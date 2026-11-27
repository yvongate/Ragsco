# Importer les documents réels en production (story 8.16, Action manuelle P13)

Document écrit par l'agent de développement, **appliqué par le porteur**. L'agent n'importe aucun document réel, ne reçoit aucun secret ni aucune donnée de production et n'a pas exécuté cette procédure. L'import a lieu **par l'espace administrateur de PRODUCTION**, avec le compte administrateur désigné par `ADMIN_EMAIL`. C'est l'étape M9 de l'epic 7 : la production doit contenir **le même corpus que celui sur lequel la qualité a été mesurée**.

## 1. Avant de commencer

| Condition | Comment la constater |
|-----------|----------------------|
| Production déployée, administrateur connecté une première fois (P6) | `python -m app.exploitation sante` : un seul administrateur |
| Les PDF réels de l'évaluation sont sous la main | les mêmes fichiers que ceux importés dans la base de développement pour l'évaluation (epic 7, étape M2) |
| `DATABASE_URL_LECTURE` de production dans **votre** environnement (rôle de lecture seule) | jamais dans le dépôt ni dans une conversation ; voir `docs/exploitation/supabase-production.md` |
| Référence de l'évaluation présente | `backend/evals/baseline.json` (empreinte du corpus de l'évaluation) |

Ne passez à la suite que si les cinq lignes sont vraies. N'importez **aucun autre document** en production tant qu'il n'a pas été ajouté au jeu d'évaluation et que la qualité n'a pas été remesurée : ce qui n'a pas été évalué ne doit pas être servi.

## 2. Importer, un par un

Dans l'espace administrateur de production, page des Documents (import par bouton ou par glisser-déposer) :

1. Importez le PDF avec **le même nom de Document** et **la même Matière** que dans la base de développement et que dans le jeu de questions (`document_attendu` de `backend/evals/questions.jsonl` désigne un Document par son nom : un nom différent est un autre Document, et l'évaluation ne le retrouve plus).
2. Attendez l'état **« Terminé »** avant de passer au suivant (un PDF à la fois limite la charge sur l'instance gratuite de Render).
3. Ouvrez le panneau de détail : relevez les heures de début et de fin d'indexation, donc la **durée d'indexation** de ce Document.
4. Si le service dormait, le premier import attend le réveil (« Réveil du serveur… ») : c'est normal, ce n'est pas un échec.

Tenez à la main la liste : nom du Document, Matière, état final, durée en minutes. Elle ne contient aucun extrait de cours.

## 3. Contrôles après le dernier import

Depuis `backend/`, avec `DATABASE_URL_LECTURE` dans votre environnement :

```
python -m app.exploitation sante --ecrire-preuve
python -m evals empreinte-corpus --base production --comparer-developpement
```

| Contrôle | Attendu | Si ce n'est pas le cas |
|----------|---------|------------------------|
| `sante` : Documents par statut | tous `termine`, aucun `echec`, aucun `contenu_suspect` non traité | fiche F5 (indexation en échec) ou F10 (contenu suspect) de `docs/exploitation/incidents.md` |
| Durée d'indexation relevée de chaque Document | 10 minutes au plus (SM-6 : 100 % des Documents `termine` sous 10 minutes, échecs sous 5 %) | consigner, chercher la cause (taille du PDF, veille de Render), réimporter si besoin |
| `empreinte-corpus --base production` | « Corpus de production identique à celui de l'évaluation » | voir la section 4 |

## 4. Un écart n'est jamais ignoré

- **Document en `echec`** : relancez l'indexation depuis le panneau de détail ; si elle échoue encore, corrigez le fichier (PDF protégé, trop lourd, corrompu) puis réimportez ; consultez F5.
- **Écart de corpus** (`--comparer-developpement` liste les Documents manquants, en trop ou au nombre de passages différent) : trouvez la cause (nom ou Matière différents, fichier différent, Document oublié) et corrigez **la production** pour qu'elle redevienne identique.
- **Corpus volontairement différent** (un autre fichier retenu en production) : le jeu de l'epic 7 doit alors être réécrit et la qualité remesurée sur ce corpus (`docs/technique/evaluation.md`, étapes M1 à M9). N'ouvrez pas l'inscription tant que la qualité mesurée ne porte pas sur le corpus servi.

## 5. Ce qu'il faut consigner

- **Journal** : une ligne datée dans `docs/exploitation/journal-exploitation.md` (table « Relevés ») : nombre de Documents terminés, en échec, durée la plus longue en minutes, résultat de `empreinte-corpus`. C'est la preuve de l'action P13.
- Le fichier d'état `backend/evals/etat-empreinte-production.json` (ignoré par Git) garde l'empreinte relevée.

## 6. Ce que cette procédure ne prouve pas

- Qu'un PDF est le bon cours (seul le nom, la Matière et le contenu indexé sont comparés à la référence).
- Que les réponses sont bonnes : c'est le rôle de l'évaluation (epic 7), rejouée sur le corpus évalué.
