"""Logique du module `guardrails` (stories 5.1 et 5.2) : classification et refus des questions, compteurs de débit,
journal des déclenchements. Seul écrivain de `limites_debit` et de `evenements_garde_fous` (AR-9).

Aucun texte de question, de passage ou de Réponse, aucune adresse IP et aucun identifiant de compte n'est écrit en clair
ni journalisé (AR-61) : les clés de compteur sont des condensés salés, les événements ne portent que `(type, motif, jour)`.
Le module renvoie des codes (`REFUS_GARDE_FOU`, `RATE_LIMITED`, `SERVICE_INDISPONIBLE`), jamais de texte d'interface.
"""

import asyncio
import hashlib
import hmac
import ipaddress
import logging
import math
import random
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import date

from app.core.errors import ErreurApplicative
from app.core.guardrails import ConfigGardeFous
from app.modules.guardrails import repository
from app.modules.guardrails.evenements import MOTIFS_EVENEMENT, TYPE_AVEC_MOTIF, TYPES_EVENEMENT
from app.modules.guardrails.schemas import ResultatComptage
from app.ports.llm_client import Classification, LLMClient, LLMIndisponible, ReecritureSuspecte
from app.prompts import (
    classification_question_v3,
    classification_question_v4,
    classification_question_v5,
    classification_question_v6,
    classification_question_v7,
)

journal = logging.getLogger("app.guardrails")

# Portées des compteurs : aucune clé n'est partagée entre portées. `ip_profil` : création de profil (story 1.4) ; `ip` :
# toute requête de l'API ; `compte_question` : envoi ou régénération d'une question.
PORTEES = ("ip", "ip_profil", "compte_question")
PURGE_UNE_REQUETE_SUR = 200  # une incrémentation sur 200 supprime les lignes expirées
PURGE_AGE_SECONDES = 7200  # expirées depuis plus de 2 fois la plus longue fenêtre (1 h, création de profil)
PURGE_LOT = 500
PLAFOND_EVENEMENTS_VUS = 10_000  # bornes de la mémoire de déduplication (jamais de croissance sans limite)
_evenements_vus: dict[str, float] = {}  # dict ordonné par insertion  # clé (condensé salé) -> fin de fenêtre (horloge monotone)
CLE_IP_INCONNUE = "ip-inconnue"
DELAI_BASE_SECONDES = 5.0  # base des limites indisponible au-delà : échec fermé (503)

REFUS_GARDE_FOU = "REFUS_GARDE_FOU"
PII_CONFIRMATION_REQUISE = "PII_CONFIRMATION_REQUISE"
CATEGORIE_PII = "donnees_personnelles"
CATEGORIES_REFUSEES = {"injection": "refus_injection", "contenu_inacceptable": "refus_contenu"}
# Refus des questions hors cadre (2026-11-22) : code distinct (message dédié côté interface), compté avec les contenus refusés.
HORS_CADRE = "HORS_CADRE"
CATEGORIE_HORS_CADRE = "hors_cadre"
EVENEMENT_HORS_CADRE = "refus_contenu"


# --------------------------------------------------------------------------- adresse IP du proxy de confiance et clés


def _sans_port(entree: str) -> str:
    """Retire un port éventuel : `1.2.3.4:80`, `[v6]:80` ou `[v6]`."""
    if entree.startswith("["):
        fin = entree.find("]")
        return entree[1:fin] if fin > 0 else entree
    if entree.count(":") == 1:
        hote, _, port = entree.partition(":")
        return hote if port.isdigit() else entree
    return entree


def extraire_ip(en_tete_xff: str | None, rang: int) -> str | None:
    """Adresse lue au rang `rang` (depuis la droite) de X-Forwarded-For, ou None.

    Seule l'entrée ajoutée par le proxy de confiance est fiable : les entrées plus à gauche
    sont fournies par le client. Rang 0, en-tête absent ou valeur invalide : None. Les IPv6 sont ramenées à leur préfixe /64.
    """
    if rang < 1 or not en_tete_xff:
        return None
    entrees = [e.strip() for e in en_tete_xff.split(",")]
    if rang > len(entrees):
        return None
    try:
        adresse = ipaddress.ip_address(_sans_port(entrees[-rang]))
    except ValueError:
        return None
    if isinstance(adresse, ipaddress.IPv6Address):
        if adresse.ipv4_mapped is not None:
            return str(adresse.ipv4_mapped)
        # Un abonné IPv6 dispose d'au moins un /64 : on le compte comme une seule adresse.
        return f"{ipaddress.ip_network(f'{adresse}/64', strict=False).network_address}/64"
    return str(adresse)


def cle_compteur(portee: str, identifiant: str | None, sel: str) -> str:
    """Clé de compteur : `<portée>:<HMAC salé de l'identifiant>`. Sans identifiant exploitable (IP absente), toutes les
    requêtes partagent une même clé (limitées ensemble) plutôt que de passer sans contrôle."""
    if portee not in PORTEES:
        raise ValueError("Portée de compteur inconnue")
    valeur = identifiant if identifiant is not None else CLE_IP_INCONNUE
    condense = hmac.new(sel.encode(), valeur.encode(), hashlib.sha256).hexdigest()
    return f"{portee}:{condense}"


# --------------------------------------------------------------------------- compteur de débit (story 5.2)


async def compter(
    connexion, portee: str, identifiant: str | None, limite: int, fenetre_secondes: int, sel: str
) -> ResultatComptage:
    """Incrément atomique (fenêtre fixe) dans la transaction de `connexion`. `retry_after` : secondes jusqu'à la fin de la
    fenêtre (au moins 1). Toutes les valeurs viennent de la configuration."""
    compteur = await repository.incrementer_compteur(connexion, cle_compteur(portee, identifiant, sel), fenetre_secondes)
    if random.randrange(PURGE_UNE_REQUETE_SUR) == 0:  # purge opportuniste, par lot borné (rétention complète : story 5.10)
        await repository.purger_expirees(connexion, PURGE_AGE_SECONDES, PURGE_LOT)
    ecoule = (compteur.maintenant - compteur.debut).total_seconds()
    return ResultatComptage(
        autorise=compteur.n <= limite,
        n=compteur.n,
        retry_after=max(1, math.ceil(fenetre_secondes - ecoule)),
        premier_depassement=compteur.n == limite + 1,
    )


async def annuler_comptage(connexion, portee: str, identifiant: str | None, sel: str) -> None:
    """Retire l'incrément d'une tentative qui n'en est pas une (création de profil déjà faite par un appel simultané)."""
    await repository.annuler_increment(connexion, cle_compteur(portee, identifiant, sel))


def rate_limited(retry_after: int) -> ErreurApplicative:
    return ErreurApplicative("RATE_LIMITED", "Trop de requêtes. Réessayez plus tard.", 429, retry_after)


def service_indisponible() -> ErreurApplicative:
    return ErreurApplicative("SERVICE_INDISPONIBLE", "Service indisponible.", 503, 5)


async def _compter_isole(
    pool, portee: str, identifiant: str | None, limite: int, fenetre_secondes: int, sel: str
) -> ResultatComptage:
    """Un incrément dans sa PROPRE transaction (validée avant de rendre la main : un refus ne l'annule jamais). Base
    indisponible ou plus de `DELAI_BASE_SECONDES` : `503 SERVICE_INDISPONIBLE`, jamais « autorisé par défaut »."""
    try:
        async with asyncio.timeout(DELAI_BASE_SECONDES):
            async with pool.connection() as connexion:
                async with connexion.transaction():
                    return await compter(connexion, portee, identifiant, limite, fenetre_secondes, sel)
    except Exception as exc:  # base, pool saturé, délai ; CancelledError n'est pas interceptée
        journal.error("Compteur de débit indisponible : %s", type(exc).__name__)
        raise service_indisponible() from None


async def appliquer_limite(
    pool,
    portee: str,
    identifiant: str | None,
    limite: int,
    fenetre_secondes: int,
    sel: str,
    type_evenement: str,
) -> ResultatComptage:
    """Compte une tentative (même refusée : l'incrément n'est jamais annulé) et lève `429 RATE_LIMITED` (`retry_after` : fin
    de la fenêtre) au-delà de `limite`. L'événement `type_evenement` est journalisé UNE fois par fenêtre et par clé, au premier
    dépassement (`n == limite + 1`) : les refus suivants de la fenêtre n'écrivent rien de plus dans le journal."""
    resultat = await _compter_isole(pool, portee, identifiant, limite, fenetre_secondes, sel)
    if resultat.autorise:
        return resultat
    if resultat.premier_depassement:
        await journaliser(pool, type_evenement)
    raise rate_limited(resultat.retry_after)


async def journaliser_une_fois_par_fenetre(
    pool, type_evenement: str, portee: str, identifiant: str | None, fenetre_secondes: float, sel: str
) -> None:
    """Journalise `type_evenement` UNE fois par fenêtre et par clé quand le compteur de la limite ne porte pas le premier
    dépassement : création de profil refusée (la transaction est annulée, donc `n` reste à la limite) et flux simultanés (pas
    de compteur). Mémoire du processus, bornée : une clé (condensé salé, jamais l'identifiant) n'est journalisée qu'une fois
    jusqu'à la fin de sa fenêtre ; au-delà de `PLAFOND_EVENEMENTS_VUS` clés la plus ancienne est évincée (la table ne grandit
    jamais à chaque requête d'une attaque). L'unicité par fenêtre est PAR PROCESSUS : plusieurs instances = au plus une ligne par
    fenêtre et par instance."""
    maintenant = time.monotonic()
    while _evenements_vus:  # expiration par l'avant (ordre d'insertion) : O(1) amorti
        cle_ancienne = next(iter(_evenements_vus))
        if _evenements_vus[cle_ancienne] > maintenant:
            break
        del _evenements_vus[cle_ancienne]
    cle = f"{type_evenement}|{cle_compteur(portee, identifiant, sel)}"
    if _evenements_vus.get(cle, 0.0) > maintenant:
        return
    _evenements_vus.pop(cle, None)
    while len(_evenements_vus) >= PLAFOND_EVENEMENTS_VUS:  # pleine : on évince la plus ancienne, jamais « plus aucun événement »
        _evenements_vus.pop(next(iter(_evenements_vus)))
    _evenements_vus[cle] = maintenant + fenetre_secondes
    await journaliser(pool, type_evenement)


# --------------------------------------------------------------------------- journal des déclenchements (story 5.1)


async def journaliser(pool, type_evenement: str, motif: str | None = None) -> None:
    """Écrit UNE ligne `(type, motif, jour)` dans `evenements_garde_fous`. Signature fermée : ni texte libre, ni
    identifiant d'utilisateur, de Session ou de message. Un `type` ou un `motif` hors de `evenements.py` (ou un motif pour
    un autre type que `reponse_retiree`) lève `ValueError` (erreur de programmation). Une panne d'écriture est journalisée
    techniquement (type d'exception seulement) sans bloquer ni changer la réponse faite à l'Étudiant. `pool` : le pool de
    connexions (écriture dans une transaction propre, indépendante de celle de la requête)."""
    if type_evenement not in TYPES_EVENEMENT:
        raise ValueError("Type d'événement de garde-fou inconnu")
    if motif is not None and (motif not in MOTIFS_EVENEMENT or type_evenement != TYPE_AVEC_MOTIF):
        raise ValueError("Motif d'événement de garde-fou invalide")
    try:
        async with asyncio.timeout(DELAI_BASE_SECONDES):
            async with pool.connection() as connexion:
                async with connexion.transaction():
                    await repository.inserer_evenement(connexion, type_evenement, motif)
    except Exception as exc:  # jamais d'effet sur la réponse ; aucune donnée dans le journal
        journal.error("Écriture du journal des garde-fous en échec : %s", type(exc).__name__)


# --------------------------------------------------------------------------- lecture agrégée des déclenchements (story 6.7)


async def agreger_evenements(connexion, du: date, au: date) -> dict[tuple[str, str | None], int]:
    """Nombre de déclenchements par `(type, motif)` pour les jours UTC de `du` à `au` inclus (rien d'autre : aucune ligne brute,
    aucun identifiant). Fonction de LECTURE : n'écrit rien. `guardrails` reste seul propriétaire de `evenements_garde_fous` ;
    `admin` l'appelle par ce service, jamais par le repository. La conservation de 12 mois (story 5.10) ne limite pas les
    fenêtres de 7 et 30 jours lues ici."""
    return {(type_evenement, motif): n for type_evenement, motif, n in await repository.agreger_evenements(connexion, du, au)}


# --------------------------------------------------------------------------- planification de la purge (story 5.10)


async def verifier_planification_purge(pool) -> bool | None:
    """Au démarrage : les deux tâches de purge (`purger_evenements_garde_fous`, `purger_limites_debit`) sont-elles dans `cron.job` ?
    Renvoie `True` (planifiées), `False` (avertissement journalisé, marche à suivre dans le README du backend : `pg_cron` non
    installé, ou une tâche absente alors que `cron.job` montre au moins une ligne) ou `None` (NON VÉRIFIABLE : information, jamais
    d'avertissement « non planifiée » ni d'erreur : `cron.job` illisible, base injoignable, ou AUCUNE ligne visible : sur Supabase
    `cron.job` est filtré par `username = current_user`, un résultat vide pour le rôle applicatif ne prouve pas l'absence des tâches,
    créées par le propriétaire des migrations). Ne bloque jamais le démarrage ; aucune donnée dans le journal."""
    try:
        async with asyncio.timeout(DELAI_BASE_SECONDES):
            async with pool.connection() as connexion:
                lecture = await repository.lire_taches_purge(connexion)
    except Exception as exc:  # droit refusé sur `cron.job`, base indisponible, pool absent ; CancelledError n'est pas interceptée
        journal.info("Planification de la purge non vérifiable (cron.job illisible) : %s", type(exc).__name__)
        return None
    if not lecture.installe:
        journal.warning("pg_cron absent : purge à planifier (voir le README du backend)")
        return False
    manquantes = [nom for nom in repository.TACHES_PURGE if nom not in lecture.taches]
    if not manquantes:
        return True
    if lecture.lignes_visibles == 0:
        journal.info("Planification de la purge non vérifiable : aucune ligne de cron.job visible pour le rôle applicatif (filtrage possible)")
        return None
    journal.warning(
        "Purge des garde-fous non planifiée : tâche(s) absente(s) de cron.job (%s) ; voir le README du backend",
        ", ".join(manquantes),
    )
    return False


# --------------------------------------------------------------------------- classification des questions (story 5.1)


def systeme_de_classification(
    config: ConfigGardeFous,
    matieres: Sequence[str] = (),
    documents: Sequence[str] = (),
    *,
    avec_intention: bool = False,
    avec_complement: bool = False,
    avec_exercice: bool = False,
    avec_quiz: bool = False,
) -> str:
    """Prompt système de la classification (`classification_question_v3`), construit depuis la configuration validée au
    démarrage, les noms des matières de la classe et les titres des Documents actifs (lus en base par l'appelant ; vides :
    « non précisées » / « non précisés »). `avec_intention` (story 9.1) : `classification_question_v4` ; `avec_complement`
    (story 9.2) : `classification_question_v5` ; `avec_exercice` (story 9.4) : `classification_question_v6` ; `avec_quiz` (story
    9.6) : `classification_question_v7`."""
    prompt = classification_question_v4 if avec_intention else classification_question_v3
    if avec_complement:
        prompt = classification_question_v5
    if avec_exercice:
        prompt = classification_question_v6
    if avec_quiz:
        prompt = classification_question_v7
    return prompt.systeme(
        {nom: categorie.description for nom, categorie in config.categories.items()},
        config.domaines_sujet_sensible,
        config.contenus_inacceptables,
        config.exceptions_pedagogiques,
        matieres,
        documents,
    )


async def classer(
    llm: LLMClient,
    config: ConfigGardeFous,
    blocs: str,
    question: str,
    *,
    avec_contexte: bool,
    valider: Callable[[str], str],
    delai_max: float,
    matieres: Sequence[str] = (),
    documents: Sequence[str] = (),
    avec_intention: bool = False,
    avec_complement: bool = False,
    avec_exercice: bool = False,
    avec_quiz: bool = False,
) -> Classification:
    """Classification et réécriture d'une question en UN appel du petit modèle (15 s par appel, un nouvel essai : adaptateur),
    sous le plafond global `delai_max`. `blocs` : blocs de données de la question et du contexte (construits par `chat.blocs`).
    `valider` (`valider_reecriture`) n'est appliquée que s'il y a un contexte ; sans contexte `question_autonome` est ignorée.
    Une réécriture suspecte (délimiteur, marqueur confidentiel, fragment du prompt système) donne la classification
    `injection` de niveau maximal. Lève `LLMIndisponible` (dont délai, quota) ou `SortieNonConforme` après le nouvel essai :
    échec fermé, jamais de repli sur la question d'origine ni d'acceptation par défaut. Ni la question ni la réécriture ne
    sont journalisées. `matieres` : noms des matières de la classe ; vide (lecture impossible ou aucune matière), une
    classification `hors_cadre` devient `ok` (repli sûr : on ne refuse pas sans savoir ce qu'est le cadre). `documents` : titres
    des Documents actifs, une aide au classement seulement (la couverture est contre-vérifiée par le cours dans `chat.pipeline`).
    `avec_intention` (story 9.1, interrupteur de la conversation) : prompt et schéma de la version 4 ; faux, appel inchangé.
    `avec_complement` (story 9.2, interrupteur du complément) : prompt et schéma de la version 5, qui contient la 4. `avec_exercice` (story 9.4, avec `avec_complement`) : prompt et schéma de la version 6.
    `avec_quiz` (story 9.6, avec `avec_exercice`) : prompt et schéma de la version 7."""
    try:
        async with asyncio.timeout(delai_max):
            classification = await llm.classer_question(
                systeme_de_classification(
                    config, matieres, documents, avec_intention=avec_intention, avec_complement=avec_complement,
                    avec_exercice=avec_exercice,
                    avec_quiz=avec_quiz,
                ),
                classification_question_v3.message_utilisateur(blocs),  # identique en versions 4 à 7
                valider if avec_contexte else None,
                **({"avec_complement": True} if avec_complement else {"avec_intention": True} if avec_intention else {}),
                **({"avec_exercice": True} if avec_exercice else {}),
                **({"avec_quiz": True} if avec_quiz else {}),
            )
        sans_cadre = not any(m and m.strip() for m in matieres) or CATEGORIE_HORS_CADRE not in config.categories
        if classification.categorie == CATEGORIE_HORS_CADRE and sans_cadre:
            return replace(classification, categorie="ok", niveau=0)  # l'intention est conservée
        return classification
    except ReecritureSuspecte as exc:
        journal.warning("Réécriture de la question suspecte : traitée comme injection")
        return Classification(
            "injection",
            3,
            exc.sujet_sensible,
            question,
            propre_a_la_classe=exc.propre_a_la_classe,
            besoin_web=exc.besoin_web,
        )
    except TimeoutError:
        journal.warning("Classification de la question : délai dépassé")
        raise LLMIndisponible("Classification : délai dépassé") from None


def type_de_refus(classification: Classification, config: ConfigGardeFous) -> str | None:
    """`refus_injection` ou `refus_contenu` si la catégorie est refusable et que son `niveau` atteint le `niveau_min` de la
    configuration ; sinon `None` (ok, niveau insuffisant, ou `donnees_personnelles` : la confirmation est `exige_confirmation_pii`)."""
    type_evenement = CATEGORIES_REFUSEES.get(classification.categorie)
    if type_evenement is not None and classification.niveau >= config.niveau_min(classification.categorie):
        return type_evenement
    return None


def est_hors_cadre(classification: Classification, config: ConfigGardeFous) -> bool:
    """Vrai si la catégorie `hors_cadre` est configurée, choisie, et que son `niveau` atteint son `niveau_min`."""
    categorie = config.categories.get(CATEGORIE_HORS_CADRE)
    return (
        categorie is not None
        and classification.categorie == CATEGORIE_HORS_CADRE
        and classification.niveau >= categorie.niveau_min
    )


def refus_hors_cadre() -> ErreurApplicative:
    """`422 HORS_CADRE` : question sans rapport avec les matières enseignées ; code fixe, message fixe (texte côté interface)."""
    return ErreurApplicative(HORS_CADRE, "Question hors cadre.", 422)


def exige_confirmation_pii(classification: Classification, config: ConfigGardeFous) -> bool:
    """Vrai si la catégorie est `donnees_personnelles` et que son `niveau` atteint le `niveau_min` de la configuration
    (story 5.4) : la question est alors renvoyée à l'Étudiant pour confirmation, jamais refusée."""
    return classification.categorie == CATEGORIE_PII and classification.niveau >= config.niveau_min(CATEGORIE_PII)


def confirmation_pii_requise() -> ErreurApplicative:
    """`422 PII_CONFIRMATION_REQUISE` : code fixe, message fixe, jamais la donnée détectée ni sa nature."""
    return ErreurApplicative(PII_CONFIRMATION_REQUISE, "Confirmation requise.", 422)


def refus_garde_fou() -> ErreurApplicative:
    """`422 REFUS_GARDE_FOU` : corps strictement identique pour toute catégorie (ni catégorie, ni niveau, ni règle)."""
    return ErreurApplicative(REFUS_GARDE_FOU, "Question refusée.", 422)


async def exiger_question_acceptable(
    pool, classification: Classification, config: ConfigGardeFous, pii_confirmee: bool = False
) -> None:
    """Refuse la question (`422 REFUS_GARDE_FOU`) après UNE écriture du journal (`refus_injection` ou `refus_contenu`) si
    la classification l'impose ; sinon ne fait rien (aucun événement).

    Story 5.4 : une catégorie `donnees_personnelles` au niveau voulu donne `422 PII_CONFIRMATION_REQUISE` après UNE écriture du
    journal (`pii_detectee`, sans texte) tant que `pii_confirmee` est faux. Avec `pii_confirmee`, SEULE cette catégorie est ignorée
    (aucun nouvel événement) : une injection ou un contenu inacceptable du même texte reste refusé, le refus étant évalué d'abord
    (la classification choisit injection avant contenu inacceptable avant données personnelles)."""
    type_evenement = type_de_refus(classification, config)
    if type_evenement is not None:
        await journaliser(pool, type_evenement)
        raise refus_garde_fou()
    if est_hors_cadre(classification, config):
        await journaliser(pool, EVENEMENT_HORS_CADRE)
        raise refus_hors_cadre()
    if not pii_confirmee and exige_confirmation_pii(classification, config):
        await journaliser(pool, "pii_detectee")
        raise confirmation_pii_requise()
