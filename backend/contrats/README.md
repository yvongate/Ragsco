# Contrats exportés par le backend

## `evenements-sse.schema.json` (story 3.2, lu par la story 3.5)

Schéma JSON (brouillon 2020-12) des charges utiles `data:` des six événements du flux
`POST /api/v1/sessions/{session_id}/messages` : `etape`, `jeton`, `sources`, `retrait`, `fin`, `erreur` (AD-29).

- `evenements.<nom>` associe le nom de l'événement (ligne `event:`) à un `$ref` vers `$defs` (un modèle par
  événement, `additionalProperties: false`).
- Source de vérité : les modèles Pydantic de `backend/app/modules/chat/schemas.py`. Le test
  `test_contrat_schema_des_six_evenements_identique_au_fichier_versionne` compare le schéma généré à ce fichier et
  ÉCHOUE en cas de dérive (il ne le réécrit pas). Après un changement voulu des modèles, régénérer explicitement :
  `docker compose run --rm -T -e REGENERER_CONTRATS=1 backend pytest -q tests/test_recherche_generation.py -k contrat_schema`
  puis versionner le fichier (ne jamais l'éditer à la main).
- Côté frontend (story 3.5) : lire ce fichier dans les tests (chemin relatif depuis `frontend/` :
  `../backend/contrats/evenements-sse.schema.json`) pour valider que le client SSE reconnaît les six événements et
  leurs champs (dont `retrait`, `erreur` de type `refus` et `sujet_sensible`, toujours `false` côté serveur) ; une
  évolution du contrat change `x-version-contrat`.
- Aucune phrase d'interface dans les charges : seulement des codes (`code`, `motif`, `issue`) ; les textes sont dans
  `frontend/src/lib/messages/`.
