"""Socle de l'agent (story 9.5, AD-42) : boucle en Python, bornée, à liste d'outils fermée, et l'outil `chercher_cours`.

Branchée à la conversation pour le quiz et sa correction seulement (story 9.6, `chat.voie_agent`, les trois interrupteurs
allumés) : la voie fournit son prompt système, le bloc du quiz en cours et le plafond de passages.

`executer_agent` déroule les appels du modèle principal (`LLMClient.appeler_avec_outils`, aucun flux : un texte n'est rendu
qu'entier, pour passer les contrôles de sortie AVANT affichage) et exécute les outils demandés. Bornes : `appels_max` appels
au modèle par message (4 au plus ; ni l'adaptateur ni la boucle ne réessaient), `OUTILS_MAX` outils exécutés, `delai_max`
secondes pour le tout. Au dernier appel permis, ou quand plus aucun outil ne peut être exécuté, aucun outil n'est
utilisable : sans échange d'outils dans les messages rien n'est déclaré, sinon les outils restent déclarés et interdits.
Un texte qui accompagne une demande d'outils est ignoré. Tous les appels d'un tour sont validés avant d'en exécuter un seul :
nom hors des outils proposés ou arguments non conformes, rien n'est exécuté (`non_conforme`).

Outils : les noms possibles sont ceux de `NOMS_OUTILS` ; seuls ceux du `RegistreOutils` de la demande sont déclarés et
exécutables. L'identité et les droits ne sont jamais des arguments du modèle : ils viennent du `ContexteDemande`, construit
par le serveur. Un outil rend un `ResultatOutil` (texte ou passages) et c'est la BOUCLE qui l'encadre en bloc de données non
fiable (`chat.blocs`) : aucun outil ne peut rendre au modèle un contenu non encadré. Les passages sont numérotés une fois pour
toute la demande ; `ResultatAgent.passages[n - 1]` est le passage cité `[n]`.

L'annulation (`CancelledError`, arrêt demandé par l'Étudiant) se propage toujours, même si un composant l'a absorbée. Aucun
texte de question, de passage, de réponse ni d'argument n'est journalisé.
"""

import asyncio
import logging
import re
import unicodedata
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from app.core.config import Settings
from app.modules.chat.blocs import (
    bloc_resultat_outil,
    blocs_de_donnees,
    blocs_du_contexte,
    contient_marqueur_confidentiel,
    neutraliser_marqueur_complement,
    question_neutralisee,
)
from app.modules.chat.controles import contient_valeur
from app.modules.chat.pipeline import (
    FRAGMENT_PROMPT_MOTS,
    PLAFOND_ECARTS_PAR_QUESTION,
    PortsPipeline,
    RechercheDesCoursImpossible,
    contient_fragment_de_prompt,
    empreintes_agent,
    empreintes_quiz,
    rechercher_dans_les_cours,
    _mots,
    _normaliser_mots,
    _tracer,
)
from app.ports.llm_client import (
    AppelOutil,
    DeclarationOutil,
    LLMIndisponible,
    LLMQuotaEpuise,
    MessageAgent,
    SortieNonConforme,
    lire_objet_json,
)
from app.ports.pipeline_reponse import ContexteSession
from app.ports.retriever import PassageTrouve
from app.prompts import agent_v1
from app.prompts.reponse_v1 import CANARI

journal = logging.getLogger("app.chat")

# Liste FERMÉE des actions de l'agent : enregistrer un autre nom est une erreur de programmation.
NOMS_OUTILS = ("chercher_cours", "expliquer", "creer_quiz", "corriger", "aider_exercice")
APPELS_MAX = 4  # appels au modèle principal par message, au plus
OUTILS_MAX = 4  # outils exécutés par message, au plus
ARGUMENTS_LONGUEUR_MAX = 20_000  # texte JSON des arguments d'un appel, avant lecture
RESULTAT_TEXTE_MAX = 12_000  # résultat textuel d'un outil, dans son bloc
REQUETE_COURS_MAX = 500

PHRASE_PLAFOND = "Ragsco n'a pas pu terminer votre demande : le nombre d'étapes permis est atteint sans réponse."
PHRASE_DELAI = "Ragsco n'a pas pu terminer votre demande dans le temps permis."
AUCUN_PASSAGE = "Aucun passage de vos cours ne correspond à cette recherche."
OUTIL_NON_EXECUTE = "Outil non exécuté : le nombre d'outils permis pour cette demande est atteint."
PASSAGES_AU_MAXIMUM = (
    "Le nombre de passages permis pour cette demande est atteint : aucun nouveau passage ne sera fourni. Appuyez-vous sur ceux "
    "déjà reçus."
)

# Un nom d'argument est en `snake_case` ASCII ; qu'il désigne une identité, un droit, une Session ou un compte est une
# erreur de programmation.
_NOM_ARGUMENT = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")
_ARGUMENT_INTERDIT = re.compile(
    r"(?:^|_)(?:(?:identifiant|identite|user|utilisateur|etudiant|compte|session|role|droit|admin|email|jeton)s?(?:id|uuid)?"
    r"|id|uuid)s?(?:_|$)"
)

Issue = Literal["reponse", "plafond", "delai", "panne", "non_conforme"]


# --------------------------------------------------------------------------- outils


@dataclass(frozen=True)
class Champ:
    """Argument d'un outil, toujours obligatoire. `genre` : `str` (`minimum` et `maximum` bornent la longueur, blancs de bord
    non comptés pour le minimum), `int` (bornes de la valeur) ou `bool` (sans borne)."""

    nom: str
    description: str
    genre: type = str
    minimum: int | None = None
    maximum: int | None = None


@dataclass
class ContexteDemande:
    """Contexte d'UNE demande, construit par le serveur et passé aux outils par le code : ce que le modèle ne choisit jamais
    (ports, identité de l'Étudiant et Session pour les outils qui en auront besoin) et le budget d'événements
    `source_ecartee` de la demande."""

    ports: PortsPipeline = field(repr=False)
    etudiant_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    budget_ecarts: list[int] = field(default_factory=lambda: [PLAFOND_ECARTS_PAR_QUESTION])


@dataclass(frozen=True)
class ResultatOutil:
    """Ce qu'un outil rend à la boucle : des passages de cours, sinon un texte. La boucle l'encadre."""

    texte: str = field(default="", repr=False)
    passages: tuple[PassageTrouve, ...] = field(default=(), repr=False)


class OutilIndisponible(Exception):
    """Panne d'un outil (aucune donnée dans le message). `credit_epuise` : crédit du fournisseur d'IA épuisé ;
    `recherche` : la recherche des cours est en panne."""

    def __init__(self, credit_epuise: bool = False, recherche: bool = False) -> None:
        super().__init__("Outil indisponible")
        self.credit_epuise = credit_epuise
        self.recherche = recherche


ExecutionOutil = Callable[[ContexteDemande, Mapping[str, Any]], Awaitable[ResultatOutil]]


@dataclass(frozen=True)
class Outil:
    nom: str
    description: str
    champs: tuple[Champ, ...]
    executer: ExecutionOutil
    # Contrôle des arguments conformes, avant toute exécution du tour ; lève `SortieNonConforme` (message sans valeur).
    controler: Callable[[Mapping[str, Any]], None] | None = None

    def declaration(self) -> DeclarationOutil:
        """Schéma strict (objet fermé, tous les champs requis). Les bornes sont dites dans les descriptions et contrôlées par
        le code (`lire_arguments`) : le mode strict du fournisseur ne les accepte pas toutes."""
        types = {str: "string", int: "integer", bool: "boolean"}
        return DeclarationOutil(
            self.nom,
            self.description,
            {
                "type": "object",
                "properties": {c.nom: {"type": types[c.genre], "description": c.description} for c in self.champs},
                "required": [c.nom for c in self.champs],
                "additionalProperties": False,
            },
        )


class RegistreOutils:
    """Outils d'UNE demande : seuls ceux-ci sont déclarés au modèle et exécutables."""

    def __init__(self, outils: Iterable[Outil] = ()) -> None:
        self._outils: dict[str, Outil] = {}
        for outil in outils:
            self.enregistrer(outil)

    def enregistrer(self, outil: Outil) -> None:
        """`ValueError` (erreur de programmation) : nom hors de la liste fermée ou déjà pris, schéma sans bornes, type non
        admis, champ répété ou nom d'argument désignant une identité ou un droit."""
        if outil.nom not in NOMS_OUTILS:
            raise ValueError("Outil hors de la liste fermée")
        if outil.nom in self._outils:
            raise ValueError("Outil déjà enregistré")
        if len({c.nom for c in outil.champs}) != len(outil.champs):
            raise ValueError("Argument répété")
        for champ in outil.champs:
            if champ.genre not in (str, int, bool):
                raise ValueError("Type d'argument non admis")
            if not _NOM_ARGUMENT.fullmatch(champ.nom):
                raise ValueError("Un nom d'argument est en snake_case ASCII")
            if _ARGUMENT_INTERDIT.search(champ.nom):
                raise ValueError("Un argument ne porte ni identité, ni droit, ni identifiant")
            if champ.genre is not bool and (champ.minimum is None or champ.maximum is None or champ.minimum > champ.maximum):
                raise ValueError("Argument sans bornes")
        self._outils[outil.nom] = outil

    def obtenir(self, nom: str) -> Outil | None:
        return self._outils.get(nom)

    def declarations(self) -> tuple[DeclarationOutil, ...]:
        return tuple(o.declaration() for o in self._outils.values())


def lire_arguments(brut: str, champs: Iterable[Champ]) -> dict[str, Any]:
    """Arguments JSON d'un appel, à schéma strict : objet, exactement les champs déclarés, types exacts (un booléen n'est
    pas un entier), bornes, aucune clé dupliquée, aucun caractère de contrôle ni demi-codet. `SortieNonConforme` sinon (le
    message ne contient aucune valeur)."""
    if len(brut) > ARGUMENTS_LONGUEUR_MAX:
        raise SortieNonConforme("Arguments trop longs")
    contenu = lire_objet_json(brut)
    attendus = {c.nom: c for c in champs}
    if set(contenu) != set(attendus):
        raise SortieNonConforme("Arguments hors schéma")
    for nom, champ in attendus.items():
        valeur = contenu[nom]
        if type(valeur) is not champ.genre:
            raise SortieNonConforme("Argument d'un autre type")
        if champ.genre is str:
            if any(unicodedata.category(c) in ("Cc", "Cs") and c not in "\t\n\r" for c in valeur):
                raise SortieNonConforme("Argument avec caractère interdit")
            visible = "".join(c for c in valeur if unicodedata.category(c) != "Cf").strip()  # invisibles : jamais comptés
            if len(visible) < champ.minimum or len(valeur) > champ.maximum:  # type: ignore[operator]
                raise SortieNonConforme("Argument hors bornes")
        elif champ.genre is int and not champ.minimum <= valeur <= champ.maximum:  # type: ignore[operator]
            raise SortieNonConforme("Argument hors bornes")
    return contenu


async def _chercher_cours(contexte: ContexteDemande, arguments: Mapping[str, Any]) -> ResultatOutil:
    """Recherche existante des cours (`pipeline.rechercher_dans_les_cours`) : lecture seule, aucun web."""
    try:
        passages = await rechercher_dans_les_cours(contexte.ports, arguments["requete"].strip(), contexte.budget_ecarts)
    except RechercheDesCoursImpossible as exc:
        raise OutilIndisponible(exc.credit_epuise, exc.recherche) from None
    return ResultatOutil(passages=tuple(passages)) if passages else ResultatOutil(texte=AUCUN_PASSAGE)


def _controler_requete(arguments: Mapping[str, Any]) -> None:
    """La requête, écrite par le modèle, part vers l'embedder et le petit modèle : ni délimiteur, ni canari, ni fragment
    d'un prompt système, ceux de l'agent, du quiz et de sa correction compris (exemples cités exclus)."""
    requete = arguments["requete"]
    mots = _mots(requete)
    empreintes = empreintes_agent() | empreintes_quiz()
    if (
        contient_marqueur_confidentiel(requete)
        or contient_valeur(requete, CANARI, _normaliser_mots)
        or contient_fragment_de_prompt(requete)
        or any(tuple(mots[i : i + FRAGMENT_PROMPT_MOTS]) in empreintes for i in range(len(mots) - FRAGMENT_PROMPT_MOTS + 1))
    ):
        raise SortieNonConforme("Argument suspect")


CHERCHER_COURS = Outil(
    "chercher_cours",
    agent_v1.DESCRIPTION_CHERCHER_COURS,
    (Champ("requete", agent_v1.DESCRIPTION_REQUETE, str, 1, REQUETE_COURS_MAX),),
    _chercher_cours,
    _controler_requete,
)


# --------------------------------------------------------------------------- boucle


@dataclass(frozen=True)
class ReglagesAgent:
    """Réglages de la boucle. `actif` faux (défaut) : aucun outil n'est fourni au modèle. `passages_max` (story 9.6) :
    passages distincts servis au plus sur toute la demande (`None` : aucune borne propre). La borne atteinte, le résultat qui la
    remplit le dit, plus aucun outil n'est exécuté et aucun n'est utilisable à l'appel suivant."""

    actif: bool = False
    appels_max: int = APPELS_MAX
    delai_max: float = 120.0
    max_tokens: int | None = 2500
    passages_max: int | None = None

    def __post_init__(self) -> None:
        if not 1 <= self.appels_max <= APPELS_MAX:
            raise ValueError("appels_max doit être compris entre 1 et 4")
        if not self.delai_max > 0:
            raise ValueError("delai_max doit être positif")

    @classmethod
    def depuis(cls, reglages: Settings) -> "ReglagesAgent":
        return cls(
            actif=reglages.tuteur_agent,
            appels_max=reglages.agent_appels_max,
            delai_max=reglages.agent_delai_max_secondes,
            max_tokens=reglages.generation_max_tokens,
        )


@dataclass(frozen=True)
class EtapeAgent:
    """Étape annoncée : `modele` (un appel au modèle principal) ou `outil` (exécution de l'outil `outil`)."""

    type: Literal["modele", "outil"]
    outil: str | None = None


@dataclass(frozen=True)
class ResultatAgent:
    """`texte` : la réponse entière (`reponse`), la phrase fixe (`plafond`, `delai`), vide (`panne`, `non_conforme`). Il n'a
    passé AUCUN contrôle de sortie : l'appelant les applique avant tout affichage. `passages` : ceux servis au modèle, dans
    l'ordre de leurs numéros. `appels` : appels au modèle principal."""

    issue: Issue
    texte: str = field(default="", repr=False)
    passages: tuple[PassageTrouve, ...] = field(default=(), repr=False)
    appels: int = 0
    credit_epuise: bool = False
    recherche_indisponible: bool = False  # `panne` : la recherche des cours est en cause


class _Demande:
    """État d'une demande, lisible même quand la boucle est arrêtée par le délai."""

    def __init__(
        self,
        tache: asyncio.Task,
        etape: Callable[[EtapeAgent], None] | None,
        traceur: object | None,
        passages_max: int | None = None,
    ) -> None:
        self._passages_max = passages_max
        self.appels = 0
        self.outils = 0
        self._demandes = 0
        self._passages: list[PassageTrouve] = []
        self._numeros: dict[uuid.UUID, int] = {}
        self._tache = tache
        self._annulations = tache.cancelling()
        self._etape = etape
        self._traceur = traceur
        self._etapes: list[EtapeAgent] = []

    def verifier_arret(self) -> None:
        """Après chaque attente : une annulation (arrêt ou délai) absorbée par un composant est relevée ici."""
        if self._tache.cancelling() > self._annulations:
            raise asyncio.CancelledError

    def annoncer(self, etape: EtapeAgent) -> None:
        """Rappel de l'appelant puis traceur (`agent_etapes` : toutes les étapes jusqu'ici, la dernière en fin)."""
        self._etapes.append(etape)
        if self._etape is not None:
            try:
                self._etape(etape)
            except Exception as exc:  # un rappel défaillant ne casse jamais la demande
                journal.warning("Rappel d'étape de l'agent en échec : %s", type(exc).__name__)
        _tracer(self._traceur, "agent_etapes", tuple(self._etapes))

    def identifiant(self) -> str:
        """Identifiant d'une demande d'outil, unique sur toute la demande."""
        self._demandes += 1
        return f"appel_{self._demandes}"

    @property
    def passages_au_maximum(self) -> bool:
        return self._passages_max is not None and len(self._passages) >= self._passages_max

    def admettre(self, passages: Iterable[PassageTrouve]) -> tuple[list[PassageTrouve], bool]:
        """Passages qui peuvent être servis (ceux déjà servis, puis les nouveaux dans la limite de `passages_max`) et, vrai si
        au moins un nouveau passage est refusé."""
        admis: list[PassageTrouve] = []
        nouveaux: set[uuid.UUID] = set()
        refus = False
        for p in passages:
            if p.passage_id not in self._numeros and p.passage_id not in nouveaux:
                if self._passages_max is not None and len(self._passages) + len(nouveaux) >= self._passages_max:
                    refus = True
                    continue
                nouveaux.add(p.passage_id)
            admis.append(p)
        return admis, refus

    def servir(self, passages: Iterable[PassageTrouve]) -> list[int]:
        """Numéro de chaque passage, unique et stable sur la demande (un passage déjà servi garde le sien)."""
        numeros = []
        for p in passages:
            if p.passage_id not in self._numeros:
                self._passages.append(p)
                self._numeros[p.passage_id] = len(self._passages)
            numeros.append(self._numeros[p.passage_id])
        return numeros

    def finir(
        self, issue: Issue, texte: str = "", *, credit_epuise: bool = False, recherche: bool = False
    ) -> ResultatAgent:
        journal.info("Agent terminé : %s (%d appels au modèle, %d outils)", issue, self.appels, self.outils)
        return ResultatAgent(issue, texte, tuple(self._passages), self.appels, credit_epuise, recherche)


async def executer_agent(
    question: str,
    session: ContexteSession,
    contexte: ContexteDemande,
    registre: RegistreOutils,
    reglages: ReglagesAgent,
    *,
    etape: Callable[[EtapeAgent], None] | None = None,
    traceur: object | None = None,
    systeme: str = agent_v1.SYSTEME,
    donnees: str = "",
    maths: bool = False,
) -> ResultatAgent:
    """Traite une demande. `systeme`, `donnees` (blocs déjà construits par `chat.blocs`, après ceux du contexte) et `maths`
    (exposants et indices de la demande écrits `^` et `_`) sont fournis par la voie qui branche la boucle (story 9.6).

    Ne lève rien d'attendu (voir `ResultatAgent.issue`) ; seule l'annulation se propage. Le délai
    total couvre les appels au modèle et les outils : à son dépassement, l'appel en cours est annulé (issue `delai`)."""
    tache = asyncio.current_task()
    assert tache is not None
    demande = _Demande(tache, etape, traceur, reglages.passages_max)
    annulations = tache.cancelling()
    try:
        async with asyncio.timeout(reglages.delai_max) as limite:
            ouverture = _messages_d_ouverture(question, session, contexte.ports, systeme, donnees, maths)
            resultat = await _boucle(ouverture, contexte, registre, reglages, demande)
    except TimeoutError:
        if not limite.expired():
            raise
        return demande.finir("delai", PHRASE_DELAI)
    if tache.cancelling() > annulations:  # arrêt absorbé par un composant : jamais avalé
        raise asyncio.CancelledError
    if limite.expired():  # délai absorbé par un composant
        return demande.finir("delai", PHRASE_DELAI)
    return resultat


def _messages_d_ouverture(
    question: str, session: ContexteSession, ports: PortsPipeline, systeme: str, donnees: str, maths: bool
) -> list[MessageAgent]:
    """Prompt système, puis contexte, blocs de la voie et question neutralisés comme dans le pipeline."""
    blocs = blocs_du_contexte(
        session,
        plafond_message=ports.parametres.plafond_message_contexte,
        plafond_resume=ports.parametres.plafond_resume,
    )
    blocs = "\n\n".join(b for b in (blocs, donnees) if b)
    propre = question_neutralisee(question, maths=maths)
    return [
        MessageAgent("systeme", systeme),
        MessageAgent("utilisateur", agent_v1.message_utilisateur(_sans_marqueur(blocs, ports), _sans_marqueur(propre, ports))),
    ]


def _sans_marqueur(texte: str, ports: PortsPipeline) -> str:
    """Complément allumé (story 9.2) : aucune donnée non fiable ne porte son marqueur."""
    return neutraliser_marqueur_complement(texte) if ports.tuteur_complement else texte


def _encadrer(nom: str, resultat: ResultatOutil, demande: _Demande, ports: PortsPipeline) -> str:
    """Résultat d'un outil en bloc de données non fiable, neutralisé ; les passages reçoivent leur numéro de la demande."""
    if resultat.passages:
        passages, refus = demande.admettre(resultat.passages)
        blocs = []
        if passages:
            blocs.append(
                blocs_de_donnees(
                    passages, plafond_passage=ports.parametres.plafond_passage, numeros=demande.servir(passages)
                )
            )
        if refus or demande.passages_au_maximum:  # dit dès que la borne est atteinte, pas à la recherche suivante
            blocs.append(bloc_resultat_outil(nom, PASSAGES_AU_MAXIMUM, plafond=RESULTAT_TEXTE_MAX))
        bloc = "\n\n".join(blocs)
    else:
        bloc = bloc_resultat_outil(nom, resultat.texte, plafond=RESULTAT_TEXTE_MAX)
    return _sans_marqueur(bloc, ports)


def _valider_tour(
    appels: Iterable[AppelOutil], proposes: frozenset[str], registre: RegistreOutils
) -> list[tuple[AppelOutil, Outil, dict[str, Any]]]:
    """Tous les appels d'un tour, validés AVANT toute exécution : identifiants distincts, outil proposé à cet appel,
    arguments conformes. `SortieNonConforme` sinon."""
    valides, identifiants = [], set()
    for appel in appels:
        outil = registre.obtenir(appel.nom) if appel.nom in proposes else None
        if outil is None:
            raise SortieNonConforme("Outil inconnu ou non proposé")
        if appel.id in identifiants:
            raise SortieNonConforme("Identifiant d'appel répété")
        identifiants.add(appel.id)
        arguments = lire_arguments(appel.arguments, outil.champs)
        if outil.controler is not None:
            outil.controler(arguments)
        valides.append((appel, outil, arguments))
    return valides


async def _boucle(
    messages: list[MessageAgent],
    contexte: ContexteDemande,
    registre: RegistreOutils,
    reglages: ReglagesAgent,
    demande: _Demande,
) -> ResultatAgent:
    ports = contexte.ports
    declarations = registre.declarations() if reglages.actif else ()
    while demande.appels < reglages.appels_max:
        # Dernier appel permis, ou plus aucun outil exécutable ou utile (passages au maximum) : le modèle doit répondre.
        borne_atteinte = (
            demande.appels + 1 == reglages.appels_max or demande.outils >= OUTILS_MAX or demande.passages_au_maximum
        )
        # Un échange d'outils déjà dans les messages oblige à les déclarer encore ; ils sont alors interdits.
        echange = any(m.appels for m in messages)
        offerts = () if borne_atteinte and not echange else declarations
        interdits = borne_atteinte and bool(offerts)
        demande.annoncer(EtapeAgent("modele"))
        demande.appels += 1
        try:
            reponse = await ports.llm.appeler_avec_outils(
                tuple(messages), offerts, reglages.max_tokens, outils_interdits=interdits
            )
            demande.verifier_arret()
            texte, appels = reponse.texte, reponse.appels
        except LLMQuotaEpuise:
            journal.warning("Agent : crédit du fournisseur d'IA épuisé")
            return demande.finir("panne", credit_epuise=True)
        except LLMIndisponible as exc:  # dont refus définitif et réponse coupée
            journal.warning("Agent : modèle indisponible (%s)", type(exc).__name__)
            return demande.finir("panne")
        except SortieNonConforme:
            journal.warning("Agent : sortie du modèle non conforme")
            return demande.finir("non_conforme")
        except Exception as exc:  # adaptateur défaillant ; CancelledError n'est pas interceptée
            journal.error("Agent : appel du modèle en échec (%s)", type(exc).__name__)
            return demande.finir("panne")
        if not appels and texte.strip():
            return demande.finir("reponse", texte)
        if borne_atteinte:  # aucun texte livrable au dernier appel : rien n'est exécuté
            return demande.finir("plafond", PHRASE_PLAFOND)
        if not appels:
            journal.warning("Agent : réponse vide du modèle")
            return demande.finir("non_conforme")
        try:
            tour = _valider_tour(appels, frozenset(d.nom for d in offerts), registre)
        except SortieNonConforme as exc:  # message sûr : ni nom ni argument
            journal.warning("Agent : demande d'outil refusée (%s)", exc)
            return demande.finir("non_conforme")
        # Les identifiants du fournisseur peuvent se répéter d'un tour à l'autre : ceux de l'historique sont du serveur.
        tour = [(replace(appel, id=demande.identifiant()), outil, arguments) for appel, outil, arguments in tour]
        # Le texte qui accompagne la demande n'est ni gardé ni renvoyé au modèle.
        messages.append(MessageAgent("assistant", appels=tuple(appel for appel, _, _ in tour)))
        for appel, outil, arguments in tour:
            # Chaque demande attend un résultat : celui-ci dit pourquoi elle n'a pas été exécutée.
            if demande.outils >= OUTILS_MAX or demande.passages_au_maximum:
                motif = PASSAGES_AU_MAXIMUM if demande.passages_au_maximum else OUTIL_NON_EXECUTE
                contenu = _sans_marqueur(bloc_resultat_outil(outil.nom, motif, plafond=RESULTAT_TEXTE_MAX), ports)
            else:
                demande.outils += 1
                demande.annoncer(EtapeAgent("outil", outil.nom))
                try:
                    resultat = await outil.executer(contexte, arguments)
                    demande.verifier_arret()
                    contenu = _encadrer(outil.nom, resultat, demande, ports)
                except OutilIndisponible as exc:
                    journal.warning("Agent : outil %s indisponible", outil.nom)
                    return demande.finir("panne", credit_epuise=exc.credit_epuise, recherche=exc.recherche)
                except Exception as exc:  # outil défaillant ; CancelledError n'est pas interceptée
                    journal.error("Agent : outil %s en échec (%s)", outil.nom, type(exc).__name__)
                    return demande.finir("panne")
            messages.append(MessageAgent("outil", contenu, id_appel=appel.id))
    raise AssertionError("inatteignable")  # pragma: no cover  (le dernier appel termine toujours la demande)
