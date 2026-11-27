"""Schémas du module `admin` : types d'événements d'usage (story 6.1) et comptes Étudiants (stories 6.2 et 6.3).

Aucun champ de contenu : ni titre, ni évaluation, ni identifiant de Session ; le rôle n'est exposé que par le booléen
`est_administrateur`."""

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, StrictBool

TypeEvenement = Literal["question", "question_matiere", "document_cite", "erreur", "session_creee"]


class CompteReponse(BaseModel):
    id: uuid.UUID
    email: str
    nom: str | None
    actif: bool
    derniere_connexion: datetime | None
    nb_questions: int
    est_administrateur: bool


class CompteListe(BaseModel):
    """Page de la liste des comptes ; `next_cursor` est nul à la dernière page."""

    items: list[CompteReponse]
    next_cursor: str | None


class AccesEntree(BaseModel):
    """Corps du PUT .../acces : le booléen `actif` est le seul champ accepté (jamais l'identifiant, qui vient du chemin)."""

    model_config = ConfigDict(extra="forbid")

    actif: StrictBool


# --------------------------------------------------------------------------- tableau de bord et statistiques (stories 6.4 et 6.5)
#
# Chiffres et noms seulement : aucun texte de question, identifiant d'Étudiant, de Session ou de message.

StatutDocument = Literal["en_attente", "en_cours", "termine", "echec"]


class CompteursDocuments(BaseModel):
    """`total = indexes + en_cours + en_attente + en_echec` (Documents `actif`)."""

    total: int
    indexes: int
    en_cours: int
    en_attente: int
    en_echec: int


class CompteursEtudiants(BaseModel):
    inscrits: int
    desactives: int


class CompteursQuestions(BaseModel):
    total: int
    sept_jours: int
    trente_jours: int


class PointJour(BaseModel):
    """Un jour UTC (`AAAA-MM-JJ`) et son nombre."""

    jour: date
    n: int


class DocumentRecent(BaseModel):
    id: uuid.UUID
    nom: str
    statut: StatutDocument
    date: datetime


class TableauDeBord(BaseModel):
    documents: CompteursDocuments
    etudiants: CompteursEtudiants
    sessions_creees: int
    questions: CompteursQuestions
    serie_questions: list[PointJour]
    documents_recents: list[DocumentRecent]


class MatiereInterrogee(BaseModel):
    matiere_id: uuid.UUID
    nom: str
    questions: int


class DocumentCite(BaseModel):
    document_id: uuid.UUID
    nom: str
    matiere: str
    citations: int


class DocumentJamaisCite(BaseModel):
    document_id: uuid.UUID
    nom: str
    matiere: str


class TotauxStatistiques(BaseModel):
    questions: int
    erreurs: int


class Statistiques(BaseModel):
    """Statistiques agrégées d'une période de 7 ou 30 jours UTC (aujourd'hui compris). `donnees_suffisantes` faux : séries et
    classements vides (le client affiche « Pas assez de données pour afficher ce graphique. »)."""

    donnees_suffisantes: bool
    matieres: list[MatiereInterrogee]
    documents: list[DocumentCite]
    documents_jamais_cites: list[DocumentJamaisCite]
    serie_questions: list[PointJour]
    serie_erreurs: list[PointJour]
    totaux: TotauxStatistiques


# --------------------------------------------------------------------------- déclenchements de garde-fous (story 6.7)
#
# Comptes agrégés seulement : aucun texte de question, aucun identifiant, aucune adresse, aucune ligne brute.

CleBlocGardeFous = Literal["demandes_refusees", "tentatives_injection", "reponses_retirees", "depassements_limite_minute"]


class BlocGardeFous(BaseModel):
    """Total de la période pour un bloc ; `hausse` est évaluée indépendamment de la période (7 derniers jours contre les 30
    jours précédents). `rapport` (entier, arrondi à l'inférieur) n'existe que pour une hausse dont la moyenne n'est pas nulle."""

    cle: CleBlocGardeFous
    total: int
    hausse: bool
    rapport: int | None


class MotifsRetrait(BaseModel):
    sources_insuffisantes: int
    verification_indisponible: int
    contenu_non_conforme: int
    reponse_trop_longue: int


class AutresGardeFous(BaseModel):
    pii_detectee: int
    source_ecartee: int
    limite_ip: int


class GardeFous(BaseModel):
    """Déclenchements agrégés d'une période de 7 ou 30 jours UTC. `donnees_suffisantes` faux : le service est trop récent
    (le client affiche « Pas assez de données pour afficher ce graphique. »), les totaux restent exacts."""

    donnees_suffisantes: bool
    blocs: list[BlocGardeFous]
    motifs_retrait: MotifsRetrait
    autres: AutresGardeFous
