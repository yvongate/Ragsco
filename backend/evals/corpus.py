"""Lecture SEULE des Documents de la base de développement (stories 7.2 et suivantes) : nom, SHA-256 et nombre de pages.

Aucune écriture, jamais : la connexion est ouverte en lecture seule (`default_transaction_read_only`) et la requête est un SELECT. Seuls
les Documents `actif` dont l'indexation est `termine` sont considérés (les autres ne sont pas interrogeables par les Étudiants).
"""

from dataclasses import dataclass

import psycopg


@dataclass(frozen=True)
class DocumentCorpus:
    nom: str  # nom du Document tel qu'il apparaît dans l'application (`documents.nom`)
    hash_sha256: str
    nb_pages: int | None


_REQUETE = (
    "SELECT d.nom, d.hash_sha256, d.nb_pages FROM documents d JOIN indexation i ON i.document_id = d.id "
    "WHERE d.etat = 'actif' AND i.statut = 'termine' ORDER BY d.nom, d.id"
)


# Story 7.12 : le calcul de l'empreinte vit dans `app.exploitation.empreinte` (réutilisé par l'outil d'exploitation de l'epic 8) ; noms conservés ici.
from app.exploitation.empreinte import REQUETE_EMPREINTE as _REQUETE_EMPREINTE  # noqa: E402,F401
from app.exploitation.empreinte import empreinte_corpus, lire_empreinte_corpus  # noqa: E402,F401


def lire_corpus(dsn: str) -> list[DocumentCorpus]:
    """Documents `actif` et `termine` de la base visée, en lecture seule."""
    with psycopg.connect(dsn, options="-c default_transaction_read_only=on") as connexion:
        lignes = connexion.execute(_REQUETE).fetchall()
    return [DocumentCorpus(nom, hash_sha256, nb_pages) for nom, hash_sha256, nb_pages in lignes]
