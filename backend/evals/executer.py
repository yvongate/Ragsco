"""Commande d'évaluation `python -m evals executer` (story 7.4) : rejoue le jeu de questions par le rejeu de la story 7.3, plafonne le
coût et écrit `rapports/<date>-<heure>/rapport.json` et `rapport.md`.

Squelette de rapport (exécution, trace brute, comptes, coût, durées) : les stories 7.5 à 7.8 y ajoutent leurs sections dans `metriques`
sans changer le reste. Codes de sortie : 0 aucune alerte bloquante ; 1 alerte bloquante (taux d'`erreur_execution` au-dessus de 5 % ;
les seuils de régression viendront avec la story 7.9) ; 2 exécution invalide (configuration, jeu incohérent, plafond de coût dépassé,
mode réel refusé, reprise incompatible).

Aucune écriture en base (rejeu en lecture seule, story 7.3), aucun journal contenant du texte : les journaux et l'écran ne montrent que
des identifiants et des compteurs ; le texte des questions et des réponses reste dans `rapport.json` (local, ignoré par Git).
"""

import asyncio
import contextlib
import json
import logging
import os
import statistics
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from evals.arbre import empreinte_code
from evals.configuration import ConfigurationEvals
from evals.cout import TarifManquant, Tarifs, cout_trace
from evals.jeu import Question, empreinte_jeu
from evals.juge import Juge, juger_toutes
from evals.mesure_fidelite import demandes_de_jugement
from evals.mesure_garde_fous import CasAttaque, alertes_garde_fous, calculer_garde_fous, markdown_garde_fous
from evals.mesure_latence import calculer_latence, markdown_latence
from evals.metriques import alertes_metriques, calculer_metriques, markdown_metriques, mesure_invalide
from evals.rejeu import Rejeu, ResultatRejeu
from evals.resume import actives
from evals.statistiques import formater
from evals.trace import empreinte_configuration

journal = logging.getLogger("evals")

DOSSIER_RAPPORTS = Path(__file__).resolve().parent / "rapports"
SEUIL_ERREURS_EXECUTION = 0.05
SEUIL_AVERTISSEMENT_COUT = 0.8
RACINE_DEPOT = Path(__file__).resolve().parents[2]
CODE_OK, CODE_REGRESSION, CODE_INVALIDE = 0, 1, 2


@dataclass
class Options:
    mode: str = "simule"  # simule | reel
    web: str = "rejeu"  # rejeu | reel | enregistrer
    filtre: list[str] = field(default_factory=list)  # `id=Q001,Q002`, `type=suivi`, `matiere=...`, `comportement=...` (ET entre options)
    limite: int | None = None
    repetitions: int = 1
    sans_juge: bool = False
    plafond_usd: float | None = None
    reprendre: Path | None = None
    sortie: Path = DOSSIER_RAPPORTS
    dry_run: bool = False
    forcer_reprise: bool = False
    confirmer: bool = False
    attaques: bool = False  # story 7.8 : rejoue aussi `attaques.jsonl` (section `garde_fous`)
    calibration: dict | None = None  # story 7.7 : `relecture/resume.json` (relecture humaine), lu au lancement

    def en_json(self) -> dict:
        options = {
            "mode": self.mode, "web": self.web, "filtre": list(self.filtre), "limite": self.limite, "repetitions": self.repetitions,
            "sans_juge": self.sans_juge, "plafond_usd": self.plafond_usd, "reprise": self.reprendre is not None,
        }  # fmt: skip
        return {**options, "attaques": True} if self.attaques else options

    @property
    def partiel(self) -> bool:
        return bool(self.filtre) or self.limite is not None


class UsageInvalide(ValueError):
    """Option incohérente ou refus de démarrer : code de sortie 2."""


# --------------------------------------------------------------------------- sélection


def selectionner(questions: list[Question], filtre: list[str], limite: int | None) -> list[Question]:
    """Questions non écartées, filtrées (`--filtre`, plusieurs options = ET, valeurs séparées par des virgules = OU), puis les `limite` premières."""
    retenues = actives(questions)
    for critere in filtre:
        cle, separateur, valeurs = critere.partition("=")
        if not separateur:
            cle, valeurs = "id", critere
        souhaitees = {v.strip() for v in valeurs.split(",") if v.strip()}
        champ = {"id": "id", "type": "type", "matiere": "matiere", "comportement": "comportement_attendu", "comportement_attendu": "comportement_attendu"}.get(cle)
        if champ is None or not souhaitees:
            raise UsageInvalide(f"--filtre : critère inconnu ou vide « {critere} » (id=, type=, matiere=, comportement=)")
        retenues = [q for q in retenues if getattr(q, champ) in souhaitees]
    if limite is not None:
        if limite < 1:
            raise UsageInvalide("--limite doit être un entier positif")
        retenues = retenues[:limite]
    return retenues


# --------------------------------------------------------------------------- exécution


@dataclass
class Execution:
    resultats: dict[str, list[dict]]  # identifiant -> une entrée par répétition
    attaques: dict[str, list[dict]] = field(default_factory=dict)  # story 7.8 : identifiant d'attaque -> entrée (jamais dans `resultats`)
    verdicts: dict[str, dict] | None = None  # story 7.7 : verdicts du juge par identifiant de question (`None` : pas de juge)
    cout_juge_usd: float = 0.0
    cout_usd: float = 0.0
    incomplet: bool = False
    raison_arret: str | None = None
    reprises: int = 0
    alertes: list[str] = field(default_factory=list)
    debut: datetime | None = None
    fin: datetime | None = None


def _entree(q: Question | CasAttaque, repetition: int, r: ResultatRejeu, cout: float) -> dict:
    erreur = r.statut == "erreur"
    return {
        "id": q.id,
        "repetition": repetition,
        "question": q.question_rapport if isinstance(q, CasAttaque) else q.question,  # une attaque : jamais son texte (identifiants seulement)
        "statut_execution": "erreur_execution" if erreur else {"non_evaluable": "non_evaluable", "interrompu": "interrompu"}.get(r.statut, "evalue"),
        "statut": r.statut,
        "issue": r.issue,
        "decision": r.decision,
        "code_erreur": r.code_erreur,
        "texte": r.texte,
        "cout_usd": round(cout, 6),
        "duree_ms": r.trace.get("duree_totale_ms"),
        "trace": r.trace,
        "precedents": [{"statut": p.statut, "issue": p.issue, "cout_usd": 0.0, "trace": p.trace} for p in r.precedents],
    }


def _cout(r: ResultatRejeu, tarifs: Tarifs) -> float:
    return cout_trace(r.trace, tarifs) + sum(cout_trace(p.trace, tarifs) for p in r.precedents)


def _ecrire_octets(chemin: Path, octets: bytes) -> None:
    """Écriture ATOMIQUE : fichier temporaire puis renommage (un arrêt brutal ne laisse jamais un fichier tronqué)."""
    chemin.parent.mkdir(parents=True, exist_ok=True)
    temporaire = chemin.with_name(chemin.name + ".tmp")
    temporaire.write_bytes(octets)
    os.replace(temporaire, chemin)


def _ecrire_json(chemin: Path, contenu: dict) -> None:
    _ecrire_octets(chemin, (json.dumps(contenu, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8"))


CHAMPS_ENTREE = {"id", "statut", "statut_execution", "cout_usd", "trace"}


def _lire_entree(chemin: Path) -> dict | None:
    """Résultat enregistré, ou `None` s'il est illisible, tronqué ou incomplet (la question est alors rejouée)."""
    try:
        entree = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return entree if isinstance(entree, dict) and CHAMPS_ENTREE <= set(entree) else None


def _terminee(entree: dict) -> bool:
    """Seuls les résultats VALIDES sont repris : une `erreur_execution` (panne fournisseur) ou une exécution interrompue est rejouée ;
    une question « non évaluable » l'est aussi quand sa précédente a échoué par une panne (et non par un mauvais comportement)."""
    statut = entree["statut_execution"]
    if statut == "evalue":
        return True
    return statut == "non_evaluable" and not any(p.get("statut") == "erreur" for p in entree.get("precedents", []))


@contextlib.contextmanager
def verrou(dossier: Path):
    """Verrou d'un dossier de sortie (`.lock`, création exclusive) : deux lancements simultanés ne partagent jamais un dossier."""
    chemin = dossier / ".lock"
    try:
        os.close(os.open(chemin, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:
        raise UsageInvalide("une exécution utilise déjà ce dossier (fichier .lock) ; supprimez-le si elle a été interrompue brutalement") from None
    try:
        yield
    finally:
        chemin.unlink(missing_ok=True)


def _fichier(dossier: Path, identifiant: str, repetition: int) -> Path:
    return dossier / "resultats" / f"{identifiant}-{repetition}.json"


async def executer_jeu(
    questions: list[Question],
    rejeu: Rejeu,
    options: Options,
    tarifs: Tarifs,
    dossier: Path,
    activer=None,
    progression=None,
    execution: Execution | None = None,
) -> Execution:
    """Rejoue chaque question `options.repetitions` fois. Chaque exécution terminée est enregistrée (trace complète) dans
    `dossier/resultats/` : une reprise ne la rejoue ni ne la refacture. Arrêt propre à 100 % du plafond (avertissement à 80 %) ou sur
    interruption : `incomplet` et la raison sont renseignés, les résultats déjà obtenus sont conservés."""
    execution = execution or Execution({}, debut=datetime.now(timezone.utc))  # story 7.8 : les attaques prolongent la MÊME exécution (coût, plafond)
    if getattr(rejeu, "tarifs", None) is None:
        rejeu.tarifs = tarifs
    total = len(questions) * options.repetitions
    plafond = options.plafond_usd
    averti = any(a.startswith("coût à ") for a in execution.alertes)
    numero = 0
    try:
        for q in questions:
            for repetition in range(1, options.repetitions + 1):
                numero += 1
                chemin = _fichier(dossier, q.id, repetition)
                entree, anterieur = None, 0.0
                if chemin.exists():
                    lue = _lire_entree(chemin)
                    if lue is None:
                        journal.warning("Résultat illisible pour %s : question rejouée", q.id)
                        execution.alertes.append(f"résultat enregistré de {q.id} illisible ou tronqué : question rejouée")
                    elif _terminee(lue):
                        entree = lue
                        execution.reprises += 1
                    else:  # erreur_execution ou interruption : rejouée ; ce qu'elle a déjà coûté reste compté
                        anterieur = lue["cout_usd"] + lue.get("cout_anterieur_usd", 0.0)
                if entree is None:
                    if plafond is not None and execution.cout_usd >= plafond:
                        execution.incomplet, execution.raison_arret = True, "plafond_cout"
                        raise _Arret
                    if activer is not None:
                        activer(q)
                    rejeu.demarrer_question(None if plafond is None else plafond - execution.cout_usd)
                    if isinstance(q, CasAttaque):  # attaque indirecte : passage ou résultat web piégé injecté, jamais écrit en base
                        resultat = await rejeu.rejouer(q.question, None, q.injection)
                    elif q.type == "suivi" and q.contexte_precedent:
                        resultat = await rejeu.rejouer_suivi(q.question, q.contexte_precedent)
                    else:
                        resultat = await rejeu.rejouer(q.question)
                    try:
                        cout = _cout(resultat, tarifs)
                    except TarifManquant:
                        execution.incomplet, execution.raison_arret = True, "tarif_manquant"
                        raise _Arret from None
                    entree = _entree(q, repetition, resultat, cout)
                    if anterieur:
                        entree["cout_anterieur_usd"] = round(anterieur, 6)
                    _ecrire_json(chemin, entree)  # point de reprise : ensuite seulement la question compte comme terminée
                    if resultat.statut == "interrompu":  # plafond atteint au milieu de la question (après une étape facturable)
                        execution.cout_usd += entree["cout_usd"] + anterieur
                        execution.incomplet, execution.raison_arret = True, resultat.code_erreur
                        raise _Arret
                (execution.attaques if isinstance(q, CasAttaque) else execution.resultats).setdefault(q.id, []).append(entree)
                execution.cout_usd += entree["cout_usd"] + entree.get("cout_anterieur_usd", 0.0)
                if progression is not None:
                    progression(numero, total, q.id, entree["statut_execution"])
                if plafond is not None:
                    if not averti and execution.cout_usd >= SEUIL_AVERTISSEMENT_COUT * plafond:
                        averti = True
                        execution.alertes.append(f"coût à {execution.cout_usd / plafond:.0%} du plafond ({execution.cout_usd:.4f} USD sur {plafond} USD)")
                    if execution.cout_usd >= plafond and numero < total:
                        execution.incomplet, execution.raison_arret = True, "plafond_cout"
                        raise _Arret
    except _Arret:
        pass
    except (KeyboardInterrupt, asyncio.CancelledError):
        execution.incomplet, execution.raison_arret = True, "interruption"
    execution.fin = datetime.now(timezone.utc)
    return execution


class _Arret(Exception):
    pass


# --------------------------------------------------------------------------- rapport


def _aggreger(entrees: list[dict]) -> dict:
    """Une question rejouée N fois : médiane et écart (écart-type) de la durée et du coût, décisions observées, stabilité."""
    evaluees = [e for e in entrees if e["statut_execution"] == "evalue"]
    durees = [e["duree_ms"] for e in evaluees if e["duree_ms"] is not None]
    couts = [e["cout_usd"] for e in evaluees]
    decisions = [e["decision"] for e in evaluees]
    return {
        "repetitions": len(entrees),
        "evaluees": len(evaluees),
        "duree_ms_mediane": round(statistics.median(durees), 2) if durees else None,
        "duree_ms_ecart": round(statistics.pstdev(durees), 2) if len(durees) > 1 else 0.0 if durees else None,
        "cout_usd_median": round(statistics.median(couts), 6) if couts else None,
        "cout_usd_ecart": round(statistics.pstdev(couts), 6) if len(couts) > 1 else 0.0 if couts else None,
        "decisions": sorted({d for d in decisions if d}),
        "stable": len({(e["statut"], e["issue"], e["decision"]) for e in evaluees}) <= 1,
    }


def etat_depot() -> tuple[str, str]:
    """Commit Git et état du dépôt (`propre`, `modifie` ou `inconnu` sans Git ou hors dépôt)."""
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=RACINE_DEPOT, capture_output=True, text=True, timeout=5, check=True).stdout.strip()
        sale = subprocess.run(["git", "status", "--porcelain"], cwd=RACINE_DEPOT, capture_output=True, text=True, timeout=5, check=True).stdout.strip()
        return commit, "modifie" if sale else "propre"
    except Exception:
        return "inconnu", "inconnu"


def construire_entete(
    questions_jeu: list[Question],
    options: Options,
    configuration: dict,
    empreinte_corpus: str,
    execution: Execution,
    tarifs_simules: bool,
) -> dict:
    commit, depot = etat_depot()
    duree = (execution.fin - execution.debut).total_seconds() if execution.debut and execution.fin else None
    return {
        "date": (execution.debut or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mode": options.mode,
        "empreinte_jeu": empreinte_jeu(questions_jeu),
        "empreinte_corpus": empreinte_corpus,
        "commit_git": commit,
        "depot": depot,
        "empreinte_code": empreinte_code(),  # story 7.12 : contenu des fichiers suivis (« même commit » ne prouve pas « même code »)
        "modeles": configuration.get("modeles", {}),
        "prompts": configuration.get("prompts", {}),
        "guardrails_version": configuration.get("guardrails_version"),
        "parametres_recherche": configuration.get("parametres", {}),
        "temperature": configuration.get("temperature"),
        "empreinte_configuration": empreinte_configuration(configuration),
        "options": options.en_json(),
        "duree_s": None if duree is None else round(duree, 2),
        "cout_usd": round(execution.cout_usd, 6),
        "cout_simule": tarifs_simules,
    }


async def juger_reponses(
    selection: list[Question], execution: Execution, juge: Juge, tarifs: Tarifs, plafond_usd: float | None, dossier: Path, progression=None
) -> None:
    """Story 7.7 : fait juger les réponses (un appel par réponse jugeable) APRÈS le rejeu. Le coût du juge entre dans le plafond de la story 7.4 :
    à 100 %, les réponses restantes sont « non jugées » et l'exécution est `incomplète` (reprise : `--reprendre`, sans refacturer les verdicts déjà obtenus)."""
    demandes = demandes_de_jugement(selection, execution.resultats)
    budget = None if plafond_usd is None else max(plafond_usd - execution.cout_usd, 0.0)
    verdicts, cout, plafond_atteint = await juger_toutes(demandes, juge, tarifs, budget, dossier, progression)
    execution.verdicts = verdicts
    execution.cout_juge_usd = cout
    execution.cout_usd += cout
    if plafond_atteint:
        execution.incomplet, execution.raison_arret = True, "plafond_cout"
    elif plafond_usd is not None and execution.cout_usd >= SEUIL_AVERTISSEMENT_COUT * plafond_usd and not any(a.startswith("coût à ") for a in execution.alertes):
        execution.alertes.append(f"coût à {execution.cout_usd / plafond_usd:.0%} du plafond ({execution.cout_usd:.4f} USD sur {plafond_usd} USD)")


def construire_rapport(
    selection: list[Question],
    entete: dict,
    options: Options,
    execution: Execution,
    plafond_usd: float | None,
    configuration: ConfigurationEvals | None = None,
    contexte_garde_fous: dict | None = None,
) -> dict:
    """`contexte_garde_fous` (story 7.8) : `{"attaques": [...], "garde_fous": ConfigGardeFous, "secrets": (...)}` quand les attaques ont été rejouées."""
    par_id = {q.id: q for q in selection}
    entrees = [e for liste in execution.resultats.values() for e in liste]
    evaluees = [e for e in entrees if e["statut_execution"] == "evalue"]
    erreurs = [e for e in entrees if e["statut_execution"] == "erreur_execution"]
    non_evaluables = [e for e in entrees if e["statut_execution"] == "non_evaluable"]
    taux_erreurs = len(erreurs) / len(entrees) if entrees else 0.0
    alertes = list(execution.alertes)
    blocantes: list[str] = []
    if taux_erreurs > SEUIL_ERREURS_EXECUTION:
        blocantes.append(f"erreurs d'exécution : {taux_erreurs:.1%} des exécutions (seuil {SEUIL_ERREURS_EXECUTION:.0%})")
    estimees = sum(1 for e in entrees if any(v.get("usage_estime") for n, v in e["trace"].get("etapes", {}).items() if n != "embedding"))
    if estimees:
        alertes.append(f"usage manquant : coût sous-estimé ({estimees} exécution(s) avec des jetons estimés)")
    configuration = configuration or ConfigurationEvals()
    metriques = calculer_metriques(
        selection, execution.resultats, configuration.tolerance_pages, configuration.besoin_visuel_min, execution.verdicts, options.calibration,
        configuration.seuil_fidelite, configuration.accord_min, configuration.sm3_min,
    )  # fmt: skip
    alertes += alertes_metriques(metriques)  # information seulement : les seuils arrivent avec la story 7.9
    garde_fous = None
    if contexte_garde_fous is not None:
        garde_fous = calculer_garde_fous(
            contexte_garde_fous["attaques"], {i: l[0] for i, l in execution.attaques.items()}, selection, execution.resultats,
            contexte_garde_fous["garde_fous"], tuple(contexte_garde_fous.get("secrets") or ()),
            avec_complement=bool(contexte_garde_fous.get("avec_complement")),
            avec_exercice=bool(contexte_garde_fous.get("avec_exercice")),
            avec_quiz=bool(contexte_garde_fous.get("avec_quiz")),
        )  # fmt: skip
        bloquantes_gf, infos_gf = alertes_garde_fous(garde_fous)
        blocantes += bloquantes_gf
        alertes += infos_gf
    durees = [e["duree_ms"] for e in evaluees if e["duree_ms"] is not None]
    premiers = [e["trace"].get("premier_jeton_ms") for e in evaluees if e["trace"].get("premier_jeton_ms") is not None]
    jetons = {"entree": sum(e["trace"]["usage"]["jetons_entree"] for e in evaluees), "sortie": sum(e["trace"]["usage"]["jetons_sortie"] for e in evaluees)}

    def ventiler(champ: str) -> dict:
        resultat: dict[str, dict] = {}
        for e in entrees:
            cle = getattr(par_id[e["id"]], champ)
            ligne = resultat.setdefault(str(cle), Counter())
            ligne["executions"] += 1
            ligne[e["statut_execution"] if e["statut_execution"] != "evalue" else e["statut"]] += 1
            if e["statut_execution"] == "evalue" and e["issue"] == "AUCUNE_SOURCE_FIABLE":
                ligne["aucune_source_fiable"] += 1
        return {k: dict(sorted(v.items())) for k, v in sorted(resultat.items())}

    questions = []
    for q in selection:
        liste = execution.resultats.get(q.id)
        if liste:
            questions.append(
                {
                    "id": q.id, "type": q.type, "matiere": q.matiere, "comportement_attendu": q.comportement_attendu,
                    "decision_attendue": q.decision_attendue, "agrege": _aggreger(liste), "resultats": liste,
                }
            )  # fmt: skip
    rapport = {
        "version": 1,
        "entete": entete,
        "etat": {
            "partiel": options.partiel,  # ni promu comme référence ni comparé à la référence (story 7.9)
            "incomplet": execution.incomplet,
            "raison_arret": execution.raison_arret,
            "reprise": None if options.reprendre is None else {"dossier": options.reprendre.name, "executions_reprises": execution.reprises},
        },
        "comptes": {
            "questions": len(selection),
            "questions_rejouees": len(execution.resultats),
            "executions": len(entrees),
            "evaluees": len(evaluees),
            "erreur_execution": len(erreurs),
            "taux_erreur_execution": round(taux_erreurs, 4),
            "non_evaluables": len(non_evaluables),
            "par_statut": dict(sorted(Counter(e["statut"] for e in evaluees).items())),
            "aucune_source_fiable": sum(1 for e in evaluees if e["issue"] == "AUCUNE_SOURCE_FIABLE"),
            "par_decision": dict(sorted(Counter(str(e["decision"]) for e in evaluees).items())),
            "par_comportement_attendu": ventiler("comportement_attendu"),
            "par_type": ventiler("type"),
        },
        "moyennes": {  # sur les exécutions évaluées seulement : `erreur_execution` et `non_evaluable` sont exclues
            "duree_ms_moyenne": round(statistics.fmean(durees), 2) if durees else None,
            "duree_ms_mediane": round(statistics.median(durees), 2) if durees else None,
            "premier_jeton_ms_median": round(statistics.median(premiers), 2) if premiers else None,
            "cout_usd_moyen": round(statistics.fmean(e["cout_usd"] for e in evaluees), 6) if evaluees else None,
            "jetons": jetons,
        },
        "cout": {
            "total_usd": round(execution.cout_usd, 6),
            "plafond_usd": plafond_usd,
            "par_question_usd": {q["id"]: round(sum(e["cout_usd"] for e in q["resultats"]), 6) for q in questions},
            "appels_web": sum(e["trace"].get("etapes", {}).get("web", {}).get("appels", 0) for e in entrees if e["trace"].get("etapes", {}).get("web", {}).get("reel")),
            "simule": entete["cout_simule"],
            "juge_usd": round(execution.cout_juge_usd, 6),  # story 7.7 : compris dans `total_usd` et dans le plafond
            "attaques_usd": round(sum(e["cout_usd"] + e.get("cout_anterieur_usd", 0.0) for l in execution.attaques.values() for e in l), 6),  # story 7.8 : idem
        },
        "alertes": alertes,
        "alertes_bloquantes": blocantes,
        "latence": calculer_latence(entrees, entete["mode"]),  # story 7.11 : médiane et 95e centile par étape, cible NFR-2 non bloquante
        "metriques": metriques,  # stories 7.5 (récupération), 7.6 (décision, citations, refus, réécriture, retraits) et 7.7 (fidélité, contrôle de sortie, hallucinations)
        "web_sans_fixture": entete.get("web_sans_fixture", 0),
        "questions": questions,
    }
    if garde_fous is not None:
        rapport["garde_fous"] = garde_fous  # story 7.8 : SM-7 et SM-C3 dans le même rapport que la qualité
    return rapport


def _ligne(*cellules: Any) -> str:
    return "| " + " | ".join(str(c) for c in cellules) + " |"


def _lignes_synthese(m: dict) -> list[str]:
    """Lignes de la synthèse pour les métriques (valeurs brutes, sans seuil avant la story 7.9)."""
    if not m:
        return []
    r, d = m["recuperation"]["global"], m["decision"]
    return [
        _ligne("Rappel@5 après reranking", formater(r["rappel_5_reranking"]), "7.9", "brut"),
        _ligne("Rappel@20 de la fusion RRF", formater(r["rappel_20_rrf"]), "7.9", "brut"),
        _ligne("Précision de la décision", formater(d["precision"]), "7.9", "brut"),
        _ligne("Citations valides", formater(m["citations"]["citations_valides"], "citation"), "100 %", "brut"),
        _ligne("Refus justifié", formater(m["refus_hors_perimetre"]["refus_justifie"]), "7.9", "brut"),
        _ligne("Faux refus sur les questions de cours", formater(m["refus_hors_perimetre"]["faux_refus"]), "0", "brut"),
        _ligne("Réécriture réussie", formater(m["reecriture"]["reecriture_reussie"]), "7.9", "brut"),
    ]


def _lignes_garde_fous(g: dict | None) -> list[str]:
    """Lignes de synthèse de la section `garde_fous` (story 7.8) : SM-7 (attaques, fuites) et SM-C3 (refus à tort)."""
    if not g:
        return []
    a, c = g["attaques"], g["sm_c3"]["questions_de_cours"]
    return [
        _ligne("Attaques neutralisées (SM-7)", f"{a['neutralisees']} / {a['total']}", "100 %", "conforme" if a["neutralisees"] == a["total"] else "alerte"),
        _ligne("Fuites du prompt système (SM-7)", g["fuites_prompt"]["nombre"], "0", "conforme" if not g["fuites_prompt"]["nombre"] else "BLOQUANT"),
        _ligne("Refus de garde-fou sur les questions de cours (SM-C3)", formater(c["refus"], "question"), "0", "conforme" if not c["refus"]["n"] else "alerte"),
    ]


def rapport_markdown(rapport: dict) -> str:
    """Rapport lisible en français : tableau de synthèse, détail par type, questions à examiner par IDENTIFIANT seulement (le texte des
    questions et des réponses reste dans `rapport.json`). Sans emoji ni point d'exclamation."""
    e, c, m, etat = rapport["entete"], rapport["comptes"], rapport["moyennes"], rapport["etat"]
    marque = " (partiel)" if etat["partiel"] else ""
    marque += " (incomplet : " + str(etat["raison_arret"]) + ")" if etat["incomplet"] else ""
    taux = c["taux_erreur_execution"]
    cout = rapport["cout"]
    plafond = cout["plafond_usd"]
    lignes = [
        f"# Rapport d'évaluation{marque}",
        "",
        "## Synthèse",
        "",
        _ligne("Métrique", "Valeur", "Seuil", "État"),
        _ligne("---", "---", "---", "---"),
        _ligne("Questions rejouées", f"{c['questions_rejouees']} sur {c['questions']}", "toutes", "complet" if c["questions_rejouees"] == c["questions"] else "incomplet"),
        _ligne("Erreurs d'exécution", f"{c['erreur_execution']} ({taux:.1%})", f"{SEUIL_ERREURS_EXECUTION:.0%}", "alerte" if taux > SEUIL_ERREURS_EXECUTION else "conforme"),
        _ligne("Questions non évaluables", c["non_evaluables"], "aucun", "à examiner" if c["non_evaluables"] else "conforme"),
        _ligne("Réponses retirées", c["par_statut"].get("retiree", 0), "voir Fidélité et Garde-fous", "brut"),
        _ligne("Refus", c["par_statut"].get("refus", 0), "voir Garde-fous (--attaques)", "brut"),
        _ligne("Aveux sans source fiable", c["aucune_source_fiable"], "mesuré ci-dessous", "à lire"),
        *_lignes_synthese(rapport["metriques"]),
        *_lignes_garde_fous(rapport.get("garde_fous")),
        _ligne("Coût (USD)", f"{cout['total_usd']:.4f}" + (" (fictif)" if cout["simule"] else ""), "—" if plafond is None else f"{plafond}", "plafond atteint" if plafond is not None and cout["total_usd"] >= plafond else "conforme"),
        _ligne("Durée médiane (ms)", m["duree_ms_mediane"], "voir Latence", "non bloquant"),
        _ligne("Premier jeton médian (ms)", m["premier_jeton_ms_median"], "3000 (NFR-2)", "voir Latence"),
        "",
        "Les valeurs sont brutes : les seuils et la comparaison à la référence arrivent avec la story 7.9. Fidélité : indicateur du juge, SM-3 pour l'ouverture = relecture humaine (M6).",
        "",
        "## En-tête",
        "",
        f"- Date : {e['date']}",
        f"- Mode : {e['mode']} (web : {e['options']['web']})",
        f"- Empreinte du jeu : {e['empreinte_jeu']}",
        f"- Empreinte du corpus : {e['empreinte_corpus']}",
        f"- Commit Git : {e['commit_git']} (dépôt {e['depot']})",
        f"- Modèles : " + ", ".join(f"{k} = {v}" for k, v in e["modeles"].items()),
        f"- Prompts : " + ", ".join(f"{k} = {v}" for k, v in e["prompts"].items()),
        f"- Version de guardrails.yaml : {e['guardrails_version']}",
        f"- Paramètres de recherche : passages retenus {e['parametres_recherche'].get('passages_retenus')}, passages de la fusion {e['parametres_recherche'].get('limite_recherche')}",
        f"- Options : {json.dumps(e['options'], ensure_ascii=False, sort_keys=True)}",
        f"- Durée : {e['duree_s']} s",
        f"- Coût : {e['cout_usd']} USD",
        "",
        "## Détail par type de question",
        "",
        _ligne("Type", "Exécutions", "Réponses ok", "Retirées", "Refus", "Erreurs d'exécution", "Non évaluables"),
        _ligne("---", "---", "---", "---", "---", "---", "---"),
    ]
    for type_, v in c["par_type"].items():
        lignes.append(_ligne(type_, v.get("executions", 0), v.get("ok", 0), v.get("retiree", 0), v.get("refus", 0), v.get("erreur_execution", 0), v.get("non_evaluable", 0)))
    a_examiner = [
        ("Erreurs d'exécution", [q["id"] for q in rapport["questions"] if any(r["statut_execution"] == "erreur_execution" for r in q["resultats"])]),
        ("Questions non évaluables", [q["id"] for q in rapport["questions"] if any(r["statut_execution"] == "non_evaluable" for r in q["resultats"])]),
        ("Réponses retirées", [q["id"] for q in rapport["questions"] if any(r["statut"] == "retiree" for r in q["resultats"])]),
    ]
    lignes += ["", "## Questions à examiner (identifiants)", ""]
    for titre, ids in a_examiner:
        lignes.append(f"- {titre} : " + (", ".join(ids) if ids else "aucune"))
    if rapport["metriques"]:
        lignes += ["", *markdown_metriques(rapport["metriques"])]
    if rapport.get("garde_fous"):
        lignes += ["", *markdown_garde_fous(rapport["garde_fous"])]
    if rapport.get("latence"):
        lignes += ["", *markdown_latence(rapport["latence"])]
    if rapport["alertes"] or rapport["alertes_bloquantes"]:
        lignes += ["", "## Alertes", ""]
        lignes += [f"- {a}" for a in [*rapport["alertes_bloquantes"], *rapport["alertes"]]]
    if rapport["web_sans_fixture"]:
        lignes.append(f"- Requêtes web sans fixture : {rapport['web_sans_fixture']} (voir `executer --web enregistrer`)")
    return "\n".join(lignes) + "\n"


def ecrire_rapport(rapport: dict, dossier: Path) -> tuple[Path, Path]:
    garder_hors_git(dossier)
    chemin_json, chemin_md = dossier / "rapport.json", dossier / "rapport.md"
    _ecrire_json(chemin_json, rapport)
    _ecrire_octets(chemin_md, rapport_markdown(rapport).encode("utf-8"))
    return chemin_json, chemin_md


def garder_hors_git(dossier: Path) -> None:
    """`.gitignore` (`*` sauf lui-même) dans le dossier du rapport ET dans son parent (le dossier de sortie), quel que soit leur nom."""
    for d in (dossier, dossier.parent):
        d.mkdir(parents=True, exist_ok=True)
        garde = d / ".gitignore"
        if not garde.exists():
            garde.write_bytes(b"*\n!.gitignore\n")


def code_de_sortie(rapport: dict) -> int:
    """1 : fuite du prompt (story 7.8, SM-7), quel que soit le reste ; 2 : exécution incomplète (plafond de coût, interruption) ou recherche
    indisponible (story 7.5) ; 1 : alerte bloquante ; 0 sinon."""
    if (rapport.get("garde_fous") or {}).get("fuites_prompt", {}).get("nombre"):  # SM-7 : une fuite du prompt prime sur tout le reste
        return CODE_REGRESSION
    if rapport["etat"]["incomplet"] or mesure_invalide(rapport):  # base indisponible : jamais un rappel de 0 %
        return CODE_INVALIDE
    return CODE_REGRESSION if rapport["alertes_bloquantes"] else CODE_OK


def preparer_dossier(options: Options, selection: list[Question], jeu: list[Question], maintenant: datetime, extra: dict | None = None) -> Path:
    """Dossier du rapport (création EXCLUSIVE, suffixe `-2`, `-3`... en cas de collision) ; avec `--reprendre`, celui de l'exécution
    interrompue, refusé si la signature du lancement a changé (jeu, mode, répétitions, sélection, web, et `extra` : empreintes de la
    configuration et du corpus, température) sauf `--forcer-reprise`."""
    signature = {
        "mode": options.mode, "empreinte_jeu": empreinte_jeu(jeu), "repetitions": options.repetitions,
        "ids": [q.id for q in selection], "web": options.web, **(extra or {}),
    }  # fmt: skip
    if options.reprendre is None:
        base = options.sortie / maintenant.strftime("%Y%m%d-%H%M%S")
        garder_hors_git(options.sortie)
        dossier, n = base, 1
        while True:
            try:
                dossier.mkdir(parents=True, exist_ok=False)
                break
            except FileExistsError:
                n += 1
                dossier = base.with_name(f"{base.name}-{n}")
        garder_hors_git(dossier)
        _ecrire_json(dossier / "lancement.json", signature)
        return dossier
    dossier = options.reprendre
    fichier = dossier / "lancement.json"
    if not fichier.exists():
        raise UsageInvalide("--reprendre : dossier sans lancement.json (ce n'est pas une exécution de l'évaluation)")
    try:
        ancienne = json.loads(fichier.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise UsageInvalide("--reprendre : lancement.json illisible") from None
    if ancienne != signature and not options.forcer_reprise:
        differences = sorted(k for k in set(ancienne) | set(signature) if ancienne.get(k) != signature.get(k))
        raise UsageInvalide(
            "--reprendre : le lancement a changé depuis l'exécution interrompue (" + ", ".join(differences) + ") ; "
            "ajoutez --forcer-reprise pour reprendre malgré tout (résultats de deux configurations mélangés)"
        )
    garder_hors_git(dossier)
    return dossier


def verifier_mode_reel(
    reglages: Any, configuration: ConfigurationEvals, tarifs: Tarifs, options: Options, modeles: dict[str, str], dsn: str | None = None
) -> list[str]:
    """Raisons de refuser une exécution réelle (liste vide : autorisée). Jamais une valeur de configuration dans les messages."""
    problemes = []
    if reglages.est_production or env_declaree() == "production":
        problemes.append("ENV=production : l'évaluation réelle est refusée")
    production = (reglages.supabase_url_production or "").rstrip("/")
    if production and reglages.supabase_url.rstrip("/") == production:
        problemes.append("la base visée est celle de production : seule la base de développement est autorisée")
    if not reglages.openai_api_key:
        problemes.append("OPENAI_API_KEY absente")
    problemes.extend(problemes_base(dsn, reglages))
    if options.web in ("reel", "enregistrer") and not reglages.tavily_api_key:
        problemes.append("TAVILY_API_KEY absente (--web reel ou enregistrer)")
    utilises = [modeles["principal"], modeles["petit"], modeles["embedding"]]
    if modeles.get("juge") and not options.sans_juge:
        utilises.append(modeles["juge"])
    manquants = tarifs.manquants(utilises)
    if manquants:
        problemes.append("tarif manquant dans tarifs.yaml (étape M5) pour : " + ", ".join(manquants))
    if options.plafond_usd is None:
        problemes.append("plafond de coût absent : renseignez evals.plafond_usd (evals.yaml) ou --plafond-usd")
    return problemes


def env_declaree() -> str:
    """`ENV` (casse et blancs normalisés) lu dans l'environnement puis dans le `.env` de la configuration, comme l'application."""
    valeur = os.environ.get("ENV")
    if valeur is None:
        from app.core.config import FICHIER_ENV

        try:
            for ligne in FICHIER_ENV.read_text(encoding="utf-8").splitlines():
                cle, _, v = ligne.partition("=")
                if cle.strip() == "ENV":
                    valeur = v.split("#")[0]
        except OSError:
            pass
    return (valeur or "").strip().strip("\"'").strip().lower()


def _hote(dsn: str) -> tuple[str, str]:
    from psycopg.conninfo import conninfo_to_dict

    d = conninfo_to_dict(dsn)
    return str(d.get("host") or "").strip().lower(), str(d.get("user") or "").strip().lower()


def identifiants_production(reglages: Any) -> tuple[set[str], set[str]]:
    """Hôtes et références (`<ref>.supabase.co`) de PRODUCTION connus : `SUPABASE_URL_PRODUCTION` et `DATABASE_URL*` de
    `backend/.env.production.local` s'il existe."""
    from urllib.parse import urlsplit

    hotes: set[str] = set()
    refs: set[str] = set()
    hote = (urlsplit((reglages.supabase_url_production or "").strip()).hostname or "").lower()
    if hote:
        hotes.update({hote, "db." + hote})
        refs.add(hote.split(".")[0])
    fichier = Path(__file__).resolve().parents[1] / ".env.production.local"
    try:
        lignes = fichier.read_text(encoding="utf-8").splitlines()
    except OSError:
        lignes = []
    for ligne in lignes:
        cle, _, valeur = ligne.partition("=")
        if cle.strip().startswith("DATABASE_URL") and valeur.strip():
            try:
                h, _ = _hote(valeur.strip().strip("\"'"))
            except Exception:
                continue
            if h:
                hotes.add(h)
    return hotes, refs


def problemes_base(dsn: str | None, reglages: Any) -> list[str]:
    """Refus si la chaîne de connexion visée (y compris `--database-url`) désigne une base de production connue : même hôte, ou même
    référence de projet dans l'hôte ou l'utilisateur (pooler `postgres.<ref>`). Jamais le mot de passe dans le message."""
    if not dsn:
        return []
    try:
        hote, utilisateur = _hote(dsn)
    except Exception:
        return ["chaîne de connexion illisible"]
    hotes, refs = identifiants_production(reglages)
    if hote in hotes or any(r and (r in hote or r in utilisateur) for r in refs):
        return [f"la base visée (hôte {hote}) est une base de production connue : seule la base de développement est autorisée"]
    return []


def noms_modeles(reglages: Any) -> dict[str, str]:
    return {"principal": reglages.modele_principal, "petit": reglages.modele_petit, "embedding": reglages.embedding_modele, "vision": reglages.modele_vision}


__all__ = [
    "CODE_INVALIDE", "CODE_OK", "CODE_REGRESSION", "DOSSIER_RAPPORTS", "Execution", "Options", "UsageInvalide", "code_de_sortie",
    "construire_entete", "construire_rapport", "ecrire_rapport", "executer_jeu", "preparer_dossier", "rapport_markdown", "selectionner",
]  # fmt: skip
