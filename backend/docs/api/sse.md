# Protocole SSE du chat

OpenAPI ne décrit pas un flux d'événements : ce document décrit celui de la réponse à une question. Les noms d'événements et les tableaux de
champs ci-dessous sont **générés** depuis les modèles Pydantic de `backend/app/modules/chat/schemas.py` (`python -m app.documentation_api
--ecrire`) et vérifiés par `tests/test_documentation_api.py` ; le texte autour est écrit à la main. Le schéma JSON des charges utiles est
aussi exporté dans `backend/contrats/evenements-sse.schema.json` (version du contrat : `1`, champ `x-version-contrat`).

## Transport

- `POST /api/v1/sessions/{session_id}/messages` (envoi d'une question) et `POST /api/v1/sessions/{session_id}/messages/{message_id}/regenerate`
  (régénération de la dernière réponse) répondent en `Content-Type: text/event-stream`, avec `Cache-Control: no-cache` et `X-Accel-Buffering: no`.
- Le client lit le flux avec `fetch` (pas `EventSource`, qui ne sait ni faire un `POST` ni envoyer d'en-tête `Authorization`). Chaque requête porte
  `Authorization: Bearer <jeton d'accès Supabase>` ; le jeton n'est jamais passé dans l'adresse.
- Corps de l'envoi : `{client_message_id (UUID), contenu (texte de 2 000 caractères au plus), pii_confirmee (booléen, facultatif)}`, sans champ
  supplémentaire. Exercice apporté actif (règle 10) : la limite est celle de `longueur_max_question` (`GET /api/v1/me`). La régénération n'a pas de corps.
- Une trame est `event: <nom>` puis `data: <JSON sur une ligne>` puis une ligne vide. Les lignes `: keep-alive` (commentaires) maintiennent la
  connexion : le client les ignore.
- Le serveur vérifie le compte, la Session et la session d'authentification toutes les 10 secondes et avant l'écriture finale. Un échec arrête la
  génération par un événement `erreur` (`COMPTE_DESACTIVE`, `SESSION_SUPPRIMEE` ou `CONNEXION_EXPIREE`) et n'écrit rien. Un compte supprimé
  (`DELETE /api/v1/me`) pendant un flux donne `SESSION_SUPPRIMEE`.
- Si le client coupe la connexion, la réponse est finalisée côté serveur (`interrompue` si du texte avait été produit).

## Ordre garanti

Un flux est une suite d'événements qui se termine par exactement un événement terminal, `fin` ou `erreur` ; rien n'est émis après lui.

1. `etape` `analyse`, puis `etape` `recherche`, puis `etape` `notation` (quand des passages ont été trouvés).
2. Pour les décisions `mixte` et `web` : `etape` `recherche` avec `source: "web"` (consultation du web), après la notation.
3. `etape` `generation` (avec `decision`) puis un ou plusieurs `jeton`. Pas de génération quand la décision est `web` sans résultat : `fin` suit les étapes.
4. `etape` `verification` (contrôle de sortie), puis `sources` s'il y a au moins une Source citée, puis `fin`.
5. Réponse retirée par le contrôle de sortie : `etape` `verification`, `retrait`, puis `fin` avec `statut: "retiree"` (pas d'événement `sources`).
6. Panne : `erreur` à la place de `fin`, à n'importe quel moment ; le texte déjà émis est conservé côté serveur (réponse `erreur` ou `interrompue`),
   sauf après une reprise (règle 7).
7. Reprise (une fois au plus, `FONDEMENT_REGENERATION`) : quand le contrôle du fondement juge la réponse non soutenue, `etape` `verification` est
   suivie de `etape` `reprise` (avec `decision`) au lieu de `retrait`, puis de nouveaux `jeton`, puis `etape` `verification`, et la suite des règles
   4 ou 5. À partir de `reprise`, un délai ou une panne ne donne plus `erreur` mais `retrait` (`sources_insuffisantes`) puis `fin` avec
   `statut: "retiree"` ; une coupure par le client écrit la même réponse retirée. Les échecs de vérification du compte, de la Session et de la connexion gardent leurs
   événements `erreur`. La fuite du prompt dans la reprise l'arrête aussitôt (`retrait` `contenu_non_conforme`, sans second `verification`).

8. Réponse de conversation (interrupteur serveur `TUTEUR_CONVERSATION`, éteint par défaut) : une salutation, un remerciement ou une demande de
   présentation reçoit un texte préécrit par `etape` `analyse`, un `jeton` portant le texte entier, puis `fin` avec `statut: "ok"`,
   `decision: null`, `issue: "ok"`, `web_non_consulte: false` et `sujet_sensible: false`. Ni autre `etape`, ni `sources`, ni `retrait` :
   aucune recherche, génération ou vérification n'a lieu pour répondre. Exception : un message de conversation que la classification juge
   hors cadre au niveau du refus est d'abord contre-vérifié par le cours (recherche et notation, sans génération), comme toute question ainsi
   classée ; le refus `422 HORS_CADRE` reste prioritaire. La régénération suit la même voie et le rejeu redonne la même `fin`. Changement
   compatible : les noms d'événements et les champs sont inchangés (version du contrat : `1`).

9. Complément hors des cours (interrupteur serveur `TUTEUR_COMPLEMENT`, éteint par défaut) : quand la question n'est ni propre à la classe ni en
   besoin du web, aucune recherche web n'a lieu (pas d'`etape` `recherche` `source: "web"`) et une génération suit toujours, même pour la décision
   `web` ou sans aucun Document interrogeable (sans `etape` `notation` quand aucun passage n'a été cherché ou trouvé). La réponse peut porter, après
   la partie tirée des cours, un complément séparé par une ligne contenant seulement `[[HORS_COURS]]`. Les `jeton` transportent le texte brut du
   modèle ; le texte **enregistré** (rejeu, `GET …/messages`) est normalisé par le serveur : partie cours, ligne vide, `[[HORS_COURS]]`, complément
   (ou `[[HORS_COURS]]` puis complément sans partie cours), sans aucun marqueur `[n]` dans le complément. Il contient le marqueur une fois au plus,
   et seulement quand un complément a été admis. Les Sources (`sources`) ne viennent que de la partie cours : une réponse faite d'un complément seul
   n'en a aucune, et `fin` peut alors porter `decision: "web"`, `issue: "ok"` sans événement `sources`. Les contrôles de la règle 4 et la reprise
   s'appliquent. Changement compatible : les noms d'événements et les champs sont inchangés (version du contrat : `1`).

10. Exercice apporté (interrupteurs serveur `TUTEUR_COMPLEMENT` et `TUTEUR_EXERCICE`, éteints par défaut) : `contenu` accepte 12 000
   caractères (`longueur_max_question` de `GET /api/v1/me`, 2 000 sinon). Après le classement, un message de plus de 2 000 caractères qui
   n'est ni un énoncé ni une demande sur l'énoncé en cours reçoit le même `422 QUESTION_TROP_LONGUE` en JSON, rien d'enregistré. La réponse sur un
   exercice suit la règle 9 (jamais de web). Quand elle aboutit, un **dernier `jeton` arrive après `etape` `verification`** (avant `sources`
   et `fin`) : il porte des phrases fixes du serveur, déjà comprises dans le texte enregistré : la coupure de la réponse quand le fournisseur l'a
   arrêtée faute de place (« La réponse a été coupée car elle était trop longue. Demandez la suite. »), puis, quand un complément existe,
   « Cette solution peut contenir des erreurs et ne remplace pas la correction de votre enseignant. ». Un bloc de code resté ouvert est d'abord
   fermé. Aucune phrase sur une réponse retirée, interrompue ou en erreur. Après une reprise, la règle est la même. Changement compatible : les
   noms d'événements et les champs sont inchangés (version du contrat : `1`).

11. Quiz et correction (interrupteurs serveur `TUTEUR_AGENT`, `TUTEUR_COMPLEMENT` et `TUTEUR_EXERCICE`, éteints par défaut) : une demande de
   quiz, ou des réponses au quiz en cours, suivent `etape` `analyse`, `etape` `recherche` (une à chaque recherche de l'agent, plusieurs
   possibles à la suite ; pas d'`etape` `notation`), `etape` `generation` (`decision: "cours"`), `etape` `verification`, puis **un seul
   `jeton`** portant la réponse entière, déjà contrôlée, `sources` et `fin`. Réponse retirée : `retrait` puis `fin` sans aucun `jeton` ;
   jamais de reprise. Aucun passage : `fin` `web` / `AUCUNE_SOURCE_FIABLE` après les étapes `recherche`. Plafond d'étapes ou délai de
   l'agent : un `jeton` portant une phrase fixe puis `fin` `statut: "ok"`, `decision: null`, `issue: "ok"`, sans `sources`. La longueur
   reste 2 000 caractères. Changement compatible : les noms d'événements et les champs sont inchangés (version du contrat : `1`).

Un rejeu (voir plus bas) n'émet aucun `etape`.

## Événements

### `etape`

Progression de la recherche. `etape` vaut `analyse`, `recherche`, `notation`, `generation`, `verification` ou `reprise` (la réponse
affichée a été refusée et va être réécrite : le client efface le texte et les Sources reçus, les `jeton` suivants forment la nouvelle réponse ;
`decision` l'accompagne). `nb_documents` et `nb_passages` sont
facultatifs selon l'étape ; `decision` n'accompagne que `generation` ; `source: "web"` signale la consultation du web (l'étape garde le nom
`recherche` : un client qui ignore `source` affiche une recherche ordinaire).

<!-- DEBUT tableau-champs:etape (généré par `python -m app.documentation_api --ecrire`, ne pas modifier) -->
| Champ | Type | Obligatoire |
|-------|------|-------------|
| `etape` | `analyse` ou `recherche` ou `notation` ou `generation` ou `verification` ou `reprise` | oui |
| `nb_documents` | entier ou `null` | non (omis si absent) |
| `nb_passages` | entier ou `null` | non (omis si absent) |
| `decision` | `cours` ou `mixte` ou `web` ou `null` | non (omis si absent) |
| `source` | texte ou `null` | non (omis si absent) |
<!-- FIN tableau-champs:etape -->

### `jeton`

Un fragment du texte de la réponse, à concaténer dans l'ordre d'arrivée. Les marqueurs de citation `[n]` renvoient aux Sources de l'événement `sources`.

<!-- DEBUT tableau-champs:jeton (généré par `python -m app.documentation_api --ecrire`, ne pas modifier) -->
| Champ | Type | Obligatoire |
|-------|------|-------------|
| `texte` | texte | oui |
<!-- FIN tableau-champs:jeton -->

### `sources`

Sources citées de la réponse, séparées : `cours` (types `cours` et `visuel`) puis `web`. Chaque Source a la forme du schéma `SourceCitee` de
`openapi.json`, la même que celle de `GET /api/v1/sessions/{session_id}/messages`. Toute valeur textuelle est une donnée, jamais du code.

<!-- DEBUT tableau-champs:sources (généré par `python -m app.documentation_api --ecrire`, ne pas modifier) -->
| Champ | Type | Obligatoire |
|-------|------|-------------|
| `message_id` | UUID | oui |
| `cours` | liste de `SourceCitee` | oui |
| `web` | liste de `SourceCitee` | oui |
<!-- FIN tableau-champs:sources -->

### `retrait`

La réponse affichée est retirée par le contrôle de sortie. Le client remplace le texte par le message de retrait ; le serveur conserve la réponse
masquée. Toujours suivi de `fin` avec `statut: "retiree"`.

<!-- DEBUT tableau-champs:retrait (généré par `python -m app.documentation_api --ecrire`, ne pas modifier) -->
| Champ | Type | Obligatoire |
|-------|------|-------------|
| `message_id` | UUID | oui |
| `motif` | `sources_insuffisantes` ou `verification_indisponible` ou `contenu_non_conforme` ou `reponse_trop_longue` | oui |
<!-- FIN tableau-champs:retrait -->

### `fin`

Dernier événement d'une réponse réussie. `decision` : `cours` (réponse tirée des cours), `mixte` (cours et complément web, ou cours seuls si le
web n'a pas pu être consulté) ou `web` (aucun cours ne suffit) ; `null` pour une réponse de conversation (règle 8). Avec le complément hors des cours (règle 9), `web` et `issue: "ok"` désignent aussi une
réponse sans aucune Source. `issue` : `ok`, ou `AUCUNE_SOURCE_FIABLE` (aveu : aucune génération, message vide).
`web_non_consulte` est vrai quand le complément web était nécessaire mais n'a pas pu être consulté. `sujet_sensible` est repris de la classification
de la question.

<!-- DEBUT tableau-champs:fin (généré par `python -m app.documentation_api --ecrire`, ne pas modifier) -->
| Champ | Type | Obligatoire |
|-------|------|-------------|
| `message_id` | UUID | oui |
| `statut` | `ok` ou `retiree` | oui |
| `decision` | `cours` ou `mixte` ou `web` ou `null` | oui |
| `issue` | `ok` ou `AUCUNE_SOURCE_FIABLE` | oui |
| `web_non_consulte` | booléen | oui |
| `sujet_sensible` | booléen | oui |
<!-- FIN tableau-champs:fin -->

### `erreur`

Panne ou refus en cours de flux. `type: "panne"` : la question est conservée, le client propose « Renvoyer » (ou agit selon le code : voir
[erreurs.md](erreurs.md)). `type: "refus"` est réservé au contrat : les refus (`REFUS_GARDE_FOU`, `PII_CONFIRMATION_REQUISE`, `RATE_LIMITED`) sont
aujourd'hui rendus **avant** le flux, en réponse HTTP JSON. `retry_after` est en secondes.

<!-- DEBUT tableau-champs:erreur (généré par `python -m app.documentation_api --ecrire`, ne pas modifier) -->
| Champ | Type | Obligatoire |
|-------|------|-------------|
| `type` | `refus` ou `panne` | oui |
| `code` | `FOURNISSEUR_IA_INDISPONIBLE` ou `RECHERCHE_INDISPONIBLE` ou `SESSION_SUPPRIMEE` ou `SERVICE_INDISPONIBLE` ou `COMPTE_DESACTIVE` ou `CONNEXION_EXPIREE` ou `ERREUR_INTERNE` ou `REFUS_GARDE_FOU` ou `PII_CONFIRMATION_REQUISE` ou `RATE_LIMITED` ou `IA_CREDIT_EPUISE` | oui |
| `retry_after` | entier ou `null` | non (omis si absent) |
<!-- FIN tableau-champs:erreur -->

## `client_message_id` : idempotence et renvoi

Le client génère un UUID par question et le conserve tant que la question n'a pas abouti.

- Même `client_message_id`, même contenu, réponse `ok` déjà enregistrée : **rejeu**. Aucun appel au modèle, aucune limite de débit : un seul `jeton`
  portant le texte complet (omis si le texte est vide), puis `sources` s'il y en a, puis `fin`. Cela couvre le renvoi après une coupure.
- Même identifiant, réponse précédente en erreur ou interrompue : nouvelle génération liée à la question **existante** (ni nouvelle question, ni nouveau titre).
- Même identifiant alors qu'une génération est déjà en cours (moins de 5 minutes) : `409 REQUETE_INVALIDE` sans effet.
- Même identifiant avec un autre contenu : `422 REQUETE_INVALIDE` sans effet.

## Refus et panne

- **Refus** : la demande n'est pas traitée et rien n'est écrit. `422 REFUS_GARDE_FOU` (injection ou contenu inacceptable, corps identique pour toute catégorie),
  `422 PII_CONFIRMATION_REQUISE` (données personnelles détectées : le client renvoie la même question avec `pii_confirmee: true` après confirmation),
  `422 QUESTION_TROP_LONGUE`, `429 RATE_LIMITED` (avec `Retry-After`).
- **Panne** : un fournisseur ou le serveur est indisponible. Avant le flux : `503 FOURNISSEUR_IA_INDISPONIBLE`, `503 IA_CREDIT_EPUISE`,
  `503 SERVICE_INDISPONIBLE` ou `503 AUTH_INDISPONIBLE` en JSON, rien d'écrit. Pendant le flux : événement `erreur` de type `panne`
  (`FOURNISSEUR_IA_INDISPONIBLE`, `IA_CREDIT_EPUISE`, `RECHERCHE_INDISPONIBLE`, `SERVICE_INDISPONIBLE`, `ERREUR_INTERNE`, ou l'un des trois
  échecs de vérification). `IA_CREDIT_EPUISE` : le crédit du fournisseur d'IA est épuisé (tout `402`, ou un code de quota) ; aucun nouvel
  essai, la panne dure jusqu'à la recharge du crédit.

## Réponses HTTP JSON qui précèdent le flux

Avant d'ouvrir le flux, la route valide, enregistre la question puis répond en `200 text/event-stream`. Toute erreur détectée avant cette étape est une
réponse JSON `{code, message, retry_after?, details?, request_id}` avec le statut HTTP correspondant : `401 CONNEXION_EXPIREE`, `403 COMPTE_DESACTIVE` ou
`ACCES_REFUSE`, `404 SESSION_INTROUVABLE` ou `MESSAGE_INTROUVABLE`, `409`, `422`, `429`, `503`. Le client lit donc d'abord le statut et le type de contenu :
`application/json` signifie une erreur, `text/event-stream` un flux.

## Exemples de flux

Les exemples sont vérifiés par le test : chaque charge utile est validée par son modèle et l'ordre respecte les règles ci-dessus.

### Décision `cours`

```sse
event: etape
data: {"etape": "analyse"}

event: etape
data: {"etape": "recherche", "nb_documents": 4}

event: etape
data: {"etape": "notation", "nb_documents": 2, "nb_passages": 3}

event: etape
data: {"etape": "generation", "decision": "cours"}

event: jeton
data: {"texte": "Un routeur transmet les paquets "}

event: jeton
data: {"texte": "entre réseaux [1]."}

event: etape
data: {"etape": "verification"}

event: sources
data: {"message_id": "6f1f6c0e-8d0a-4f7e-9d6f-3a0f5b1d2c01", "cours": [{"id": "0b8f1d34-6b7e-4a5e-8b0a-1c2d3e4f5a01", "ordre": 1, "type": "cours", "titre": "Réseaux", "page_ou_section": "p. 12", "extrait": "Un routeur relie plusieurs réseaux.", "matiere": "Réseaux"}], "web": []}

event: fin
data: {"message_id": "6f1f6c0e-8d0a-4f7e-9d6f-3a0f5b1d2c01", "statut": "ok", "decision": "cours", "issue": "ok", "web_non_consulte": false, "sujet_sensible": false}
```

### Décision `mixte`

```sse
event: etape
data: {"etape": "analyse"}

event: etape
data: {"etape": "recherche", "nb_documents": 4}

event: etape
data: {"etape": "notation", "nb_documents": 1, "nb_passages": 1}

event: etape
data: {"etape": "recherche", "source": "web"}

event: etape
data: {"etape": "generation", "decision": "mixte"}

event: jeton
data: {"texte": "Le cours le définit [1], et un article récent le précise [2]."}

event: etape
data: {"etape": "verification"}

event: sources
data: {"message_id": "6f1f6c0e-8d0a-4f7e-9d6f-3a0f5b1d2c02", "cours": [{"id": "0b8f1d34-6b7e-4a5e-8b0a-1c2d3e4f5a02", "ordre": 1, "type": "cours", "titre": "Réseaux", "page_ou_section": "p. 3"}], "web": [{"id": "0b8f1d34-6b7e-4a5e-8b0a-1c2d3e4f5a03", "ordre": 2, "type": "web", "titre": "Article", "url": "https://exemple.org/article", "domaine": "exemple.org", "extrait_web": "Extrait court."}]}

event: fin
data: {"message_id": "6f1f6c0e-8d0a-4f7e-9d6f-3a0f5b1d2c02", "statut": "ok", "decision": "mixte", "issue": "ok", "web_non_consulte": false, "sujet_sensible": false}
```

### Décision `web`

```sse
event: etape
data: {"etape": "analyse"}

event: etape
data: {"etape": "recherche", "nb_documents": 4}

event: etape
data: {"etape": "notation", "nb_documents": 0, "nb_passages": 0}

event: etape
data: {"etape": "recherche", "source": "web"}

event: etape
data: {"etape": "generation", "decision": "web"}

event: jeton
data: {"texte": "D'après les résultats web [1], la norme a été publiée en 2020."}

event: etape
data: {"etape": "verification"}

event: sources
data: {"message_id": "6f1f6c0e-8d0a-4f7e-9d6f-3a0f5b1d2c03", "cours": [], "web": [{"id": "0b8f1d34-6b7e-4a5e-8b0a-1c2d3e4f5a04", "ordre": 1, "type": "web", "titre": "Norme", "url": "https://exemple.org/norme", "domaine": "exemple.org", "extrait_web": "Publiée en 2020."}]}

event: fin
data: {"message_id": "6f1f6c0e-8d0a-4f7e-9d6f-3a0f5b1d2c03", "statut": "ok", "decision": "web", "issue": "ok", "web_non_consulte": false, "sujet_sensible": false}
```

### Aveu `AUCUNE_SOURCE_FIABLE`

Aucune génération : le message est vide et `fin` porte l'aveu.

```sse
event: etape
data: {"etape": "analyse"}

event: etape
data: {"etape": "recherche", "nb_documents": 4}

event: etape
data: {"etape": "notation", "nb_documents": 0, "nb_passages": 0}

event: etape
data: {"etape": "recherche", "source": "web"}

event: fin
data: {"message_id": "6f1f6c0e-8d0a-4f7e-9d6f-3a0f5b1d2c04", "statut": "ok", "decision": "web", "issue": "AUCUNE_SOURCE_FIABLE", "web_non_consulte": false, "sujet_sensible": false}
```

### Réponse retirée

```sse
event: etape
data: {"etape": "analyse"}

event: etape
data: {"etape": "recherche", "nb_documents": 4}

event: etape
data: {"etape": "notation", "nb_documents": 1, "nb_passages": 2}

event: etape
data: {"etape": "generation", "decision": "cours"}

event: jeton
data: {"texte": "Une réponse que le contrôle de sortie écarte."}

event: etape
data: {"etape": "verification"}

event: retrait
data: {"message_id": "6f1f6c0e-8d0a-4f7e-9d6f-3a0f5b1d2c05", "motif": "sources_insuffisantes"}

event: fin
data: {"message_id": "6f1f6c0e-8d0a-4f7e-9d6f-3a0f5b1d2c05", "statut": "retiree", "decision": "cours", "issue": "ok", "web_non_consulte": false, "sujet_sensible": false}
```

### Reprise après un premier refus

Le client efface le premier texte à `etape` `reprise` ; seule la nouvelle réponse est enregistrée.

```sse
event: etape
data: {"etape": "analyse"}

event: etape
data: {"etape": "recherche", "nb_documents": 4}

event: etape
data: {"etape": "notation", "nb_documents": 1, "nb_passages": 2}

event: etape
data: {"etape": "generation", "decision": "cours"}

event: jeton
data: {"texte": "Un routeur transmet les paquets et chiffre tout le trafic [1]."}

event: etape
data: {"etape": "verification"}

event: etape
data: {"etape": "reprise", "decision": "cours"}

event: jeton
data: {"texte": "Un routeur transmet les paquets entre réseaux [1]."}

event: etape
data: {"etape": "verification"}

event: sources
data: {"message_id": "6f1f6c0e-8d0a-4f7e-9d6f-3a0f5b1d2c06", "cours": [{"id": "0b8f1d34-6b7e-4a5e-8b0a-1c2d3e4f5a05", "ordre": 1, "type": "cours", "titre": "Réseaux", "page_ou_section": "p. 12", "extrait": "Un routeur relie plusieurs réseaux.", "matiere": "Réseaux"}], "web": []}

event: fin
data: {"message_id": "6f1f6c0e-8d0a-4f7e-9d6f-3a0f5b1d2c06", "statut": "ok", "decision": "cours", "issue": "ok", "web_non_consulte": false, "sujet_sensible": false}
```

### Panne en cours de flux

```sse
event: etape
data: {"etape": "analyse"}

event: etape
data: {"etape": "recherche", "nb_documents": 4}

event: erreur
data: {"type": "panne", "code": "RECHERCHE_INDISPONIBLE"}
```
