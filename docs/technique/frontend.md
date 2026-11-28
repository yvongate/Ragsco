# Frontend (Next.js)

Référence technique du frontend, déplacée du `README.md` racine (stories 1.1b à 2.4). Texte inchangé. Retour : [README du dépôt](../../README.md), [index de la documentation](../README.md).

## Frontend (Next.js)

Prérequis : Node 22 ou plus. Depuis `frontend/` :

- `npm install` : installe les dépendances (versions épinglées).
- Copier `.env.local.example` vers `.env.local` et renseigner les trois seules variables publiques :
  `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`, `NEXT_PUBLIC_API_URL`. Aucune clé de service ici.
- `npm run dev` : serveur de développement (http://localhost:3000).
- `npm run build` puis `npm run start` : build et serveur de production.
- `npm run lint` et `npm run typecheck` : ESLint et TypeScript.
- `npm run test:unitaires` (alias `npm test`) : tests unitaires du client d'API et du bandeau « Réveil du serveur… » (Vitest, jsdom, horloge simulée).
- `npm run test:contraste` : test de contraste WCAG 2.1 (clair et sombre) des tokens de `globals.css` (`node:test`, sans dépendance).
- `npm run test:en-tetes` : build puis test des en-têtes de sécurité (CSP à nonce, HSTS, etc.) sur `next start` (`node:test`, sans dépendance).
- `npm run gen:api` : exporte le schéma OpenAPI du backend (via Docker, avec des valeurs factices : aucun `.env`
  backend valide n'est requis pour l'export) puis écrit les types dans `frontend/src/lib/api/schema.ts`.
  Ce fichier est généré : ne jamais le modifier à la main, relancer la commande après un changement d'API.

Sécurité : `frontend/src/proxy.ts` pose une CSP stricte avec un nonce par requête (`frame-ancestors 'none'`,
pas de `unsafe-inline` en production) ; `frontend/next.config.ts` ajoute HSTS, `X-Content-Type-Options: nosniff`
et `Referrer-Policy`. Les pages sont donc rendues dynamiquement (nécessaire au nonce).

Connexion (frontend) : `/` (carte « Continuer avec GitHub », Supabase PKCE), `/auth/callback` (échange du code puis
`POST /api/v1/me`), `/accueil` (Étudiant), `/admin` (Administrateur, garde `GET /api/v1/admin/acces`) et
`/connexion-expiree`. Le jeton part en `Authorization: Bearer` (jamais de cookie vers l'API). L'URL de rappel à
déclarer côté Supabase et GitHub est `<origine du frontend>/auth/callback`, sans paramètre ; `retour` est conservé dans
`sessionStorage`. Le code est dans `frontend/src/lib/auth/` ; les brouillons locaux dans `frontend/src/lib/brouillons.ts`.

Horloge : le backend refuse un jeton dont `iat` est dans le futur au-delà de 10 s. Si l'horloge de la machine est en
retard de plus de 10 s sur celle de Supabase, toute connexion réelle donne `401 CONNEXION_EXPIREE` : resynchroniser
l'horloge de Windows (et celle de Docker Desktop) avant de diagnostiquer autre chose.

Coquille et mode d'affichage (frontend) : `/accueil`, `/admin` et `/parametres` partagent la coquille
(`frontend/src/components/coquille/` : barre latérale de 280 px à partir de 821 px, tiroir à 820 px et moins, menu du profil).
Les groupes de routes `(student)`, `(admin)` et `(commun)` ont chacun un `layout.tsx` qui monte `GardeEspace`, laquelle
affiche la coquille avec des squelettes pendant `GET /api/v1/me`. Le mode (`clair`, `sombre`, `systeme`) est appliqué par la
classe `dark` sur `<html>` ; un script en ligne du layout racine (nonce lu dans l'en-tête `x-nonce`) lit le cache local
(`localStorage`, clé `ragsco.mode-affichage`) avant l'hydratation. Le choix est enregistré par `PATCH /api/v1/me`
(`frontend/src/lib/theme/`). Aucune bibliothèque de fenêtres flottantes n'est utilisée : le menu et le tiroir n'émettent
aucun attribut `style=""`, la CSP reste sans `unsafe-inline` ni `style-src-attr`.

Information de première connexion (story 1.8) : la migration `0004` ajoute `profils.information_vue_le` (nulle tant que
l'information n'est pas vue ; `UPDATE` accordé à `ragsco_app` pour cette colonne seulement). `ProfilReponse` expose le
booléen `information_vue` (jamais la date). `POST /api/v1/me/information-vue` (sans corps, `204`, idempotent : la date n'est
écrite qu'une fois) concerne le profil du jeton. Sur `/accueil`, un Étudiant qui ne l'a pas vue voit un encadré non bloquant
(`frontend/src/components/information/`) ; les textes et la durée des sauvegardes sont dans `frontend/src/lib/messages/information.ts`.
La page Paramètres d'un Étudiant propose « Vos données et leur conservation » ; la phrase de suppression de compte (story 8.1)
est prête mais non affichée (`SUPPRESSION_COMPTE_DISPONIBLE`).

Documents (story 2.2, administration) : la page `/admin/documents` importe un PDF (formulaire déplié, progression par
`XMLHttpRequest`, jeton `Bearer` sans cookie, 25 Mo au plus, contrôlé aussi côté client) et liste les Documents
(tri, recherche, « Afficher plus »). Code dans `frontend/src/components/documents/` et `frontend/src/lib/documents/`,
textes par code d'erreur dans `frontend/src/lib/messages/documents.ts`.
Renoncement documenté : aucune analyse antimalware des fichiers importés en v1 (seuls la signature `%PDF-`, la taille et le
doublon SHA-256 sont contrôlés côté serveur ; le fichier original n'est jamais servi ni affiché).

Suivi de l'indexation (story 2.4, frontend) : tant qu'un Document affiché est `en_attente` ou `en_cours`, la liste
se réactualise toutes les 2 s (mêmes tri, recherche et lignes chargées ; arrêt onglet caché, reprise immédiate au retour ;
une seule requête à la fois). Barre `role="progressbar"` et « 12 / 40 pages » (largeur posée par JavaScript, CSP sans
`unsafe-inline`), toast « Document indexé : `<nom>` » et annonce lecteur d'écran à chaque passage à `termine` page ouverte,
ligne en `echec` dépliable (message par `code_erreur`, jamais le texte du serveur) avec « Relancer l'indexation »
(`POST /api/v1/admin/documents/{id}/indexation`). Si l'actualisation échoue, la dernière liste reste affichée avec un
bandeau et des essais à 3, 6 puis 15 s (option `sansRejeu` du client d'API : l'actualisation ne rejoue pas seule).
Code : `use-liste-documents.ts`, `progression-indexation.tsx`, `detail-echec.tsx`.

shadcn : initialisé avec le thème « neutral » (`frontend/components.json`) ; aucun composant shadcn.io n'est installé.

Bloc « Hors de vos cours » (story 9.3, frontend) : `frontend/src/lib/complement.ts` (fonctions pures, alignées sur
`backend/app/modules/chat/complement.py`) sépare la partie cours et le complément d'une réponse de l'assistant ; la question de
l'étudiant n'est jamais traitée. Le découpage s'applique au texte affiché, donc de la même façon au flux en direct (texte brut du
modèle) et au message rechargé (texte normalisé par le serveur). Les deux textes diffèrent dans du code,
donc le rendu aussi : voir [Sessions et réponses](sessions-et-reponses.md). `components/chat/bloc-hors-cours.tsx` rend une région nommée
(titre, mention permanente, contour pointillé `border-strong`, icône décorative, fin réservée aux lecteurs d'écran), après le texte et
les chips de la partie cours. Son texte n'a aucun `[n]` hors code et son Markdown ne reçoit aucune source. Pendant la génération, le
curseur d'écriture passe sur le bloc. `Reponse` reçoit `aboutie` (statut `ok` reçu) : faux, un début de marqueur en fin de texte est
masqué ; vrai sans partie cours, « Vos cours ne traitent pas ce point. » précède le bloc. « Copier » écrit la partie cours, une ligne
vide, le titre, la mention puis le complément ; la sélection de repli va jusqu'à la fin du bloc. Une réponse sans `[[` est rendue
telle quelle. Textes dans `lib/messages/reponse.ts` ; contrastes déjà couverts par `tests/contraste.test.mjs` (aucune couleur nouvelle).

Longueur d'une question (story 9.4) : le compositeur lit `longueur_max_question` du profil en cache (`GET /api/v1/me` ; absente : 2 000).
Le compteur apparaît à 80 % de la limite. Avec 12 000, la saisie reste possible au-delà de 2 000 sans avertissement d'erreur ; si le serveur
refuse un long message qui n'est pas un exercice (`QUESTION_TROP_LONGUE`), le message affiché est celui du refus à 2 000 caractères et la
saisie est conservée.
