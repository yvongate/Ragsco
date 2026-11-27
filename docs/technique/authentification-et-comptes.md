# Authentification, profils, rôles et suppression de compte

Référence technique du backend, déplacée du `README.md` racine (stories 1.4 à 1.6 et 8.1). Texte inchangé. Retour : [README du dépôt](../../README.md), [index de la documentation](../README.md).

## Profil Étudiant et vérification du jeton

`POST /api/v1/me` (en-tête `Authorization: Bearer <jeton Supabase>`) crée le profil à la première connexion
(`201`) puis le renvoie (`200`). Le jeton est vérifié localement : clés publiques lues dans
`SUPABASE_URL/auth/v1/.well-known/jwks.json` (cache de `JWKS_TTL_SECONDES`), `alg` limité à ES256 et RS256,
puis `iss`, `aud`, `exp`, `sub`. Échec : `401 CONNEXION_EXPIREE` ; JWKS injoignable : `503 AUTH_INDISPONIBLE`.
Jeton valide mais sans adresse e-mail principale utilisable (claim `email` absent, vide, blanc ou contenant NUL) :
`403 EMAIL_ABSENT`.

La création de profils est limitée à 30 par heure et par IP (`limites.creation_profil_par_ip` dans
`backend/config/guardrails.yaml`) : au-delà, `429 RATE_LIMITED` avec `retry_after`. L'IP vient de
`X-Forwarded-For` au rang `PROXY_RANG_IP` (en partant de la droite ; le proxy de confiance doit ajouter l'adresse
réelle du client) et n'est stockée que sous forme d'un HMAC salé par `IP_SEL` (requis en production, 16 caractères non blancs au moins). Sans IP
exploitable, les créations partagent un même compteur.

Rôle applicatif : la migration `0001` crée le rôle `ragsco_app` (SELECT, INSERT, UPDATE sur `profils` et
`limites_debit`, aucun DDL, RLS active avec politique réservée à ce rôle) sans mot de passe. Le poser hors dépôt,
avec le rôle propriétaire (qui doit avoir le droit de créer des rôles, `CREATEROLE`, comme le rôle `postgres` de Supabase) : `ALTER ROLE ragsco_app PASSWORD '...'`, puis utiliser ce rôle dans `DATABASE_URL`
(`DATABASE_URL_MIGRATIONS` reste celle du propriétaire).

## Session vérifiée à chaque requête

Toute route protégée (`GET`/`POST /api/v1/me`, `GET /api/v1/admin/acces` et les suivantes) enchaîne, dans cet ordre :
signature locale du jeton (`401 CONNEXION_EXPIREE`), e-mail principal présent dans le jeton (`403 EMAIL_ABSENT`), session encore active côté Supabase Auth, profil existant
(`401 CONNEXION_EXPIREE` s'il est absent, sauf pour `POST /api/v1/me` qui le crée), puis compte actif
(`403 COMPTE_DESACTIVE`, sans écriture). Une session révoquée donne `401 CONNEXION_EXPIREE` avant tout contrôle du
compte ; si Supabase ne répond pas en 5 s ou répond en erreur, `503 AUTH_INDISPONIBLE` (échec fermé, même pour un
jeton valide). La session n'est jamais mise en cache. La vérification passe par le port `SessionAuth`
(`app/ports/`) et l'adaptateur `app/adapters/supabase_auth.py`, qui appelle `GET SUPABASE_URL/auth/v1/user` avec le
jeton de la personne (`SUPABASE_SERVICE_KEY` n'y sert que d'en-tête `apikey` et n'est jamais journalisée). Sa durée
est journalisée en millisecondes (`duree_ms`) avec l'issue (`etat`), sans donnée sensible. Un `401` ou `403` de
Supabase n'est lu comme session révoquée que si son `error_code` est `session_not_found`, `user_not_found`,
`bad_jwt` ou `session_expired` ; tout autre refus (clé invalide, corps illisible) est traité comme
`503 AUTH_INDISPONIBLE` et journalisé en erreur. Aucune nouvelle variable d'environnement.

Changements de comportement depuis la story 1.5 : `GET /api/v1/admin/acces` sans profil répond `401
CONNEXION_EXPIREE` (et non plus `403`), et `POST /api/v1/me` d'un compte désactivé répond `403
COMPTE_DESACTIVE` (et non plus `200`).

## Connexion avec GitHub

Le seul fournisseur de connexion est GitHub (Supabase Auth). Configuration :

1. Sur GitHub : réglages développeur (Settings → Developer settings) → OAuth Apps → New OAuth App. L'adresse de
   rappel (Authorization callback URL) est `https://<ref>.supabase.co/auth/v1/callback`, où `<ref>` est la référence du
   projet Supabase.
2. Dans Supabase : Authentication → Providers → GitHub : activer le fournisseur, puis y coller le Client ID et le
   Client Secret de l'OAuth App.

GitHub n'a ni écran de consentement ni utilisateurs de test : toute personne ayant un compte GitHub peut se connecter.
Le jeton Supabase porte `app_metadata.provider = "github"` ; le nom affiché est lu dans `user_metadata`
(`full_name`, puis `name`, puis `user_name`). `ADMIN_EMAIL` doit être l'e-mail principal vérifié du compte GitHub
de l'administrateur.

Attention : un compte GitHub peut masquer son e-mail. Le jeton n'en porte alors aucun, et la connexion est refusée
(`403 EMAIL_ABSENT`, et non `401` ; aucun profil créé, rien n'est compté dans `limites_debit`, aucun appel de session
Supabase). Le frontend affiche alors un message dédié : la personne doit ajouter une adresse e-mail vérifiée dans ses
réglages GitHub (ou autoriser l'accès à ses e-mails), puis réessayer.

## Rôles et premier administrateur

Deux rôles : `etudiant` (défaut) et `administrateur`, stockés dans `profils.role` (migration `0002`) et toujours lus
en base, jamais dans le jeton. Un seul administrateur, garanti par un index unique partiel. À la création du profil
seulement, le rôle est `administrateur` si le jeton a `email_verified` vrai, le fournisseur `github`
(`app_metadata.provider`) et un e-mail égal à `ADMIN_EMAIL` (casse ignorée, ni alias `+x` ni points normalisés).
Sinon, ou si un administrateur existe déjà, le profil est `etudiant` (avertissement journalisé sans e-mail).
Modifier `ADMIN_EMAIL` ne change aucun rôle existant, et aucune route ne permet de modifier un rôle ; en cas de
besoin, passer par une intervention SQL avec le rôle propriétaire. `GET /api/v1/me` renvoie le profil
(`id, email, nom, actif, role`) sans écriture ; `GET /api/v1/admin/acces` répond `204` à l'administrateur,
`403 ACCES_REFUSE` à un étudiant et `401 CONNEXION_EXPIREE` sans jeton valide.
Depuis `0002`, `ragsco_app` ne peut plus modifier `role` ni `id` (UPDATE colonne par colonne) : une migration qui ajoute
une colonne modifiable doit l'accorder explicitement.

## Suppression de compte (story 8.1)

`DELETE /api/v1/me` (sans corps ni paramètre ; l'identifiant vient du jeton) supprime le compte de l'Étudiant et toutes ses données : `auth.service.supprimer_compte`
ouvre UNE transaction qui supprime toutes les Sessions (`sessions.service`, messages, résumés, évaluations et références de sources emportés) puis la ligne `profils`
(`compteurs_profil` part en cascade) ; APRÈS validation, le port `AuthAdmin.supprimer_utilisateur` supprime l'utilisateur Supabase Auth (un nouvel essai au plus,
5 s). Si cette seconde étape échoue : `503 AUTH_INDISPONIBLE` alors que les données sont déjà effacées ; un nouvel appel (jeton encore valide, profil absent) la
termine et répond `204`, sans rien recréer. L'Administrateur reçoit `409 ADMIN_NON_SUPPRIMABLE`. Les compteurs agrégés anonymes, les événements de garde-fous et les
limites de débit ne sont ni lus ni modifiés. Migration `0026_suppression_compte.sql` : le seul droit nouveau est `DELETE` sur `profils` pour le rôle applicatif.

Demande reçue hors de l'application (e-mail) : le porteur exécute, avec ses propres variables d'environnement (jamais de secret donné à l'agent de développement),
`python -m app.exploitation supprimer-compte --profil-id <uuid> --confirmer` depuis `backend/`. La commande appelle la même fonction, refuse l'Administrateur,
n'imprime ni e-mail ni nom (identifiant pseudonymisé et nombre de Sessions supprimées seulement) et peut être relancée si l'étape d'authentification a échoué.
Tests : `docker compose run --rm -T backend pytest -q tests/test_suppression_compte.py`.
