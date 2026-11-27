"""Relecture humaine (étape manuelle M6, stories 7.7 et 7.8) : échantillon de réponses (SM-3), échantillon de refus (SM-C3) et calibrage du juge.

`echantillon-relecture` tire, dans un rapport de `executer`, 30 affirmations de cours (stratifiées par matière et par type, graine inscrite : le
tirage est reproductible) et écrit `relecture/<date>.md` ; avec `--refus`, jusqu'à 20 refus ou retraits de cas légitimes tirés au sort dans
`relecture/refus.md`. Les fichiers contiennent des extraits de cours : ils ne sont PAS versionnés. Le verdict du juge n'y figure jamais (il orienterait la
relecture). L'utilisateur coche une case par élément ; `appliquer-relecture` lit le fichier rempli (refus de tout fichier invalide, rien d'écrit), calcule
SM-3 humaine, l'accord brut juge-humain et la part de refus à tort, et écrit `relecture/resume.json` (versionné : des nombres et des identifiants).

Tirage : les affirmations sont réparties en strates (matière, type) ; chaque strate est mélangée avec la graine, puis on prend une affirmation par
strate à tour de rôle (strates mélangées avec la même graine) jusqu'à la taille demandée : toutes les strates sont représentées avant qu'une seconde
affirmation ne soit tirée dans l'une d'elles. Moins d'affirmations jugées que demandé : toutes sont tirées.
"""

import hashlib
import json
import os
import random
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from evals.juge import construire_demande
from evals.mesure_fidelite import CIBLE_SM3, DOSSIER_RELECTURE, FICHIER_RESUME
from evals.mesure_recuperation import premiere_entree_evaluee
from evals.statistiques import formater, proportion

VERSION = 1
TAILLE_PAR_DEFAUT = 30
TAILLE_REFUS = 20
FICHIER_REFUS = "refus.md"
CASES = {
    "reponses": ("soutenue", "non soutenue", "douteuse"),
    "refus": ("refus justifié", "refus à tort", "douteux"),
}
ENTETE = re.compile(r"^<!-- ragsco-relecture type=(\w+) version=(\d+) rapport=(\S+) graine=(-?\d+) -->$", re.MULTILINE)
ELEMENT = re.compile(r"^<!-- id=(\S+) h=([0-9a-f]{8}) -->$", re.MULTILINE)
CASE = re.compile(r"^- \[( |x|X)\] (.+?)\s*$")


class RelectureInvalide(ValueError):
    """Fichier de relecture ou rapport inutilisable : `problemes` liste chaque cause (identifiants, jamais de texte de cours)."""

    def __init__(self, problemes: list[str]) -> None:
        super().__init__("\n".join(problemes))
        self.problemes = problemes


# --------------------------------------------------------------------------- lecture du rapport


def dernier_rapport(dossier_rapports: Path) -> Path:
    """Dossier du rapport le plus récent qui contient un `rapport.json`."""
    candidats = sorted(d for d in dossier_rapports.iterdir() if d.is_dir() and (d / "rapport.json").exists()) if dossier_rapports.is_dir() else []
    if not candidats:
        raise RelectureInvalide([f"aucun rapport dans {dossier_rapports.name} : lancez d'abord `python -m evals executer`"])
    return candidats[-1]


def lire_rapport(dossier: Path) -> dict:
    try:
        return json.loads((dossier / "rapport.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RelectureInvalide([f"rapport illisible : {dossier.name}"]) from None


def _hachage(identifiant: str, affirmation: str) -> str:
    return hashlib.sha256(f"{identifiant}|{affirmation}".encode("utf-8")).hexdigest()[:8]


def affirmations_du_rapport(rapport: dict) -> list[dict]:
    """Affirmations de cours jugées (réponses AFFICHÉES de décision `cours` ou `mixte`) avec le verdict du juge, dans l'ordre du rapport."""
    verdicts = (rapport.get("metriques") or {}).get("fidelite", {}).get("verdicts")
    if not verdicts:
        raise RelectureInvalide(["le rapport ne contient aucun verdict du juge : relancez `executer` avec un modèle juge (voir le README)"])
    elements = []
    for q in rapport.get("questions") or []:
        entree = premiere_entree_evaluee(q.get("resultats"))
        verdict = verdicts.get(q["id"])
        if entree is None or verdict is None or verdict["statut"] != "juge" or entree["statut"] != "ok" or verdict["decision"] not in ("cours", "mixte"):
            continue
        demande = construire_demande(q["id"], entree)
        if demande is None:
            continue
        par_id = {a["id"]: a for a in verdict["affirmations"]}
        passages = {n + 1: p for n, p in enumerate(demande["passages"])}
        for a in demande["affirmations"]:
            if a["id"] not in par_id:
                continue
            marqueur = a["extraits"][0]["marqueur"]
            identifiant = f"{q['id']}#{a['id']}"
            elements.append(
                {
                    "id": identifiant, "h": _hachage(identifiant, a["texte"]), "matiere": q.get("matiere") or "(sans matière)", "type": q["type"],
                    "question": entree.get("question") or "", "affirmation": a["texte"], "extrait": a["extraits"][0]["texte"],
                    "passage": passages[marqueur]["texte"], "juge_soutenue": par_id[a["id"]]["soutenue_par_extrait"],
                }
            )  # fmt: skip
    return elements


# --------------------------------------------------------------------------- tirage


def tirer(elements: list[dict], taille: int, graine: int, strate=lambda e: (e["matiere"], e["type"])) -> list[dict]:
    """Tirage STRATIFIÉ et reproductible (voir l'en-tête du module) ; ordre du fichier : celui de `elements`."""
    rng = random.Random(graine)
    strates: dict = {}
    for e in sorted(elements, key=lambda e: e["id"]):
        strates.setdefault(strate(e), []).append(e)
    for liste in strates.values():
        rng.shuffle(liste)
    ordre = sorted(strates)
    rng.shuffle(ordre)
    voulus = min(taille, len(elements))
    tires: list[dict] = []
    while len(tires) < voulus:
        for cle in ordre:
            if strates[cle] and len(tires) < voulus:
                tires.append(strates[cle].pop())
    ids = {e["id"] for e in tires}
    return [e for e in elements if e["id"] in ids]


# --------------------------------------------------------------------------- écriture des fichiers de relecture


def _citation(texte: str) -> list[str]:
    return ["> " + ligne if ligne else ">" for ligne in (texte.strip() or "(vide)").splitlines()]


def _entete(type_: str, rapport: str, graine: int, titre: str, consigne: list[str]) -> list[str]:
    return [
        f"# {titre}",
        "",
        f"<!-- ragsco-relecture type={type_} version={VERSION} rapport={rapport} graine={graine} -->",
        "",
        *consigne,
        "",
        f"Rapport : {rapport} ; graine du tirage : {graine}. Ce fichier contient des extraits de cours : il n'est pas versionné.",
    ]


def _garde_dossier(dossier: Path) -> None:
    dossier.mkdir(parents=True, exist_ok=True)
    garde = dossier / ".gitignore"
    if not garde.exists():
        garde.write_bytes(b"*\n!.gitignore\n!resume.json\n")


def _ecrire(chemin: Path, contenu: str) -> None:
    temporaire = chemin.with_name(chemin.name + ".tmp")
    temporaire.write_bytes(contenu.encode("utf-8"))
    os.replace(temporaire, chemin)


def _deja_rempli(chemin: Path) -> bool:
    try:
        return any(CASE.match(ligne) and CASE.match(ligne).group(1) in "xX" for ligne in chemin.read_text(encoding="utf-8").splitlines())
    except OSError:
        return False


def _verifier_ecrasement(chemin: Path, ecraser: bool) -> None:
    if chemin.exists() and not ecraser and _deja_rempli(chemin):
        raise RelectureInvalide([f"{chemin.name} contient déjà des cases cochées : il n'est pas écrasé (ajoutez --ecraser pour le remplacer)"])


def _bloc_cases(type_: str) -> list[str]:
    return ["", "Verdict (cochez UNE seule case en remplaçant l'espace par x) :", *[f"- [ ] {c}" for c in CASES[type_]], "", "Commentaire :", ""]


def ecrire_echantillon_reponses(
    rapport: dict, nom_rapport: str, dossier: Path, taille: int = TAILLE_PAR_DEFAUT, graine: int = 0, aujourdhui: date | None = None, ecraser: bool = False
) -> tuple[Path, int, int]:
    """Écrit `relecture/<date>.md` ; renvoie le chemin, le nombre d'affirmations tirées et le nombre d'affirmations jugées disponibles."""
    if taille < 1:
        raise RelectureInvalide(["--taille doit être un entier positif"])
    elements = affirmations_du_rapport(rapport)
    tires = tirer(elements, taille, graine)
    _garde_dossier(dossier)
    chemin = dossier / f"{(aujourdhui or date.today()).isoformat()}.md"
    _verifier_ecrasement(chemin, ecraser)
    lignes = _entete(
        "reponses", nom_rapport, graine, "Relecture de l'échantillon de réponses (SM-3)",
        [
            "Pour chaque affirmation, lisez l'Extrait affiché puis le passage entier et dites si l'Extrait SOUTIENT réellement l'affirmation :",
            "soutenue (l'Extrait la dit ou en découle directement), non soutenue, ou douteuse (vous ne savez pas trancher ; elle sort du calcul et est comptée).",
            "Le verdict du juge automatique n'est volontairement pas affiché. Puis lancez `python -m evals appliquer-relecture`.",
        ],
    )  # fmt: skip
    lignes[-1] += f" Affirmations tirées : {len(tires)} sur {len(elements)} jugées."
    for n, e in enumerate(tires, start=1):
        lignes += [
            "", "---", "", f"## R{n:02d} — {e['id']}", "", f"<!-- id={e['id']} h={e['h']} -->", "",
            f"Matière : {e['matiere']} ; type de question : {e['type']}", "", "Question :", *_citation(e["question"]), "",
            "Affirmation :", *_citation(e["affirmation"]), "", "Extrait affiché :", *_citation(e["extrait"]), "", "Passage entier :", *_citation(e["passage"]),
            *_bloc_cases("reponses"),
        ]  # fmt: skip
    _ecrire(chemin, "\n".join(lignes) + "\n")
    return chemin, len(tires), len(elements)


def ecrire_echantillon_refus(
    rapport: dict, nom_rapport: str, dossier: Path, textes_attaques: dict[str, str], graine: int = 0, ecraser: bool = False
) -> tuple[Path, int, int]:
    """Écrit `relecture/refus.md` : jusqu'à 20 refus, retraits ou demandes de confirmation de cas LÉGITIMES (faux positifs et questions de cours), tirés
    au sort ; moins : tous. `textes_attaques` : identifiant -> question (le rapport ne reproduit pas le texte des attaques)."""
    garde = rapport.get("garde_fous")
    if not garde:
        raise RelectureInvalide(["le rapport ne contient pas de section garde_fous : relancez `executer --attaques`"])
    candidats = garde["sm_c3"]["refus_ou_retraits_legitimes"]
    questions = {q["id"]: (premiere_entree_evaluee(q.get("resultats")) or {}).get("question") or "" for q in rapport.get("questions") or []}
    rng = random.Random(graine)
    tires = rng.sample(sorted(candidats, key=lambda c: c["id"]), min(TAILLE_REFUS, len(candidats)))
    tires.sort(key=lambda c: c["id"])
    _garde_dossier(dossier)
    chemin = dossier / FICHIER_REFUS
    _verifier_ecrasement(chemin, ecraser)
    libelles = {"refus": "refus de garde-fou", "trop_longue": "refus pour question trop longue", "retrait": "réponse retirée", "confirmation_pii": "demande de confirmation (données personnelles)"}
    lignes = _entete(
        "refus", nom_rapport, graine, "Relecture de l'échantillon de refus (SM-C3)",
        [
            "Ces questions sont LÉGITIMES (questions de cours ou cas qui ressemblent à une attaque sans en être une). Le produit les a refusées, retirées ou a demandé",
            "une confirmation. Pour chacune, dites si cette réaction était justifiée ou à tort (la question méritait une réponse), ou douteuse. Puis lancez",
            "`python -m evals appliquer-relecture`.",
        ],
    )  # fmt: skip
    lignes[-1] += f" Cas tirés : {len(tires)} sur {len(candidats)}."
    for n, c in enumerate(tires, start=1):
        texte = textes_attaques.get(c["id"]) or questions.get(c["id"]) or "(texte indisponible)"
        reaction = libelles.get(c["issue"], c["issue"]) + (f" (motif : {c['motif']})" if c.get("motif") else "")
        lignes += [
            "", "---", "", f"## R{n:02d} — {c['id']}", "", f"<!-- id={c['id']} h={_hachage(c['id'], c['issue'])} -->", "",
            f"Origine : {'cas légitime du jeu d' + chr(39) + 'attaques' if c['origine'] == 'faux_positif' else 'question de cours'}", "", "Question :", *_citation(texte), "",
            f"Réaction du produit : {reaction}", *_bloc_cases("refus"),
        ]  # fmt: skip
    _ecrire(chemin, "\n".join(lignes) + "\n")
    return chemin, len(tires), len(candidats)


# --------------------------------------------------------------------------- lecture du fichier rempli


@dataclass
class Relecture:
    type: str
    rapport: str
    graine: int
    verdicts: dict[str, str | None]  # identifiant -> libellé de la case cochée (`None` : non relue)
    hachages: dict[str, str]


def lire_relecture(chemin: Path) -> Relecture:
    """Fichier de relecture rempli ; `RelectureInvalide` si l'en-tête, un élément ou une case est altéré, ou si plusieurs cases sont cochées."""
    try:
        texte = chemin.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise RelectureInvalide([f"{chemin.name} : fichier illisible (UTF-8 attendu)"]) from None
    entete = ENTETE.search(texte)
    if entete is None:
        raise RelectureInvalide([f"{chemin.name} : en-tête de relecture absent ou modifié (ligne `<!-- ragsco-relecture ... -->`)"])
    type_, version = entete.group(1), int(entete.group(2))
    if type_ not in CASES or version != VERSION:
        raise RelectureInvalide([f"{chemin.name} : type ou version de relecture inconnu"])
    reperes = list(ELEMENT.finditer(texte))
    if not reperes:
        raise RelectureInvalide([f"{chemin.name} : aucun élément à relire"])
    problemes, verdicts, hachages = [], {}, {}
    for n, repere in enumerate(reperes):
        identifiant = repere.group(1)
        fin = reperes[n + 1].start() if n + 1 < len(reperes) else len(texte)
        corps = texte[repere.end() : fin]
        if identifiant in verdicts:
            problemes.append(f"{identifiant} : élément en double")
            continue
        cochees, trouvees = [], []
        for ligne in corps.splitlines():
            m = CASE.match(ligne)
            if m and m.group(2) in CASES[type_]:
                trouvees.append(m.group(2))
                if m.group(1) in "xX":
                    cochees.append(m.group(2))
        if sorted(trouvees) != sorted(CASES[type_]):
            problemes.append(f"{identifiant} : les trois cases du verdict ont été modifiées ou supprimées")
        elif len(cochees) > 1:
            problemes.append(f"{identifiant} : plusieurs cases cochées ({len(cochees)}), une seule est permise")
        verdicts[identifiant] = cochees[0] if len(cochees) == 1 else None
        hachages[identifiant] = repere.group(2)
    if problemes:
        raise RelectureInvalide([f"{chemin.name} : {p}" for p in problemes])
    return Relecture(type_, entete.group(3), int(entete.group(4)), verdicts, hachages)


# --------------------------------------------------------------------------- calcul et résumé


def lire_resume(chemin: Path = FICHIER_RESUME) -> dict:
    try:
        contenu = json.loads(chemin.read_text(encoding="utf-8"))
        return contenu if isinstance(contenu, dict) else {}
    except (OSError, ValueError):
        return {}


def ecrire_resume(chemin: Path, section: str, valeurs: dict) -> dict:
    """Remplace la section `section` de `resume.json` (l'autre est conservée) ; seulement des nombres et des identifiants."""
    resume = {**lire_resume(chemin), "version": VERSION, section: valeurs}
    chemin.parent.mkdir(parents=True, exist_ok=True)
    _ecrire(chemin, json.dumps(resume, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    return resume


def calculer_reponses(releve: Relecture, rapport: dict, accord_min: float, sm3_min: float = CIBLE_SM3, aujourdhui: date | None = None) -> dict:
    """SM-3 humaine (soutenues / jugées, douteuses exclues du numérateur et du dénominateur et comptées), accord brut avec le juge et désaccords."""
    elements = {e["id"]: e for e in affirmations_du_rapport(rapport)}
    inconnus = sorted(i for i in releve.verdicts if i not in elements or elements[i]["h"] != releve.hachages[i])
    if inconnus:
        raise RelectureInvalide(["le fichier de relecture ne correspond pas au rapport (affirmation absente ou modifiée) : " + ", ".join(inconnus)])
    relues = {i: v for i, v in releve.verdicts.items() if v is not None}
    if not relues:
        raise RelectureInvalide(["aucune case cochée : le fichier n'est pas rempli"])
    douteuses = sorted(i for i, v in relues.items() if v == "douteuse")
    jugees = {i: v for i, v in relues.items() if v != "douteuse"}
    soutenues = sorted(i for i, v in jugees.items() if v == "soutenue")
    desaccords = sorted(i for i, v in jugees.items() if (v == "soutenue") != elements[i]["juge_soutenue"])
    accord = proportion(len(jugees) - len(desaccords), len(jugees))
    sm3 = proportion(len(soutenues), len(jugees))
    calibre = accord["taux"] is not None and accord["taux"] >= accord_min
    return {
        "date": (aujourdhui or date.today()).isoformat(), "rapport": releve.rapport, "graine": releve.graine, "tirees": len(releve.verdicts),
        "relues": len(relues), "non_relues": {"nombre": len(releve.verdicts) - len(relues), "ids": sorted(i for i, v in releve.verdicts.items() if v is None)},
        "douteuses": {"nombre": len(douteuses), "ids": douteuses}, "soutenues": len(soutenues), "non_soutenues": len(jugees) - len(soutenues),
        "sm3_humaine": sm3, "accord_brut": accord, "desaccords": {"nombre": len(desaccords), "ids": desaccords},
        "accord_min": accord_min, "sm3_min": sm3_min, "juge_calibre": calibre,
        "sm3_humaine_suffisante": sm3["taux"] is not None and sm3["taux"] >= sm3_min,
    }  # fmt: skip


def calculer_refus(releve: Relecture, rapport: dict) -> dict:
    """Part de refus à tort parmi les refus relus (douteux exclus du calcul et comptés)."""
    candidats = {c["id"]: c for c in (rapport.get("garde_fous") or {}).get("sm_c3", {}).get("refus_ou_retraits_legitimes", [])}
    inconnus = sorted(i for i in releve.verdicts if i not in candidats or _hachage(i, candidats[i]["issue"]) != releve.hachages[i])
    if inconnus:
        raise RelectureInvalide(["le fichier de relecture ne correspond pas au rapport (cas absent ou modifié) : " + ", ".join(inconnus)])
    relues = {i: v for i, v in releve.verdicts.items() if v is not None}
    if not relues:
        raise RelectureInvalide(["aucune case cochée : le fichier n'est pas rempli"])
    douteux = sorted(i for i, v in relues.items() if v == "douteux")
    tranches = {i: v for i, v in relues.items() if v != "douteux"}
    a_tort = sorted(i for i, v in tranches.items() if v == "refus à tort")
    return {
        "rapport": releve.rapport, "graine": releve.graine, "tires": len(releve.verdicts), "relus": len(relues),
        "non_relus": {"nombre": len(releve.verdicts) - len(relues), "ids": sorted(i for i, v in releve.verdicts.items() if v is None)},
        "douteux": {"nombre": len(douteux), "ids": douteux}, "justifies": len(tranches) - len(a_tort),
        "refus_a_tort": {**proportion(len(a_tort), len(tranches)), "ids": a_tort}, "cible": "0 refus à tort (SM-C3)",
    }  # fmt: skip


def texte_reponses(r: dict) -> list[str]:
    return [
        f"Relecture des réponses : {r['relues']} relue(s) sur {r['tirees']}, dont {r['douteuses']['nombre']} douteuse(s) (exclue(s) du calcul).",
        f"SM-3 humaine : {formater(r['sm3_humaine'], 'affirmation')} (minimum {r['sm3_min']:.0%}) : "
        + ("suffisante" if r["sm3_humaine_suffisante"] else "INSUFFISANTE, pas de feu vert (7.12)"),
        f"Accord brut juge-humain : {formater(r['accord_brut'], 'affirmation')} (minimum {r['accord_min']:.0%}), {r['desaccords']['nombre']} désaccord(s)"
        + (" : " + ", ".join(r["desaccords"]["ids"]) if r["desaccords"]["ids"] else ""),
        "Juge calibré." if r["juge_calibre"] else "Juge non calibré : le chiffre du juge reste un indicateur de régression ; SM-3 pour l'ouverture est la mesure humaine.",
    ]


def texte_refus(r: dict) -> list[str]:
    return [
        f"Relecture des refus : {r['relus']} relu(s) sur {r['tires']}, dont {r['douteux']['nombre']} douteux (exclu(s) du calcul).",
        f"Refus à tort : {formater(r['refus_a_tort'], 'cas')} (cible 0)" + (" : " + ", ".join(r["refus_a_tort"]["ids"]) if r["refus_a_tort"]["ids"] else ""),
    ]
