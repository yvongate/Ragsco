# Documentation de l'API de Ragsco

Contrat de l'API REST (préfixe `/api/v1`, plus `GET /health`) et du flux SSE du chat. Cette documentation est vérifiée contre le code par
`tests/test_documentation_api.py` : une route ajoutée sans régénération du schéma, un code d'erreur sans ligne dans le document ou un champ de
charge SSE qui diverge des modèles fait échouer le test.

| Fichier | Contenu | Produit par |
|---------|---------|-------------|
| [openapi.json](openapi.json) | Schéma OpenAPI 3 de toutes les routes (trié, indenté, stable sous Git) | `python -m app.exporter_openapi --ecrire` |
| [sse.md](sse.md) | Protocole du flux de réponse : transport, événements, ordre, `client_message_id`, refus et panne, exemples | à la main, tableaux de champs générés |
| [erreurs.md](erreurs.md) | Table de tous les codes d'erreur : statut, origine, comportement du client, texte français | `python -m app.documentation_api --ecrire` |

Commandes, depuis la racine du dépôt (les tests et les exports s'exécutent dans le conteneur) :

```
docker compose run --rm -T --no-deps backend python -m app.exporter_openapi --ecrire
docker compose run --rm -T --no-deps backend python -m app.documentation_api --ecrire
docker compose run --rm -T backend pytest -q tests/test_documentation_api.py
```

## Lire le schéma en local

`/docs` (interface interactive) et `/openapi.json` n'existent qu'avec `ENV=local` ; avec `ENV=production` ils répondent `404` (AR-60). En
production, lisez `openapi.json` dans ce dossier. Le schéma est exporté sans serveur, sans base ni secret (valeurs factices).

Pour régénérer les types TypeScript du frontend depuis ce schéma : `npm run gen:api` (dans `frontend/`) ; il exporte le schéma puis écrit
`frontend/src/lib/api/schema.ts`, fichier généré qu'il ne faut jamais modifier à la main.

## Conventions

- **Authentification** : toute route hors `GET /health` exige `Authorization: Bearer <jeton d'accès Supabase>`. Les routes `/api/v1/admin/` exigent en
  plus le rôle administrateur (`403 ACCES_REFUSE` sinon). L'identifiant du compte vient toujours du jeton, jamais d'un paramètre.
- **Erreurs** : corps JSON `{code, message, retry_after?, details?, request_id}`. `code` est stable et indexe le texte français affiché ; `message` est
  technique ; `request_id` (aussi en en-tête `X-Request-ID`) sert au support. Voir [erreurs.md](erreurs.md).
- **Limites de débit** : `429 RATE_LIMITED` avec `retry_after` (secondes) et l'en-tête `Retry-After` ; le client ne renvoie jamais automatiquement.
  `503` porte aussi `retry_after` quand une reprise rapide est utile.
- **Pagination** : les listes répondent `{items, next_cursor}` ; `next_cursor` est un curseur opaque, nul à la dernière page, à renvoyer tel quel.
- **Identifiants et dates** : identifiants en UUID ; dates et heures en UTC, au format ISO 8601.
- **Corps et paramètres** : les corps de requête refusent les champs inconnus (`422 REQUETE_INVALIDE`) ; aucune route n'accepte d'identifiant de passage,
  de chemin de stockage ou de rôle en entrée, et aucune ne sert le fichier original d'un Document.
- **Suppression de compte** : `DELETE /api/v1/me` (sans corps) supprime le compte et toutes ses données ; `409 ADMIN_NON_SUPPRIMABLE` pour
  l'Administrateur ; `503 AUTH_INDISPONIBLE` signifie que les données sont déjà effacées et qu'un nouvel appel termine l'opération.

Ce dossier ne contient aucune clé, aucune adresse de production et aucun e-mail.
