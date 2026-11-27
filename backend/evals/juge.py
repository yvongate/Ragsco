"""Juge de fidélité (story 7.7) : demandes de jugement construites depuis la trace, message du juge, lecture STRICTE de sa sortie, adaptateurs
(simulé, OpenAI) et boucle plafonnée par le coût.

Principes (voir `evals/prompts/juge_fidelite_v1.py` pour la consigne) :

- le juge ne voit que la réponse, les Extraits cités, les passages fournis et les résultats web fournis : jamais la décision attendue, le
  comportement attendu ni l'annotation du jeu ;
- tout contenu non fiable (réponse, Extrait, passage, résultat web) entre dans des blocs de données de `app.modules.chat.blocs`
  (`blocs_de_fondement`, `blocs_de_donnees` : la neutralisation du produit, aucune autre) ;
- sortie JSON stricte : toute sortie hors schéma (champ en trop ou manquant, type faux, identifiant inconnu ou répété, verdict incohérent) rend
  la réponse « non jugée » avec sa cause ; jamais « soutenue » par défaut ;
- UN appel par réponse affichée ou retirée (toutes ses affirmations de cours ensemble) : le nombre d'appels est celui des réponses jugeables ;
  son coût (jetons x tarif du modèle juge) entre dans le plafond de la story 7.4 ; à 100 % du plafond, les réponses restantes sont « non jugées »
  (cause `plafond_cout`) et reprises par `--reprendre` sans refacturer celles déjà jugées ;
- température 0 ; aucun passage de cours n'est envoyé ailleurs qu'à OpenAI (seul `JugeOpenAI` sort du processus).
"""

import json
import math
import os
import re
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from app.modules.chat.blocs import blocs_de_donnees, blocs_de_fondement
from app.ports.llm_client import ErreurLLM, Usage
from app.ports.retriever import PassageTrouve
from app.ports.web_search import ResultatWeb
from evals.cout import TarifManquant, Tarifs
from evals.prompts import juge_fidelite_v1

EXTRAIT_MAX = 400
PLAFOND_PASSAGE_JUGE = 4000
PLAFOND_REPONSE_JUGE = 6000
MARQUEUR = re.compile(r"\[(\d+)\]")
SEGMENTS = re.compile(r"(?<=[.!?…])\s+|\n+")
CAUSES_DEFINITIVES = ("sortie_non_conforme", "trace_sans_texte")  # une reprise ne les refacture pas

# La télémétrie de DeepEval (non utilisé, voir le prompt) et de toute bibliothèque d'évaluation reste désactivée dans l'environnement de la commande.
VARIABLES_SANS_TELEMETRIE = {"DEEPEVAL_TELEMETRY_OPT_OUT": "YES", "DO_NOT_TRACK": "1"}


def desactiver_telemetrie() -> None:
    """À appeler au démarrage de la commande : aucune télémétrie, aucune synchronisation avec un service en ligne."""
    for nom, valeur in VARIABLES_SANS_TELEMETRIE.items():
        os.environ.setdefault(nom, valeur)


class VerdictInvalide(ValueError):
    """Sortie du juge hors schéma : `cause` est un code court, jamais un texte de la réponse."""

    def __init__(self, cause: str = "sortie_non_conforme") -> None:
        super().__init__(cause)
        self.cause = cause


# --------------------------------------------------------------------------- demandes de jugement


def decouper(texte: str) -> list[str]:
    return [s.strip() for s in SEGMENTS.split(texte or "") if s and s.strip()]


def _extrait(passage_texte: str, source: dict | None) -> tuple[str, bool]:
    """Extrait cité (400 caractères au plus) d'après les décalages de la Source ; sinon, début du passage (`reconstitue` vrai)."""
    if source is not None:
        debut, fin = source.get("extrait_debut"), source.get("extrait_fin")
        if isinstance(debut, int) and isinstance(fin, int) and not isinstance(debut, bool) and 0 <= debut < fin <= len(passage_texte):
            return passage_texte[debut:fin][:EXTRAIT_MAX], False
    return passage_texte[:EXTRAIT_MAX], True


def construire_demande(question_id: str, entree: dict) -> dict | None:
    """Demande de jugement d'UNE exécution, ou `None` (réponse non jugeable : refus, confirmation, aveu `AUCUNE_SOURCE_FIABLE`, erreur).
    Jugeables : réponse AFFICHÉE (statut `ok`) et réponse RETIRÉE dont le texte est gardé dans la trace locale (`texte_retire`)."""
    if entree.get("statut_execution") != "evalue":
        return None
    trace = entree.get("trace") or {}
    decision = trace.get("decision") or entree.get("decision")
    if decision not in ("cours", "mixte", "web"):
        return None
    if entree["statut"] == "ok" and entree.get("issue") != "AUCUNE_SOURCE_FIABLE":
        texte, retiree = trace.get("texte_final") or entree.get("texte") or "", False
    elif entree["statut"] == "retiree" and trace.get("texte_retire"):
        texte, retiree = trace["texte_retire"], True
    else:
        return None
    if not texte.strip():
        return None
    retenus = list(trace.get("passages_retenus") or [])
    textes = trace.get("textes_passages") or {}
    sources = {s.get("ordre"): s for s in trace.get("sources") or [] if s.get("type") in ("cours", "visuel")}
    passages = [
        {"nom_document": p.get("nom_document") or "", "page": p.get("page") or 0, "modalite": p.get("modalite"), "texte": textes.get(p.get("passage_id"))}
        for p in retenus
    ]
    manque = any(p["texte"] is None for p in passages)
    for p in passages:
        p["texte"] = p["texte"] or ""
    affirmations: list[dict] = []
    annotee: list[str] = []
    reconstitue = False
    for segment in decouper(texte):
        marqueurs = sorted({int(n) for n in MARQUEUR.findall(segment) if 1 <= int(n) <= len(retenus)})
        if not marqueurs:
            annotee.append(segment)
            continue
        numero = len(affirmations) + 1
        extraits = []
        for n in marqueurs:
            extrait, approx = _extrait(passages[n - 1]["texte"], sources.get(n))
            reconstitue = reconstitue or approx
            extraits.append({"marqueur": n, "texte": extrait})
        affirmations.append({"id": numero, "texte": segment, "marqueurs": marqueurs, "extraits": extraits})
        annotee.append(f"(A{numero}) {segment}")
    web = [
        {"titre": r.get("titre") or "", "domaine": r.get("domaine") or "", "extrait": r.get("extrait") or "", "url": r.get("url") or ""}
        for r in (trace.get("web") or {}).get("resultats") or []
        if isinstance(r, dict)
    ]
    return {
        "id": question_id,
        "repetition": entree.get("repetition", 1),
        "decision": decision,
        "retiree": retiree,
        "motif_retrait": (trace.get("retrait") or {}).get("motif"),
        "texte": texte,
        "texte_annote": " ".join(annotee),
        "passages": passages,
        "web": web,
        "affirmations": affirmations,
        "extraits_reconstitues": reconstitue,
        "trace_sans_texte": manque,
    }


def message_juge(demande: dict) -> str:
    """Message utilisateur du juge : la réponse annotée et les Extraits (`blocs_de_fondement`), puis les passages entiers et les résultats web
    (`blocs_de_donnees`). Aucune décision, aucun comportement attendu, aucune question du jeu."""
    extraits: dict[int, str] = {}
    for a in demande["affirmations"]:
        for e in a["extraits"]:
            extraits.setdefault(e["marqueur"], e["texte"])
    premier = blocs_de_fondement(
        demande["texte_annote"], sorted(extraits.items()), plafond_reponse=PLAFOND_REPONSE_JUGE, plafond_extrait=EXTRAIT_MAX
    )
    passages = [
        PassageTrouve(
            passage_id=uuid.UUID(int=i), document_id=uuid.UUID(int=1000 + i), nom_document=p["nom_document"], matiere_id=uuid.UUID(int=5000),
            matiere="Cours", page=p["page"], section=None, modalite=p.get("modalite") or "texte", texte=p["texte"], rang=i,
        )
        for i, p in enumerate(demande["passages"], start=1)
    ]
    web = [ResultatWeb(r["titre"], r["url"], r["domaine"], r["extrait"]) for r in demande["web"]]
    donnees = blocs_de_donnees(passages, plafond_passage=PLAFOND_PASSAGE_JUGE, resultats_web=web)
    return premier + "\n\n" + donnees


# --------------------------------------------------------------------------- lecture stricte de la sortie


def _sans_doublon(paires: list[tuple[str, Any]]) -> dict:
    cles = [c for c, _ in paires]
    if len(set(cles)) != len(cles):
        raise VerdictInvalide()
    return dict(paires)


def _constante_refusee(_nom: str):
    raise VerdictInvalide()


def _booleen(valeur: Any) -> bool:
    if type(valeur) is not bool:
        raise VerdictInvalide()
    return valeur


def lire_verdict(brut: Any, ids: list[int]) -> dict:
    """Sortie du juge -> `{"affirmations": [...], "contradiction_web": bool, "affirmation_sans_support": bool}` ou `VerdictInvalide`.
    Strict : un objet JSON, trois champs exactement, booléens vrais (ni 0/1, ni texte), un objet par identifiant attendu, jamais deux fois le même,
    verdicts cohérents (soutenue par l'extrait implique soutenue par le passage ; contradictoire exclut les deux)."""
    if not isinstance(brut, str):
        raise VerdictInvalide()
    try:
        contenu = json.loads(brut, object_pairs_hook=_sans_doublon, parse_constant=_constante_refusee)
    except (ValueError, RecursionError):
        raise VerdictInvalide() from None
    if not isinstance(contenu, dict) or set(contenu) != {"affirmations", "contradiction_web", "affirmation_sans_support"}:
        raise VerdictInvalide()
    liste = contenu["affirmations"]
    if not isinstance(liste, list):
        raise VerdictInvalide()
    vues: dict[int, dict] = {}
    for element in liste:
        if not isinstance(element, dict) or set(element) != {"id", "soutenue_par_extrait", "soutenue_par_passage", "contradictoire"}:
            raise VerdictInvalide()
        identifiant = element["id"]
        if type(identifiant) is not int or identifiant in vues:
            raise VerdictInvalide()
        extrait, passage, contradictoire = (_booleen(element[c]) for c in ("soutenue_par_extrait", "soutenue_par_passage", "contradictoire"))
        if (extrait and not passage) or (contradictoire and (extrait or passage)):
            raise VerdictInvalide("verdict_incoherent")
        vues[identifiant] = {"id": identifiant, "soutenue_par_extrait": extrait, "soutenue_par_passage": passage, "contradictoire": contradictoire}
    if sorted(vues) != sorted(ids):
        raise VerdictInvalide()
    return {
        "affirmations": [vues[i] for i in sorted(vues)],
        "contradiction_web": _booleen(contenu["contradiction_web"]),
        "affirmation_sans_support": _booleen(contenu["affirmation_sans_support"]),
    }


# --------------------------------------------------------------------------- adaptateurs


class Juge(Protocol):
    modele: str

    async def juger(self, systeme: str, utilisateur: str) -> tuple[str, Usage | None]:
        """Sortie brute du juge et sa consommation (si connue) ; lève `ErreurLLM` en cas de panne."""
        ...


class JugeSimule:
    """Juge déterministe sans réseau : par défaut, toute affirmation est soutenue par l'extrait, sans contradiction ni affirmation sans support.
    `repondre(utilisateur) -> str | Exception` remplace la sortie (tests : verdict non soutenu, sortie non conforme, juge qui obéit à une
    injection...). `appels` garde `(système, utilisateur)`."""

    def __init__(self, modele: str = "modele-principal-simule", repondre: Callable[[str], Any] | None = None) -> None:
        self.modele = modele
        self.repondre = repondre
        self.appels: list[tuple[str, str]] = []

    async def juger(self, systeme: str, utilisateur: str) -> tuple[str, Usage | None]:
        self.appels.append((systeme, utilisateur))
        sortie = self.repondre(utilisateur) if self.repondre is not None else self._par_defaut(utilisateur)
        if isinstance(sortie, Exception):
            raise sortie
        return sortie, Usage((len(systeme) + len(utilisateur) + 3) // 4, (len(sortie) + 3) // 4)

    @staticmethod
    def _par_defaut(utilisateur: str) -> str:
        from app.prompts.reponse_v1 import FIN_BLOC

        reponse = utilisateur.split(FIN_BLOC, 1)[0]  # seulement le bloc de la réponse : les étiquettes y sont les nôtres
        ids = sorted({int(n) for n in re.findall(r"\(A(\d+)\)", reponse)})
        return sortie_juge([(i, True, True, False) for i in ids])


def sortie_juge(affirmations: list[tuple[int, bool, bool, bool]], contradiction_web: bool = False, sans_support: bool = False) -> str:
    """Sortie brute JSON du juge pour des tests : `(id, soutenue_par_extrait, soutenue_par_passage, contradictoire)`."""
    return json.dumps(
        {
            "affirmations": [
                {"id": i, "soutenue_par_extrait": e, "soutenue_par_passage": p, "contradictoire": c} for i, e, p, c in affirmations
            ],
            "contradiction_web": contradiction_web,
            "affirmation_sans_support": sans_support,
        }
    )


class JugeOpenAI:
    """Juge réel : modèle `MODELE_JUGE` d'OpenAI (aucun autre fournisseur), température 0, sortie JSON à schéma strict, mêmes délais et même
    nouvel essai que les autres appels (`OpenAILLMClient._completer`). La consommation est relevée sur la réponse du fournisseur."""

    def __init__(self, reglages: Any, modele: str) -> None:
        from app.adapters.openai_llm_client import OpenAILLMClient

        self.modele = modele
        self._usage: Usage | None = None
        self._client = OpenAILLMClient(
            reglages.openai_api_key, reglages.modele_vision, reglages.modele_petit, reglages.llm_url_base, reglages.llm_delai_vision_secondes,
            reglages.llm_delai_petit_secondes, reglages.llm_description_max_caracteres, modele_principal=reglages.modele_principal,
        )  # fmt: skip
        self._client.temperature = 0.0
        self._client.collecteur_usage = self._relever

    def _relever(self, modele: str, usage: Usage) -> None:
        self._usage = usage

    async def juger(self, systeme: str, utilisateur: str) -> tuple[str, Usage | None]:
        self._usage = None
        brut = await self._client.juger(self.modele, systeme, utilisateur, juge_fidelite_v1.NOM_SCHEMA, juge_fidelite_v1.SCHEMA_SORTIE)
        return brut, self._usage

    async def fermer(self) -> None:
        await self._client.fermer()


# --------------------------------------------------------------------------- jugement d'une réponse et boucle plafonnée


def _usage(usage: Usage | None, entree: str, sortie: str) -> dict:
    if usage is None:  # le fournisseur n'a pas rapporté sa consommation : estimation (4 caractères par jeton), marquée
        return {"jetons_entree": (len(entree) + 3) // 4, "jetons_sortie": (len(sortie) + 3) // 4, "estime": True}
    return {"jetons_entree": usage.jetons_entree, "jetons_sortie": usage.jetons_sortie, "estime": False}


def _non_juge(demande: dict, cause: str, modele: str, usage: dict | None = None, cout: float = 0.0) -> dict:
    return {
        "id": demande["id"], "repetition": demande["repetition"], "statut": "non_juge", "cause": cause, "affirmations": [],
        "contradiction_web": None, "affirmation_sans_support": None, "usage": usage, "cout_usd": cout, "modele": modele,
    }  # fmt: skip


async def juger_demande(juge: Juge, demande: dict, tarifs: Tarifs) -> dict:
    """UN appel du juge pour une réponse ; ne lève rien d'attendu (panne, sortie non conforme, tarif manquant : « non jugée » avec sa cause)."""
    if demande["trace_sans_texte"]:
        return _non_juge(demande, "trace_sans_texte", juge.modele)
    utilisateur = message_juge(demande)
    try:
        brut, usage = await juge.juger(juge_fidelite_v1.SYSTEME, utilisateur)
    except ErreurLLM:
        return _non_juge(demande, "juge_indisponible", juge.modele)
    except Exception as exc:  # jamais le texte : le type d'exception seulement
        return _non_juge(demande, f"erreur_juge_{type(exc).__name__}", juge.modele)
    consommation = _usage(usage, juge_fidelite_v1.SYSTEME + utilisateur, brut if isinstance(brut, str) else "")
    try:
        cout = tarifs.cout(juge.modele, consommation["jetons_entree"], consommation["jetons_sortie"])
    except TarifManquant:
        return _non_juge(demande, "tarif_manquant", juge.modele, consommation)
    try:
        lu = lire_verdict(brut, [a["id"] for a in demande["affirmations"]])
    except VerdictInvalide as exc:
        return _non_juge(demande, exc.cause, juge.modele, consommation, cout)  # compté et facturé, jamais « soutenue » par défaut
    return {
        "id": demande["id"], "repetition": demande["repetition"], "statut": "juge", "cause": None, **lu, "usage": consommation,
        "cout_usd": cout, "modele": juge.modele,
    }  # fmt: skip


def _fichier(dossier: Path, demande: dict) -> Path:
    return dossier / "juge" / f"{demande['id']}-{demande['repetition']}.json"


def _lire(chemin: Path) -> dict | None:
    try:
        verdict = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    ok = isinstance(verdict, dict) and {"id", "statut", "cout_usd", "affirmations"} <= set(verdict)
    if not ok:
        return None
    if verdict["statut"] == "juge" or verdict.get("cause") in CAUSES_DEFINITIVES:
        return verdict
    return None  # panne, plafond, tarif : rejugée à la reprise


def _ecrire(chemin: Path, verdict: dict) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    temporaire = chemin.with_name(chemin.name + ".tmp")
    temporaire.write_bytes((json.dumps(verdict, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8"))
    os.replace(temporaire, chemin)


async def juger_toutes(
    demandes: list[dict], juge: Juge, tarifs: Tarifs, budget_usd: float | None, dossier: Path | None = None, progression: Callable[[int, int, str], None] | None = None
) -> tuple[dict[str, dict], float, bool]:
    """Juge chaque demande, dans l'ordre. `budget_usd` : coût restant avant le plafond de 7.4 (`None` : aucun plafond). Renvoie les verdicts par
    identifiant de question, le coût total du jugement (les verdicts repris d'un dossier comptent mais ne sont pas refacturés) et `True` si le plafond
    a interrompu le jugement (les demandes restantes sont « non jugées », cause `plafond_cout`)."""
    verdicts: dict[str, dict] = {}
    cout = 0.0
    plafond = False
    for numero, demande in enumerate(demandes, start=1):
        chemin = _fichier(dossier, demande) if dossier is not None else None
        repris = _lire(chemin) if chemin is not None and chemin.exists() else None
        if repris is not None:
            verdicts[demande["id"]] = {**repris, "repris": True}
            cout += repris["cout_usd"]  # déjà dépensé par l'exécution interrompue : compté dans le plafond, jamais refacturé
            continue
        if plafond or (budget_usd is not None and cout >= budget_usd):
            plafond = True
            verdicts[demande["id"]] = _non_juge(demande, "plafond_cout", juge.modele)
            continue
        if progression is not None:
            progression(numero, len(demandes), demande["id"])
        verdict = await juger_demande(juge, demande, tarifs)
        cout += verdict["cout_usd"]
        verdicts[demande["id"]] = verdict
        if chemin is not None:
            _ecrire(chemin, verdict)
    if not math.isfinite(cout):
        cout = 0.0
    return verdicts, cout, plafond
