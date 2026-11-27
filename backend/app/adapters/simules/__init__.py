"""Adaptateurs SIMULÉS des ports (story 7.3), regroupés en un seul endroit : `LLMClient`, `Embedder`, `Retriever`, `Reranker`,
`Reclasseur`, `WebSearch`, `GroundingChecker`, `FileStorage` et `AuthAdmin` (story 8.1).

Ils servent aux tests (réexportés par `tests/fakes/`) et à l'évaluation en mode simulé (`python -m evals executer --mode simule` :
aucune clé, aucun réseau). Ils savent rejouer des réponses scriptées (`scenarios_flux`, `sorties_*`, `notes`, `resultats`) et injecter
une panne (`pannes.py` : délai, erreur 5xx, quota, sortie non conforme, coupure en cours de flux). Aucun ne doit être sélectionné en
production : `core.deps.refuser_simules_en_production` fait échouer le démarrage (AR-60).
"""

MODULE_SIMULES = __name__


_MODULES_SIMULES = (MODULE_SIMULES, "evals.simules")  # simulateurs de ce paquet et du mode simulé de l'évaluation


def est_simule(objet: object, _profondeur: int = 0) -> bool:
    """Vrai si `objet` est (une instance d')un adaptateur simulé : classe de ce paquet ou de `evals.simules`, ou enveloppe de mesure
    (`*Mesure` de l'évaluation, attribut `_cible`) autour d'un simulateur."""
    module = getattr(type(objet), "__module__", "") or ""
    if any(module == m or module.startswith(m + ".") for m in _MODULES_SIMULES):
        return True
    cible = objet.__dict__.get("_cible") if hasattr(objet, "__dict__") else None
    return cible is not None and cible is not objet and _profondeur < 5 and est_simule(cible, _profondeur + 1)
