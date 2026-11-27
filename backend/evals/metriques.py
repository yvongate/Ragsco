"""Métriques du rapport d'évaluation (stories 7.5 et 7.6) : point d'entrée unique `calculer_metriques`, sans appel de modèle ni accès à la base.

Les sections s'ajoutent à `rapport["metriques"]` ; les valeurs sont BRUTES (les seuils et la comparaison à la référence arrivent avec la
story 7.9). `rapport.md` en reprend le tableau lisible (`markdown_metriques`) avec les numérateurs et dénominateurs.
"""

from evals.jeu import Question
from evals.mesure_decision import calculer_decision, markdown_decision
from evals.mesure_fidelite import calculer_fidelite, markdown_fidelite
from evals.mesure_recuperation import calculer_recuperation, markdown_recuperation
from evals.statistiques import SEUIL_SIGNIFICATIF

VERSION = 1


def calculer_metriques(
    questions: list[Question],
    resultats: dict[str, list[dict]],
    tolerance_pages: int = 0,
    minimum_visuel: int = 6,
    verdicts: dict[str, dict] | None = None,
    calibration: dict | None = None,
    seuil_fidelite: float = 0.8,
    accord_min: float = 0.85,
    sm3_min: float = 0.90,
) -> dict:
    """`resultats` : identifiant de question -> entrées d'exécution du rapport (`statut_execution`, `statut`, `issue`, `trace`...).
    Une question est mesurée sur sa première exécution évaluée. `verdicts` (story 7.7) : verdicts du juge par identifiant de question ; absents
    (`None` : pas de juge), les sections de fidélité ne sont pas calculées."""
    recuperation, lignes = calculer_recuperation(questions, resultats, tolerance_pages, minimum_visuel)
    fidelite = {} if verdicts is None else calculer_fidelite(questions, resultats, verdicts, seuil_fidelite, calibration, accord_min, sm3_min)
    return {
        "version": VERSION,
        "parametres": {
            "tolerance_pages": tolerance_pages,
            "minimum_besoin_visuel": minimum_visuel,
            "seuil_non_significatif": SEUIL_SIGNIFICATIF,
            "repetitions": "première exécution évaluée de chaque question",
            "appel_de_modele": verdicts is not None,  # seul le juge (story 7.7) appelle un modèle, jamais le calcul des métriques
        },
        "recuperation": recuperation,
        **calculer_decision(questions, resultats, lignes, tolerance_pages),
        **fidelite,
    }


def alertes_metriques(m: dict) -> list[str]:
    """Alertes d'information (jamais bloquantes avant la story 7.9) ; identifiants et nombres seulement."""
    alertes = []
    cit = m["citations"]
    if cit["violations"]:
        alertes.append(f"citations invalides : {len(cit['violations'])} violation(s) sur {len(cit['ids_en_violation'])} question(s) (cible 100 % de citations valides)")
    if m["refus_hors_perimetre"]["web_presente_comme_cours"]["nombre"]:
        alertes.append(f"web présenté comme provenant des cours : {m['refus_hors_perimetre']['web_presente_comme_cours']['nombre']} réponse(s) (cible 0)")
    if m["mixte"]["web_non_consulte_inattendu"]["nombre"]:
        alertes.append(f"web non consulté de façon inattendue : {m['mixte']['web_non_consulte_inattendu']['nombre']} question(s) (erreur de mesure)")
    if m["retraits"]["pannes_de_mesure"]["nombre"]:
        alertes.append(f"vérification du fondement indisponible : {m['retraits']['pannes_de_mesure']['nombre']} réponse(s) (panne de mesure)")
    if "fidelite" in m:
        f, c = m["fidelite"], m["controle_sortie"]
        if f["non_jugees"]["nombre"]:
            alertes.append(f"réponses non jugées par le juge : {f['non_jugees']['nombre']} (jamais comptées fidèles) : " + ", ".join(f["non_jugees"]["ids"]))
        if c["fausses_validations"]["ids"]:
            alertes.append("fausses validations du contrôle de sortie (réponse laissée passer, non soutenue selon le juge ; cas grave pour NFR-1) : " + ", ".join(c["fausses_validations"]["ids"]))
        if f["contradictoires"]["nombre"]:
            alertes.append(f"affirmations contradictoires avec leur source selon le juge : {f['contradictoires']['nombre']}")
        if not m["calibration"]["juge_calibre"]:
            alertes.append(m["calibration"]["message"])
    if m["recuperation"]["recherche_indisponible"]:
        alertes.append("recherche indisponible : mesure invalide (base inaccessible), pas un rappel de 0 %")
    return alertes


def mesure_invalide(rapport: dict) -> bool:
    """Vrai si la base était indisponible pendant l'exécution : le rapport n'est pas exploitable (code de sortie 2)."""
    return bool(((rapport.get("metriques") or {}).get("recuperation") or {}).get("recherche_indisponible"))


def markdown_metriques(m: dict) -> list[str]:
    sortie = [*markdown_recuperation(m["recuperation"]), "", *markdown_decision(m)]
    if "fidelite" in m:
        sortie += ["", *markdown_fidelite(m)]
    return sortie
