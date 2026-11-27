"""Énumération UNIQUE des événements d'usage comptés (story 6.1) : source du `CHECK` de la migration `0025_compteurs.sql`
(un test compare les deux) et des types acceptés par `admin.service.enregistrer_evenement`.

Un compteur ne dit ni qui ni quoi : jamais de texte de question, de titre, d'adresse ni d'identifiant de Session ou de message."""

import uuid

QUESTION = "question"
QUESTION_MATIERE = "question_matiere"
DOCUMENT_CITE = "document_cite"
ERREUR = "erreur"
SESSION_CREEE = "session_creee"

TYPES_EVENEMENT = (QUESTION, QUESTION_MATIERE, DOCUMENT_CITE, ERREUR, SESSION_CREEE)

# Identifiant sentinelle (UUID nul) de l'absence de Matière ou de Document dans `compteurs_agreges` (sans clé étrangère).
SENTINELLE = uuid.UUID(int=0)

TYPES_AVEC_MATIERE = (QUESTION_MATIERE, DOCUMENT_CITE)
TYPE_AVEC_DOCUMENT = DOCUMENT_CITE
TYPE_AVEC_PROFIL = QUESTION
