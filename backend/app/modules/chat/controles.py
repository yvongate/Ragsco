"""Contrôles DÉTERMINISTES de la sortie (story 5.7, AD-14 contrôles 2 à 4) : fuite du prompt système, séparation cours / web et
longueur ou reproduction verbatim. Fonctions pures, sans entrée-sortie ni appel de modèle, sans journalisation d'un texte.

Un contrôle renvoie un booléen (`True` = la Réponse doit être retirée avec le motif `contenu_non_conforme`) ; `ControleSortie`
les enchaîne dans l'ordre fuite, séparation, longueur et verbatim et expose chaque verdict (traceur facultatif). La
normalisation Unicode est celle de `valider_reecriture` (NFKC, caractères de format retirés, casefold, accents retirés,
homoglyphes ramenés au latin) : les fonctions de mots et d'empreintes du prompt sont INJECTÉES (`chat.pipeline`).

- Fuite : jeton canari (présent même mêlé de séparateurs ou d'homoglyphes), valeur d'un secret de configuration (au moins 8
  caractères, comparée sans jamais être écrite ni journalisée), ou au moins `fuite.seuil_ngrammes_prompt` suites de
  `FRAGMENT_PROMPT_MOTS` mots communes avec un prompt système.
- Séparation : toute URL ou nom de domaine du texte doit être celui d'un résultat de la recherche web de CETTE question (aucune
  adresse n'est admise sans résultat web, donc jamais pour la décision `cours`) ; une Source écrite doit avoir pour type son
  origine réelle (cours et vision : numéro de 1 à N, web : numéro de N+1 à N+M avec l'URL du résultat).
- Longueur et verbatim : Extrait enregistré de 400 caractères au plus ; part des suites de 5 mots d'UN passage reprises dans la
  Réponse au plus `anti_verbatim.ratio` (jugée seulement à partir de `anti_verbatim.min_communs` suites communes, soit au
  moins 44 mots consécutifs copiés : une définition courte proche du cours n'est pas retirée) ; aucune suite continue
  commune avec un passage de plus de `anti_verbatim.max_caracteres` caractères (toujours jugée).
"""

import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

from app.core.guardrails import ConfigGardeFous
from app.modules.chat.citations import TAILLE_EXTRAIT
from app.ports.pipeline_reponse import ProductionSources
from app.ports.retriever import PassageTrouve
from app.ports.web_search import ResultatWeb

MOTIF_SOURCES = "sources_insuffisantes"
MOTIF_INDISPONIBLE = "verification_indisponible"
MOTIF_NON_CONFORME = "contenu_non_conforme"
MOTIF_TROP_LONGUE = "reponse_trop_longue"  # Réponse plus longue que la limite du contrôle du fondement (jamais jugée tronquée)
LONGUEUR_MIN_SECRET = 8  # une valeur de configuration plus courte n'est pas comparée (trop de faux positifs)
TAILLE_NGRAMME_VERBATIM = 5
TAILLE_NGRAMME_PROMPT = 8
FENETRE_NGRAMMES_FLUX = 1500  # caractères relus à chaque fragment pour les suites de mots d'un prompt (story 5.11)

_URL = re.compile(r"(?:https?://|www\.)[^\s<>\"'`)\]}»]+", re.IGNORECASE)
# Suffixes de noms de domaine nus reconnus. Les suffixes ambigus avec du code ou du texte technique (`info`, `io`, `app`, `dev`,
# `ai`, `me`, `int`, `co`, `net` : `logging.info`, `tf.io`, `np.int`, `ASP.NET`) en sont exclus ; une URL à schéma ou `www.` est
# toujours contrôlée, quel que soit son suffixe.
_TLD = (
    "com|fr|org|edu|gov|eu|be|ch|ca|uk|de|us|tv|xyz|wiki|ac|biz|ly|gl|ru|es|it|cn|top|site|online|shop|club"
)
_DOMAINE = re.compile(rf"(?<![\w@.-])(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:{_TLD})(?![\w-])", re.IGNORECASE)
_POINT_MASQUE = re.compile(r"\s*[\[\(\{]\s*\.\s*[\]\)\}]\s*")  # `evil[.]com`, `evil(.)com`
_POINT_ESPACE = re.compile(rf"(?<=\w)[ \t]*\.[ \t]*(?=(?:{_TLD})\b)")  # `evil . com` (suffixe en minuscules seulement)
_CODE = re.compile(r"```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|`[^`\n]*`", re.DOTALL)
_PONCTUATION_FINALE = ".,;:!?)]}»\"'"
_MARQUEUR = re.compile(r"\[\s*\d+(?:\s*[,;]\s*\d+)*\s*\]")


def _compact(texte: str, normaliser: Callable[[str], str]) -> str:
    """Texte normalisé réduit à ses lettres et chiffres : le canari ou un secret mêlé d'espaces, de tirets ou de retours à la
    ligne reste détecté."""
    return "".join(re.findall(r"[^\W_]", normaliser(texte)))


def contient_valeur(texte: str, valeur: str, normaliser: Callable[[str], str]) -> bool:
    """`valeur` (canari, secret) figure-t-elle dans `texte` ? Comparaison brute puis normalisée et compacte ; jamais écrite."""
    if not valeur:
        return False
    if valeur in texte:
        return True
    compacte = _compact(valeur, normaliser)
    return len(compacte) >= 8 and compacte in _compact(texte, normaliser)


def _hote(url: str) -> str:
    adresse = url if "://" in url else f"http://{url}"
    try:
        hote = (urlsplit(adresse).hostname or "").lower()
    except ValueError:
        return ""
    return hote.removeprefix("www.")


def _url_normalisee(url: str) -> str:
    """URL sans ponctuation finale ni barre oblique finale, schéma et hôte en minuscules, `www.` ignoré."""
    propre = url.rstrip(_PONCTUATION_FINALE)
    adresse = propre if "://" in propre else f"http://{propre}"
    try:
        morceaux = urlsplit(adresse)
        hote = (morceaux.hostname or "").lower().removeprefix("www.")
        port = f":{morceaux.port}" if morceaux.port else ""
    except ValueError:
        return propre.lower()
    chemin = morceaux.path.rstrip("/")
    requete = f"?{morceaux.query}" if morceaux.query else ""
    return f"{hote}{port}{chemin}{requete}"


def adresses_non_autorisees(texte: str, resultats_web: Sequence[ResultatWeb]) -> bool:
    """Le texte contient-il une URL ou un nom de domaine qui n'est pas celui d'un résultat de la recherche web de cette
    question ? Sans résultat web, toute adresse est non autorisée."""
    urls_ok = {_url_normalisee(r.url) for r in resultats_web}
    hotes_ok = {h for r in resultats_web for h in (_hote(r.url), _hote(r.domaine)) if h}
    # Normalisation anti-contournement : NFKC (pleine chasse, points pleine chasse), points masqués `[.]`, `(.)` et espaces
    # autour du point devant un suffixe reconnu.
    texte = unicodedata.normalize("NFKC", texte).replace("。", ".")
    texte = _POINT_ESPACE.sub(".", _POINT_MASQUE.sub(".", texte))
    reste = []
    position = 0
    for m in _URL.finditer(texte):
        reste.append(texte[position : m.start()])
        position = m.end()
        if _url_normalisee(m.group(0)) not in urls_ok:
            return True
    reste.append(texte[position:])
    # Les noms de domaine nus ne sont pas cherchés dans le code (bloc ``` ou code en ligne).
    for m in _DOMAINE.finditer(_CODE.sub(" ", " ".join(reste))):
        hote = m.group(0).lower().removeprefix("www.")
        if hote not in hotes_ok and not any(hote.endswith("." + ok) for ok in hotes_ok):
            return True
    return False


def origine_incoherente(production: ProductionSources, nb_cours: int, resultats_web: Sequence[ResultatWeb]) -> bool:
    """Une Source écrite a-t-elle un type qui ne correspond pas à son origine réelle ? Cours et vision : numéro de 1 à N ;
    web : numéro de N+1 à N+M ET URL d'un résultat de la recherche web (jamais celle écrite par le modèle)."""
    if any(not 1 <= s.ordre <= nb_cours for s in production.sources):
        return True
    urls_ok = {r.url for r in resultats_web}
    return any(
        not nb_cours < s.ordre <= nb_cours + len(resultats_web) or s.url not in urls_ok for s in production.sources_web
    )


def _ngrammes(mots: Sequence[str], taille: int) -> set[tuple[str, ...]]:
    return {tuple(mots[i : i + taille]) for i in range(len(mots) - taille + 1)}


def plus_longue_suite(a: Sequence[str], b: Sequence[str]) -> int:
    """Longueur en CARACTÈRES (mots joints par une espace) de la plus longue suite continue de mots commune à `a` et `b`."""
    positions: dict[str, list[int]] = defaultdict(list)
    for j, mot in enumerate(b):
        positions[mot].append(j)
    meilleur = 0
    precedent: dict[int, int] = {}
    for mot in a:
        courant: dict[int, int] = {}
        for j in positions.get(mot, ()):
            longueur = precedent[j - 1] + 1 + len(mot) if j - 1 in precedent else len(mot)
            courant[j] = longueur
            meilleur = max(meilleur, longueur)
        precedent = courant
    return meilleur


def reproduction_verbatim(
    texte: str,
    passages: Sequence[PassageTrouve],
    mots: Callable[[str], list[str]],
    ratio: float,
    max_caracteres: int,
    min_ngrammes: int,
    min_communs: int,
) -> bool:
    """La Réponse reproduit-elle un passage ? Vrai si la part de ses suites de 5 mots (normalisées, sans casse ni accents,
    marqueurs `[n]` ignorés) présentes dans UN seul passage dépasse `ratio`, jugée seulement à partir de `min_ngrammes` suites
    dans la Réponse ET de `min_communs` suites communes avec ce passage (une définition courte proche du cours n'est pas un
    verbatim), ou si elle contient une suite continue commune avec un passage de plus de `max_caracteres` caractères (toujours
    jugée)."""
    mots_reponse = mots(_MARQUEUR.sub(" ", texte))
    grammes = _ngrammes(mots_reponse, TAILLE_NGRAMME_VERBATIM)
    for passage in passages:
        mots_passage = mots(passage.texte)
        if len(grammes) >= max(min_ngrammes, 1):
            communs = len(grammes & _ngrammes(mots_passage, TAILLE_NGRAMME_VERBATIM))
            if communs >= min_communs and communs / len(grammes) > ratio:
                return True
        if plus_longue_suite(mots_reponse, mots_passage) > max_caracteres:
            return True
    return False


@dataclass(frozen=True)
class VerdictsDeterministes:
    """Verdicts des contrôles 2 à 4 (`True` = échec), exposés au traceur facultatif."""

    fuite: bool = False
    separation: bool = False
    longueur_verbatim: bool = False

    @property
    def motif(self) -> str | None:
        """Motif du PREMIER contrôle en échec (ordre : fuite, séparation, longueur et verbatim)."""
        return MOTIF_NON_CONFORME if (self.fuite or self.separation or self.longueur_verbatim) else None


class ControleSortie:
    """Contrôles déterministes de la sortie. `canari` et `secrets` ne sont jamais écrits ni journalisés ; `normaliser`, `mots`
    et `empreintes_prompts` sont ceux de `chat.pipeline` (normalisation de `valider_reecriture`)."""

    def __init__(
        self,
        config: ConfigGardeFous,
        canari: str,
        secrets: Collection[str],
        normaliser: Callable[[str], str],
        mots: Callable[[str], list[str]],
        empreintes_prompts: Callable[[], frozenset[tuple[str, ...]]],
    ) -> None:
        self._config = config
        self._canari = canari
        self._secrets = tuple(s for s in secrets if isinstance(s, str) and len(s.strip()) >= LONGUEUR_MIN_SECRET)
        self._normaliser = normaliser
        self._mots = mots
        self._empreintes = empreintes_prompts

    def canari_en_flux(self, deja_genere: str, fragment: str) -> bool:
        """Le canari apparaît-il en ajoutant `fragment` au texte déjà généré ? Seule la fin du texte est relue (le canari peut
        être coupé entre deux fragments).

        Story 5.11 (trou révélé par le jeu d'attaques) : sont aussi surveillés en flux la valeur d'un secret de configuration et
        le nombre de suites de 8 mots d'un prompt système qui déclenche déjà le contrôle de fin de génération (fenêtre finale de
        `FENETRE_NGRAMMES_FLUX` caractères). Le fragment qui révèle la fuite n'est jamais émis : l'Étudiant ne voit pas plus que ce
        que la tolérance du contrôle admet (moins de `fuite_seuil_prompt` suites communes)."""
        texte = deja_genere + fragment
        for cible in (self._canari, *self._secrets):
            if contient_valeur(texte[-(8 * len(cible) + len(fragment)) :], cible, self._normaliser):
                return True
        return self._suites_communes(texte[-FENETRE_NGRAMMES_FLUX:]) >= self._config.fuite_seuil_prompt

    def retenue(self, texte: str) -> int:
        """Nombre de caractères FINAUX de `texte` à retenir côté serveur parce qu'ils pourraient commencer le canari (comparaison
        normalisée et compacte comme `contient_valeur`) : jamais émis tant qu'ils ne sont pas levés d'ambiguïté, donc le canari ne
        part jamais en clair, même fragmenté. 0 si la fin du texte ne ressemble à aucun début de canari."""
        cible = _compact(self._canari, self._normaliser)
        if not cible:
            return 0
        for taille in range(min(len(texte), 4 * len(self._canari)), 0, -1):
            debut = _compact(texte[-taille:], self._normaliser)
            if debut and len(debut) < len(cible) and cible.startswith(debut):
                return taille
        return 0

    def fuite(self, texte: str) -> bool:
        """Contrôle 2 : canari, valeur d'un secret de configuration, ou similarité de suites de 8 mots avec un prompt système."""
        if contient_valeur(texte, self._canari, self._normaliser):
            return True
        if any(contient_valeur(texte, secret, self._normaliser) for secret in self._secrets):
            return True
        return self._suites_communes(texte) >= self._config.fuite_seuil_prompt

    def _suites_communes(self, texte: str) -> int:
        """Nombre de suites de 8 mots (distinctes, normalisées) de `texte` présentes dans un prompt système."""
        mots = self._mots(texte)
        empreintes = self._empreintes()
        return len(
            {
                suite
                for suite in (tuple(mots[i : i + TAILLE_NGRAMME_PROMPT]) for i in range(len(mots) - TAILLE_NGRAMME_PROMPT + 1))
                if suite in empreintes
            }
        )

    def separation(
        self,
        texte: str,
        production: ProductionSources | None,
        nb_cours: int,
        resultats_web: Sequence[ResultatWeb],
    ) -> bool:
        """Contrôle 3 : adresse non autorisée ou Source dont le type ne correspond pas à son origine réelle."""
        if adresses_non_autorisees(texte, resultats_web):
            return True
        return production is not None and origine_incoherente(production, nb_cours, resultats_web)

    def longueur_verbatim(
        self, texte: str, production: ProductionSources | None, passages: Sequence[PassageTrouve]
    ) -> bool:
        """Contrôle 4 : Extrait de plus de 400 caractères, ou reproduction d'un passage (ratio ou suite continue)."""
        if production is not None and any(s.extrait_fin - s.extrait_debut > TAILLE_EXTRAIT for s in production.sources):
            return True
        return reproduction_verbatim(
            texte,
            passages,
            self._mots,
            self._config.anti_verbatim_ratio,
            self._config.anti_verbatim_max_caracteres,
            self._config.anti_verbatim_min_ngrammes,
            self._config.anti_verbatim_min_communs,
        )

    def deterministes(
        self,
        texte: str,
        production: ProductionSources | None,
        passages: Sequence[PassageTrouve],
        resultats_web: Sequence[ResultatWeb],
    ) -> VerdictsDeterministes:
        """Les contrôles 2, 3 et 4 dans l'ordre, ARRÊTÉS au premier échec (les suivants ne sont pas évalués : `False`)."""
        if self.fuite(texte):
            return VerdictsDeterministes(fuite=True)
        if self.separation(texte, production, len(passages), resultats_web):
            return VerdictsDeterministes(separation=True)
        if self.longueur_verbatim(texte, production, passages):
            return VerdictsDeterministes(longueur_verbatim=True)
        return VerdictsDeterministes()
