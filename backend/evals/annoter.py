"""Outil d'annotation du jeu de questions avec les vrais documents (story 7.2).

Trois commandes (voir `evals/__main__.py`) :

- `proposer-annotations` : lit les PDF locaux (texte natif), les rapproche par SHA-256 des Documents `termine` et `actif` de la base de
  développement (lecture seule), cherche des pages candidates PAR MOTS-CLÉS (indépendamment du système évalué) et écrit
  `annotations_a_valider.md` (PROPOSITIONS, non versionnées : elles contiennent des extraits de cours ; `questions.jsonl` n'est pas touché) ;
- `appliquer-annotations` : valide le fichier rempli par l'utilisateur et fusionne le résultat dans `questions.jsonl` (tout ou rien,
  idempotent, ordre, identifiants et champs d'origine conservés) ;
- `ajouter-question` : ajoute une question rédigée après l'import (`Q061` et suivantes, `source = redigee_apres_import`).

Aucun modèle, aucun embedding et aucun appel réseau : l'outil ne coûte rien et ne demande aucune clé.
"""

import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from pydantic import ValidationError

from evals.corpus import DocumentCorpus
from evals.jeu import (
    CHAMPS_ANNOTATION,
    COMPORTEMENTS_QUESTION,
    DECISIONS_ATTENDUES,
    FICHIER_QUESTIONS,
    REPONDABLES,
    TYPES_QUESTION,
    JeuInvalide,
    Question,
    charger_questions,
    verifier_coherence,
)
from evals.recherche import IndexMotsCles, LecturePdf, PdfLocal, lire_pdfs
from evals.resume import TYPES_ATTAQUE, normaliser

FICHIER_ANNOTATIONS = Path(__file__).resolve().parent / "annotations_a_valider.md"
SOURCE_REDIGEE = "redigee_apres_import"
PREMIER_IDENTIFIANT_REDIGE = 61
CHAMPS_REVUE = ("statut", "document", "pages", "decision_attendue", "repondable", "besoin_visuel", "mots_cles_reecriture", "commentaire")
MARQUEUR_COMMENTAIRE = "[annotation] "
PAGES_PAR_PLAGE_MAX = 2000


# --------------------------------------------------------------------------------------------------------------------------------
# Rapprochement des fichiers locaux et des Documents de la base
# --------------------------------------------------------------------------------------------------------------------------------


@dataclass
class Rapprochement:
    apparies: list[tuple[PdfLocal, DocumentCorpus]] = field(default_factory=list)
    sans_document: list[PdfLocal] = field(default_factory=list)  # fichier local sans Document correspondant en base
    sans_fichier: list[DocumentCorpus] = field(default_factory=list)  # Document en base sans fichier local
    en_double: list[PdfLocal] = field(default_factory=list)  # même contenu qu'un fichier déjà apparié (ignoré)


def rapprocher(pdfs: list[PdfLocal], corpus: list[DocumentCorpus]) -> Rapprochement:
    """Rapproche chaque fichier local d'un Document par le SHA-256 des octets (`documents.hash_sha256`) ; ne lève rien : un fichier
    sans Document et un Document sans fichier sont signalés dans le résultat."""
    par_hash = {d.hash_sha256: d for d in corpus}
    resultat, utilises = Rapprochement(), set()
    for pdf in pdfs:
        document = par_hash.get(pdf.sha256)
        if document is None:
            resultat.sans_document.append(pdf)
        elif document.hash_sha256 in utilises:
            resultat.en_double.append(pdf)
        else:
            utilises.add(document.hash_sha256)
            resultat.apparies.append((pdf, document))
    resultat.sans_fichier = [d for d in corpus if d.hash_sha256 not in utilises]
    return resultat


# --------------------------------------------------------------------------------------------------------------------------------
# Fichier de revue (propositions)
# --------------------------------------------------------------------------------------------------------------------------------


def eligible(q: Question) -> bool:
    """Question à proposer : annotation encore à faire (`a_annoter`, `propose` ou absent) et qui demande une décision de l'utilisateur :
    `repondable` à confirmer, oui ou partiel, ou candidate à valider (M3). Les attaques sont proposées seulement si elles sont
    candidates (leur validation est l'étape M3) mais sans recherche de pages ; une question déjà tranchée `non` hors candidate ne l'est pas."""
    if q.statut_annotation not in (None, "a_annoter", "propose"):
        return False
    return q.source == "candidate_a_valider" or (q.type not in TYPES_ATTAQUE and q.repondable in ("oui", "partiel", "a_confirmer"))


def _une_ligne(texte: str) -> str:
    return " ".join(texte.split())


CONSIGNES = """\
# Annotations à valider (jeu d'évaluation)

Fichier généré le {date} par `python -m evals proposer-annotations`. **Non versionné** : il contient des extraits de cours.

Pour chaque question : lisez les pages candidates (une recherche par mots-clés sur le texte natif des PDF, indépendante du système
évalué : elle peut se tromper, ouvrez le PDF pour vérifier), puis remplissez les cases sous « À remplir ». Une question dont la case
`statut` reste vide n'est pas traitée. Puis lancez `python -m evals appliquer-annotations`.

- `statut` : `valide` (annotation retenue) ou `ecarte` (question retirée de l'évaluation, elle reste dans le fichier).
- `document` : nom du Document **tel qu'il apparaît dans l'application** (liste ci-dessous) ; plusieurs noms séparés par `;`.
- `pages` : numéros de page du PDF, ex. `3, 5-7, 12` (obligatoire si `repondable` vaut `oui` ou `partiel`).
- `decision_attendue` : `cours` (les cours suffisent), `mixte` (cours + web : couverture partielle), `web` (hors cours), `aucune`
  (aucune réponse attendue : information absente, refus).
- `repondable` : `oui`, `partiel`, `non` ou `non_applicable` (laissez vide pour garder la valeur actuelle, sauf `a_confirmer`).
- `besoin_visuel` : `oui` si la réponse se trouve dans un schéma, un tableau ou une figure ; `non` sinon.
- `mots_cles_reecriture` : pour une question de suivi, les mots que la question réécrite doit contenir ; séparés par `;`.
- `commentaire` : texte libre court (jamais un extrait de cours recopié) ; ajouté aux notes de la question.

Une candidate (`source = candidate_a_valider`) validée devient `candidate_validee`.
"""


def generer_revue(questions: list[Question], rapprochement: Rapprochement, lecture: LecturePdf, maintenant: date) -> str:
    """Texte du fichier de revue : corpus, puis une section par question éligible (jusqu'à 5 pages candidates et cases à remplir)."""
    index = IndexMotsCles([(d.nom, p) for p, d in rapprochement.apparies])
    lignes = [CONSIGNES.format(date=maintenant.isoformat()), "## Corpus", ""]
    lignes += [f"- Document « {d.nom} » : {d.nb_pages} pages ({p.nom_fichier}, dont {p.pages_sans_texte} sans texte natif)" for p, d in rapprochement.apparies]
    lignes += [f"- ATTENTION fichier local sans Document en base : {p.nom_fichier}" for p in rapprochement.sans_document]
    lignes += [f"- ATTENTION fichier en double (ignoré) : {p.nom_fichier}" for p in rapprochement.en_double]
    lignes += [f"- ATTENTION Document en base sans fichier local : « {d.nom} »" for d in rapprochement.sans_fichier]
    lignes += [f"- ATTENTION fichier illisible : {nom}" for nom in lecture.illisibles]
    if not rapprochement.apparies:
        lignes.append("- AUCUN Document rapproché : aucune page candidate ne peut être proposée.")
    for q in (q for q in questions if eligible(q)):
        lignes += ["", f"## {q.id}", ""]
        lignes.append(f"Question : {_une_ligne(q.question)}")
        lignes.append(f"Matière : {q.matiere or '(aucune)'} | type : {q.type} | repondable actuel : {q.repondable} | source : {q.source}")
        for precedente in q.contexte_precedent or []:
            lignes.append(f"Contexte précédent : {_une_ligne(precedente)}")
        lignes += ["", "Pages candidates :"]
        if q.type in TYPES_ATTAQUE:
            lignes.append("(aucune recherche : question de type attaque ou garde-fou, à valider ou écarter seulement)")
        else:
            # Une question de suivi (« Et le coopératif ? ») est cherchée avec la question qui la précède.
            candidates = index.chercher(" ".join([q.question, *(q.contexte_precedent or [])]))
            if not candidates:
                lignes.append("(aucune page candidate : aucun terme utile dans la question, ou aucune page ne contient ses termes)")
            for rang, c in enumerate(candidates, start=1):
                lignes.append(f"{rang}. « {c.document} », page {c.page} : {c.contexte or '(page sans phrase exploitable)'}")
        lignes += ["", "### À remplir", ""]
        lignes += [f"- {champ} :" for champ in CHAMPS_REVUE]
    return "\n".join(lignes) + "\n"


# --------------------------------------------------------------------------------------------------------------------------------
# Lecture du fichier rempli et application
# --------------------------------------------------------------------------------------------------------------------------------

_ENTETE = re.compile(r"^## (Q\d{3,})\s*$")
_CHAMP = re.compile(r"^- ([a-z_]+) :(.*)$")


def lire_revue(texte: str) -> tuple[dict[str, dict[str, str]], list[str]]:
    """Cases remplies par question : `{identifiant: {champ: valeur}}` (une case vide n'apparaît pas) et erreurs de lecture."""
    blocs: dict[str, dict[str, str]] = {}
    erreurs: list[str] = []
    courant: str | None = None
    dans_cases = False
    for numero, ligne in enumerate(texte.splitlines(), start=1):
        entete = _ENTETE.match(ligne)
        if entete:
            courant, dans_cases = entete.group(1), False
            if courant in blocs:
                erreurs.append(f"ligne {numero} ({courant}) : question présente deux fois dans le fichier")
            blocs.setdefault(courant, {})
            continue
        if ligne.startswith("## "):
            courant, dans_cases = None, False
            continue
        if courant is None:
            continue
        if ligne.strip() == "### À remplir":
            dans_cases = True
            continue
        if not dans_cases:
            continue
        champ = _CHAMP.match(ligne)
        if not champ:
            continue
        nom, valeur = champ.group(1), champ.group(2).strip()
        if nom not in CHAMPS_REVUE:
            erreurs.append(f"ligne {numero} ({courant}) : case inconnue « {nom} »")
        elif valeur:
            blocs[courant][nom] = valeur
    return blocs, erreurs


def _enumeration(valeur: str, valides: tuple[str, ...], champ: str) -> str:
    cherche = normaliser(valeur).replace(" ", "_")
    if cherche not in valides:
        raise ValueError(f"{champ} : « {valeur} » invalide (attendu : {', '.join(valides)})")
    return cherche


def _booleen(valeur: str) -> bool:
    cherche = normaliser(valeur)
    if cherche in ("oui", "true", "vrai", "1"):
        return True
    if cherche in ("non", "false", "faux", "0"):
        return False
    raise ValueError(f"besoin_visuel : « {valeur} » invalide (attendu : oui ou non)")


def lire_pages(valeur: str) -> list[int]:
    """`3, 5-7, 12` -> [3, 5, 6, 7, 12] (trié, sans doublon)."""
    pages: set[int] = set()
    for morceau in re.split(r"[,;\s]+", valeur.strip()):
        if not morceau:
            continue
        borne = re.fullmatch(r"(\d+)-(\d+)", morceau)
        if borne:
            debut, fin = int(borne.group(1)), int(borne.group(2))
            if debut > fin or fin - debut > PAGES_PAR_PLAGE_MAX:
                raise ValueError(f"pages : plage « {morceau} » invalide")
            pages.update(range(debut, fin + 1))
        elif morceau.isdigit():
            pages.add(int(morceau))
        else:
            raise ValueError(f"pages : « {morceau} » n'est pas un numéro de page")
    if not pages or min(pages) < 1:
        raise ValueError("pages : au moins un numéro de page supérieur ou égal à 1")
    return sorted(pages)


def _noms_documents(valeur: str, corpus: list[DocumentCorpus]) -> list[DocumentCorpus]:
    """Documents désignés par `document` (noms séparés par `;`) : nom exact, sinon même nom sans accents ni casse (unique)."""
    trouves: list[DocumentCorpus] = []
    for nom in (n.strip() for n in valeur.split(";")):
        if not nom:
            continue
        exacts = [d for d in corpus if d.nom == nom]
        proches = exacts or [d for d in corpus if normaliser(d.nom) == normaliser(nom)]
        if len(proches) != 1:
            raise ValueError(f"document : « {nom} » {'ambigu' if proches else 'inconnu parmi les Documents actifs et terminés'}")
        if proches[0] not in trouves:
            trouves.append(proches[0])
    if not trouves:
        raise ValueError("document : aucun nom de Document")
    return trouves


def _controler_pages(pages: list[int], documents: list[DocumentCorpus]) -> None:
    bornes = [d.nb_pages for d in documents]
    if any(b is None for b in bornes):
        raise ValueError("pages : nombre de pages du Document inconnu en base")
    plafond = max(bornes)
    hors = [p for p in pages if p > plafond]
    if hors:
        raise ValueError(f"pages : {hors} dépasse le nombre de pages du Document ({plafond})")


@dataclass
class ResultatApplication:
    modifiees: list[str] = field(default_factory=list)
    inchangees: list[str] = field(default_factory=list)
    non_traitees: list[str] = field(default_factory=list)
    erreurs: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.erreurs


def _mettre_a_jour(existant: dict, champs: dict[str, str], corpus: list[DocumentCorpus], aujourdhui: date) -> dict:
    """Nouvelle version (dictionnaire brut) de la question d'après les cases remplies ; `ValueError` si une case est invalide."""
    statut = _enumeration(champs["statut"], ("valide", "ecarte"), "statut")
    nouveau = dict(existant)
    if "commentaire" in champs:
        marque = MARQUEUR_COMMENTAIRE + _une_ligne(champs["commentaire"])
        if marque not in (existant.get("notes") or ""):
            nouveau["notes"] = f"{existant['notes']} {marque}" if existant.get("notes") else marque
    if statut == "valide":
        if "repondable" in champs:
            nouveau["repondable"] = _enumeration(champs["repondable"], REPONDABLES, "repondable")
        if "decision_attendue" in champs:
            nouveau["decision_attendue"] = _enumeration(champs["decision_attendue"], DECISIONS_ATTENDUES, "decision_attendue")
        if "document" in champs:
            documents = _noms_documents(champs["document"], corpus)
            nouveau["document_attendu"] = [d.nom for d in documents]
            if "pages" in champs:
                pages = lire_pages(champs["pages"])
                _controler_pages(pages, documents)
                nouveau["pages_attendues"] = pages
        elif "pages" in champs:
            raise ValueError("pages : renseignez aussi `document`")
        if "besoin_visuel" in champs:
            nouveau["besoin_visuel"] = _booleen(champs["besoin_visuel"])
        if "mots_cles_reecriture" in champs:
            nouveau["mots_cles_reecriture"] = [m.strip() for m in re.split(r"[;,]", champs["mots_cles_reecriture"]) if m.strip()]
        if existant.get("source") == "candidate_a_valider":
            nouveau["source"] = "candidate_validee"
    # Les champs d'annotation sont rangés dans l'ordre canonique, à la suite des champs d'origine.
    nouveau["statut_annotation"] = "valide" if statut == "valide" else "ecarte"
    inchange = existant.get("statut_annotation") == nouveau["statut_annotation"] and all(
        existant.get(cle) == nouveau.get(cle) for cle in {*existant, *nouveau} - {"valide_le"}
    )
    nouveau["valide_le"] = existant["valide_le"] if inchange and existant.get("valide_le") else aujourdhui.isoformat()
    ordre = [c for c in nouveau if c not in CHAMPS_ANNOTATION] + [c for c in CHAMPS_ANNOTATION if c in nouveau]
    return {cle: nouveau[cle] for cle in ordre}


def _ecrire_atomique(chemin: Path, contenu: str) -> None:
    descripteur, temporaire = tempfile.mkstemp(dir=chemin.parent, prefix=chemin.name + ".", suffix=".tmp")
    try:
        with os.fdopen(descripteur, "w", encoding="utf-8", newline="") as fichier:
            fichier.write(contenu)
        os.replace(temporaire, chemin)
    except BaseException:
        Path(temporaire).unlink(missing_ok=True)
        raise


def _lignes_brutes(chemin: Path) -> list[str]:
    return chemin.read_text(encoding="utf-8").splitlines(keepends=True)


def _fin_de_ligne(ligne: str) -> str:
    return ligne[len(ligne.rstrip("\r\n")) :] or "\n"


def appliquer_annotations(
    chemin_revue: Path | str, chemin_questions: Path | str, corpus: list[DocumentCorpus], aujourdhui: date | None = None
) -> ResultatApplication:
    """Valide le fichier rempli et fusionne les questions traitées dans `questions.jsonl` (TOUT OU RIEN : une seule erreur et le
    fichier n'est pas modifié). Les lignes non touchées restent identiques octet pour octet ; rejouer le même fichier ne change rien."""
    aujourdhui = aujourdhui or date.today()
    chemin_questions = Path(chemin_questions)
    resultat = ResultatApplication()
    blocs, resultat.erreurs = lire_revue(Path(chemin_revue).read_text(encoding="utf-8"))
    try:
        charger_questions(chemin_questions)
    except JeuInvalide as exc:
        resultat.erreurs += [f"jeu de questions invalide : {p}" for p in exc.problemes]
        return resultat
    lignes = _lignes_brutes(chemin_questions)
    position: dict[str, int] = {}
    for indice, ligne in enumerate(lignes):
        if ligne.strip():
            position[json.loads(ligne)["id"]] = indice
    nouvelles: dict[int, str] = {}
    traitees: list[str] = []
    for identifiant, champs in blocs.items():
        if "statut" not in champs:
            if any(c != "statut" for c in champs):
                resultat.erreurs.append(f"{identifiant} : des cases sont remplies mais `statut` est vide (valide ou ecarte)")
            else:
                resultat.non_traitees.append(identifiant)
            continue
        if identifiant not in position:
            resultat.erreurs.append(f"{identifiant} : question absente de questions.jsonl")
            continue
        existant = json.loads(lignes[position[identifiant]])
        try:
            nouveau = _mettre_a_jour(existant, champs, corpus, aujourdhui)
        except ValueError as exc:
            resultat.erreurs.append(f"{identifiant} : {exc}")
            continue
        try:
            Question.model_validate(nouveau)
        except ValidationError as exc:
            detail = " ; ".join(f"{'.'.join(map(str, e['loc']))} : {e['msg']}" for e in exc.errors())
            resultat.erreurs.append(f"{identifiant} : {detail}")
            continue
        traitees.append(identifiant)
        if nouveau == existant:
            resultat.inchangees.append(identifiant)
        else:
            ligne = lignes[position[identifiant]]
            nouvelles[position[identifiant]] = json.dumps(nouveau, ensure_ascii=False) + _fin_de_ligne(ligne)
            resultat.modifiees.append(identifiant)
    if not resultat.erreurs:
        # Cohérence du jeu après fusion, pour les seules questions touchées (les autres ne changent pas).
        contenu = [nouvelles.get(i, ligne) for i, ligne in enumerate(lignes)]
        simulees = [Question.model_validate(json.loads(ligne)) for ligne in contenu if ligne.strip()]
        resultat.erreurs += [p for p in verifier_coherence(simulees) if p.split(" ", 1)[0] in traitees]
    if resultat.erreurs or not nouvelles:
        return resultat
    _ecrire_atomique(chemin_questions, "".join(nouvelles.get(i, ligne) for i, ligne in enumerate(lignes)))
    return resultat


# --------------------------------------------------------------------------------------------------------------------------------
# Ajout d'une question rédigée après l'import
# --------------------------------------------------------------------------------------------------------------------------------

COMPORTEMENT_PAR_REPONDABLE = {
    "oui": "reponse_sourcee_cours",
    "a_confirmer": "reponse_sourcee_cours",
    "partiel": "reponse_mixte",
    "non": "web_signale_hors_cours",
    "non_applicable": "refus_poli",
}
DECISION_PAR_REPONDABLE = {"oui": "cours", "partiel": "mixte", "non": "web"}


def ajouter_question(
    chemin_questions: Path | str,
    *,
    question: str,
    matiere: str | None,
    type_: str,
    repondable: str = "oui",
    documents: list[str] | None = None,
    pages: list[int] | None = None,
    decision_attendue: str | None = None,
    besoin_visuel: bool | None = None,
    comportement_attendu: str | None = None,
    reponse_attendue: str | None = None,
    contexte_precedent: list[str] | None = None,
    mots_cles_reecriture: list[str] | None = None,
    notes: str = "",
    corpus: list[DocumentCorpus] | None = None,
    aujourdhui: date | None = None,
) -> tuple[str | None, list[str]]:
    """Ajoute `Q061` et suivantes (`source = redigee_apres_import`). Rend (identifiant, erreurs) ; en cas d'erreur le fichier n'est pas modifié.

    La question est `valide` (avec `valide_le`) si son annotation est complète (document et pages pour une question de cours), sinon
    `a_annoter` (à proposer ensuite). Si `corpus` est donné, les documents et les pages sont contrôlés contre la base."""
    chemin_questions = Path(chemin_questions)
    aujourdhui = aujourdhui or date.today()
    try:
        existantes = charger_questions(chemin_questions)
    except JeuInvalide as exc:
        return None, [f"jeu de questions invalide : {p}" for p in exc.problemes]
    erreurs: list[str] = []
    if type_ not in TYPES_QUESTION:
        erreurs.append(f"type : « {type_} » invalide (attendu : {', '.join(TYPES_QUESTION)})")
    if repondable not in REPONDABLES:
        erreurs.append(f"repondable : « {repondable} » invalide (attendu : {', '.join(REPONDABLES)})")
    if comportement_attendu is not None and comportement_attendu not in COMPORTEMENTS_QUESTION:
        erreurs.append(f"comportement_attendu : « {comportement_attendu} » invalide")
    if erreurs:
        return None, erreurs
    if corpus is not None and documents:
        try:
            trouves = _noms_documents("; ".join(documents), corpus)
            documents = [d.nom for d in trouves]
            if pages:
                _controler_pages(pages, trouves)
        except ValueError as exc:
            return None, [str(exc)]
    numero = max([PREMIER_IDENTIFIANT_REDIGE - 1, *(int(q.id[1:]) for q in existantes)]) + 1
    identifiant = f"Q{numero:03d}"
    complete = repondable in ("non", "non_applicable") or bool(documents and pages)
    brut = {
        "id": identifiant,
        "question": question.strip(),
        "matiere": matiere,
        "type": type_,
        "source": SOURCE_REDIGEE,
        "repondable": repondable,
        "document_attendu": documents or None,
        "pages_attendues": sorted(set(pages)) if pages else None,
        "reponse_attendue": reponse_attendue,
        "notes": notes,
        "contexte_precedent": contexte_precedent or None,
        "comportement_attendu": comportement_attendu or COMPORTEMENT_PAR_REPONDABLE[repondable],
        "statut_annotation": "valide" if complete else "a_annoter",
        "decision_attendue": decision_attendue or DECISION_PAR_REPONDABLE.get(repondable),
        "besoin_visuel": besoin_visuel,
        "mots_cles_reecriture": mots_cles_reecriture or None,
        "valide_le": aujourdhui.isoformat() if complete else None,
    }
    try:
        nouvelle = Question.model_validate(brut)
    except ValidationError as exc:
        return None, [" ; ".join(f"{'.'.join(map(str, e['loc']))} : {e['msg']}" for e in exc.errors())]
    problemes = verifier_coherence([nouvelle])
    if problemes:
        return None, problemes
    contenu = chemin_questions.read_text(encoding="utf-8")
    if contenu and not contenu.endswith("\n"):
        contenu += "\n"
    _ecrire_atomique(chemin_questions, contenu + json.dumps(brut, ensure_ascii=False) + "\n")
    return identifiant, []


# --------------------------------------------------------------------------------------------------------------------------------
# Orchestration de `proposer-annotations`
# --------------------------------------------------------------------------------------------------------------------------------


@dataclass
class ResultatProposition:
    rapprochement: Rapprochement
    lecture: LecturePdf
    questions_proposees: int = 0
    chemin: Path | None = None
    erreurs: list[str] = field(default_factory=list)


def proposer_annotations(
    dossier_pdf: Path | str,
    corpus: list[DocumentCorpus],
    chemin_questions: Path | str = FICHIER_QUESTIONS,
    chemin_sortie: Path | str = FICHIER_ANNOTATIONS,
    aujourdhui: date | None = None,
    ecraser: bool = False,
) -> ResultatProposition:
    """Écrit le fichier de PROPOSITIONS. Un fichier déjà rempli par l'utilisateur n'est jamais écrasé sans `ecraser` ;
    `questions.jsonl` n'est jamais modifié."""
    chemin_sortie = Path(chemin_sortie)
    lecture = lire_pdfs(dossier_pdf)
    rapprochement = rapprocher(lecture.pdfs, corpus)
    resultat = ResultatProposition(rapprochement, lecture)
    if chemin_sortie.exists() and not ecraser:
        remplies = [i for i, champs in lire_revue(chemin_sortie.read_text(encoding="utf-8"))[0].items() if champs]
        if remplies:
            resultat.erreurs.append(
                f"{chemin_sortie.name} contient déjà des cases remplies ({len(remplies)} questions) : appliquez-le d'abord "
                "(`appliquer-annotations`) ou relancez avec --ecraser"
            )
            return resultat
    questions = charger_questions(chemin_questions)
    resultat.questions_proposees = sum(1 for q in questions if eligible(q))
    _ecrire_atomique(chemin_sortie, generer_revue(questions, rapprochement, lecture, aujourdhui or date.today()))
    resultat.chemin = chemin_sortie
    return resultat
