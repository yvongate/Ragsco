"""Logique du module `admin` (story 6.1) : écriture des compteurs d'usage anonymes. Seul écrivain de `compteurs_agreges` et de
`compteurs_profil` (AR-9). `admin` n'importe le repository d'aucun autre module (AR-3) et ne lit JAMAIS `sessions`, `messages`
ni `sources_citees` (AR-54, FR-11).

POINTS D'INSERTION (les compteurs ne s'écrivent nulle part ailleurs) :
- `sessions.service.enregistrer_question`, dans la transaction de création de la paire de messages d'un NOUVEAU
  `client_message_id` : `question` (avec le `profil_id` du propriétaire) et, si la Session ne contenait aucun message
  `utilisateur`, `session_creee`. Rien n'est compté sur refus de garde-fou (422), confirmation de données personnelles en
  attente, limite de débit, régénération, rejeu d'un `client_message_id` déjà enregistré, ni « Renvoyer ».
- `chat.service.FluxReponse._tenter`, dans la transaction de finalisation `ok` : `question_matiere` (une par Matière distincte)
  et `document_cite` (un par Document distinct) quand `sessions.service.finaliser_message` renvoie `premiere_reponse_ok`
  (aucune autre Réponse `ok` pour ce message utilisateur : une régénération ou un renvoi ultérieur ne compte jamais),
  Sources de cours et de vision seulement (jamais les Sources web ni une Réponse `retiree`, `interrompue`, `erreur`).
- `erreur` : `chat.service.analyser_question` (503 `FOURNISSEUR_IA_INDISPONIBLE` avant le flux) et `FluxReponse` (panne
  émise, réponse finalisée `erreur`), HORS transaction métier (`enregistrer_erreur`) : son échec est journalisé et ne change
  aucune réponse. Ni Stop volontaire, ni `COMPTE_DESACTIVE`, `SESSION_SUPPRIMEE`, `CONNEXION_EXPIREE`, refus ou retrait.
Aucune suppression (Session, historique, Document, compte) ne touche ces compteurs, sauf la ligne de `compteurs_profil` du
compte supprimé (`ON DELETE CASCADE`)."""

import asyncio
import base64
import hashlib
import json
import logging
import time
import unicodedata
import uuid
from datetime import date, datetime, timedelta, timezone
from datetime import time as heure

import psycopg
from psycopg import AsyncConnection

from app.core.errors import ErreurApplicative
from app.modules.admin import repository
from app.modules.admin.evenements import (
    ERREUR,
    QUESTION,
    QUESTION_MATIERE,
    SENTINELLE,
    SESSION_CREEE,
    TYPE_AVEC_DOCUMENT,
    TYPE_AVEC_PROFIL,
    TYPES_AVEC_MATIERE,
    TYPES_EVENEMENT,
)

# Services d'autres modules : permis (AR-3), jamais leur repository.
from app.modules.auth import service as auth_service
from app.modules.documents import service as documents_service
from app.modules.guardrails import service as guardrails_service

journal = logging.getLogger("app.admin")

DELAI_ECRITURE_SECONDES = 5.0  # écriture isolée de `erreur` : jamais d'attente illimitée sur la réponse à l'Étudiant


async def enregistrer_evenement(
    unite_de_travail: AsyncConnection,
    type_evenement: str,
    matiere_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
    profil_id: uuid.UUID | None = None,
) -> None:
    """Compte UN événement du jour UTC courant, DANS l'unité de travail reçue (jamais sa propre transaction : la validation
    ou l'annulation de l'appelant valide ou annule le compteur). `INSERT … ON CONFLICT DO UPDATE SET n = n + 1`.

    Signature fermée : aucun texte libre. Lève `ValueError` (erreur de programmation, rien d'écrit) pour un type hors de
    `evenements.py`, un `document_id` fourni hors `document_cite` (et requis pour lui), une `matiere_id` fournie hors
    `question_matiere` et `document_cite` (et requise pour `question_matiere`), un `profil_id` fourni hors `question` (et requis
    pour lui). Pour `question`, `compteurs_profil.nb_questions` du `profil_id` est aussi incrémenté (ligne créée au premier
    passage). Aucune fonction du module ne décrémente, ne recalcule ni ne supprime."""
    if type_evenement not in TYPES_EVENEMENT:
        raise ValueError("Type d'événement d'usage inconnu")
    if (document_id is not None) != (type_evenement == TYPE_AVEC_DOCUMENT):
        raise ValueError("Document fourni hors document_cite, ou absent pour document_cite")
    if matiere_id is not None and type_evenement not in TYPES_AVEC_MATIERE:
        raise ValueError("Matière fournie hors question_matiere et document_cite")
    if matiere_id is None and type_evenement == QUESTION_MATIERE:
        raise ValueError("Matière absente pour question_matiere")
    if (profil_id is not None) != (type_evenement == TYPE_AVEC_PROFIL):
        raise ValueError("Profil fourni hors question, ou absent pour question")
    await repository.incrementer_agrege(
        unite_de_travail, type_evenement, matiere_id or SENTINELLE, document_id or SENTINELLE
    )
    if type_evenement == QUESTION:
        await repository.incrementer_profil(unite_de_travail, profil_id)  # type: ignore[arg-type]  # vérifié ci-dessus


async def enregistrer_erreur(pool) -> None:
    """Compte UNE panne de l'assistant (`erreur`, matière et Document sentinelles) dans une transaction PROPRE, hors de toute
    transaction métier. Une panne d'écriture est journalisée techniquement (type d'exception seulement) sans rien changer à la
    réponse faite à l'Étudiant ni à l'état des messages."""
    try:
        async with asyncio.timeout(DELAI_ECRITURE_SECONDES):
            async with pool.connection() as connexion:
                async with connexion.transaction():
                    await enregistrer_evenement(connexion, ERREUR)
    except Exception as exc:  # CancelledError n'est pas interceptée ; aucune donnée dans le journal
        journal.error("Écriture du compteur d'erreurs en échec : %s", type(exc).__name__)


# --------------------------------------------------------------------------- comptes Étudiants (stories 6.2 et 6.3)

TAILLE_PAGE_DEFAUT = 20
TAILLE_PAGE_MAX = 100
LONGUEUR_MAX_Q = 100
LONGUEUR_MAX_CURSEUR = 1024
TRIS = ("adresse", "derniere_connexion")
TRI_PAR_DEFAUT = "derniere_connexion"
SENS_PAR_DEFAUT = {"adresse": "asc", "derniere_connexion": "desc"}


def requete_invalide() -> ErreurApplicative:
    return ErreurApplicative("REQUETE_INVALIDE", "Requête invalide.", 422)


def _empreinte(q: str) -> str:
    """Empreinte courte du `q` normalisé : un curseur n'est valable que pour la recherche qui l'a émis."""
    return hashlib.sha256(q.encode()).hexdigest()[:8]


def _encoder_curseur(tri: str, sens: str, q: str, cle: str | datetime | None, identifiant: uuid.UUID) -> str:
    valeur = cle.isoformat() if isinstance(cle, datetime) else cle
    brut = json.dumps({"t": tri, "s": sens, "q": _empreinte(q), "k": valeur, "i": str(identifiant)}, ensure_ascii=False)
    return base64.urlsafe_b64encode(brut.encode()).decode().rstrip("=")


def _decoder_curseur(curseur: str, tri: str, sens: str, q: str) -> tuple[str | datetime | None, uuid.UUID]:
    """Valide strictement le curseur : toute anomalie donne `422 REQUETE_INVALIDE`, jamais une 500."""
    try:
        if len(curseur) > LONGUEUR_MAX_CURSEUR or not curseur.isascii():
            raise ValueError
        brut = base64.b64decode(curseur + "=" * (-len(curseur) % 4), altchars=b"-_", validate=True)
        contenu = json.loads(brut.decode())
        if not isinstance(contenu, dict) or set(contenu) != {"t", "s", "q", "k", "i"}:
            raise ValueError
        if contenu["t"] != tri or contenu["s"] != sens or contenu["q"] != _empreinte(q):
            raise ValueError  # curseur d'un autre tri, d'un autre sens ou d'une autre recherche
        cle, identifiant = contenu["k"], contenu["i"]
        if not isinstance(identifiant, str):
            raise ValueError
        if tri == "adresse":
            if not isinstance(cle, str) or "\x00" in cle:
                raise ValueError
            cle.encode("utf-8")  # substitut isolé : UnicodeEncodeError (ValueError)
        elif cle is not None:
            if not isinstance(cle, str):
                raise ValueError
            cle = datetime.fromisoformat(cle)
            if cle.tzinfo is None or not 2000 <= cle.year <= 2200:
                raise ValueError
        return cle, uuid.UUID(identifiant)
    except Exception:  # y compris RecursionError et OverflowError : jamais de 500
        raise requete_invalide() from None


def _normaliser_q(q: str | None) -> str:
    texte = unicodedata.normalize("NFC", q or "").strip()
    if len(texte) > LONGUEUR_MAX_Q or "\x00" in texte:
        raise requete_invalide()
    return texte


def _item(compte: dict, totaux: dict[uuid.UUID, int]) -> dict:
    """Item de la liste : la ligne de l'Administrateur porte toujours 0 question ; aucune autre colonne n'est reprise."""
    est_admin = bool(compte["est_administrateur"])
    return {
        "id": compte["id"],
        "email": compte["email"],
        "nom": compte["nom"],
        "actif": compte["actif"],
        "derniere_connexion": compte["derniere_connexion"],
        "nb_questions": 0 if est_admin else int(totaux.get(compte["id"], 0)),
        "est_administrateur": est_admin,
    }


async def lister_etudiants(
    connexion: AsyncConnection,
    *,
    tri: str | None,
    sens: str | None,
    q: str | None,
    limite: int,
    curseur: str | None,
) -> dict:
    """Page de comptes. Les profils viennent de `auth.service.lister_profils` ; les totaux de questions, d'UNE requête groupée
    sur la page (`compteurs_profil`, jamais une requête par ligne). Aucune lecture de Session ni de message. Journal : nombre de
    résultats, présence d'une recherche (booléen), durée ; jamais d'e-mail, de nom ni de `q`."""
    debut = time.perf_counter()
    tri = tri or TRI_PAR_DEFAUT
    sens = sens or SENS_PAR_DEFAUT[tri]
    texte = _normaliser_q(q)
    apres = _decoder_curseur(curseur, tri, sens, texte) if curseur else None
    lignes = await auth_service.lister_profils(connexion, tri=tri, sens=sens, q=texte, apres=apres, limite=limite + 1)
    page = lignes[:limite]
    next_cursor = None
    if len(lignes) > limite:
        dernier = page[-1]
        next_cursor = _encoder_curseur(tri, sens, texte, dernier["cle"], dernier["id"])
    totaux = await repository.totaux_questions(connexion, [ligne["id"] for ligne in page])
    items = [_item(ligne, totaux) for ligne in page]
    journal.info(
        "liste_etudiants",
        extra={"nb_items": len(items), "recherche": bool(texte), "duree_ms": round((time.perf_counter() - debut) * 1000, 1)},
    )
    return {"items": items, "next_cursor": next_cursor}


async def changer_acces(pool, auth_admin, identifiant: str, actif: bool) -> dict:
    """Active ou désactive un compte (story 6.3) : `auth.service.changer_statut` (seul écrivain de `profils.actif`) dans sa propre
    transaction, puis, APRÈS validation et seulement si le compte vient d'être désactivé, tentative de révocation des sessions
    Supabase (port `AuthAdmin`) : son échec est journalisé (type d'exception seulement) et n'annule rien. Aucun compteur, aucun
    événement de garde-fou, aucune suppression. Identifiant mal formé = `COMPTE_INTROUVABLE`, comme un identifiant inconnu."""
    try:
        profil_id = uuid.UUID(identifiant)
    except (ValueError, AttributeError):
        raise auth_service.compte_introuvable() from None
    async with pool.connection() as connexion:
        async with connexion.transaction():
            resultat = await auth_service.changer_statut(connexion, profil_id, actif)
            totaux = await repository.totaux_questions(connexion, [profil_id])
    if resultat.modifie:
        journal.info("acces_compte_modifie", extra={"etat": "actif" if actif else "desactive"})
        if not actif:
            await _revoquer_sessions(auth_admin, profil_id)
    return _item(resultat.compte, totaux)


async def _revoquer_sessions(auth_admin, profil_id: uuid.UUID) -> None:
    try:
        await auth_admin.revoquer_sessions(profil_id)
    except Exception as exc:  # CancelledError n'est pas interceptée ; ni e-mail ni identifiant dans le journal
        journal.warning("Révocation des sessions Supabase en échec : %s", type(exc).__name__)


# --------------------------------------------------------------------------- tableau de bord et statistiques (stories 6.4 et 6.5)
#
# Lecture seule (transaction `READ ONLY`) : aucun compteur n'est modifié par une lecture. Les chiffres d'usage viennent de
# `compteurs_agreges` seulement (jamais `sessions`, `messages`, `sources_citees` ni `passages`) ; les Documents, les Matières et
# les comptes de `documents.service` et `auth.service`. Journaux : période et durée, jamais d'e-mail ni de nom de Document.

PERIODES = (7, 30)
DELAI_LECTURE_SECONDES = 5.0  # au-delà : 503 entier, jamais de réponse partielle
NB_ACTIVITE_RECENTE = 5
NB_CLASSEMENT = 10
NB_JAMAIS_CITES = 20


def valider_periode(periode: int) -> int:
    """`7` ou `30` ; toute autre valeur donne `422 REQUETE_INVALIDE` avant toute lecture."""
    if periode not in PERIODES:
        raise requete_invalide()
    return periode


def service_indisponible() -> ErreurApplicative:
    return ErreurApplicative("SERVICE_INDISPONIBLE", "Service indisponible.", 503, 5)


async def _lire_en_lecture_seule(pool, lecture):
    """Exécute `lecture(connexion)` dans UNE transaction en lecture seule, plafonnée à `DELAI_LECTURE_SECONDES`. Une lecture
    qui échoue (base) ou dépasse le délai donne `503 SERVICE_INDISPONIBLE` ENTIER ; seul le type d'exception est journalisé."""
    try:
        async with asyncio.timeout(DELAI_LECTURE_SECONDES):
            async with pool.connection() as connexion:
                async with connexion.transaction():
                    await connexion.execute("SET TRANSACTION READ ONLY")
                    return await lecture(connexion)
    except (TimeoutError, psycopg.Error, OSError) as exc:  # CancelledError n'est pas interceptée
        journal.error("Lecture agrégée en échec : %s", type(exc).__name__)
        raise service_indisponible() from None


def _debut_periode(aujourdhui: date, periode: int) -> date:
    """Premier jour UTC de la période : les `periode` derniers jours, aujourd'hui compris."""
    return aujourdhui - timedelta(days=periode - 1)


def _serie(valeurs: dict[date, int], aujourdhui: date, periode: int, premier: date | None) -> list[dict]:
    """Un point par jour UTC de la période, zéros explicites SEULEMENT à partir du premier jour comptabilisé du service
    (jamais de zéro avant la mise en service) ; vide quand rien n'a encore été compté."""
    if premier is None:
        return []
    depart = max(_debut_periode(aujourdhui, periode), premier)
    return [
        {"jour": depart + timedelta(days=i), "n": valeurs.get(depart + timedelta(days=i), 0)}
        for i in range((aujourdhui - depart).days + 1)
    ]


def _cle_nom(nom: str) -> str:
    """Clé de départage insensible à la casse et aux accents."""
    return "".join(c for c in unicodedata.normalize("NFD", nom) if not unicodedata.combining(c)).casefold()


async def _lire_tableau_de_bord(connexion: AsyncConnection, periode: int) -> dict:
    aujourdhui, premier = await repository.jours_de_reference(connexion)
    compte_par_statut = await documents_service.compter_par_statut(connexion)
    recents = await documents_service.lister_activite_recente(connexion, NB_ACTIVITE_RECENTE)
    comptes = await auth_service.compter_comptes(connexion)
    totaux = await repository.totaux_par_type(connexion, [QUESTION, SESSION_CREEE])
    sept = (await repository.totaux_par_type(connexion, [QUESTION], _debut_periode(aujourdhui, 7))).get(QUESTION, 0)
    trente = (await repository.totaux_par_type(connexion, [QUESTION], _debut_periode(aujourdhui, 30))).get(QUESTION, 0)
    valeurs = await repository.serie_par_jour(connexion, QUESTION, _debut_periode(aujourdhui, periode))
    indexes, en_cours = compte_par_statut["termine"], compte_par_statut["en_cours"]
    en_attente, en_echec = compte_par_statut["en_attente"], compte_par_statut["echec"]
    return {
        "documents": {
            "total": indexes + en_cours + en_attente + en_echec,
            "indexes": indexes,
            "en_cours": en_cours,
            "en_attente": en_attente,
            "en_echec": en_echec,
        },
        "etudiants": comptes,
        "sessions_creees": totaux.get(SESSION_CREEE, 0),
        "questions": {"total": totaux.get(QUESTION, 0), "sept_jours": sept, "trente_jours": trente},
        "serie_questions": _serie(valeurs, aujourdhui, periode, premier),
        "documents_recents": [
            {"id": d["id"], "nom": d["nom"], "statut": d["statut"], "date": d["date"]} for d in recents
        ],
    }


async def tableau_de_bord(pool, periode: int) -> dict:
    """Tableau de bord (story 6.4) : chiffres exacts d'une seule transaction en lecture seule. `periode` : 7 ou 30 (la route a
    déjà refusé toute autre valeur)."""
    debut = time.perf_counter()
    resultat = await _lire_en_lecture_seule(pool, lambda c: _lire_tableau_de_bord(c, periode))
    journal.info(
        "tableau_de_bord", extra={"periode": periode, "duree_ms": round((time.perf_counter() - debut) * 1000, 1)}
    )
    return resultat


async def _lire_statistiques(connexion: AsyncConnection, periode: int, min_jours: int) -> dict:
    aujourdhui, premier = await repository.jours_de_reference(connexion)
    debut = _debut_periode(aujourdhui, periode)
    totaux_periode = await repository.totaux_par_type(connexion, [QUESTION, ERREUR], debut)
    resultat = {
        "donnees_suffisantes": False,
        "matieres": [],
        "documents": [],
        "documents_jamais_cites": [],
        "serie_questions": [],
        "serie_erreurs": [],
        "totaux": {"questions": totaux_periode.get(QUESTION, 0), "erreurs": totaux_periode.get(ERREUR, 0)},
    }
    if premier is None or (aujourdhui - premier).days + 1 < min_jours:
        return resultat
    resultat["donnees_suffisantes"] = True
    resultat["serie_questions"] = _serie(
        await repository.serie_par_jour(connexion, QUESTION, debut), aujourdhui, periode, premier
    )
    resultat["serie_erreurs"] = _serie(
        await repository.serie_par_jour(connexion, ERREUR, debut), aujourdhui, periode, premier
    )
    # Matières : noms courants lus à l'affichage ; une Matière introuvable est exclue.
    par_matiere = await repository.classement_matieres(connexion, debut, SENTINELLE)
    noms_matieres = await documents_service.lire_noms_matieres(connexion, [m for m, _ in par_matiere])
    matieres = [
        {"matiere_id": m, "nom": noms_matieres[m], "questions": n} for m, n in par_matiere if m in noms_matieres
    ]
    matieres.sort(key=lambda x: (-x["questions"], _cle_nom(x["nom"]), str(x["matiere_id"])))
    resultat["matieres"] = matieres[:NB_CLASSEMENT]
    # Documents cités : un Document supprimé est exclu, ses citations ne vont à personne d'autre.
    par_document = await repository.classement_documents(connexion, debut, SENTINELLE)
    noms_documents = await documents_service.lire_noms_documents(connexion, [d for d, _ in par_document])
    documents = [
        {"document_id": d, "nom": noms_documents[d]["nom"], "matiere": noms_documents[d]["matiere"], "citations": n}
        for d, n in par_document
        if d in noms_documents
    ]
    documents.sort(key=lambda x: (-x["citations"], _cle_nom(x["nom"]), str(x["document_id"])))
    resultat["documents"] = documents[:NB_CLASSEMENT]
    # Jamais cités : indexés AVANT le premier jour de la période et absents de `document_cite` sur la période.
    cites = {d for d, _ in par_document}
    avant = await documents_service.lister_termines_avant(connexion, datetime.combine(debut, heure.min, tzinfo=timezone.utc))
    resultat["documents_jamais_cites"] = [
        {"document_id": d["id"], "nom": d["nom"], "matiere": d["matiere"]} for d in avant if d["id"] not in cites
    ][:NB_JAMAIS_CITES]
    return resultat


async def statistiques(pool, periode: int, min_jours: int) -> dict:
    """Statistiques d'usage agrégées (story 6.5) : classements, séries et totaux de la période, sans aucun contenu."""
    debut = time.perf_counter()
    resultat = await _lire_en_lecture_seule(pool, lambda c: _lire_statistiques(c, periode, min_jours))
    journal.info(
        "statistiques",
        extra={
            "periode": periode,
            "suffisantes": resultat["donnees_suffisantes"],
            "duree_ms": round((time.perf_counter() - debut) * 1000, 1),
        },
    )
    return resultat


# --------------------------------------------------------------------------- déclenchements de garde-fous (story 6.7)
#
# Les événements viennent de `guardrails.service.agreger_evenements` (jamais du repository de `guardrails`, AR-3) : des comptes par
# `(type, motif)`, jamais une ligne brute. Journaux : période, durée, nombre de hausses ; rien d'autre.

BLOCS_GARDE_FOUS = (
    ("demandes_refusees", ("refus_injection", "refus_contenu")),
    ("tentatives_injection", ("refus_injection",)),
    ("reponses_retirees", ("reponse_retiree",)),
    ("depassements_limite_minute", ("limite_minute",)),
)
JOURS_RECENTS = 7
JOURS_REFERENCE = 30


def evaluer_hausse(recent: int, reference: int, facteur: float, minimum: int, historique_suffisant: bool) -> tuple[bool, int | None]:
    """Hausse inhabituelle : `recent` (total des 7 derniers jours) >= `facteur` x moyenne hebdomadaire de la référence (total des
    30 jours précédents x 7 / 30) ET >= `minimum` ; moyenne nulle : vraie dès que `recent` atteint `minimum`. Jamais de hausse sans
    `historique_suffisant`. Renvoie `(hausse, rapport)` ; `rapport` = rapport arrondi à l'inférieur, `None` si la moyenne est nulle."""
    if not historique_suffisant or recent < minimum:
        return False, None
    if reference == 0:
        return True, None
    if recent * JOURS_REFERENCE < facteur * JOURS_RECENTS * reference:
        return False, None
    return True, (recent * JOURS_REFERENCE) // (JOURS_RECENTS * reference)


def _somme(comptes: dict[tuple[str, str | None], int], types: tuple[str, ...]) -> int:
    return sum(n for (type_evenement, _), n in comptes.items() if type_evenement in types)


async def _lire_garde_fous(connexion: AsyncConnection, periode: int, min_jours: int, config) -> dict:
    aujourdhui, premier = await repository.jours_de_reference(connexion)
    jours_de_donnees = 0 if premier is None else (aujourdhui - premier).days + 1
    debut_recent = _debut_periode(aujourdhui, JOURS_RECENTS)
    fin_reference = debut_recent - timedelta(days=1)
    debut_reference = fin_reference - timedelta(days=JOURS_REFERENCE - 1)
    periodique = await guardrails_service.agreger_evenements(connexion, _debut_periode(aujourdhui, periode), aujourdhui)
    recents = (
        periodique
        if periode == JOURS_RECENTS
        else await guardrails_service.agreger_evenements(connexion, debut_recent, aujourdhui)
    )
    reference = await guardrails_service.agreger_evenements(connexion, debut_reference, fin_reference)
    historique = jours_de_donnees >= config.hausse_min_historique_jours
    blocs = []
    for cle, types in BLOCS_GARDE_FOUS:
        hausse, rapport = evaluer_hausse(
            _somme(recents, types), _somme(reference, types), config.hausse_facteur, config.hausse_minimum, historique
        )
        blocs.append({"cle": cle, "total": _somme(periodique, types), "hausse": hausse, "rapport": rapport})
    return {
        "donnees_suffisantes": jours_de_donnees >= min_jours,
        "blocs": blocs,
        "motifs_retrait": {
            motif: periodique.get(("reponse_retiree", motif), 0)
            for motif in ("sources_insuffisantes", "verification_indisponible", "contenu_non_conforme", "reponse_trop_longue")
        },
        "autres": {
            "pii_detectee": _somme(periodique, ("pii_detectee",)),
            "source_ecartee": _somme(periodique, ("source_ecartee",)),
            "limite_ip": _somme(periodique, ("limite_ip",)),
        },
    }


async def garde_fous(pool, periode: int, min_jours: int, config) -> dict:
    """Déclenchements agrégés de garde-fous (story 6.7) sur `periode` jours UTC (7 ou 30) et règle de hausse inhabituelle (7
    derniers jours contre les 30 jours précédents, quelle que soit la période affichée). `config` : `ConfigGardeFous` (seuils)."""
    debut = time.perf_counter()
    resultat = await _lire_en_lecture_seule(pool, lambda c: _lire_garde_fous(c, periode, min_jours, config))
    journal.info(
        "garde_fous",
        extra={
            "periode": periode,
            "suffisantes": resultat["donnees_suffisantes"],
            "nb_hausses": sum(1 for b in resultat["blocs"] if b["hausse"]),
            "duree_ms": round((time.perf_counter() - debut) * 1000, 1),
        },
    )
    return resultat
