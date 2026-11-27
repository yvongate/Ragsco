"""Adaptateur du port `WebSearch` (story 3.11) : API REST de recherche web par httpx.

`POST {url_base}/search` avec `{"query", "max_results", "search_depth": "basic", ...}` et la clé dans l'en-tête
`Authorization` seulement. Délai de 8 s par appel, un seul nouvel essai (erreur réseau, délai, 408/409/429/5xx), puis
`WebSearchIndisponible` ; refus définitif (401, 403, 400...) : aucun nouvel essai. Au plus 5 résultats. Chaque résultat
doit avoir une URL ABSOLUE `http(s)` avec un nom d'hôte et sans identifiants (`user:mot@hote`) ; sinon il est écarté. Le
domaine est déduit de l'URL (nom d'hôte en minuscules, `www.` retiré), jamais d'un autre champ. Le titre (300 caractères
au plus, le domaine à défaut) et l'extrait (400 caractères au plus, coupé à un mot avec « … ») sont du texte brut : blancs
normalisés, caractères de contrôle et de format retirés. Doublons d'URL écartés. Clé absente : chaque appel lève
`WebSearchIndisponible` sans rien envoyer. Ni la clé, ni la requête, ni les résultats, ni le détail d'une exception ne sont
journalisés ou renvoyés.
"""

import asyncio
import logging
import math
import unicodedata
from collections.abc import Awaitable, Callable

import httpx

from app.ports.web_search import EXTRAIT_WEB_MAX, NOMBRE_RESULTATS_MAX, ResultatWeb, WebSearchIndisponible, couper, domaine_de, est_coupe

journal = logging.getLogger("app.web")

DELAI_SECONDES = 8.0
ESSAIS = 2  # un appel + un seul nouvel essai
LIMITES = httpx.Limits(max_connections=5, max_keepalive_connections=2)
STATUTS_REESSAYABLES = frozenset({408, 409, 429, 500, 502, 503, 504})
ATTENTE_MAX_SECONDES = 2.0  # plafond de l'attente `Retry-After` avant le second essai
TITRE_MAX = 300


def _texte_brut(valeur: object) -> str:
    """Texte sans caractère de contrôle ni de format, blancs normalisés ; vide si ce n'est pas une chaîne."""
    if not isinstance(valeur, str):
        return ""
    nettoye = "".join(
        " " if c.isspace() else c
        for c in valeur
        if c.isspace() or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn")
    )
    return " ".join(nettoye.split())


def lire_resultats(donnees: object, nombre: int, plafond_extrait: int = EXTRAIT_WEB_MAX) -> list[ResultatWeb]:
    """Résultats valides d'une réponse du fournisseur (au plus `nombre`) ; lève `ValueError` si la forme est inattendue."""
    if not isinstance(donnees, dict) or not isinstance(donnees.get("results"), list):
        raise ValueError("forme inattendue")
    resultats: list[ResultatWeb] = []
    vus: set[str] = set()
    for element in donnees["results"]:
        if not isinstance(element, dict):
            continue
        url = element.get("url")
        domaine = domaine_de(url) if isinstance(url, str) else None
        if domaine is None or url in vus:
            continue
        vus.add(url)
        titre = couper(_texte_brut(element.get("title")), TITRE_MAX) or domaine
        brut = _texte_brut(element.get("content"))
        plafond = min(plafond_extrait, EXTRAIT_WEB_MAX)
        resultats.append(
            ResultatWeb(titre=titre, url=url, domaine=domaine, extrait=couper(brut, plafond), extrait_partiel=est_coupe(brut, plafond))
        )
        if len(resultats) >= nombre:
            break
    return resultats


class _ErreurTransitoire(Exception):
    """Erreur qui justifie le nouvel essai ; le texte ne contient que le type d'erreur ou le statut."""

    def __init__(self, message: str, attente: float = 0.0) -> None:
        super().__init__(message)
        self.attente = attente


def _lire_retry_after(valeur: str | None) -> float:
    try:
        secondes = float(valeur) if valeur is not None else 0.0
    except ValueError:
        return 0.0
    return secondes if math.isfinite(secondes) and secondes > 0 else 0.0


class TavilyWebSearch:
    """Client httpx partagé : à fermer avec `fermer()` à l'arrêt."""

    def __init__(
        self,
        cle_api: str | None,
        url_base: str = "https://api.tavily.com",
        delai: float = DELAI_SECONDES,
        plafond_extrait: int = EXTRAIT_WEB_MAX,
        transport: httpx.AsyncBaseTransport | None = None,
        attente: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._cle = cle_api
        self._url = f"{url_base.rstrip('/')}/search"
        self._delai = delai
        self._plafond_extrait = plafond_extrait
        self._attente = attente  # injectable : les tests n'attendent pas réellement
        self._http = httpx.AsyncClient(timeout=delai, limits=LIMITES, transport=transport)

    async def fermer(self) -> None:
        await self._http.aclose()

    async def rechercher(self, requete: str, nombre: int = NOMBRE_RESULTATS_MAX) -> list[ResultatWeb]:
        nombre = max(1, min(nombre, NOMBRE_RESULTATS_MAX))
        if not self._cle:
            journal.error("Clé de recherche web absente : recherche impossible")
            raise WebSearchIndisponible("Clé absente")
        for essai in range(1, ESSAIS + 1):
            try:
                return await self._appeler(requete, nombre)
            except _ErreurTransitoire as exc:
                journal.warning("Recherche web en échec (essai %s sur %s) : %s", essai, ESSAIS, exc)
                if essai == ESSAIS:
                    raise WebSearchIndisponible("Service de recherche indisponible") from None
                if exc.attente > 0:
                    await self._attente(min(exc.attente, ATTENTE_MAX_SECONDES))
        raise AssertionError("inatteignable")  # pragma: no cover

    async def _appeler(self, requete: str, nombre: int) -> list[ResultatWeb]:
        corps = {
            "query": requete,
            "max_results": nombre,
            "search_depth": "basic",
            "include_answer": False,
            "include_raw_content": False,
            "include_images": False,
        }
        try:
            reponse = await asyncio.wait_for(
                self._http.post(self._url, json=corps, headers={"Authorization": f"Bearer {self._cle}"}),
                timeout=self._delai,
            )
        except Exception as exc:  # délai, réseau ; CancelledError n'est pas interceptée ; le détail peut citer la requête
            raise _ErreurTransitoire(type(exc).__name__) from None
        if reponse.status_code in STATUTS_REESSAYABLES:
            raise _ErreurTransitoire(
                f"statut {reponse.status_code}", _lire_retry_after(reponse.headers.get("retry-after"))
            )
        if reponse.status_code != 200:
            journal.error("Recherche web refusée : statut %s", reponse.status_code)  # refus définitif : pas de nouvel essai
            raise WebSearchIndisponible(f"Requête refusée (statut {reponse.status_code})")
        try:
            return lire_resultats(reponse.json(), nombre, self._plafond_extrait)
        except Exception:
            raise WebSearchIndisponible("Réponse de recherche illisible") from None
