"""Pannes injectables dans les simulateurs (story 7.3) : délai, erreur 5xx, erreur de quota, sortie non conforme, coupure en cours
de flux. Chaque fonction rend l'exception que lèverait l'adaptateur réel ; elles s'utilisent dans les scénarios des simulateurs
(`FauxLLMClient.scenarios_flux`, `sorties_*`, `pannes`, `panne`...). Aucun texte de question ni de réponse dans les messages."""

from app.ports.llm_client import LLMIndisponible, LLMQuotaEpuise, SortieNonConforme


def panne_delai_depasse() -> Exception:
    """Délai dépassé (l'adaptateur réel lève `LLMIndisponible` après son nouvel essai)."""
    return LLMIndisponible("délai dépassé")


def panne_5xx() -> Exception:
    """Erreur 5xx du fournisseur (après le nouvel essai)."""
    return LLMIndisponible("fournisseur du modèle indisponible (5xx)")


def panne_quota() -> Exception:
    """Quota ou facturation épuisé : aucun nouvel essai."""
    return LLMQuotaEpuise("quota du fournisseur épuisé")


def sortie_non_conforme() -> Exception:
    """Sortie hors schéma strict."""
    return SortieNonConforme("sortie du modèle non conforme")


def scenario_flux_coupe(debut: str = "Début de réponse ") -> list:
    """Scénario de `FauxLLMClient.scenarios_flux` : un fragment de texte puis une coupure en cours de flux."""
    return [debut, LLMIndisponible("flux du modèle interrompu")]


def scenario_flux_lent(secondes: float = 3600.0) -> list:
    """Scénario de flux sans premier jeton dans le délai (blocage annulable)."""
    return [secondes]
