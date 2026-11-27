# Codes d'erreur de l'API

<!-- Fichier GÉNÉRÉ par `python -m app.documentation_api --ecrire` depuis `app/core/errors.py` (`CODES_ERREUR`) et `frontend/src/lib/messages/`.
     Ne pas le modifier à la main : `tests/test_documentation_api.py` échoue s'il diverge du code. -->

Toute erreur HTTP de l'API est un objet JSON `{code, message, retry_after?, details?, request_id}` ; en cours de flux SSE, l'événement
`erreur` porte `{type, code, retry_after?}` (voir [sse.md](sse.md)). Le champ `message` est une description technique courte : le client
affiche toujours le texte français de `frontend/src/lib/messages/` indexé par `code` (colonne « Texte affiché »), jamais le `message` du serveur.
Un code inconnu du client reçoit le texte de repli générique.

48 codes. Origines : `route` (réponse HTTP JSON), `événement erreur` (flux SSE), `champ code_erreur d'un Document`
(échec d'indexation lu dans le détail d'un Document), `champ issue de l'événement fin` (aveu, pas une erreur), `interface` (code propre au client).

| Code | Statut HTTP | Origine | Comportement attendu du client | Texte affiché (fichier de `lib/messages/`) |
|------|-------------|---------|--------------------------------|--------------------------------------------|
| `ACCES_REFUSE` | 403 | route | Page d'accès refusé (rôle insuffisant) | « Vous n'avez pas accès à cette page. » (`erreurs.ts`) |
| `ADMIN_NON_DESACTIVABLE` | 409 | route | Afficher le texte, sans action de reprise | « Le compte administrateur ne peut pas être désactivé. » (`etudiants.ts`) |
| `ADMIN_NON_SUPPRIMABLE` | 409 | route | Afficher le texte, sans action de reprise | « Le compte administrateur ne peut pas être supprimé. » (`erreurs.ts`) |
| `AUCUNE_SOURCE_FIABLE` | - | champ issue de l'événement fin | Afficher l'aveu (aucune source fiable), proposer de reformuler | « Je n'ai trouvé aucune source fiable pour répondre. Essayez de reformuler. » (`erreurs.ts`) |
| `AUCUN_TEXTE` | - | champ code_erreur d'un Document | Afficher le motif ; relance possible | « Aucun texte ni aucune description exploitable n'a pu être extrait de ce document. » (`documents.ts`) |
| `AUTH_INDISPONIBLE` | 503 | route | Réessayer après `Retry-After` ; à la suppression de compte, relancer termine l'étape | « Le service est momentanément indisponible. Réessayez dans un instant. » (`erreurs.ts`) |
| `COMPTE_DESACTIVE` | 403 | route et événement erreur | Écran « Accès refusé » ; en cours de flux, rien n'est écrit | « Votre compte est désactivé. Vous ne pouvez pas accéder à Ragsco. » (`erreurs.ts`) |
| `COMPTE_INTROUVABLE` | 404 | route | Afficher le texte, recharger la liste des comptes | « Ce compte n'existe plus. » (`etudiants.ts`) |
| `CONNEXION_EXPIREE` | 401 | route et événement erreur | Écran de connexion | « Votre connexion a expiré. Reconnectez-vous. » (`erreurs.ts`) |
| `DOCUMENT_EN_SUPPRESSION` | 409 | route | Afficher le texte, sans action de reprise | « Ce document est en cours de suppression. Réessayez dans un instant. » (`documents.ts`) |
| `DOCUMENT_INTROUVABLE` | 404 | route | Afficher le texte, sans action de reprise | « Ce document n'existe plus. » (`detail-document.ts`) |
| `DOUBLON` | 409 | route | Afficher le texte, lien vers le Document existant (`details.document_id`) | « Ce document a déjà été importé. » (`documents.ts`) |
| `EMAIL_ABSENT` | 403 | route | Afficher le texte (ajouter une adresse e-mail vérifiée chez GitHub), aucun accès | « Votre compte GitHub n'a pas d'adresse e-mail vérifiée. Ajoutez-en une dans vos réglages GitHub, puis réessayez. » (`erreurs.ts`) |
| `ENVOI_EN_COURS` | - | interface (jamais émis par le serveur) | Afficher le texte, sans action de reprise | « Une réponse est en cours. Patientez avant d'envoyer une autre question. » (`erreurs.ts`) |
| `ERREUR_HTTP` | - | route | Texte de repli générique | « Quelque chose s'est mal passé. Réessayez dans un instant. » (`erreurs.ts`) |
| `ERREUR_INTERNE` | 500 | route et événement erreur | Afficher le texte, proposer « Renvoyer » (la question est conservée) | « Une erreur est survenue. Réessayez dans un instant. » (`erreurs.ts`) |
| `FICHIER_ILLISIBLE` | - | champ code_erreur d'un Document | Afficher le motif ; relance possible | « Ce document n'a pas pu être lu. Il est peut-être corrompu ou protégé par un mot de passe. » (`documents.ts`) |
| `FICHIER_REFUSE` | 422 | route | Afficher le texte, sans action de reprise | « Ce fichier n'a pas pu être accepté. » (`documents.ts`) |
| `FICHIER_TROP_VOLUMINEUX` | 413 | route | Afficher le texte, sans action de reprise | « Fichier trop volumineux (25 Mo maximum). » (`documents.ts`) |
| `FLUX_INTERROMPU` | - | interface (jamais émis par le serveur) | Réponse interrompue : texte conservé, « Renvoyer » | « La réponse n'a pas pu être générée. Votre question est conservée. » (`erreurs.ts`) |
| `FORMAT_NON_PRIS_EN_CHARGE` | 415 | route | Afficher le texte, sans action de reprise | « Format non pris en charge. » (`documents.ts`) |
| `FOURNISSEUR_IA_INDISPONIBLE` | 503 | route et événement erreur | Afficher le texte, proposer « Renvoyer » (la question est conservée) | « La réponse n'a pas pu être générée. Votre question est conservée. » (`erreurs.ts`) |
| `HORS_CADRE` | 422 | route | Afficher le texte, laisser reformuler ou corriger la saisie | « Cette question sort du cadre du cours. Reformulez-la à partir d'un chapitre. » (`erreurs.ts`) |
| `IA_CREDIT_EPUISE` | 503 | route, événement erreur et champ code_erreur d'un Document | Afficher le texte (indisponibilité durable), la question est conservée, sans « Renvoyer » ; Document : recharger le crédit puis relancer l'indexation | « Ragsco est temporairement indisponible. Votre question est conservée, réessayez plus tard. » (`erreurs.ts`) |
| `IMAGE_INTROUVABLE` | 404 | route | Afficher le texte, sans action de reprise | « Cette image n'est plus disponible. » (`erreurs.ts`) |
| `INDEXATION_DELAI_DEPASSE` | - | champ code_erreur d'un Document | Afficher le motif ; relance possible | « L'indexation a pris trop de temps et a été arrêtée. » (`documents.ts`) |
| `INDEXATION_NON_RELANCABLE` | 409 | route | Afficher le texte, sans action de reprise | « Cette indexation n'est pas relançable dans son état actuel. » (`detail-document.ts`) |
| `MATIERE_EXISTANTE` | 409 | route | Afficher le texte, sans action de reprise | « Cette matière existe déjà. » (`detail-document.ts`) |
| `MATIERE_INTROUVABLE` | 404 | route | Afficher le texte, sans action de reprise | « Cette matière n'existe plus. » (`detail-document.ts`) |
| `MESSAGE_INTROUVABLE` | 404 | route | Afficher le texte, sans action de reprise | « Ce message n'existe plus. » (`erreurs.ts`) |
| `METHODE_NON_AUTORISEE` | 405 | route | Texte de repli générique | « Quelque chose s'est mal passé. Réessayez dans un instant. » (`erreurs.ts`) |
| `NOMBRE_PAGES_EXCEDE` | - | champ code_erreur d'un Document | Afficher le motif ; relance possible | « Ce document dépasse le nombre de pages autorisé. » (`documents.ts`) |
| `NON_TROUVE` | 404 | route | Texte de repli générique | « Quelque chose s'est mal passé. Réessayez dans un instant. » (`erreurs.ts`) |
| `PASSAGE_INTROUVABLE` | 404 | route | Afficher le texte, sans action de reprise | « Ce passage n'existe plus. La liste a été actualisée. » (`detail-document.ts`) |
| `PASSAGE_OBSOLETE` | 409 | route | Afficher le texte, recharger les passages en quarantaine | « Ce passage n'est plus à traiter. La liste a été actualisée. » (`detail-document.ts`) |
| `PII_CONFIRMATION_REQUISE` | 422 | route et événement erreur | Dialogue de confirmation, renvoyer avec `pii_confirmee` si l'Étudiant confirme | « Votre message semble contenir des données personnelles. Voulez-vous vraiment l'envoyer ? » (`erreurs.ts`) |
| `QUESTION_EN_COURS` | - | interface (jamais émis par le serveur) | Afficher le texte, sans action de reprise | « Votre question est déjà en cours de traitement. Réessayez dans un instant. » (`erreurs.ts`) |
| `QUESTION_TROP_LONGUE` | 422 | route | Afficher le texte, laisser reformuler ou corriger la saisie | « Votre question dépasse 2 000 caractères. Raccourcissez-la pour l'envoyer. » (`erreurs.ts`) |
| `RATE_LIMITED` | 429 | route et événement erreur | Attendre `retry_after` (secondes) avant de renvoyer | « Vous envoyez beaucoup de questions. Patientez quelques instants avant de réessayer. » (`erreurs.ts`) |
| `RECHERCHE_INDISPONIBLE` | - | événement erreur | Afficher le texte, proposer « Renvoyer » (la question est conservée) | « La recherche dans les cours est indisponible. Réessayez dans un instant. » (`erreurs.ts`) |
| `REFUS_GARDE_FOU` | 422 | route et événement erreur | Afficher le texte, laisser reformuler ou corriger la saisie | « Cette demande ne peut pas être traitée. Vous pouvez la reformuler. » (`erreurs.ts`) |
| `REGENERATION_IMPOSSIBLE` | 409 | route | Afficher le texte, sans action de reprise | « Cette action n'est plus possible sur cette réponse. » (`erreurs.ts`) |
| `REQUETE_INVALIDE` | 400, 409, 422 | route | Afficher le texte, laisser reformuler ou corriger la saisie | « Votre demande n'a pas pu être traitée. Vérifiez-la puis réessayez. » (`erreurs.ts`) |
| `SERVICE_INDISPONIBLE` | 503 | route et événement erreur | Afficher le texte, proposer « Renvoyer » (la question est conservée) | « Le service est momentanément indisponible. Réessayez dans un instant. » (`erreurs.ts`) |
| `SESSION_INTROUVABLE` | 404 | route | Afficher le texte, revenir à l'Accueil | « Cette session n'existe plus. » (`erreurs.ts`) |
| `SESSION_SUPPRIMEE` | - | événement erreur | Afficher le texte, revenir à l'Accueil ; rien n'est écrit | « Cette session n'existe plus. » (`erreurs.ts`) |
| `STOCKAGE_INDISPONIBLE` | - | champ code_erreur d'un Document | Afficher le motif ; relance possible | « Le stockage des fichiers est indisponible. Relancez l'indexation dans un instant. » (`documents.ts`) |
| `VISION_INDISPONIBLE` | - | champ code_erreur d'un Document | Afficher le motif ; relance possible | « La lecture des pages par l'analyse d'image est indisponible. Relancez l'indexation dans un instant. » (`documents.ts`) |

## Lecture de la table

- `REQUETE_INVALIDE` couvre aussi `409` (envoi dont le `client_message_id` est déjà pris en charge) et `400` (en production, requête sans adresse du proxy de confiance) ;
  le corps d'erreur ne renvoie jamais les valeurs reçues.
- `ERREUR_HTTP` est le code de repli du cadre applicatif pour un statut HTTP non listé ici.
- `RATE_LIMITED` et `SERVICE_INDISPONIBLE` portent `retry_after` (secondes) et l'en-tête `Retry-After`.
- Un compte supprimé n'a plus de code propre : son jeton donne `CONNEXION_EXPIREE`, et un flux en cours se termine par `SESSION_SUPPRIMEE`.
