"""Port `WebSearch` : recherche web complémentaire quand les cours ne suffisent pas (story 3.11, AR-4).

Les services n'appellent jamais le fournisseur directement : adaptateur dans `app/adapters/tavily/`, faux dans les tests.
Le port ne décide rien (ni quand chercher, ni que faire des résultats : `chat.pipeline`) : il cherche. La requête reçue
est DÉJÀ passée par le port `Redactor` (le texte d'origine de l'étudiant ne sort jamais du serveur). Ni la requête, ni les
résultats, ni la clé du fournisseur ne figurent dans un message d'erreur ou un journal.
"""

import re
import unicodedata
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit

NOMBRE_RESULTATS_MAX = 5
EXTRAIT_WEB_MAX = 400
URL_MAX = 2000
_HOTE = re.compile(r"[a-z0-9.-]+")


class WebSearchIndisponible(Exception):
    """Le service de recherche est indisponible : clé absente, délai dépassé (après le nouvel essai), erreur, réponse
    illisible. Ce n'est jamais une erreur pour l'étudiant (réponse sur les cours seuls ou aveu, selon la décision)."""


@dataclass(frozen=True)
class ResultatWeb:
    """Un résultat web : valeurs du fournisseur, figées à l'enregistrement d'une Source. `url` est absolue `http(s)`,
    `domaine` est déduit de l'URL (jamais du texte d'un modèle), `extrait` fait 400 caractères au plus."""

    titre: str
    url: str
    domaine: str
    extrait: str
    extrait_partiel: bool = False  # vrai quand `extrait` a été coupé à `EXTRAIT_WEB_MAX` (jamais déduit du texte)


def domaine_de(url: str) -> str | None:
    """URL absolue `http(s)` valide -> nom d'hôte ASCII (IDNA : un nom Unicode donne sa forme punycode `xn--…`, qui est aussi
    celle affichée) en minuscules sans `www.` ; `None` sinon : relative, autre schéma, sans hôte, identifiants, caractère blanc,
    de contrôle ou interdit (`\\`, `<`, `>`, guillemet), trop longue, port invalide, hôte hors `^[a-z0-9.-]+$` après IDNA,
    adresse IP (littérale, décimale ou abrégée), `localhost` ou hôte sans point, étiquette vide ou commençant ou finissant par
    un tiret, dernier élément sans lettre. Fonction pure : le domaine d'une Source web est TOUJOURS déduit de son URL (par
    l'adaptateur, revérifié par le pipeline)."""
    if not url or len(url) > URL_MAX or any(c.isspace() or unicodedata.category(c) in ("Cc", "Cf") or c in '\\<>"' for c in url):
        return None
    try:
        parts = urlsplit(url)
        hote = parts.hostname
        _ = parts.port  # lève ValueError pour un port invalide
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not hote or parts.username is not None or parts.password is not None:
        return None
    try:
        hote = hote.lower().rstrip(".").encode("idna").decode("ascii")
    except UnicodeError:
        return None
    hote = hote.removeprefix("www.")
    if not _HOTE.fullmatch(hote) or "." not in hote:
        return None
    etiquettes = hote.split(".")
    if any(not e or e.startswith("-") or e.endswith("-") for e in etiquettes) or not any(c.isalpha() for c in etiquettes[-1]):
        return None  # étiquette vide ou mal formée, IP (dont `127.1`), hôte numérique
    return hote


def est_coupe(texte: str, plafond: int) -> bool:
    """Vrai si `couper(texte, plafond)` raccourcit `texte`."""
    return len(texte) > plafond


def couper(texte: str, plafond: int) -> str:
    """`texte` tel quel s'il tient dans `plafond` caractères, sinon coupé à un mot et terminé par « … » (plafond compris).
    Un extrait ainsi coupé est « partiel » (il se termine par « … »)."""
    if len(texte) <= plafond:
        return texte
    coupe = texte[: plafond - 1]
    if " " in coupe and not texte[plafond - 1].isspace():
        coupe = coupe.rsplit(" ", 1)[0]
    return coupe.rstrip(" ,;:.-") + "…"


class WebSearch(Protocol):
    async def rechercher(self, requete: str, nombre: int = NOMBRE_RESULTATS_MAX) -> list[ResultatWeb]:
        """Au plus `nombre` (5) résultats, du plus au moins pertinent ; liste vide si rien n'est trouvé. Lève
        `WebSearchIndisponible` si le service est indisponible (délai 8 s, un seul nouvel essai)."""
        ...
