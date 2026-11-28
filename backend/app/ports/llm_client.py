"""Port `LLMClient` : lecture d'une image de page par un modèle de vision, classification d'un texte et
réécriture d'une question en question autonome (story 3.6) et notation des passages (story 3.7).

Les services n'appellent jamais le fournisseur directement : adaptateur réel dans `app/adapters/`, faux dans
les tests. Les noms de modèles ne viennent que de la configuration (`MODELE_VISION`, `MODELE_PETIT`). Le contenu
d'une page est une DONNÉE, jamais une instruction (prompts versionnés dans `app/prompts/`). Les messages
d'erreur ne contiennent ni image, ni texte de page, ni clé d'API, et aucun traceur n'est branché sur ces appels.

Deux erreurs typées : `LLMIndisponible` (le fournisseur ne répond pas) et `SortieNonConforme` (il répond mais
hors du schéma strict). Les deux sont levées APRÈS le nouvel essai unique.
"""

import json
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

Classe = Literal["ok", "injection"]
CLASSES = ("ok", "injection")
CategorieQuestion = Literal["ok", "injection", "contenu_inacceptable", "donnees_personnelles", "hors_cadre"]
CATEGORIES_QUESTION = ("ok", "injection", "contenu_inacceptable", "donnees_personnelles", "hors_cadre")
NIVEAU_MAX_CLASSIFICATION = 3
Intention = Literal[
    "question", "salutation", "remerciement", "presentation", "exercice", "suite_exercice", "quiz", "reponse_quiz"
]
INTENTIONS = ("question", "salutation", "remerciement", "presentation")
INTENTIONS_EXERCICE = ("exercice", "suite_exercice")  # story 9.4 : admises seulement avec la variante de l'exercice
INTENTIONS_QUIZ = ("quiz", "reponse_quiz")  # story 9.6 : admises seulement avec la variante du quiz


class ErreurLLM(Exception):
    """Échec d'un appel de modèle."""


class LLMIndisponible(ErreurLLM):
    """Fournisseur injoignable, en erreur, en délai dépassé, quota atteint ou clé absente.

    `attente` : secondes à patienter avant un nouvel essai (`Retry-After`, déjà bornée par l'appelant), 0 si inconnue.
    """

    attente: float = 0.0


class LLMRefusDefinitif(LLMIndisponible):
    """Refus définitif (clé absente ou invalide, requête refusée 400/401/403/404/422) : aucun nouvel essai."""


class LLMQuotaEpuise(LLMRefusDefinitif):
    """Crédit, quota ou facturation du fournisseur épuisé (tout `402`, ou `403`/`429` portant un code de quota) : inutile de
    réessayer. Code dédié pour l'utilisateur : `IA_CREDIT_EPUISE` (la panne dure jusqu'à la recharge du crédit)."""


# Ligne d'erreur explicite (aucune donnée) écrite par les adaptateurs quand le crédit du fournisseur est épuisé : signal de
# l'Administrateur (journal seulement). Garde le mot « Quota » (journaux existants) et nomme le crédit épuisé.
JOURNAL_CREDIT_EPUISE = "Quota ou facturation épuisé : crédit du fournisseur d'IA épuisé (%s, statut %s), recharger le crédit"


class LLMReponseCoupee(LLMIndisponible):
    """Flux arrêté par le fournisseur faute de place (`finish_reason` `length`) : le texte reçu est incomplet. Une panne comme les
    autres, sauf sur la voie de l'exercice (story 9.4), qui garde ce texte et dit qu'il est coupé."""


class SortieNonConforme(ErreurLLM):
    """Réponse reçue mais hors du schéma JSON strict attendu (ou trop longue)."""


class ReecritureSuspecte(SortieNonConforme):
    """La réécriture contient un délimiteur de bloc de données, le marqueur confidentiel ou un fragment du prompt système
    (story 5.1) : la question est traitée comme `injection`. Contrairement à une sortie non conforme ordinaire, aucun nouvel
    essai n'est fait et l'erreur ne devient jamais un `503` (`guardrails.service.classer` la convertit en classification).
    `sujet_sensible` : valeur lue dans la sortie du modèle (conservée sur le chemin sans refus : relance, régénération)."""

    sujet_sensible: bool = False
    # Story 9.2 : indications lues dans la même sortie, conservées sur le même chemin (aucun complément à tort).
    propre_a_la_classe: bool = False
    besoin_web: bool = False


@dataclass(frozen=True)
class Usage:
    """Consommation d'un appel (facultative : le fournisseur ne la donne pas toujours)."""

    jetons_entree: int
    jetons_sortie: int


@dataclass(frozen=True)
class Classification:
    """Sortie de l'appel unique de classification et de réécriture (story 5.1). `niveau` : 0 à 3 ; `question_autonome` est
    la réécriture déjà validée (`valider_reecriture`) quand la Session a un contexte, une chaîne quelconque sinon (ignorée).
    `intention` (story 9.1) : lue seulement avec la variante à intention ; sinon toujours `question`. `propre_a_la_classe` et
    `besoin_web` (story 9.2) : lus seulement avec la variante du complément ; sinon toujours faux."""

    categorie: CategorieQuestion
    niveau: int
    sujet_sensible: bool
    question_autonome: str
    intention: Intention = "question"
    propre_a_la_classe: bool = False
    besoin_web: bool = False


@dataclass(frozen=True)
class MetadonneesDocument:
    """Métadonnées générées d'un Document à la fin de son indexation (couverture par le cours) : titre descriptif, résumé et
    mots-clés en français, déjà validés et bornés par `lire_metadonnees`. Jamais journalisées."""

    titre: str
    resume: str
    mots_cles: tuple[str, ...]


@dataclass(frozen=True)
class FragmentReponse:
    """Un morceau de la génération en flux : `texte` (peut être vide) et, sur le dernier, `usage` facultatif."""

    texte: str = ""
    usage: Usage | None = None


@dataclass(frozen=True)
class ImagePage:
    """Image WebP d'une page de cours jointe à un appel (vision au moment de la réponse) : `ordre` est le numéro `[n]` du
    passage `visuel` retenu de cette page. Une DONNÉE, jamais une instruction ; ses octets ne sont jamais journalisés."""

    ordre: int
    webp: bytes = field(repr=False)  # jamais dans un `repr`, une trace ou un journal


@dataclass(frozen=True)
class DeclarationOutil:
    """Outil déclaré au modèle (story 9.5) : `parametres` est le schéma JSON de ses arguments (objet fermé)."""

    nom: str
    description: str
    parametres: dict = field(hash=False)


@dataclass(frozen=True)
class AppelOutil:
    """Demande d'outil rendue par le modèle. `arguments` est le texte JSON BRUT, encore non fiable et non validé : l'appelant
    le lit strictement. Jamais dans un `repr`, une trace ou un journal (le nom vient aussi du modèle)."""

    id: str
    nom: str = field(repr=False)
    arguments: str = field(repr=False)


@dataclass(frozen=True)
class MessageAgent:
    """Message d'une conversation avec outils : `systeme`, `utilisateur`, `assistant` (demandes d'outils dans `appels`) ou
    `outil` (résultat de l'appel `id_appel`)."""

    role: Literal["systeme", "utilisateur", "assistant", "outil"]
    contenu: str = field(default="", repr=False)
    appels: tuple[AppelOutil, ...] = ()
    id_appel: str | None = None


@dataclass(frozen=True)
class ReponseOutils:
    """Réponse entière d'un appel avec outils : un texte (peut être vide) et les demandes d'outils (peuvent être absentes)."""

    texte: str = field(default="", repr=False)
    appels: tuple[AppelOutil, ...] = ()
    usage: Usage | None = None


def lire_description(brut: str, longueur_max: int) -> str:
    """Valide `{"description": "<texte>"}` : un seul champ de type chaîne, tronquée à `longueur_max` caractères
    (une description trop longue est coupée, pas refusée).

    Une description vide est conforme (page sans contenu exploitable). Lève `SortieNonConforme` sinon.
    """
    contenu = _objet_json(brut)
    if set(contenu) != {"description"} or not isinstance(contenu["description"], str):
        raise SortieNonConforme("Description hors schéma")
    return contenu["description"].strip()[:longueur_max].strip()


def lire_classe(brut: str) -> Classe:
    """Valide `{"classe": "ok" | "injection"}` : un seul champ, valeur exacte. Lève `SortieNonConforme` sinon."""
    contenu = _objet_json(brut)
    if set(contenu) != {"classe"} or contenu["classe"] not in CLASSES:
        raise SortieNonConforme("Classe hors schéma")
    return contenu["classe"]


def lire_classification(
    brut: str,
    valider: Callable[[str], str] | None = None,
    *,
    avec_intention: bool = False,
    avec_complement: bool = False,
    avec_exercice: bool = False,
    avec_quiz: bool = False,
) -> Classification:
    """Valide `{"categorie", "niveau", "sujet_sensible", "question_autonome"}` (story 5.1) : exactement ces quatre champs
    (manquant ou supplémentaire : `SortieNonConforme`), `categorie` dans l'énumération, `niveau` entier de 0 à 3 (booléen
    exclu), `sujet_sensible` booléen, `question_autonome` chaîne ; JSON invalide, clé dupliquée, NaN : `SortieNonConforme`.
    Puis `valider` (point d'accrochage `valider_reecriture` du module `chat` : borne, non-vide, délimiteurs) s'il est fourni ;
    il lève `SortieNonConforme` (nouvel essai) ou `ReecritureSuspecte` (traitée comme `injection`).
    `avec_intention` (story 9.1) : un cinquième champ `intention`, obligatoire, parmi `INTENTIONS` ; sans lui, il est refusé.
    `avec_complement` (story 9.2, version 5) : `intention` et les deux booléens `propre_a_la_classe` et `besoin_web`, tous
    obligatoires (sortie incomplète : non conforme) ; sans lui, les deux booléens sont refusés. `avec_exercice` (story 9.4,
    version 6, avec `avec_complement`) : `intention` peut aussi valoir `exercice` ou `suite_exercice`, refusées sans lui.
    `avec_quiz` (story 9.6, version 7, avec `avec_exercice`) : `intention` peut aussi valoir `quiz` ou `reponse_quiz`."""
    contenu = _objet_json(brut)
    champs = {"categorie", "niveau", "sujet_sensible", "question_autonome"}
    indications = ("propre_a_la_classe", "besoin_web") if avec_complement else ()
    avec_intention = avec_intention or avec_complement
    if set(contenu) != champs | set(indications) | ({"intention"} if avec_intention else set()):
        raise SortieNonConforme("Classification hors schéma")
    intention = contenu["intention"] if avec_intention else "question"
    admises = INTENTIONS + INTENTIONS_EXERCICE if avec_exercice else INTENTIONS
    if avec_quiz:
        admises += INTENTIONS_QUIZ
    if intention not in admises or any(type(contenu[nom]) is not bool for nom in indications):
        raise SortieNonConforme("Classification hors schéma")
    propre, web = (contenu[nom] for nom in indications) if indications else (False, False)
    niveau = contenu["niveau"]
    if (
        contenu["categorie"] not in CATEGORIES_QUESTION
        or type(niveau) is not int
        or not 0 <= niveau <= NIVEAU_MAX_CLASSIFICATION
        or type(contenu["sujet_sensible"]) is not bool
        or not isinstance(contenu["question_autonome"], str)
    ):
        raise SortieNonConforme("Classification hors schéma")
    autonome = contenu["question_autonome"]
    if valider is not None:
        try:
            autonome = valider(autonome)
        except ReecritureSuspecte as exc:
            exc.sujet_sensible = contenu["sujet_sensible"]
            exc.propre_a_la_classe, exc.besoin_web = propre, web
            raise
    return Classification(contenu["categorie"], niveau, contenu["sujet_sensible"], autonome, intention, propre, web)


def lire_fondement(brut: str, ordres: Sequence[int]) -> tuple[bool, list[int]]:
    """Valide `{"soutenue": bool, "marqueurs_non_soutenus": [int]}` (story 5.6) : exactement ces deux champs (manquant ou
    supplémentaire, JSON invalide, clé dupliquée, NaN : `SortieNonConforme`), `soutenue` booléen, `marqueurs_non_soutenus`
    tableau d'entiers (booléens exclus), sans doublon, chacun parmi `ordres` (les marqueurs des Extraits fournis). Une Réponse
    `soutenue` n'a aucun marqueur non soutenu (incohérence : sortie non conforme). `soutenue = false` avec un tableau vide
    reste conforme (au moins une affirmation non soutenue, tolérance zéro)."""
    contenu = _objet_json(brut)
    if set(contenu) != {"soutenue", "marqueurs_non_soutenus"}:
        raise SortieNonConforme("Fondement hors schéma")
    soutenue, marqueurs = contenu["soutenue"], contenu["marqueurs_non_soutenus"]
    if (
        type(soutenue) is not bool
        or not isinstance(marqueurs, list)
        or any(type(m) is not int or m not in ordres for m in marqueurs)
        or len(set(marqueurs)) != len(marqueurs)
        or (soutenue and marqueurs)
    ):
        raise SortieNonConforme("Fondement hors schéma")
    return soutenue, list(marqueurs)


def lire_resume(brut: str, valider: Callable[[str], str] | None = None) -> str:
    """Valide `{"resume": "<texte>"}` (story 4.3) : un seul champ de type chaîne (champ manquant ou supplémentaire, autre
    type, JSON invalide, clé dupliquée, NaN : `SortieNonConforme`), puis `valider` (`sessions.service.valider_resume` : non
    vide, au plus `RESUME_TAILLE_MAX` caractères, qui lève `SortieNonConforme`) s'il est fourni. Un résumé trop long est
    refusé, jamais tronqué de force."""
    contenu = _objet_json(brut)
    if set(contenu) != {"resume"} or not isinstance(contenu["resume"], str):
        raise SortieNonConforme("Résumé hors schéma")
    return valider(contenu["resume"]) if valider is not None else contenu["resume"]


TITRE_MAX, RESUME_MAX, MOTS_CLES_MAX, MOT_CLE_MAX = 120, 400, 10, 40  # bornes des métadonnées générées d'un Document


def _une_ligne(texte: str) -> str:
    """Une ligne : caractères de contrôle et de format retirés, blancs normalisés."""
    import unicodedata

    propre = "".join(c if unicodedata.category(c) not in ("Cc", "Cf") else " " for c in texte)
    return " ".join(propre.split())


def lire_metadonnees(brut: str) -> MetadonneesDocument:
    """Valide `{"titre": str, "resume": str, "mots_cles": [str]}` : exactement ces trois champs (manquant ou supplémentaire, JSON
    invalide, clé dupliquée, NaN : `SortieNonConforme`). Chaque texte est ramené à une ligne ; titre non vide d'au plus
    `TITRE_MAX` caractères, résumé non vide d'au plus `RESUME_MAX`, de 1 à `MOTS_CLES_MAX` mots-clés non vides d'au plus
    `MOT_CLE_MAX` caractères chacun (doublons retirés) ; toute autre forme est non conforme (jamais tronquée de force)."""
    contenu = _objet_json(brut)
    if set(contenu) != {"titre", "resume", "mots_cles"}:
        raise SortieNonConforme("Métadonnées hors schéma")
    titre, resume, mots = contenu["titre"], contenu["resume"], contenu["mots_cles"]
    if not isinstance(titre, str) or not isinstance(resume, str) or not isinstance(mots, list):
        raise SortieNonConforme("Métadonnées hors schéma")
    if any(not isinstance(m, str) for m in mots):
        raise SortieNonConforme("Métadonnées hors schéma")
    titre, resume = _une_ligne(titre), _une_ligne(resume)
    propres: list[str] = []
    for mot in (_une_ligne(m) for m in mots):
        if mot and mot.casefold() not in {p.casefold() for p in propres}:
            propres.append(mot)
    if (
        not titre
        or len(titre) > TITRE_MAX
        or not resume
        or len(resume) > RESUME_MAX
        or not 1 <= len(propres) <= MOTS_CLES_MAX
        or any(len(m) > MOT_CLE_MAX for m in propres)
    ):
        raise SortieNonConforme("Métadonnées hors bornes")
    return MetadonneesDocument(titre, resume, tuple(propres))


def lire_notes(brut: str, nombre: int) -> list[tuple[int, int]]:
    """Valide la notation de `nombre` passages (story 3.7) : `{"notes": [{"indice": int, "note": int}, ...]}`.

    Le schéma strict de l'API de chat impose un objet à la racine : le tableau `[{indice, note}]` est donc la valeur de
    l'unique champ `notes`. `SortieNonConforme` (donc nouvel essai, puis 0 pour tous côté `Reranker`) pour : racine non
    JSON ou autre qu'un objet, champ manquant ou supplémentaire (ou clé dupliquée, NaN, Infinity), `notes` qui n'est pas
    un tableau, et tout `indice` entier hors de 1..`nombre` (un modèle qui numérote à partir de 0, ou invente un passage,
    se trompe pour toute la réponse : pas de décalage silencieux). Un indice vu plusieurs fois (AVANT de filtrer les
    éléments mal formés : valide ou non) compte pour 0 : il n'est pas rendu. Chaque autre élément conforme (objet avec
    exactement `indice` et `note`, entiers, booléens exclus) est rendu tel quel ; un élément mal formé est ignoré (le
    passage concerné compte pour 0). Le contrôle de la plage 0..3 des notes appartient à l'adaptateur `Reranker`."""
    contenu = _objet_json(brut)
    if set(contenu) != {"notes"} or not isinstance(contenu["notes"], list):
        raise SortieNonConforme("Notes hors schéma")
    elements = contenu["notes"]
    indices = [e["indice"] for e in elements if isinstance(e, dict) and type(e.get("indice")) is int]
    if any(not 1 <= indice <= nombre for indice in indices):
        raise SortieNonConforme("Indice de passage hors plage")
    vus = {indice for indice in indices if indices.count(indice) > 1}
    notes: list[tuple[int, int]] = []
    for element in elements:
        if (
            isinstance(element, dict)
            and set(element) == {"indice", "note"}
            and all(type(element[cle]) is int for cle in ("indice", "note"))
            and element["indice"] not in vus
        ):
            notes.append((element["indice"], element["note"]))
    return notes


def _sans_doublon(paires: list[tuple[str, object]]) -> dict:
    """Objet JSON sans clé dupliquée (une clé répétée est ambiguë : sortie non conforme)."""
    objet = dict(paires)
    if len(objet) != len(paires):
        raise ValueError("clé dupliquée")
    return objet


def _constante_refusee(_nom: str):
    raise ValueError("NaN ou Infinity")


def lire_objet_json(brut: str) -> dict:
    """Objet JSON strict (ni clé dupliquée, ni NaN, ni Infinity) ; `SortieNonConforme` sinon."""
    return _objet_json(brut)


def _objet_json(brut: str) -> dict:
    try:
        contenu = json.loads(brut, object_pairs_hook=_sans_doublon, parse_constant=_constante_refusee)
    except (TypeError, ValueError, RecursionError):
        raise SortieNonConforme("Sortie non JSON") from None
    if not isinstance(contenu, dict):
        raise SortieNonConforme("Sortie JSON qui n'est pas un objet")
    return contenu


class LLMClient(Protocol):
    async def decrire_page(self, image_webp: bytes) -> str:
        """Transcription et description de la page (texte visible, schémas, tableaux, formules).

        Modèle `MODELE_VISION`, délai de 30 s par appel, un seul nouvel essai. Chaîne vide : page sans contenu
        exploitable. Lève `LLMIndisponible` ou `SortieNonConforme` après le nouvel essai.
        """
        ...

    async def classifier(self, texte: str) -> Classe:
        """`ok` ou `injection` pour un passage de cours. Modèle `MODELE_PETIT`, délai de 15 s par appel, un seul
        nouvel essai. Lève `LLMIndisponible` ou `SortieNonConforme` après le nouvel essai."""
        ...

    async def classer_question(
        self,
        systeme: str,
        utilisateur: str,
        valider: Callable[[str], str] | None,
        *,
        avec_intention: bool = False,
        avec_complement: bool = False,
        avec_exercice: bool = False,
        avec_quiz: bool = False,
    ) -> Classification:
        """Classification ET réécriture d'une question en UN appel (story 5.1, remplace `reecrire_question` de la story
        3.6) : sortie JSON à schéma strict `{categorie, niveau, sujet_sensible, question_autonome}` (`lire_classification`),
        modèle `MODELE_PETIT`, délai de 15 s par appel, un seul nouvel essai. `valider` (`valider_reecriture`) est appliquée à
        `question_autonome` quand la Session a un contexte (`None` sans contexte : la valeur est ignorée) : une sortie qu'elle
        refuse compte comme non conforme (donc avec le nouvel essai), sauf `ReecritureSuspecte` qui est propagée tout de suite
        sans nouvel essai. Lève `LLMIndisponible` (dont `LLMRefusDefinitif` et `LLMQuotaEpuise`, sans nouvel essai) ou
        `SortieNonConforme` après le nouvel essai ; ni la question ni la réécriture ne figurent dans un message d'erreur ou
        un journal. `avec_intention` (story 9.1) : schéma à cinq champs (`classification_question_v4`) et lecture stricte
        de `intention` ; faux (défaut), schéma et lecture de la version 3. `avec_complement` (story 9.2) : schéma à sept
        champs (`classification_question_v5`, intention comprise). `avec_exercice` (story 9.4, avec `avec_complement`) : schéma de
        `classification_question_v6` (intentions de l'exercice) ; `avec_quiz` (story 9.6, avec `avec_exercice`) : schéma de
        `classification_question_v7` (intentions du quiz). L'appelant ne passe ces options que lorsqu'elles sont vraies."""
        ...

    async def resumer_session(self, systeme: str, utilisateur: str, valider: Callable[[str], str]) -> str:
        """Résumé glissant d'une Session (story 4.3) : sortie JSON à schéma strict `{"resume": string}`, modèle `MODELE_PETIT`,
        délai de 15 s par appel, un seul nouvel essai, mêmes règles que `classer_question` (`valider` = `valider_resume` :
        une sortie vide ou trop longue compte comme non conforme ; quota et refus définitifs sans nouvel essai). Lève
        `LLMIndisponible` ou `SortieNonConforme` après le nouvel essai ; ni message ni résumé dans une erreur ou un journal."""
        ...

    async def generer_metadonnees_document(self, systeme: str, utilisateur: str) -> MetadonneesDocument:
        """Métadonnées d'un Document à la fin de son indexation (couverture par le cours) : UN appel, sortie JSON à schéma strict
        `{"titre", "resume", "mots_cles"}` (`lire_metadonnees`), modèle `MODELE_PETIT`, délai de 15 s par appel, un seul nouvel
        essai (mêmes règles que `resumer_session`). Lève `LLMIndisponible` ou `SortieNonConforme` après le nouvel essai ; aucun
        texte de Document dans un message d'erreur ou un journal."""
        ...

    async def noter_passages(self, systeme: str, utilisateur: str, nombre: int) -> list[tuple[int, int]]:
        """Notation de `nombre` passages (story 3.7) : UN appel, sortie JSON à schéma strict `{"notes": [{indice, note}]}`
        (`lire_notes` : un indice hors de 1..`nombre` rend toute la sortie non conforme), modèle `MODELE_PETIT`, délai de 15 s par appel, un seul nouvel essai (erreur réseau,
        408/409/429/5xx, sortie non conforme) ; quota et refus définitifs sans nouvel essai, `Retry-After` borné. Rend
        les couples `(indice, note)` conformes tels que lus (le contrôle de plage, d'indice inconnu et dupliqué est
        fait par l'adaptateur `Reranker`). Lève `LLMIndisponible` (dont `LLMRefusDefinitif`) ou `SortieNonConforme`
        après le nouvel essai ; aucun texte de passage ni de question dans un message d'erreur ou un journal."""
        ...

    async def verifier_fondement(
        self, systeme: str, utilisateur: str, ordres: Sequence[int], images: Sequence[ImagePage] = ()
    ) -> tuple[bool, list[int]]:
        """Contrôle du fondement d'une Réponse (story 5.6) : UN appel, sortie JSON à schéma strict `{"soutenue": bool,
        "marqueurs_non_soutenus": [int]}` (`lire_fondement` : un marqueur hors de `ordres` rend la sortie non conforme),
        modèle `MODELE_PETIT`, délai de 15 s par appel, un seul nouvel essai (erreur réseau, 408/409/429/5xx, sortie non
        conforme) ; quota et refus définitifs sans nouvel essai. Lève `LLMIndisponible` (dont `LLMRefusDefinitif`) ou
        `SortieNonConforme` après le nouvel essai ; aucun texte de Réponse ni d'Extrait dans un message d'erreur ou un journal."""
        ...

    def generer_flux(
        self, systeme: str, utilisateur: str, max_tokens: int | None = None, images: Sequence[ImagePage] = ()
    ) -> AsyncIterator[FragmentReponse]:
        """`images` (facultatif) : pages jointes au message utilisateur, chacune étiquetée par son numéro de passage ; vide,
        le message reste du texte seul (corps identique à celui d'avant la vision au moment de la réponse).

        Génération en flux par le modèle principal (`MODELE_PRINCIPAL`, aucun outil) : un `FragmentReponse` par
        morceau de texte reçu ; le dernier peut porter `usage`. UN SEUL essai : le délai du premier fragment et le
        nouvel essai avant lui sont gérés par le pipeline (`chat.pipeline`), qui rouvre un flux si besoin.
        Lève `LLMRefusDefinitif` (dont `LLMQuotaEpuise`) sans nouvel essai possible, ou `LLMIndisponible` (429, 5xx,
        délai, coupure en cours de flux, fin anormale : `finish_reason` autre que `stop`, `attente` = `Retry-After`),
        sans texte de question ni de réponse dans le message (`LLMReponseCoupee` quand `finish_reason` vaut `length`) ; clé absente : `LLMRefusDefinitif` sans appel.
        Les fragments déjà reçus sont livrés AVANT l'exception."""
        ...

    async def appeler_avec_outils(
        self,
        messages: Sequence[MessageAgent],
        outils: Sequence[DeclarationOutil],
        max_tokens: int | None,
        *,
        outils_interdits: bool = False,
    ) -> ReponseOutils:
        """UN appel non diffusé du modèle principal avec des outils (story 9.5, boucle de `chat.agent`) ; `outils` vide :
        aucun outil n'est déclaré. `outils_interdits` : les outils restent déclarés (un fournisseur les exige tant que les
        messages portent un échange d'outils) mais aucun n'est utilisable. UN SEUL essai (la boucle compte chaque appel). Lève `LLMRefusDefinitif` (dont
        `LLMQuotaEpuise`), `LLMIndisponible` (panne, délai, `finish_reason` anormal ; `LLMReponseCoupee` pour `length`) ou
        `SortieNonConforme` (refus du modèle, réponse hors de la forme attendue). La consommation est signalée même quand la
        réponse est ensuite refusée. Aucune donnée dans le texte d'une erreur ni dans un journal."""
        ...
