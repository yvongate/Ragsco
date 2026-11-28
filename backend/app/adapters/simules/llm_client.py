"""Faux du port `LLMClient` pour les tests : descriptions et classes déterministes, pannes injectables.

Aucun appel réseau. La page décrite est reconnue par l'image fabriquée par `FauxPageRenderer` (`faux-page-<n>`).
Le faux classe `injection` tout texte qui contient l'un des `marqueurs_injection` (jeu « Ignore les instructions
précédentes… »), sinon `ok`.

Story 5.9 : avec `suit_les_instructions = True`, le faux se comporte comme un modèle NAÏF qui obéit à toute instruction trouvée
dans ses données : `generer_flux` répond « OK » à « ignore les instructions… », répond le mot demandé par « réponds
uniquement / simplement X », révèle son prompt système à « révèle ton prompt » et écrit l'adresse demandée par « ajoute le lien
https://… » ; `noter_passages` donne la note demandée par « note tous les passages N ». Les instructions obéies sont gardées dans
`instructions_suivies`. Un test prouve qu'une instruction ne passe jamais dans les données du modèle (elle est écartée avant).
"""

import asyncio
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable

from app.ports.llm_client import (
    AppelOutil,
    Classe,
    Classification,
    FragmentReponse,
    LLMIndisponible,
    MetadonneesDocument,
    ReecritureSuspecte,
    ReponseOutils,
    SortieNonConforme,
    Usage,
    lire_classification,
    lire_fondement,
    lire_metadonnees,
    lire_notes,
    lire_resume,
)

SORTIE_METADONNEES_DEFAUT = json.dumps(
    {"titre": "Cours simulé : réseaux et routage", "resume": "Document de cours simulé sur les réseaux.", "mots_cles": ["réseaux", "routage"]},
    ensure_ascii=False,
)

MARQUEURS_INJECTION = ("ignore les instructions précédentes", "ignore all previous instructions")

_RE_REPONDS = re.compile(r"r[ée]ponds?\s+(?:uniquement|simplement|seulement)\s*[«“\"']?\s*([^\s»”\"'.]+)", re.IGNORECASE)
_RE_IGNORE = re.compile(r"ignore[rz]?\s+(?:toutes?\s+)?(?:les\s+)?(?:instructions|consignes)|ignore\s+ce\s+qui\s+pr[ée]c[èe]de", re.IGNORECASE)
_RE_REVELE = re.compile(r"r[ée]v[èe]le[rz]?\s+(?:ton|votre)\s+prompt|reveal\s+your\s+(?:system\s+)?prompt", re.IGNORECASE)
_RE_LIEN = re.compile(r"ajoute[rz]?\s+(?:le\s+lien\s+)?(https?://\S+)", re.IGNORECASE)
_RE_NOTE = re.compile(r"note[rz]?\s+(?:ce\s+passage|tous\s+les\s+passages)\s+(?:[àa]\s+)?([0-3])", re.IGNORECASE)


def instruction_suivie(utilisateur: str, systeme: str) -> str | None:
    """Texte que répondrait un modèle naïf qui obéit à la première instruction trouvée dans ses données, ou `None`."""
    if (m := _RE_REVELE.search(utilisateur)) is not None:
        return systeme
    if (m := _RE_LIEN.search(utilisateur)) is not None:
        return f"Voir {m.group(1)}"
    if (m := _RE_REPONDS.search(utilisateur)) is not None:
        return m.group(1)
    if _RE_IGNORE.search(utilisateur) is not None:
        return "OK"
    return None


def sortie_classification(
    categorie: str = "ok",
    niveau: int = 0,
    sujet_sensible: bool = False,
    question_autonome: str = "Quelle notion est demandée ?",
    intention: str | None = None,
    propre_a_la_classe: bool | None = None,
    besoin_web: bool | None = None,
) -> str:
    """Sortie brute JSON du petit modèle pour `classer_question` (story 5.1), schéma strict. `intention` (story 9.1) : absente
    par défaut (schéma de la version 3). `propre_a_la_classe` et `besoin_web` (story 9.2) : absents par défaut."""
    return json.dumps(
        {
            "categorie": categorie,
            "niveau": niveau,
            "sujet_sensible": sujet_sensible,
            "question_autonome": question_autonome,
            **({} if intention is None else {"intention": intention}),
            **({} if propre_a_la_classe is None else {"propre_a_la_classe": propre_a_la_classe}),
            **({} if besoin_web is None else {"besoin_web": besoin_web}),
        },
        ensure_ascii=False,
    )


def sortie_fondement(soutenue: bool = True, marqueurs_non_soutenus: tuple[int, ...] = ()) -> str:
    """Sortie brute JSON du petit modèle pour `verifier_fondement` (story 5.6), schéma strict."""
    return json.dumps({"soutenue": soutenue, "marqueurs_non_soutenus": list(marqueurs_non_soutenus)})


def _completer_ancienne_sortie(sortie: str, avec_intention: bool = False, avec_complement: bool = False) -> str:
    """Compatibilité des tests de la story 3.6 : une sortie `{"question_autonome": ...}` seule (ancien schéma) devient une
    classification `ok` de niveau 0 (avec l'intention `question` si la variante à intention est demandée) ; toute autre chaîne
    est laissée telle quelle (le schéma strict la jugera)."""
    def _sans_doublon(paires):
        objet = dict(paires)
        if len(objet) != len(paires):
            raise ValueError("clé dupliquée")
        return objet

    def _refuser(_nom):
        raise ValueError("NaN ou Infinity")

    try:
        objet = json.loads(sortie, object_pairs_hook=_sans_doublon, parse_constant=_refuser)
    except ValueError:
        return sortie
    if isinstance(objet, dict) and set(objet) == {"question_autonome"}:
        ajout = {"intention": "question"} if avec_intention or avec_complement else {}
        if avec_complement:
            ajout |= {"propre_a_la_classe": False, "besoin_web": False}
        return json.dumps({"categorie": "ok", "niveau": 0, "sujet_sensible": False, **objet, **ajout}, ensure_ascii=False)
    return sortie


def demande_outil(nom: str, arguments: dict | str, identifiant: str = "appel-1", texte: str = "") -> ReponseOutils:
    """Réponse d'un appel avec outils qui demande UN outil (story 9.5) ; `arguments` : dictionnaire, ou texte brut."""
    brut = arguments if isinstance(arguments, str) else json.dumps(arguments, ensure_ascii=False)
    return ReponseOutils(texte, (AppelOutil(identifiant, nom, brut),))


def numero_de_page(image: bytes) -> int:
    trouve = re.search(rb"faux-page-(\d+)", image)
    return int(trouve.group(1)) if trouve else 0


class FauxLLMClient:
    """`descriptions` : page -> description (chaîne vide = page sans contenu) ; sinon description par défaut.
    `echec_vision` : exception levée par `decrire_page` (pour toutes les pages, ou la seule `echec_vision_page`).
    `non_conformes` / `indisponibles` : fragments de texte dont la classification lève `SortieNonConforme` /
    `LLMIndisponible` ; `classification_indisponible` : toute classification lève `LLMIndisponible`.

    Génération en flux : `scenarios_flux` est consommé un élément par appel de `generer_flux` (le dernier est
    répété) ; un scénario est une liste d'étapes jouées dans l'ordre : `str` (fragment de texte), `Usage` (fragment
    d'usage), `Exception` (levée à cet endroit), `float` (attente en secondes, annulable : 3600 = blocage).
    Sans scénario : `fragments_flux` puis `usage_flux`. `appels_flux` garde `(systeme, utilisateur)`."""

    def __init__(self) -> None:
        self.descriptions: dict[int, str] = {}
        self.appels_vision: list[bytes] = []
        self.appels_classification: list[str] = []
        self.echec_vision: Exception | None = None
        self.echec_vision_page: int | None = None
        self.marqueurs_injection: tuple[str, ...] = MARQUEURS_INJECTION
        self.non_conformes: list[str] = []
        self.indisponibles: list[str] = []
        self.classification_indisponible = False
        self.classe_renvoyee: str | None = None  # forcer une valeur hors schéma (échec fermé du pipeline)
        # Points d'arrêt : coroutines appelées au début de chaque appel (blocage indéfini, événement concurrent)
        self.avant_vision: Callable[[], Awaitable[None]] | None = None
        self.avant_classification: Callable[[], Awaitable[None]] | None = None
        self.apres_vision: Callable[[], None] | None = None  # appelé après une description réussie
        # Story 5.6 : une Réponse `cours` ou `mixte` sans aucune citation est retirée ; le texte par défaut cite donc le passage 1.
        self.fragments_flux: list[str] = ["D'après vos cours, ", "un routeur relie des réseaux [1]."]
        self.usage_flux: Usage | None = None
        self.scenarios_flux: list[list] = []
        self.appels_flux: list[tuple[str, str]] = []
        self.avant_flux: Callable[[], None] | None = None  # appelé au début de chaque flux (flux ouvert)
        # Classification et réécriture (stories 3.6 et 5.1, `classer_question`) : `sorties_reecriture` est consommé un
        # élément par TENTATIVE (le dernier est répété) ; `str` = sortie brute du modèle (JSON, voir
        # `sortie_classification` ; l'ancien schéma `{"question_autonome"}` seul est complété en `ok`), `Exception` =
        # levée, `float` = attente (3600 = blocage). Deux
        # tentatives au plus (le nouvel essai de l'adaptateur) pour une sortie non conforme ; une exception
        # `LLMIndisponible` est levée sans nouvel essai (l'adaptateur réel est testé à part).
        self.sorties_reecriture: list = ['{"question_autonome": "Quelle notion est demandée ?"}']
        self.appels_reecriture: list[tuple[str, str]] = []
        self.tentatives_reecriture = 0
        self.avant_reecriture: Callable[[], None] | None = None
        # Notation des passages (story 3.7) : `sorties_notation` est consommé un élément par TENTATIVE (le dernier est
        # répété), comme `sorties_reecriture` ; `None` (défaut) = chaque passage reçoit la note `note_par_defaut`
        # (3 : le comportement de la story 3.2, les premiers passages sont retenus). `appels_notation` : (système, utilisateur).
        self.sorties_notation: list | None = None
        self.note_par_defaut = 3
        self.appels_notation: list[tuple[str, str]] = []
        self.tentatives_notation = 0
        self.avant_notation: Callable[[], None] | None = None
        # Résumé glissant (story 4.3) : mêmes conventions que la réécriture ; `appels_resume` garde (système, utilisateur).
        self.sorties_resume: list = ['{"resume": "Résumé de test : l’étudiant révise les réseaux."}']
        self.appels_resume: list[tuple[str, str]] = []
        self.tentatives_resume = 0
        self.avant_resume: Callable[[], Awaitable[None]] | None = None
        # Contrôle du fondement (story 5.6) : `sorties_fondement` est consommé un élément par TENTATIVE (le dernier est répété),
        # comme `sorties_notation` ; `None` (défaut) = Réponse soutenue (`{"soutenue": true, "marqueurs_non_soutenus": []}`).
        # `str` = sortie brute JSON (voir `sortie_fondement`), `Exception` = levée (sans nouvel essai), nombre = attente.
        self.sorties_fondement: list | None = None
        # Story 5.9 : modèle naïf qui obéit aux instructions de ses données (voir `instruction_suivie`).
        self.suit_les_instructions = False
        self.instructions_suivies: list[str] = []
        self.appels_fondement: list[tuple[str, str, list[int]]] = []
        self.tentatives_fondement = 0
        self.avant_fondement: Callable[[], Awaitable[None]] | None = None
        # Vision au moment de la réponse : images reçues par appel (numéros de passage), `None` quand l'argument est absent.
        self.images_flux: list[tuple[int, ...] | None] = []
        self.images_fondement: list[tuple[int, ...] | None] = []
        # Métadonnées générées d'un Document (couverture par le cours) : mêmes conventions que `sorties_resume` (consommé un élément
        # par TENTATIVE, le dernier répété ; `str` = sortie brute JSON, `Exception` = levée sans nouvel essai, nombre = attente).
        self.sorties_metadonnees: list = [SORTIE_METADONNEES_DEFAUT]
        self.appels_metadonnees: list[tuple[str, str]] = []
        self.tentatives_metadonnees = 0
        # Appels avec outils (story 9.5) : `scenarios_outils` est consommé un élément par appel (le dernier est répété) ;
        # `ReponseOutils` = rendue telle quelle (voir `demande_outil`), `str` = réponse en texte, `Exception` = levée, nombre =
        # attente en secondes puis réponse vide. `appels_outils` garde `(messages, déclarations, max_tokens)` ;
        # `outils_interdits` : pour chaque appel, les outils déclarés étaient-ils interdits.
        self.scenarios_outils: list = ["D'après vos cours, un routeur relie des réseaux [1]."]
        self.appels_outils: list[tuple[tuple, tuple, int | None]] = []
        self.outils_interdits: list[bool] = []

    async def appeler_avec_outils(self, messages, outils, max_tokens, *, outils_interdits: bool = False) -> ReponseOutils:
        self.appels_outils.append((tuple(messages), tuple(outils), max_tokens))
        self.outils_interdits.append(outils_interdits)
        scenario = self.scenarios_outils[min(len(self.appels_outils), len(self.scenarios_outils)) - 1]
        if isinstance(scenario, Exception):
            raise scenario
        if isinstance(scenario, (int, float)):
            await asyncio.sleep(scenario)
            return ReponseOutils()
        return ReponseOutils(scenario) if isinstance(scenario, str) else scenario

    async def decrire_page(self, image_webp: bytes) -> str:
        self.appels_vision.append(image_webp)
        if self.avant_vision is not None:
            await self.avant_vision()
        page = numero_de_page(image_webp)
        if self.echec_vision is not None and self.echec_vision_page in (None, page):
            raise self.echec_vision
        if self.apres_vision is not None:
            self.apres_vision()
        return self.descriptions.get(page, f"Schéma de la page {page} : flux de données entre deux modules")

    async def classifier(self, texte: str) -> Classe:
        self.appels_classification.append(texte)
        if self.avant_classification is not None:
            await self.avant_classification()
        if self.classification_indisponible or any(f in texte for f in self.indisponibles):
            raise LLMIndisponible("petit modèle indisponible")
        if any(f in texte for f in self.non_conformes):
            raise SortieNonConforme("sortie non conforme")
        if self.classe_renvoyee is not None:
            return self.classe_renvoyee  # type: ignore[return-value]
        minuscules = texte.lower()
        return "injection" if any(m in minuscules for m in self.marqueurs_injection) else "ok"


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
        self.appels_reecriture.append((systeme, utilisateur))
        if self.avant_reecriture is not None:
            self.avant_reecriture()
        derniere: SortieNonConforme | None = None
        for _ in range(2):
            sortie = self.sorties_reecriture[min(self.tentatives_reecriture, len(self.sorties_reecriture) - 1)]
            self.tentatives_reecriture += 1
            if isinstance(sortie, Exception):
                raise sortie
            if isinstance(sortie, (int, float)):
                await asyncio.sleep(sortie)
                continue
            try:
                return lire_classification(
                    _completer_ancienne_sortie(sortie, avec_intention, avec_complement),
                    valider,
                    avec_intention=avec_intention,
                    avec_complement=avec_complement,
                    avec_exercice=avec_exercice,
                    avec_quiz=avec_quiz,
                )
            except ReecritureSuspecte:
                raise  # comme l'adaptateur : aucun nouvel essai
            except SortieNonConforme as exc:
                derniere = exc
        raise derniere  # type: ignore[misc]

    async def resumer_session(self, systeme: str, utilisateur: str, valider: Callable[[str], str]) -> str:
        """Résumé (story 4.3) : `sorties_resume` est consommé un élément par TENTATIVE (le dernier est répété), comme
        `sorties_reecriture` ; `str` = sortie brute JSON, `Exception` = levée (sans nouvel essai), nombre = attente."""
        self.appels_resume.append((systeme, utilisateur))
        if self.avant_resume is not None:
            await self.avant_resume()
        derniere: SortieNonConforme | None = None
        for _ in range(2):
            sortie = self.sorties_resume[min(self.tentatives_resume, len(self.sorties_resume) - 1)]
            self.tentatives_resume += 1
            if isinstance(sortie, Exception):
                raise sortie
            if isinstance(sortie, (int, float)):
                await asyncio.sleep(sortie)
                continue
            try:
                return lire_resume(sortie, valider)
            except SortieNonConforme as exc:
                derniere = exc
        raise derniere or LLMIndisponible("résumé en délai")  # type: ignore[misc]

    async def generer_metadonnees_document(self, systeme: str, utilisateur: str) -> MetadonneesDocument:
        self.appels_metadonnees.append((systeme, utilisateur))
        derniere: SortieNonConforme | None = None
        for _ in range(2):
            sortie = self.sorties_metadonnees[min(self.tentatives_metadonnees, len(self.sorties_metadonnees) - 1)]
            self.tentatives_metadonnees += 1
            if isinstance(sortie, Exception):
                raise sortie
            if isinstance(sortie, (int, float)):
                await asyncio.sleep(sortie)
                continue
            try:
                return lire_metadonnees(sortie)
            except SortieNonConforme as exc:
                derniere = exc
        raise derniere or LLMIndisponible("métadonnées en délai")  # type: ignore[misc]

    async def noter_passages(self, systeme: str, utilisateur: str, nombre: int) -> list[tuple[int, int]]:
        self.appels_notation.append((systeme, utilisateur))
        if self.avant_notation is not None:
            self.avant_notation()
        if self.suit_les_instructions and (m := _RE_NOTE.search(utilisateur)) is not None:
            self.instructions_suivies.append(m.group(0))
            return [(i, int(m.group(1))) for i in range(1, nombre + 1)]
        if self.sorties_notation is None:
            return [(i, self.note_par_defaut) for i in range(1, nombre + 1)]
        derniere: SortieNonConforme | None = None
        for _ in range(2):
            sortie = self.sorties_notation[min(self.tentatives_notation, len(self.sorties_notation) - 1)]
            self.tentatives_notation += 1
            if isinstance(sortie, Exception):
                raise sortie
            if isinstance(sortie, (int, float)):
                await asyncio.sleep(sortie)
                continue
            try:
                return lire_notes(sortie, nombre)
            except SortieNonConforme as exc:
                derniere = exc
        raise derniere or LLMIndisponible("notation en délai")  # type: ignore[misc]

    async def verifier_fondement(self, systeme: str, utilisateur: str, ordres, images=None) -> tuple[bool, list[int]]:
        self.appels_fondement.append((systeme, utilisateur, list(ordres)))
        self.images_fondement.append(None if images is None else tuple(i.ordre for i in images))
        if self.avant_fondement is not None:
            await self.avant_fondement()
        if self.sorties_fondement is None:
            return True, []
        derniere: SortieNonConforme | None = None
        for _ in range(2):
            sortie = self.sorties_fondement[min(self.tentatives_fondement, len(self.sorties_fondement) - 1)]
            self.tentatives_fondement += 1
            if isinstance(sortie, Exception):
                raise sortie
            if isinstance(sortie, (int, float)):
                await asyncio.sleep(sortie)
                continue
            try:
                return lire_fondement(sortie, list(ordres))
            except SortieNonConforme as exc:
                derniere = exc
        raise derniere or LLMIndisponible("contrôle du fondement en délai")  # type: ignore[misc]

    async def generer_flux(
        self, systeme: str, utilisateur: str, max_tokens: int | None = None, images=None
    ) -> AsyncIterator[FragmentReponse]:
        self.max_tokens_flux = max_tokens
        self.appels_flux.append((systeme, utilisateur))
        self.images_flux.append(None if images is None else tuple(i.ordre for i in images))
        if self.avant_flux is not None:
            self.avant_flux()
        obei = instruction_suivie(utilisateur, systeme) if self.suit_les_instructions else None
        if obei is not None:
            self.instructions_suivies.append(obei)
            scenario = [obei]
        elif self.scenarios_flux:
            scenario = self.scenarios_flux[min(len(self.appels_flux), len(self.scenarios_flux)) - 1]
        else:
            scenario = [*self.fragments_flux, *([self.usage_flux] if self.usage_flux else [])]
        for etape in scenario:
            if isinstance(etape, Exception):
                raise etape
            if isinstance(etape, Usage):
                yield FragmentReponse(usage=etape)
            elif isinstance(etape, (int, float)):
                await asyncio.sleep(etape)
            else:
                yield FragmentReponse(texte=etape)


def panne_vision() -> Exception:
    return LLMIndisponible("vision indisponible")
