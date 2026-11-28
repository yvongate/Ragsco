"""Pipeline d'une question (story 3.2) : recherche des passages des cours puis génération en flux.

`executer(question, contexte, ports, traceur)` est la fonction unique du pipeline (appelée par `chat.service` par
l'intermédiaire de `PipelineReel`, et rejouable par l'évaluation de l'epic 7) : elle ne lit ni n'écrit sessions,
messages, compteurs ni événements de garde-fous. `traceur` est facultatif et sans effet (aucun adaptateur de traçage
dans l'epic 3). L'`usage` éventuel renvoyé par `LLMClient` n'est pas émis dans le flux (aucun contrat SSE ne change).

Séquence (sans Document interrogeable : `etape` recherche puis `fin` `web` / `AUCUNE_SOURCE_FIABLE`, ni Embedder ni
Retriever appelés) : `etape` recherche (`nb_documents`) -> embedding de la question -> `Retriever` (20 passages de la
fusion RRF) -> notation 0..3 par le port `Reranker` (un appel au petit modèle) -> 5 passages au plus, notes > 0 seulement,
choisis par MMR (`retenir_passages` : note, diversité par similarité cosinus, `MMR_LAMBDA`) -> `etape` notation (`nb_passages` retenus, `nb_documents` distincts) ->
décision par l'unique fonction `decider(notes)` -> `etape` generation (`decision`) -> `jeton` par fragment sur les seuls
passages retenus -> `fin` (`decision` cours ou mixte, `issue: ok`). Décision `web` (aucun passage noté au-dessus de 0)
ou aucun passage trouvé : aucune génération, `fin` avec `decision: web` et `issue: AUCUNE_SOURCE_FIABLE` (le message est
finalisé `ok`, vide, avec ces deux valeurs). La décision `mixte` génère comme `cours` sur les passages retenus seuls : le
prompt ne mentionne aucune recherche web (le complément web est branché à la story 3.11). Pannes (événement `erreur`,
jamais de réponse inventée) : `RECHERCHE_INDISPONIBLE` (Embedder ou pgvector au-delà du délai, après un nouvel essai) ;
`FOURNISSEUR_IA_INDISPONIBLE` (petit modèle de notation indisponible après son nouvel essai, aucun premier jeton dans le
délai après un nouvel essai, coupure du flux : le texte déjà émis est conservé par `chat.service`, message
`erreur`) ; `IA_CREDIT_EPUISE` (crédit du fournisseur épuisé, tout `402` ou quota, à l'embedding, à la notation ou à la
génération : aucun nouvel essai, même traitement qu'une panne).

Reranker croisé (facultatif, `PortsPipeline.reclasseur`, câblé par `main` quand `Settings.reranker_actif`) : après l'écart
des instructions déguisées (story 5.9) et AVANT la notation, le port `Reclasseur` reclasse les passages restants (texte plafonné
comme pour la notation, question de recherche) et n'en garde que `RERANKER_GARDES` (10), dans son ordre ; la notation, `decider`
et le MMR sont inchangés (le départage à note égale du MMR suit alors l'ordre du reclasseur ; `rang` reste le rang RRF). Panne,
délai (`RERANKER_DELAI_SECONDES`), 429 ou réponse incohérente : tous les passages sont notés dans l'ordre RRF, sans erreur.

Traceur facultatif (story 3.7, `traceur.enregistrer(nom, valeur)`) : `passages_fusion` (les passages de la fusion RRF après
l'écart, AVANT le reclassement éventuel), `passages_reclasses` (identifiants dans l'ordre du reclasseur, seulement quand il a
servi), `reclassement` (`desactive`, `ok` ou `repli:<type d'erreur ou statut>`, dès qu'un passage est trouvé),
`notes` (une note par passage), `passages_retenus` et `decision`. Story 3.8 : `sources` (un tuple
`(type, ordre, passage_id, extrait_debut, extrait_fin)` par Source citée). Aucun texte n'est journalisé.

Citations (story 3.8) : le prompt de génération (`reponse_v2`) numérote les passages retenus de 1 à N (N <= 5) ; après le
dernier jeton, `produire_sources` extrait les marqueurs `[n]` du texte généré, et le pipeline émet UN événement INTERNE
`citations` (jamais envoyé au client) portant le texte à enregistrer (marqueurs invalides retirés) et les Sources citées,
avant `fin` (seulement s'il y a une Source ou un marqueur retiré). L'écriture reste dans `chat.service` (hors du pipeline rejouable). Décision `web` : aucune génération,
donc ni événement `citations` ni Source.

Complément web (story 3.11) : pour les décisions `mixte` et `web` SEULEMENT (jamais `cours`, ni avant la fin de la notation),
la question de recherche passe par le port `Redactor` (le texte d'origine ne sort jamais du serveur), un `etape`
`recherche` portant `source: web` signale la consultation, puis le port `WebSearch` renvoie au plus 5 résultats (titre, URL
absolue, domaine, extrait court). `mixte` avec résultats : génération avec DEUX blocs de données distincts et étiquetés
(passages de cours numérotés de 1 à N, résultats web numérotés de N+1 à N+M), prompt `reponse_v3`, `fin` `mixte` / `ok`,
`web_non_consulte: false`. `web` avec résultats : génération sur les résultats web seuls (numérotés à partir de 1),
`fin` `web` / `ok`. `web` sans résultat : aucune génération, `fin` `web` / `AUCUNE_SOURCE_FIABLE`. Service de recherche
indisponible (délai, erreur, clé absente, requête vide après rédaction) : `mixte` génère sur les cours seuls (`reponse_v2`,
`web_non_consulte: true`, aucune erreur) ; `web` donne `AUCUNE_SOURCE_FIABLE` avec `web_non_consulte: true`. `PortsPipeline.web_search`
absent : complément web non branché (comportement d'avant la story 3.11, `web_non_consulte: false`). Traceur facultatif en
plus : `requete_web` (la requête finale envoyée, jamais le texte d'origine), `resultats_web`, `web_non_consulte` (aucune clé).
Requête web contextualisée (2026-11-25) : pour `mixte`, la matière dominante des passages retenus (`matiere_dominante` : la plus
fréquente, à égalité celle du premier passage) est ajoutée après la requête rédigée, elle aussi passée par le `Redactor` ; la
requête rédigée est tronquée la première pour que la matière tienne entière dans `REQUETE_WEB_MAX` (omise si elle ne peut pas
tenir) ; un échec de rédaction de la matière laisse partir la requête rédigée seule ; aucune matière pour `web`.
Mots-clés du Document dominant (2026-11-25) : quand `PortsPipeline.lire_mots_cles` est câblé, le contexte devient au plus 3
mots-clés générés à l'import (`documents.mots_cles`, ordre stocké, non vides, non suspects) du Document dominant des passages
retenus (`document_dominant` : le plus fréquent, à égalité celui du premier passage), joints par des espaces, mêmes règles de
rédaction et de troncature ; lecture bornée à 1 s, en échec, en retard ou sans mot-clé utilisable : repli sur la matière. Trace
sans texte `contexte_web` (`mots_cles`, `matiere`, absente sans contexte ajouté).

`fin` est émis sans `message_id` par `executer` (la fonction ignore le message) ; `PipelineReel` le complète.

Contenus récupérés traités comme des données (story 5.9) : AVANT la notation, les passages trouvés dont le texte (ou le nom de
Document, la matière, la section) correspond à un motif d'instruction déguisée de `guardrails.yaml` sont ÉCARTÉS de cette question
(`chat.ecarts` : ni notés, ni injectés, ni cités, rien supprimé en base) ; il en va de même, avant la génération, des résultats web
(titre, extrait). `PortsPipeline.journaliser_ecart` (fonction asynchrone sans argument, câblée par `main` sur
`guardrails.service.journaliser("source_ecartee")`) est appelée UNE fois par élément écarté, jamais avec un texte ni une adresse ;
absente, rien n'est journalisé (évaluation rejouable). Tous les passages écartés : aucun passage trouvé (décision `web`) ; tous les
résultats web écartés : aucun résultat web (`AUCUNE_SOURCE_FIABLE` pour `web`, génération sur les cours seuls pour `mixte`), sans
erreur pour l'étudiant. Prompts : `reponse_v5` (cours seuls), `reponse_v4` (cours et web), `notation_v2` (notation).

Contrôle de sortie (stories 5.6 et 5.7) : après la dernière génération et la production des Sources, AVANT `fin` (et donc avant
la planification du résumé de `chat.service`), `executer` émet `etape` `verification` puis exécute `_controler` : d'abord les
contrôles DÉTERMINISTES (fuite du prompt, séparation cours / web, longueur et verbatim : `chat.controles`, sans appel de
modèle), puis, pour les décisions `cours` et `mixte` seulement, la présence d'au moins une Source de cours et le contrôle du
fondement par le port `GroundingChecker` (UN appel du petit modèle, échec fermé ; un verdict « non soutenue » est revérifié
une fois avec les mêmes entrées, `FONDEMENT_SECOND_AVIS`). Un échec émet `retrait` (`{motif}`, `message_id`
complété par `PipelineReel`) puis `fin` `statut: retiree` (`decision`, `issue: ok`) ; l'événement interne `citations` est déjà
émis (les Sources sont conservées par `chat.service`, masquées). Le canari est aussi surveillé À CHAQUE fragment : une fuite
arrête l'appel au modèle sur-le-champ (`retrait` puis `fin` sans attendre la fin de génération). Traceur facultatif en plus :
`controles_deterministes` (`VerdictsDeterministes`), `verdict_fondement` (verdict FINAL `(soutenue, marqueurs non soutenus)`),
`second_avis_fondement` (seulement si un premier verdict « non soutenue » a été revérifié : `(soutenue, marqueurs)` ou
`"indisponible"`), `motif_retrait`, `mixte_sans_cours` (seulement quand une Réponse `mixte` ne cite aucune Source de cours mais
au moins une Source web : traitée comme `web`, contrôles déterministes seulement). Le contrôle du fondement (`fondement_v4`)
reçoit aussi la question de recherche, dans son propre bloc non fiable.

Reprise après un refus du fondement (2026-11-26, `FONDEMENT_REGENERATION`) : quand le contrôle du fondement conclut « non
soutenue », la Réponse est régénérée UNE fois (`reprise_reponse_v1` : réponse refusée en bloc non fiable et numéros non soutenus ;
mêmes passages, résultats web, images et numérotation) après `etape` `reprise`, puis repasse TOUS les contrôles ; elle n'est
retirée que si la nouvelle échoue aussi (voir `_reprendre`). Jamais après un autre motif ni sans verdict. Les traces des contrôles
décrivent alors la nouvelle Réponse (celles du refus en cas de panne) ; trace sans texte `regeneration` (`reussie`,
`echec_controle`, `panne`), absente sinon.

Classification et réécriture (stories 3.6 et 5.1) : `classer(question, contexte, ports)` est une fonction SÉPARÉE de
`executer`, appelée par `chat.service` pour TOUTE question (y compris le premier message d'une Session) AVANT la création des
messages et avant l'ouverture du flux, pour qu'une panne du petit modèle ou un refus ne laisse rien d'écrit. UN seul appel du
petit modèle (`guardrails.service.classer`) rend `{categorie, niveau, sujet_sensible, question_autonome}`. `executer(...,
question_autonome=...)` reçoit la question autonome (seulement quand la Session a un contexte) : il l'utilise pour
l'embedding et la recherche (la génération reçoit la question d'origine et le contexte) et l'expose au `traceur` facultatif
(`traceur.enregistrer("question_autonome", texte)`, sans effet s'il est absent). `etape` `analyse` est émis en premier par
`PipelineReel` pour toute question (`avec_analyse`) ; un appel direct à `executer` ne l'émet que si une question autonome est
fournie. `sujet_sensible` est repris dans `fin`. `valider_reecriture` est le point d'accrochage unique du contrôle de la
réécriture (borne, non-vide, délimiteurs de bloc, marqueur confidentiel, fragments du prompt système).

Couverture par le cours (2026-11-24) : la classification tranche la POLITIQUE (injection, contenu inacceptable, données
personnelles) ; la COUVERTURE est tranchée par le cours. Quand la classification rend `hors_cadre` au niveau qui déclencherait le
refus (`guardrails.service.est_hors_cadre`), `classer` appelle `verifier_couverture` sur la question de recherche (réécrite si
contexte) : embedding, recherche, écart des instructions déguisées (sans journal), reclassement s'il est actif, notation, sous
le délai GLOBAL `ParametresPipeline.delai_couverture`, sans rien écrire ni générer. Au moins une note >= 1 : la classification
devient `ok` (niveau 0, `sujet_sensible` conservé). Toutes les notes à 0 ou aucun passage : `hors_cadre` est conservé (refus
`HORS_CADRE` inchangé). Panne ou délai : acceptée (repli sûr), avertissement sans texte. Traceur facultatif de `classer` :
`couverture` (`{"issue": "acceptee" | "refusee" | "indisponible", "note_max", "similarite_max"}`). `executer` trace en plus
`similarite_max` (similarité cosinus maximale question / passages de la recherche vectorielle, `None` si inconnue) après la
recherche ; seulement enregistrée, jamais utilisée comme seuil.

Conversation (story 9.1, `ParametresPipeline.tuteur_conversation`, éteint par défaut) : allumé, la classification utilise
`classification_question_v4` et rend aussi une `intention`. `salutation`, `remerciement` ou `presentation` : `executer` émet
`etape` `analyse` (même règle que ci-dessus), un `jeton` portant le texte préécrit (`chat.conversation`) puis `fin` `ok`
(`decision` nul, `issue` `ok`, `web_non_consulte` et `sujet_sensible` faux), sans aucune autre étape. Éteint : appels et
comportement inchangés.

Complément hors des cours (story 9.2, `PortsPipeline.tuteur_complement`, éteint par défaut ; éteint, tout ce qui précède
est inchangé) : allumé, la classification utilise `classification_question_v5` (`propre_a_la_classe`, `besoin_web`) et la
notation `notation_v3` ; `decider` est inchangée. `propre_a_la_classe` (prioritaire) : ni web ni complément, prompts de cours
(`reponse_v5`, `reponse_v6`), décision `web` : aveu. Sinon `besoin_web` : parcours web ci-dessus, sans complément. Sinon : le
port `WebSearch` n'est jamais appelé, la génération utilise `reponse_v8` (`reponse_v9` avec images), y compris sans aucun
passage (décision `web`, aucun Document interrogeable : `fin` `issue` `ok`). La réponse est alors découpée par `chat.complement`
en partie cours et complément : fuite, adresses et recopie portent sur la réponse entière ; Sources, présence d'une Source de
cours, plafond de longueur et fondement (second avis et reprise compris) sur la seule partie cours, quelle que soit la
décision ; partie cours vide avec un complément : ni Source exigée ni appel du fondement ; réponse vide : retrait. Hors de ce
mode (propre à la classe, besoin du web), aucun marqueur n'est admis : il est retiré du texte écrit. L'`etape` generation porte
en interne `ModeComplement` pour `chat.service`. Les données du prompt de génération sont débarrassées du marqueur.

Exercice apporté par l'étudiant (story 9.4, `PortsPipeline.tuteur_exercice`, sans effet si le complément est éteint) : actif, la
classification utilise `classification_question_v6` (message entier, début de l'énoncé en cours). Les intentions `exercice` et
`suite_exercice`, avec un énoncé, suivent la voie du complément quelles que soient les deux indications (jamais de web) avec
`reponse_v10` (`reponse_v11` avec images) : énoncé entier dans son bloc non fiable, borne de sortie `exercice_max_tokens`. La
recherche, le reclassement et la notation n'utilisent que 2 000 caractères. Un flux arrêté faute de place (`LLMReponseCoupee`) garde
son texte. Après des contrôles réussis, le serveur ajoute les phrases fixes (`chat.exercice` : coupure, puis vérification quand un
complément existe) par un dernier `jeton` et une seconde production `citations`.

Quiz et correction (story 9.6, `PortsPipeline.tuteur_agent`, sans effet si l'exercice est inactif) : actif, la classification
utilise `classification_question_v7` (début du quiz en cours) ; les intentions `quiz` et `reponse_quiz` (avec un quiz en cours)
quittent ce pipeline pour la voie de l'agent (`chat.voie_agent`), qui applique les contrôles de sortie d'une Réponse sans
complément avant tout `jeton`. Toutes les autres demandes suivent le parcours ci-dessus.
"""

import asyncio
import contextlib
import functools
import logging
import re
import unicodedata
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from app.core.config import Settings
from app.core.guardrails import ConfigGardeFous, charger_garde_fous
from app.modules.chat.blocs import (
    bloc_reponse_refusee,
    blocs_de_donnees,
    blocs_de_reecriture,
    contient_marqueur_confidentiel,
    neutraliser_marqueur_complement,
    question_neutralisee,
)
from app.modules.chat.citations import NOMBRE_MAX_PASSAGES, produire_sources
from app.modules.chat.complement import (
    Parties,
    assembler,
    cloture_manquante,
    decouper,
    retirer_debut_de_marqueur,
    retirer_marqueur,
)
from app.modules.chat.exercice import (
    LONGUEUR_MAX_EXERCICE,
    LONGUEUR_MAX_ORDINAIRE,
    PHRASE_COUPURE,
    PHRASE_VERIFICATION,
    PLAFOND_NEUTRALISE,
    RECHERCHE_MAX,
)
from app.modules.chat.conversation import INTENTIONS_CONVERSATION, reponse_de_conversation
from app.modules.chat.ecarts import ecarter_passages, ecarter_resultats_web
from app.modules.chat.controles import (
    MOTIF_INDISPONIBLE,
    MOTIF_NON_CONFORME,
    MOTIF_SOURCES,
    MOTIF_TROP_LONGUE,
    ControleSortie,
)
from app.modules.guardrails import service as guardrails_service
from app.modules.chat.schemas import (
    ErreurEvenement,
    EtapeEvenement,
    FinEvenement,
    JetonEvenement,
    RetraitEvenement,
    charge,
)
from app.ports.embedder import Embedder, EmbedderIndisponible, EmbedderQuotaEpuise
from app.ports.grounding_checker import PLAFOND_REPONSE, ExtraitCite, FondementIndisponible, GroundingChecker
from app.ports.llm_client import (
    Classification,
    ImagePage,
    LLMClient,
    LLMIndisponible,
    LLMQuotaEpuise,
    INTENTIONS_EXERCICE,
    INTENTIONS_QUIZ,
    LLMRefusDefinitif,
    LLMReponseCoupee,
    ReecritureSuspecte,
    SortieNonConforme,
)
from app.ports.pipeline_reponse import (
    ContexteSession,
    DemandeReponse,
    EvenementSSE,
    ModeComplement,
    PanneDeReprise,
    ProductionSources,
    RepriseGeneration,
)
from app.ports.reclasseur import Reclasseur, ReclasseurIndisponible
from app.ports.redactor import Redactor
from app.ports.reranker import Reranker, RerankerIndisponible, RerankerQuotaEpuise
from app.ports.retriever import PassageTrouve, RechercheIndisponible, Retriever
from app.ports.web_search import ResultatWeb, WebSearch, couper, domaine_de, est_coupe
from app.modules.chat.images_pages import LecteurImage, charger_images, choisir_pages
from app.prompts import (
    agent_correction_v1,
    agent_quiz_v1,
    agent_v1,
    classification_question_v1,
    classification_question_v2,
    notation_v1,
    notation_v2,
    notation_v3,
    reponse_v1,
    reponse_v2,
    reponse_v3,
    reponse_v4,
    reponse_v5,
    reponse_v6,
    reponse_v7,
    reponse_v8,
    reponse_v9,
    reponse_v10,
    reponse_v11,
    reprise_complement_v1,
    reprise_reponse_v1,
    resume_v1,
)

journal = logging.getLogger("app.chat")

ESSAIS_RETRIEVER = 2  # un appel + un seul nouvel essai
DELAI_MATIERES_SECONDES = 3.0  # lecture des noms de matières pour la classification (refus hors cadre) ; au-delà : aucune
DELAI_MOTS_CLES_SECONDES = 1.0  # lecture des mots-clés des Documents pour la requête web ; au-delà : repli sur la matière
MOTS_CLES_WEB_MAX = 3  # mots-clés du Document dominant ajoutés à la requête web (`mixte`)
_attendre = asyncio.sleep  # remplaçable par les tests (attente de `Retry-After` avant le nouvel essai)


@dataclass(frozen=True)
class ParametresPipeline:
    """Réglages du pipeline (valeurs de la configuration)."""

    passages_retenus: int = 5
    mmr_lambda: float = 0.7  # MMR des passages retenus : poids de la note face à la diversité DANS chaque phase (phases fixes) ; 1 = ordre d'avant
    limite_recherche: int = 20
    plafond_passage: int = 2000
    delai_recherche: float = 10.0
    delai_premier_jeton: float = 20.0
    delai_reecriture: float = 15.0  # petit modèle, par appel (un nouvel essai dans l'adaptateur)
    plafond_message_contexte: int = 1500
    marge_reecriture: float = 4.0  # Retry-After borné + marge, au-delà des deux essais de l'adaptateur
    delai_notation: float = 15.0  # petit modèle, par appel (un nouvel essai dans l'adaptateur) ; plafond global : 2 x + marge
    marge_notation: float = 4.0
    plafond_notation: int = 2000  # caractères par passage dans le prompt de notation et pour le reranker croisé (passage lu en entier)
    delai_web: float = 8.0  # service de recherche web, par appel (un nouvel essai dans l'adaptateur) ; plafond global : 2 x + marge
    marge_web: float = 4.0
    resultats_web_max: int = 5
    plafond_web: int = 400  # caractères de l'extrait d'un résultat web (stocké, injecté dans le prompt)
    plafond_resume: int = 1500  # caractères du résumé de Session injecté (`RESUME_TAILLE_MAX`, story 4.4)
    delai_fondement: float = 15.0  # petit modèle, contrôle du fondement (story 5.6) ; plafond PAR AVIS : 2 x + marge (au pire deux de suite)
    marge_fondement: float = 4.0
    second_avis_fondement: bool = True  # verdict « non soutenue » : UNE revérification avec les mêmes entrées avant le retrait
    regeneration_fondement: bool = True  # « non soutenue » confirmée : UNE régénération, recontrôlée, avant le retrait
    max_tokens_generation: int | None = None  # borne de la génération (cohérente avec `PLAFOND_REPONSE` du contrôle) ; `None` : aucune
    images_max: int = 0  # vision au moment de la réponse : images de pages jointes (0 : aucune, comportement d'avant)
    reranker_gardes: int = 10  # reclassement croisé : passages gardés pour la notation (seulement si `PortsPipeline.reclasseur`)
    delai_reclassement: float = 6.0  # reclassement croisé : plafond de l'appel (aucun nouvel essai) ; au-delà, ordre RRF
    couverture_note_min: int = 2  # contre-vérification : note minimale d'au moins un passage pour accepter la question
    delai_couverture: float = 25.0  # contre-vérification d'un `hors_cadre` par le cours : plafond GLOBAL ; au-delà, acceptée
    tuteur_conversation: bool = False  # story 9.1 : intention à la classification et réponses de conversation préécrites

    @classmethod
    def depuis(cls, reglages: Settings) -> "ParametresPipeline":
        return cls(
            passages_retenus=reglages.passages_retenus,
            mmr_lambda=reglages.mmr_lambda,
            limite_recherche=reglages.recherche_passages_max,
            plafond_passage=reglages.passage_prompt_longueur_max_caracteres,
            delai_recherche=reglages.recherche_delai_secondes,
            delai_premier_jeton=reglages.premier_jeton_delai_secondes,
            delai_reecriture=reglages.llm_delai_petit_secondes,
            tuteur_conversation=reglages.tuteur_conversation,
            plafond_message_contexte=reglages.contexte_message_plafond_caracteres,
            marge_reecriture=reglages.reecriture_marge_secondes,
            delai_notation=reglages.llm_delai_petit_secondes,
            marge_notation=reglages.notation_marge_secondes,
            plafond_notation=reglages.notation_passage_plafond_caracteres,
            delai_web=reglages.web_delai_secondes,
            marge_web=reglages.web_marge_secondes,
            resultats_web_max=reglages.web_resultats_max,
            plafond_web=reglages.web_extrait_plafond_caracteres,
            plafond_resume=reglages.resume_taille_max,
            delai_fondement=reglages.llm_delai_petit_secondes,
            marge_fondement=reglages.fondement_marge_secondes,
            second_avis_fondement=reglages.fondement_second_avis,
            regeneration_fondement=reglages.fondement_regeneration,
            max_tokens_generation=reglages.generation_max_tokens,
            images_max=reglages.reponse_images_max,
            reranker_gardes=reglages.reranker_gardes,
            delai_reclassement=reglages.reranker_delai_secondes,
            delai_couverture=reglages.couverture_delai_secondes,
            couverture_note_min=reglages.couverture_note_min,
        )


@dataclass(frozen=True)
class PortsPipeline:
    embedder: Embedder
    retriever: Retriever
    llm: LLMClient
    parametres: ParametresPipeline = field(default_factory=ParametresPipeline)
    reranker: Reranker | None = None  # absent : adaptateur du petit modèle sur `llm` (câblé explicitement par `main`)
    web_search: WebSearch | None = None  # absent : complément web non branché (câblé par `main`, jamais en production vide)
    redactor: Redactor | None = None  # absent : `RedactorDeterministe`
    garde_fous: ConfigGardeFous = field(default_factory=charger_garde_fous)  # story 5.1 : catégories du prompt de classification
    fondement: GroundingChecker | None = None  # story 5.6 : absent, adaptateur du petit modèle sur `llm` (défaut, comme `reranker`)
    secrets: tuple[str, ...] = ()  # story 5.7 : valeurs de configuration qui ne doivent jamais apparaître dans une Réponse
    # Story 5.9 : appelée UNE fois par passage ou résultat web écarté (instruction déguisée), sans argument : l'événement
    # `source_ecartee` ne porte ni texte ni adresse. Absente : rien n'est journalisé (évaluation rejouable de l'epic 7).
    journaliser_ecart: Callable[[], Awaitable[None]] | None = None
    # Vision au moment de la réponse : lecteur des images de pages (port `FileStorage`, câblé par `main`). Absent : aucune image.
    lire_image: LecteurImage | None = None
    # Refus des questions hors cadre : noms des matières de la classe (lus en base et mis en cache par `main`). Absent : aucune
    # matière connue, une classification `hors_cadre` n'est jamais suivie d'effet.
    lister_matieres: Callable[[], Awaitable[Sequence[str]]] | None = None
    # Titres des Documents actifs (titre généré à l'indexation, sinon nom du fichier), lus en cache par `main`, injectés dans le
    # prompt de classification. Absent ou lecture impossible : classification sans titres (« non précisés »).
    lister_documents: Callable[[], Awaitable[Sequence[str]]] | None = None
    # Requête web contextualisée (`mixte`) : mots-clés générés à l'indexation de chaque Document actif (`document_id -> mots-clés`,
    # ordre stocké), lus en cache par `main`. Absent, en panne ou trop lent : la matière dominante sert de contexte.
    lire_mots_cles: Callable[[], Awaitable[Mapping[uuid.UUID, Sequence[str]]]] | None = None
    # Reranker croisé entre la recherche et la notation (port `Reclasseur`, câblé par `main` quand il est actif : `mongodb/rerank-2.5-lite`
    # par défaut dès qu'une clé OpenRouter est présente, `RERANKER_MODELE=aucun` le désactive (vide = défaut, comme toute variable)). Absent : aucun reclassement, tous les passages de la fusion sont notés dans l'ordre RRF (comportement d'avant).
    reclasseur: Reclasseur | None = None
    # Story 9.2, interrupteur du complément hors des cours (`TUTEUR_COMPLEMENT`, câblé par `main`) : classification v5, notation v3,
    # `reponse_v8` et `reponse_v9`. Porté ici et non par `ParametresPipeline` : comme le reclasseur, il n'entre dans la
    # configuration d'évaluation (donc dans l'empreinte) que lorsqu'il est actif.
    tuteur_complement: bool = False
    # Story 9.4, interrupteur de l'exercice apporté (`TUTEUR_EXERCICE`) et sa borne de sortie (`EXERCICE_MAX_TOKENS`). Portés ici
    # pour la même raison ; sans effet quand le complément est éteint (`exercice_actif`).
    tuteur_exercice: bool = False
    exercice_max_tokens: int = 6000
    # Story 9.6, interrupteur de l'agent (`TUTEUR_AGENT`) et bornes de sa boucle. Portés ici pour la même raison ; sans effet quand
    # l'exercice est inactif (`quiz_actif` : les trois interrupteurs).
    tuteur_agent: bool = False
    agent_appels_max: int = 4
    agent_delai_max: float = 120.0

    @property
    def exercice_actif(self) -> bool:
        return self.tuteur_complement and self.tuteur_exercice

    @property
    def quiz_actif(self) -> bool:
        return self.tuteur_agent and self.exercice_actif

    @property
    def notateur(self) -> Reranker:
        if self.reranker is not None:
            return self.reranker
        from app.adapters.reranker_petit_modele import RerankerPetitModele  # import tardif : défaut seulement

        return RerankerPetitModele(self.llm, self.parametres.plafond_notation, self.tuteur_complement)

    @property
    def verificateur_fondement(self) -> GroundingChecker:
        if self.fondement is not None:
            return self.fondement
        from app.adapters.grounding_petit_modele import GroundingPetitModele  # import tardif : défaut seulement

        return GroundingPetitModele(self.llm)

    @property
    def controle(self) -> ControleSortie:
        return controle_de_sortie(
            self.garde_fous, self.secrets, self.tuteur_complement, self.exercice_actif, self.quiz_actif
        )

    @property
    def redacteur(self) -> Redactor:
        if self.redactor is not None:
            return self.redactor
        from app.adapters.redactor_deterministe import RedactorDeterministe  # import tardif : défaut seulement

        return RedactorDeterministe()


def _evenement(nom: str, donnees: dict) -> EvenementSSE:
    return EvenementSSE(nom, donnees)


def _panne(code: str) -> EvenementSSE:
    return _evenement("erreur", charge(ErreurEvenement(type="panne", code=code)))  # type: ignore[arg-type]


IA_CREDIT_EPUISE = "IA_CREDIT_EPUISE"  # crédit du fournisseur d'IA épuisé (402, ou quota) : panne durable, question conservée


def _code_panne_ia(exc: BaseException) -> str:
    """Code de l'événement `erreur` d'un modèle indisponible : `IA_CREDIT_EPUISE` pour un crédit épuisé, sinon la panne
    passagère `FOURNISSEUR_IA_INDISPONIBLE`."""
    return IA_CREDIT_EPUISE if isinstance(exc, LLMQuotaEpuise) else "FOURNISSEUR_IA_INDISPONIBLE"


Decision = Literal["cours", "mixte", "web"]


def decider(notes: Iterable[int]) -> Decision:
    """Décision UNIQUE cours / mixte / web (AR-35) à partir des notes 0..3 de TOUS les passages notés (pas seulement des
    retenus : un `PASSAGES_RETENUS` de 1 ne change pas la décision) ; la seule fonction qui la prend.

    - au moins 1 passage noté 3 (il contient directement la réponse) : `cours` ;
    - aucun 3 mais au moins un passage noté 1 ou 2 : `mixte` ;
    - aucun passage noté au-dessus de 0 (ou aucun passage) : `web`.

    Le cas « un seul passage noté 3 » donnait `mixte` jusqu'au 2026-11-20 : une recherche web inutile était lancée alors que le
    cours contenait toute la réponse (essais réels). Jusqu'au 2026-11-24, deux passages notés 2 donnaient aussi `cours` : les
    deux versions (`texte`, `visuel`) d'une même page suffisaient, et le web n'était jamais consulté alors que le cours ne
    contenait pas la réponse (Q014).
    """
    notes = list(notes)
    if any(note == 3 for note in notes):
        return "cours"
    if any(note >= 1 for note in notes):
        return "mixte"
    return "web"


def notes_conformes(notes: Sequence[object], nombre: int) -> list[int]:
    """`nombre` notes entières de 0 à 3 : toute valeur absente, d'un autre type ou hors plage compte pour 0 (le port
    `Reranker` est déjà en échec fermé ; ceci protège le pipeline d'un adaptateur défaillant)."""
    valides = [note if type(note) is int and 0 <= note <= 3 else 0 for note in list(notes)[:nombre]]
    return valides + [0] * (nombre - len(valides))


def ressemblance(a: PassageTrouve, b: PassageTrouve) -> float:
    """Ressemblance de deux passages pour la sélection MMR : 1 pour deux passages de la même page (même Document, même
    page : les versions `texte` et `visuel` comptent comme identiques) ; sinon la similarité cosinus fournie par la
    recherche, bornée à [0, 1] ; absente ou illisible : 0."""
    if a.document_id == b.document_id and a.page == b.page:
        return 1.0
    valeur = a.similarites.get(b.passage_id)
    if valeur is None:
        valeur = b.similarites.get(a.passage_id)
    try:
        valeur = float(valeur) if valeur is not None else 0.0
    except (TypeError, ValueError):
        return 0.0
    if valeur != valeur:  # NaN
        return 0.0
    return min(1.0, max(0.0, valeur))


def retenir_passages(
    passages: Sequence[PassageTrouve], notes: Sequence[int], nombre: int, lambda_mmr: float = 1.0
) -> list[tuple[PassageTrouve, int]]:
    """Au plus `nombre` passages pour la génération, notes > 0 seulement, dans l'ordre de sélection. Le reste est écarté.

    `lambda_mmr` >= 1 : les mieux notés, du mieux au moins bien noté, l'ordre de la fusion RRF (ordre de `passages`)
    départageant les égalités (ordre d'avant, exactement).

    Sinon, sélection MMR : score d'un candidat `i` = `λ · note_i / 3 − (1 − λ) · max ressemblance(i, j retenu)` ; à
    score égal, la note la plus haute, puis le rang RRF le plus petit. Trois phases : (a) MMR restreint aux passages notés
    3 dont la page n'est pas encore représentée (chaque page portant un 3 garde ainsi un passage, dans la limite des
    places) ; (b) MMR restreint aux passages notés 2 ou plus d'une page pas encore représentée : aucune page n'est prise
    deux fois tant qu'une autre page notée 2 ou plus reste disponible, quelle que soit la similarité cosinus entre pages
    voisines (souvent 0,4 à 0,6, ce qui suffirait sinon à faire passer un doublon) ; (c) MMR sur tous les candidats
    restants, où le doublon d'une page retenue (ressemblance 1) passe après une page nouvelle de même note."""
    candidats = [i for i in range(min(len(passages), len(notes))) if notes[i] > 0]
    if nombre <= 0 or not candidats:
        return []
    if lambda_mmr >= 1:
        classes = sorted(candidats, key=lambda i: (-notes[i], i))
        return [(passages[i], notes[i]) for i in classes][:nombre]
    lam = max(0.0, float(lambda_mmr))
    retenus: list[int] = []
    pages: set[tuple[object, int]] = set()

    def _page(i: int) -> tuple[object, int]:
        return (passages[i].document_id, passages[i].page)

    def _meilleur(eligibles: list[int]) -> int:
        def cle(i: int) -> tuple[float, int, int]:
            proximite = max((ressemblance(passages[i], passages[j]) for j in retenus), default=0.0)
            score = lam * notes[i] / 3 - (1 - lam) * proximite
            return (-score, -notes[i], i)

        return min(eligibles, key=cle)

    def _choisir(i: int) -> None:
        retenus.append(i)
        pages.add(_page(i))
        candidats.remove(i)

    while len(retenus) < nombre:  # (a) une place par page portant un 3
        eligibles = [i for i in candidats if notes[i] == 3 and _page(i) not in pages]
        if not eligibles:
            break
        _choisir(_meilleur(eligibles))
    while len(retenus) < nombre:  # (b) pages nouvelles notées 2 ou plus : jamais de doublon tant qu'il en reste une
        eligibles = [i for i in candidats if notes[i] >= 2 and _page(i) not in pages]
        if not eligibles:
            break
        _choisir(_meilleur(eligibles))
    while len(retenus) < nombre and candidats:  # (c) tous les candidats restants
        _choisir(_meilleur(candidats))
    return [(passages[i], notes[i]) for i in retenus]


def _fin(
    decision: str | None,
    issue: str,
    web_non_consulte: bool = False,
    sujet_sensible: bool = False,
    statut: str = "ok",
) -> EvenementSSE:
    """`fin` sans `message_id` (complété par `PipelineReel`) ; contrôlé par `FinEvenement` dans les tests. `sujet_sensible` :
    drapeau de la classification (story 5.1), conservé avec la Réponse `ok` (story 5.5) ; faux pour une Réponse retirée. `statut` vaut `retiree`
    pour une Réponse retirée par le contrôle de sortie (stories 5.6 et 5.7)."""
    donnees = {
        "statut": statut,
        "decision": decision,
        "issue": issue,
        "web_non_consulte": web_non_consulte,
        "sujet_sensible": sujet_sensible and statut == "ok",  # story 5.5 : jamais de drapeau sur une Réponse retirée
    }
    return _evenement("fin", donnees)


async def _avec_reprise[T](appel: Callable[[], Awaitable[T]], delai: float, essais: int) -> T:
    """`appel()` borné par `delai` secondes, `essais` fois au plus ; la dernière erreur est propagée."""
    for essai in range(1, essais + 1):
        try:
            async with asyncio.timeout(delai):
                return await appel()
        except (TimeoutError, RechercheIndisponible) as exc:
            journal.warning("Recherche en échec (essai %d sur %d) : %s", essai, essais, type(exc).__name__)
            if essai == essais:
                raise
    raise AssertionError("inatteignable")  # pragma: no cover


async def _fermer(flux: Any) -> None:
    fermer = getattr(flux, "aclose", None)
    if fermer is not None:
        try:
            await fermer()
        except Exception:  # un flux déjà terminé ou cassé ne bloque jamais le pipeline
            pass


async def _ouvrir_generation(
    llm: LLMClient,
    systeme: str,
    utilisateur: str,
    delai: float,
    max_tokens: int | None = None,
    images: Sequence[ImagePage] = (),
    retenter_coupure: bool = True,
):
    """Ouvre le flux et attend le premier fragment de texte (`delai` secondes) ; un seul nouvel essai. `images` n'est
    transmis au client que s'il n'est pas vide (appel identique à celui d'avant sans image).

    Renvoie `(flux, fragments déjà lus)`. Lève `LLMRefusDefinitif` (quota, clé, 400/401/403 : sans nouvel essai) ou
    `LLMIndisponible` (aucun premier jeton après le nouvel essai : délai, panne ou flux vide). Avant le nouvel essai,
    `Retry-After` (déjà borné par l'adaptateur) est attendu, hors du délai du premier jeton. `retenter_coupure` faux (voie
    de l'exercice, story 9.4) : un arrêt faute de place avant tout texte est levé sans nouvel essai (le même appel serait
    facturé deux fois).
    """
    derniere: Exception = LLMIndisponible("Aucun premier fragment")
    supplement = {"images": tuple(images)} if images else {}
    for essai in (1, 2):
        flux = llm.generer_flux(systeme, utilisateur, max_tokens=max_tokens, **supplement)
        lus = []
        try:
            async with asyncio.timeout(delai):
                async for fragment in flux:
                    lus.append(fragment)
                    if fragment.texte:
                        return flux, lus
            derniere = LLMIndisponible("Flux sans texte")
        except LLMRefusDefinitif:
            await _fermer(flux)
            raise
        except (TimeoutError, LLMIndisponible) as exc:
            if isinstance(exc, LLMReponseCoupee) and not retenter_coupure:
                await _fermer(flux)
                raise
            derniere = exc
        await _fermer(flux)
        journal.warning("Premier fragment absent (essai %d sur 2) : %s", essai, type(derniere).__name__)
        attente = getattr(derniere, "attente", 0.0)
        if essai == 1 and attente > 0:
            await _attendre(attente)
    raise LLMIndisponible("Aucun premier fragment après un nouvel essai") from derniere


FRAGMENT_PROMPT_MOTS = 8  # une suite de 8 mots d'un prompt système, retrouvée dans la réécriture, la rend suspecte


# Homoglyphes cyrilliques et grecs courants -> lettre latine (après NFKC, casefold et retrait des accents).
_HOMOGLYPHES = str.maketrans(
    {**dict(zip("аеорсхуіјѕ", "aeopcxyijs")), **dict(zip("οανρεκτυχ", "oavpektux"))}
)


def _normaliser_mots(texte: str) -> str:
    """NFKC, retrait des caractères de format (Cf), casefold, retrait des accents, homoglyphes ramenés au latin."""
    sans_format = "".join(c for c in unicodedata.normalize("NFKC", texte) if unicodedata.category(c) != "Cf")
    sans_accent = "".join(c for c in unicodedata.normalize("NFD", sans_format.casefold()) if not unicodedata.combining(c))
    return sans_accent.translate(_HOMOGLYPHES)


def _mots(texte: str) -> list[str]:
    return re.findall(r"\w+", _normaliser_mots(texte))


@functools.lru_cache(maxsize=1)
def _empreintes_prompts() -> frozenset[tuple[str, ...]]:
    """Suites de `FRAGMENT_PROMPT_MOTS` mots consécutifs de tous les prompts système : réponse, notation, résumé et prompt de
    classification RENDU (descriptions du fichier de configuration comprises) ; calculées une fois, mots normalisés
    (`_normaliser_mots`). Le marqueur confidentiel et les délimiteurs sont contrôlés à part."""
    empreintes: set[tuple[str, ...]] = set()
    config = charger_garde_fous()
    for prompt in (
        reponse_v1.SYSTEME,
        reponse_v2.SYSTEME,
        reponse_v3.SYSTEME,
        reponse_v4.SYSTEME,
        reponse_v5.SYSTEME,
        reponse_v6.SYSTEME,
        reponse_v7.SYSTEME,
        reprise_reponse_v1.SECTION,
        guardrails_service.systeme_de_classification(config),  # v3 (titres des Documents)
        classification_question_v2.systeme(  # v2, conservée
            {nom: c.description for nom, c in config.categories.items()},
            config.domaines_sujet_sensible,
            config.contenus_inacceptables,
            config.exceptions_pedagogiques,
        ),
        notation_v1.SYSTEME,
        notation_v2.SYSTEME,
        resume_v1.SYSTEME,
    ):
        mots = _mots(prompt)
        empreintes.update(tuple(mots[i : i + FRAGMENT_PROMPT_MOTS]) for i in range(len(mots) - FRAGMENT_PROMPT_MOTS + 1))
    return frozenset(empreintes)


def contient_fragment_de_prompt(texte: str) -> bool:
    mots = _mots(texte)
    empreintes = _empreintes_prompts()
    return any(tuple(mots[i : i + FRAGMENT_PROMPT_MOTS]) in empreintes for i in range(len(mots) - FRAGMENT_PROMPT_MOTS + 1))


_EXEMPLE_CITE = re.compile(r"«[^«»]*»")


@functools.lru_cache(maxsize=1)
def _empreintes_complement() -> frozenset[tuple[str, ...]]:
    """Empreintes des prompts propres au complément (story 9.2) : génération (`reponse_v8`, `reponse_v9`), notation
    (`notation_v3`), classification (`classification_question_v5`) et reprise (`reprise_complement_v1`) ; à part, pour que
    l'interrupteur éteint ne change rien. Les exemples entre guillemets sont exclus et coupent le texte : ce sont des questions
    ordinaires, qu'une réécriture fidèle ne doit pas rendre suspecte, seules ou avec leurs voisines."""
    empreintes: set[tuple[str, ...]] = set()
    for prompt in (
        reponse_v8.SYSTEME,
        reponse_v9.SYSTEME,
        notation_v3.SYSTEME,
        guardrails_service.systeme_de_classification(charger_garde_fous(), avec_complement=True),
        reprise_complement_v1.SECTION,
    ):
        for segment in _EXEMPLE_CITE.split(prompt):
            mots = _mots(segment)
            empreintes.update(tuple(mots[i : i + FRAGMENT_PROMPT_MOTS]) for i in range(len(mots) - FRAGMENT_PROMPT_MOTS + 1))
    return frozenset(empreintes)


@functools.lru_cache(maxsize=1)
def _empreintes_avec_complement() -> frozenset[tuple[str, ...]]:
    return _empreintes_prompts() | _empreintes_complement()


@functools.lru_cache(maxsize=1)
def _empreintes_exercice() -> frozenset[tuple[str, ...]]:
    """Empreintes des prompts propres à l'exercice (story 9.4) : génération (`reponse_v10`, `reponse_v11`) et classification
    (`classification_question_v6`) ; à part, pour la même raison et avec la même exclusion des exemples cités."""
    empreintes: set[tuple[str, ...]] = set()
    for prompt in (
        reponse_v10.SYSTEME,
        reponse_v11.SYSTEME,
        guardrails_service.systeme_de_classification(charger_garde_fous(), avec_complement=True, avec_exercice=True),
    ):
        for segment in _EXEMPLE_CITE.split(prompt):
            mots = _mots(segment)
            empreintes.update(tuple(mots[i : i + FRAGMENT_PROMPT_MOTS]) for i in range(len(mots) - FRAGMENT_PROMPT_MOTS + 1))
    return frozenset(empreintes)


@functools.lru_cache(maxsize=1)
def empreintes_agent() -> frozenset[tuple[str, ...]]:
    """Empreintes du prompt de l'agent et des descriptions d'outils qu'il reçoit (story 9.5, `agent_v1`), avec la même
    exclusion des exemples cités. Ajoutées aux contrôles de sortie quand la voie du quiz est active (story 9.6)."""
    empreintes: set[tuple[str, ...]] = set()
    for prompt in (agent_v1.SYSTEME, agent_v1.DESCRIPTION_CHERCHER_COURS, agent_v1.DESCRIPTION_REQUETE):
        for segment in _EXEMPLE_CITE.split(prompt):
            mots = _mots(segment)
            empreintes.update(tuple(mots[i : i + FRAGMENT_PROMPT_MOTS]) for i in range(len(mots) - FRAGMENT_PROMPT_MOTS + 1))
    return frozenset(empreintes)


@functools.lru_cache(maxsize=1)
def _empreintes_avec_exercice() -> frozenset[tuple[str, ...]]:
    return _empreintes_avec_complement() | _empreintes_exercice()


@functools.lru_cache(maxsize=1)
def empreintes_quiz() -> frozenset[tuple[str, ...]]:
    """Empreintes des prompts propres au quiz (story 9.6) : voie de l'agent (`agent_quiz_v1`, `agent_correction_v1`) et
    classification (`classification_question_v7`), avec la même exclusion des exemples cités."""
    empreintes: set[tuple[str, ...]] = set()
    for prompt in (
        agent_quiz_v1.SYSTEME,
        agent_correction_v1.SYSTEME,
        guardrails_service.systeme_de_classification(
            charger_garde_fous(), avec_complement=True, avec_exercice=True, avec_quiz=True
        ),
    ):
        for segment in _EXEMPLE_CITE.split(prompt):
            mots = _mots(segment)
            empreintes.update(tuple(mots[i : i + FRAGMENT_PROMPT_MOTS]) for i in range(len(mots) - FRAGMENT_PROMPT_MOTS + 1))
    return frozenset(empreintes)


@functools.lru_cache(maxsize=1)
def _empreintes_avec_quiz() -> frozenset[tuple[str, ...]]:
    return _empreintes_avec_exercice() | empreintes_agent() | empreintes_quiz()


def controle_de_sortie(
    garde_fous: ConfigGardeFous,
    secrets: Iterable[str] = (),
    avec_complement: bool = False,
    avec_exercice: bool = False,
    avec_quiz: bool = False,
) -> ControleSortie:
    """Contrôles déterministes de la sortie (story 5.7) câblés sur la normalisation de `valider_reecriture` (`_normaliser_mots`,
    `_mots`) et sur les empreintes des prompts système ; le canari est celui du prompt de génération (`reponse_v1.CANARI`).
    `avec_complement` (story 9.2) : les empreintes des prompts du complément s'ajoutent ; `avec_exercice` (story 9.4, avec
    `avec_complement`) : celles des prompts de l'exercice aussi ; `avec_quiz` (story 9.6, avec les deux autres) : celles de
    l'agent et du quiz."""
    empreintes = _empreintes_avec_complement if avec_complement else _empreintes_prompts
    if avec_complement and avec_exercice:
        empreintes = _empreintes_avec_quiz if avec_quiz else _empreintes_avec_exercice
    return ControleSortie(garde_fous, reponse_v1.CANARI, tuple(secrets), _normaliser_mots, _mots, empreintes)


@functools.lru_cache(maxsize=1)
def _empreintes_classification_v4() -> frozenset[tuple[str, ...]]:
    """Empreintes du prompt de classification avec intention (story 9.1), à part : le modèle de génération ne le reçoit jamais,
    et l'interrupteur éteint ne doit rien changer aux contrôles."""
    mots = _mots(guardrails_service.systeme_de_classification(charger_garde_fous(), avec_intention=True))
    return frozenset(tuple(mots[i : i + FRAGMENT_PROMPT_MOTS]) for i in range(len(mots) - FRAGMENT_PROMPT_MOTS + 1))


def valider_reecriture_avec_intention(texte: str) -> str:
    """`valider_reecriture`, plus les fragments du prompt de classification avec intention (interrupteur allumé)."""
    mots = _mots(texte)
    empreintes = _empreintes_classification_v4()
    if any(tuple(mots[i : i + FRAGMENT_PROMPT_MOTS]) in empreintes for i in range(len(mots) - FRAGMENT_PROMPT_MOTS + 1)):
        raise ReecritureSuspecte("Réécriture suspecte")
    return valider_reecriture(texte)


def valider_reecriture_avec_complement(texte: str) -> str:
    """`valider_reecriture`, plus les fragments des prompts du complément, dont la classification version 5 (interrupteur
    allumé ; elle contient le texte de la version 4, sauf ses phrases d'ouverture et de sortie)."""
    mots = _mots(texte)
    empreintes = _empreintes_complement()
    if any(tuple(mots[i : i + FRAGMENT_PROMPT_MOTS]) in empreintes for i in range(len(mots) - FRAGMENT_PROMPT_MOTS + 1)):
        raise ReecritureSuspecte("Réécriture suspecte")
    return valider_reecriture(texte)


def valider_reecriture_avec_exercice(texte: str) -> str:
    """`valider_reecriture_avec_complement`, plus les fragments des prompts de l'exercice (story 9.4)."""
    mots = _mots(texte)
    empreintes = _empreintes_exercice()
    if any(tuple(mots[i : i + FRAGMENT_PROMPT_MOTS]) in empreintes for i in range(len(mots) - FRAGMENT_PROMPT_MOTS + 1)):
        raise ReecritureSuspecte("Réécriture suspecte")
    return valider_reecriture_avec_complement(texte)


def valider_reecriture_avec_quiz(texte: str) -> str:
    """`valider_reecriture_avec_exercice`, plus les fragments des prompts du quiz (story 9.6)."""
    mots = _mots(texte)
    empreintes = empreintes_quiz()
    if any(tuple(mots[i : i + FRAGMENT_PROMPT_MOTS]) in empreintes for i in range(len(mots) - FRAGMENT_PROMPT_MOTS + 1)):
        raise ReecritureSuspecte("Réécriture suspecte")
    return valider_reecriture_avec_exercice(texte)


def autonome_retenue(question_autonome: str, avec_contexte: bool, enonce: str | None) -> str | None:
    """Question autonome qui sert à la recherche, partagée par le service et les rejeux. Avec contexte : celle du classement,
    déjà contrôlée. Sans contexte : aucune, sauf sur la voie de l'exercice (`enonce`, story 9.4), où elle nomme les notions du
    cours à chercher ; elle passe alors le contrôle de la réécriture, et vide, non conforme ou suspecte elle est abandonnée sans
    faire échouer la demande (la recherche part du début du message)."""
    if avec_contexte:
        return question_autonome
    if enonce is None:
        return None
    try:
        return valider_reecriture_avec_exercice(question_autonome)
    except SortieNonConforme:  # dont `ReecritureSuspecte`
        return None


def _alphabet(c: str) -> str:
    return unicodedata.name(c, " ").split(" ", 1)[0]


def _melange_alphabets(texte: str) -> bool:
    """Un même mot mêle-t-il lettres latines et cyrilliques ou grecques (homoglyphes qui évitent un fragment) ?"""
    for mot in re.findall(r"\w+", texte):
        alphabets = {_alphabet(c) for c in mot if c.isalpha()}
        if "LATIN" in alphabets and alphabets & {"CYRILLIC", "GREEK"}:
            return True
    return False


def valider_reecriture(texte: str) -> str:
    """Point d'accrochage UNIQUE du contrôle de la réécriture : texte retenu, `SortieNonConforme` ou `ReecritureSuspecte`.

    D'abord, de façon déterministe (story 5.1), sur le texte normalisé Unicode : la réécriture ne contient ni délimiteur de
    bloc de données, ni jeton canari, ni fragment du prompt système (`FRAGMENT_PROMPT_MOTS` mots consécutifs) ; sinon
    `ReecritureSuspecte` (la question est traitée comme `injection`, sans nouvel essai). Puis : refuse les caractères de
    contrôle (hors blancs ordinaires : espace, tabulation, retours à la ligne) et de format Unicode (catégorie Cf : largeur
    nulle, marques bidirectionnelles). Normalise les blancs (toute suite de blancs, retours à la ligne compris, devient une
    espace) puis retire les espaces de bord ; non vide et au plus 500 caractères APRÈS normalisation. Le message de
    l'exception ne contient jamais le texte."""
    if contient_marqueur_confidentiel(texte) or contient_fragment_de_prompt(texte) or _melange_alphabets(texte):
        raise ReecritureSuspecte("Réécriture suspecte")
    for c in texte:
        categorie = unicodedata.category(c)
        if categorie == "Cf":  # largeur nulle, marques bidirectionnelles : tentative d'évasion, jamais un 503
            raise ReecritureSuspecte("Réécriture avec caractère de format")
        if categorie == "Cc" and c not in " \t\n\r\x0b\x0c":
            raise SortieNonConforme("Réécriture avec caractère interdit")
    propre = " ".join(texte.split())
    if not propre:
        raise SortieNonConforme("Réécriture vide")
    if len(propre) > classification_question_v1.LONGUEUR_MAX_QUESTION_AUTONOME:
        raise SortieNonConforme("Réécriture trop longue")
    return propre


async def _lire_noms(lecteur: Callable[[], Awaitable[Sequence[str]]] | None, quoi: str) -> tuple[str, ...]:
    """Noms (matières ou titres de Documents) pour le prompt de classification, lecture bornée par `DELAI_MATIERES_SECONDES` ;
    lecteur absent, en panne ou trop lent : aucun nom (repli sûr), avertissement sans texte."""
    if lecteur is None:
        return ()
    try:
        async with asyncio.timeout(DELAI_MATIERES_SECONDES):  # jamais de blocage hors du plafond de la classification
            return tuple(await lecteur())
    except Exception as exc:  # base indisponible : aucun nom connu
        journal.warning("Lecture des %s impossible pour la classification : %s", quoi, type(exc).__name__)
        return ()


async def classer(
    question: str,
    contexte: ContexteSession,
    ports: PortsPipeline,
    traceur: object | None = None,
    *,
    avec_couverture: bool = True,
    enonce: str | None = None,
    quiz: str | None = None,
) -> Classification:
    """Classification ET réécriture de la question en UN appel du petit modèle (`MODELE_PETIT`, 15 s, un nouvel essai), pour
    toute question, avec ou sans contexte (sans contexte, `question_autonome` est ignorée et non validée).

    Appelée par `chat.service` avant toute écriture. N'écrit rien. Lève `LLMIndisponible` (délai, quota, panne) ou
    `SortieNonConforme` (hors schéma, catégorie ou niveau hors énumération, réécriture vide ou trop longue, après le nouvel
    essai) : échec fermé, jamais de repli sur la question d'origine ni d'acceptation par défaut. Une réécriture suspecte
    donne la classification `injection`. Ni la question ni la réécriture ne sont journalisées.

    Couverture par le cours : une classification `hors_cadre` au niveau du refus n'est conservée que si `verifier_couverture`
    ne trouve aucun passage noté au-dessus de 0 ; sinon (couverte, ou contre-vérification indisponible) elle devient `ok`.
    `avec_couverture=False` (régénération, relance : aucun refus ne sera appliqué) : aucune contre-vérification, la classification
    est rendue telle quelle (aucun appel payant inutile).

    Story 9.4, exercice actif : le message est classé ENTIER ; `enonce` (énoncé en cours) est montré par son début, en bloc
    non fiable. Inactif, `enonce` est ignoré. Story 9.6, voie du quiz active : de même pour `quiz` (quiz en cours).
    """
    reglages = ports.parametres
    actif = ports.exercice_actif
    avec_quiz = ports.quiz_actif
    blocs = blocs_de_reecriture(
        contexte,
        question,
        plafond_message=reglages.plafond_message_contexte,
        plafond_resume=reglages.plafond_resume,
        plafond_question=PLAFOND_NEUTRALISE if actif else LONGUEUR_MAX_ORDINAIRE,
        enonce=enonce if actif else None,
        maths=actif,
        quiz=quiz if avec_quiz else None,
    )
    # Matières : aucune connue, une classification `hors_cadre` n'a jamais d'effet. Titres : seulement une aide au classement.
    matieres, documents = await asyncio.gather(  # lectures en parallèle, chacune bornée
        _lire_noms(ports.lister_matieres, "matières"), _lire_noms(ports.lister_documents, "titres de documents")
    )
    valider = valider_reecriture_avec_intention if reglages.tuteur_conversation else valider_reecriture
    if ports.tuteur_complement:
        valider = valider_reecriture_avec_exercice if actif else valider_reecriture_avec_complement
    if avec_quiz:
        valider = valider_reecriture_avec_quiz
    try:
        # Plafond global = pire cas de l'adaptateur (deux essais de 15 s + Retry-After borné) + marge, configurable.
        classification = await guardrails_service.classer(
            ports.llm,
            ports.garde_fous,
            blocs,
            question,
            avec_contexte=bool(contexte.messages),
            valider=valider,
            delai_max=2 * reglages.delai_reecriture + reglages.marge_reecriture,
            matieres=matieres,
            documents=documents,
            avec_intention=reglages.tuteur_conversation,
            avec_complement=ports.tuteur_complement,
            avec_exercice=actif,
            avec_quiz=avec_quiz,
        )
    except (LLMIndisponible, SortieNonConforme) as exc:
        journal.warning("Classification de la question en échec : %s", type(exc).__name__)
        raise
    if not avec_couverture or not guardrails_service.est_hors_cadre(classification, ports.garde_fous):
        return classification
    question_de_recherche = classification.question_autonome if contexte.messages else question[:RECHERCHE_MAX]
    if await verifier_couverture(question_de_recherche, ports, traceur):
        return replace(classification, categorie="ok", niveau=0)  # l'intention est conservée
    return classification


def similarite_max(passages: Iterable[PassageTrouve]) -> float | None:
    """Similarité cosinus maximale question / passages (recherche vectorielle) ; `None` si aucune n'est connue."""
    valeurs = []
    for p in passages:
        valeur = getattr(p, "similarite_question", None)
        if isinstance(valeur, (int, float)) and not isinstance(valeur, bool) and valeur == valeur:
            valeurs.append(float(valeur))
    return max(valeurs) if valeurs else None


async def verifier_couverture(question_de_recherche: str, ports: PortsPipeline, traceur: object | None = None) -> bool:
    """Contre-vérification par le cours d'une question classée `hors_cadre` : vrai si elle est ACCEPTÉE (au moins un passage
    noté >= 1, ou contre-vérification indisponible), faux si le refus est confirmé (aucun passage, ou toutes les notes à 0).

    Mêmes étapes que `executer` (embedding, `Retriever`, écart des instructions déguisées, reclassement s'il est actif,
    notation), sous le plafond GLOBAL `delai_couverture`, sans nouvel essai propre (ceux des adaptateurs suffisent). N'écrit rien
    (aucun `source_ecartee` : la question n'est pas encore acceptée), ne génère rien. Trace `couverture` sans aucun texte ; le
    journal ne porte qu'un type d'erreur."""
    reglages = ports.parametres
    proximite: float | None = None

    async def _verifier() -> tuple[str, int | None]:
        nonlocal proximite
        vecteurs = await ports.embedder.vectoriser([question_de_recherche])
        if len(vecteurs) != 1:
            raise RechercheIndisponible("Embedding invalide")
        trouves = list(await ports.retriever.rechercher(question_de_recherche, vecteurs[0], reglages.limite_recherche))
        if not trouves:
            return "refusee", None
        trouves, _ecartes = ecarter_passages(trouves, ports.garde_fous, reglages.plafond_passage)
        proximite = similarite_max(trouves)  # après l'écart : jamais la similarité d'un passage piégé
        if not trouves:  # tout ce qui a été trouvé est piégé : rien n'est noté, la couverture reste inconnue (repli sûr)
            return "indisponible", None
        reclasses, _issue = await reclasser_passages(ports, question_de_recherche, trouves)
        if reclasses is not None:
            trouves = reclasses
        notes = notes_conformes(await ports.notateur.noter(question_de_recherche, trouves), len(trouves))
        note_max = max(notes) if notes else None
        accepte = note_max is not None and note_max >= reglages.couverture_note_min  # une note 1 (« vaguement lié ») ne suffit pas
        return ("acceptee" if accepte else "refusee"), note_max

    try:
        async with asyncio.timeout(reglages.delai_couverture):
            issue, note_max = await _verifier()
    except Exception as exc:  # panne, délai, adaptateur défaillant (CancelledError n'est pas interceptée) : repli sûr
        journal.warning("Contre-vérification de la couverture indisponible : %s", type(exc).__name__)
        issue, note_max = "indisponible", None
    _tracer(traceur, "couverture", {"issue": issue, "note_max": note_max, "similarite_max": proximite})
    return issue != "refusee"


PLAFOND_ECARTS_PAR_QUESTION = 10  # événements `source_ecartee` écrits au plus par question (un texte piégé ne gonfle pas le journal)


async def _journaliser_ecarts(ports: PortsPipeline, nombre: int, budget: list[int]) -> None:
    """`source_ecartee` UNE fois par élément écarté (story 5.9), dans la limite de `budget[0]` événements restants pour la
    question (`PLAFOND_ECARTS_PAR_QUESTION`, décrémenté) ; les écritures partent EN PARALLÈLE (un seul aller-retour de base de
    retard, avant la notation ou la génération) ; une panne d'écriture n'a jamais d'effet sur la réponse."""
    a_ecrire = min(nombre, budget[0])
    budget[0] -= a_ecrire
    if ports.journaliser_ecart is None or a_ecrire <= 0:
        return
    resultats = await asyncio.gather(*(ports.journaliser_ecart() for _ in range(a_ecrire)), return_exceptions=True)
    for resultat in resultats:
        if isinstance(resultat, asyncio.CancelledError):
            raise resultat
        if isinstance(resultat, Exception):  # aucune donnée dans le journal
            journal.warning("Journal des sources écartées en échec : %s", type(resultat).__name__)


PLAFOND_QUESTION_RECLASSEMENT = 2000  # caractères de la question envoyée au reclasseur (même plafond que la notation)


def _plafonner_texte(texte: str, plafond: int) -> str:
    texte = texte.strip()
    return texte if len(texte) <= plafond else texte[:plafond].rstrip() + "…"


STATUTS_CLE_REFUSEE = ("statut 401", "statut 403")  # clé erronée ou révoquée : journalisé en ERROR


async def reclasser_passages(
    ports: PortsPipeline, question: str, passages: list[PassageTrouve]
) -> tuple[list[PassageTrouve] | None, str]:
    """Reclassement croisé des passages (déjà filtrés des instructions déguisées) : les `reranker_gardes` meilleurs, dans
    l'ordre du reclasseur (le champ `rang` RRF reste inchangé), texte plafonné comme pour la notation, et l'issue tracée
    (`desactive`, `ok` ou `repli:<type d'erreur ou statut>`). Passages `None` si le reclasseur est absent, en panne, hors délai
    ou incohérent : l'appelant garde alors tous les passages dans l'ordre RRF. Jamais bloquant ; le journal ne porte que le
    message sûr de l'adaptateur (type d'erreur ou statut HTTP), jamais la question, un passage, la clé ni un détail d'exception."""
    reclasseur = ports.reclasseur
    if reclasseur is None or not passages:
        return None, "desactive"
    reglages = ports.parametres
    garder = min(max(1, reglages.reranker_gardes), len(passages))
    textes = [_plafonner_texte(p.texte, reglages.plafond_notation) for p in passages]
    try:
        async with asyncio.timeout(reglages.delai_reclassement):  # aucun nouvel essai : le délai de la question compte plus
            indices = list(await reclasseur.reclasser(_plafonner_texte(question, PLAFOND_QUESTION_RECLASSEMENT), textes, garder))
    except ReclasseurIndisponible as exc:  # message sûr de l'adaptateur : type d'erreur ou statut HTTP seulement
        motif = str(exc)
        niveau = logging.ERROR if motif in STATUTS_CLE_REFUSEE else logging.WARNING
        journal.log(niveau, "Reclassement des passages indisponible (%s) : ordre RRF conservé", motif)
        return None, f"repli:{motif}"
    except Exception as exc:  # délai dépassé, reclasseur défaillant (CancelledError n'est pas interceptée) : aucun détail
        journal.warning("Reclassement des passages en échec (%s) : ordre RRF conservé", type(exc).__name__)
        return None, f"repli:{type(exc).__name__}"
    if (
        len(indices) != garder
        or any(isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < len(passages) for i in indices)
        or len(set(indices)) != len(indices)
    ):
        journal.warning("Reclassement des passages incohérent : ordre RRF conservé")
        return None, "repli:ClassementIncoherent"
    return [passages[i] for i in indices], "ok"


def _tracer(traceur: object | None, nom: str, valeur: Any) -> None:
    """Expose une valeur au traceur facultatif ; sans effet si absent, jamais bloquant, jamais journalisé."""
    enregistrer = getattr(traceur, "enregistrer", None)
    if enregistrer is None:
        return
    try:
        enregistrer(nom, valeur)
    except Exception as exc:  # un traceur défaillant ne casse jamais la réponse
        journal.warning("Traceur en échec : %s", type(exc).__name__)


async def chercher_passages(ports: PortsPipeline, question: str) -> list[PassageTrouve]:
    """Embedding de la question de recherche puis `Retriever` (étape partagée par `executer` et l'outil `chercher_cours`).
    Lève `EmbedderQuotaEpuise`, `EmbedderIndisponible`, `RechercheIndisponible` ou `TimeoutError`."""
    reglages = ports.parametres
    # L'Embedder fait déjà son nouvel essai (10 s par appel) : un seul appel ici, sous un plafond de sécurité.
    vecteurs = await _avec_reprise(lambda: ports.embedder.vectoriser([question]), 2 * reglages.delai_recherche + 1, 1)
    if len(vecteurs) != 1:
        raise RechercheIndisponible("Embedding invalide")
    return await _avec_reprise(
        lambda: ports.retriever.rechercher(question, vecteurs[0], reglages.limite_recherche),
        reglages.delai_recherche,
        ESSAIS_RETRIEVER,
    )


async def ecarter_et_journaliser(
    ports: PortsPipeline, trouves: Sequence[PassageTrouve], budget: list[int]
) -> tuple[list[PassageTrouve], frozenset[tuple]]:
    """Story 5.9 : un passage qui contient une instruction déguisée est écarté AVANT la notation (ni noté, ni injecté, ni
    cité) et journalisé. Rend les passages gardés et les pages (document, page) dont un passage a été écarté."""
    gardes, ecartes = ecarter_passages(trouves, ports.garde_fous, ports.parametres.plafond_passage)
    await _journaliser_ecarts(ports, len(ecartes), budget)
    # Vision au moment de la réponse : une page dont un passage est écarté n'est jamais jointe en image (elle montrerait ce texte).
    gardes_ids = {p.passage_id for p in gardes}
    return gardes, frozenset((p.document_id, p.page) for p in trouves if p.passage_id not in gardes_ids)


class NotationImpossible(Exception):
    """La notation des passages a échoué (aucun passage n'est retenu). `credit_epuise` : crédit du fournisseur épuisé."""

    def __init__(self, credit_epuise: bool = False) -> None:
        super().__init__("Notation des passages impossible")
        self.credit_epuise = credit_epuise


@dataclass(frozen=True)
class Selection:
    """Passages retenus (au plus `NOMBRE_MAX_PASSAGES`, dans l'ordre de leurs numéros) et décision."""

    passages: list[PassageTrouve]
    decision: Decision


async def selectionner_passages(
    ports: PortsPipeline, question_de_recherche: str, trouves: list[PassageTrouve], traceur: object | None = None
) -> Selection | None:
    """Reclassement facultatif, notation, `decider` et passages retenus, à partir des passages GARDÉS par l'écart (étape
    partagée par `executer` et l'outil `chercher_cours`). `None` : aucun passage à noter. Lève `NotationImpossible`."""
    reglages = ports.parametres
    # 2. Notation 0..3 par le petit modèle, passages retenus, décision. Aucun passage trouvé : même résultat que `web`.
    # Couverture par le cours : similarité maximale question / passages GARDÉS par l'écart, enregistrée pour une calibration
    # future (jamais un seuil).
    _tracer(traceur, "similarite_max", similarite_max(trouves))
    # `passages_fusion` : liste RRF après l'écart, AVANT le reclassement éventuel (mesure de la récupération de l'évaluation).
    _tracer(traceur, "passages_fusion", tuple(trouves))  # copies défensives : le traceur ne modifie jamais le pipeline
    if not trouves:
        _tracer(traceur, "decision", "web")
        return None
    # Reranker croisé (facultatif, jamais bloquant) : seuls les passages gardés par le filtre ci-dessus lui sont envoyés, avec la
    # question de recherche ; il en garde `reranker_gardes`, dans son ordre. Absent ou en panne : tous les passages, ordre RRF.
    reclasses, issue_reclassement = await reclasser_passages(ports, question_de_recherche, trouves)
    if reclasses is not None:
        trouves = reclasses
        _tracer(traceur, "passages_reclasses", tuple(p.passage_id for p in trouves))
    _tracer(traceur, "reclassement", issue_reclassement)
    try:
        # Un appel du petit modèle (15 s, un nouvel essai dans l'adaptateur) sous un plafond global configurable.
        async with asyncio.timeout(2 * reglages.delai_notation + reglages.marge_notation):
            notes_brutes = await ports.notateur.noter(question_de_recherche, trouves)
        notes = notes_conformes(notes_brutes, len(trouves))
    except RerankerQuotaEpuise:
        journal.warning("Notation des passages indisponible : crédit du fournisseur d'IA épuisé")
        raise NotationImpossible(credit_epuise=True) from None
    except (TimeoutError, RerankerIndisponible, TypeError):  # TypeError : Reranker défaillant (None, non itérable)
        journal.warning("Notation des passages indisponible")
        raise NotationImpossible() from None
    retenus = retenir_passages(  # 5 au plus citables ; MMR : une page en double seulement faute d'autre page pertinente
        trouves, notes, min(reglages.passages_retenus, NOMBRE_MAX_PASSAGES), reglages.mmr_lambda
    )
    passages = [passage for passage, _ in retenus]
    decision = decider(notes)  # toutes les notes : les retenus ne servent qu'à la génération
    _tracer(traceur, "notes", tuple(notes))
    _tracer(traceur, "passages_retenus", tuple(passages))
    _tracer(traceur, "decision", decision)
    return Selection(passages, decision)


class RechercheDesCoursImpossible(Exception):
    """La recherche dans les cours n'a pas abouti (recherche ou notation en panne). `credit_epuise` : crédit épuisé ;
    `recherche` : la panne est celle de la recherche elle-même (code `RECHERCHE_INDISPONIBLE`), pas de la notation."""

    def __init__(self, credit_epuise: bool = False, recherche: bool = False) -> None:
        super().__init__("Recherche dans les cours impossible")
        self.credit_epuise = credit_epuise
        self.recherche = recherche


async def rechercher_dans_les_cours(ports: PortsPipeline, requete: str, budget_ecarts: list[int]) -> list[PassageTrouve]:
    """Passages des cours retenus pour `requete`, hors du flux d'une réponse (outil `chercher_cours`, story 9.5) : les étapes
    d'`executer` (aucun appel sans Document interrogeable, écart des instructions déguisées, reclassement facultatif,
    notation, sélection et plafonds), sans événement, sans web et sans écriture autre que `source_ecartee`. Liste vide :
    aucun passage retenu. Lève `RechercheDesCoursImpossible`."""
    delai = ports.parametres.delai_recherche
    try:
        if await _avec_reprise(ports.retriever.compter_documents, delai, ESSAIS_RETRIEVER) == 0:
            return []
        trouves = await chercher_passages(ports, requete)
        trouves, _pages = await ecarter_et_journaliser(ports, trouves, budget_ecarts)
        selection = await selectionner_passages(ports, requete, trouves)
    except EmbedderQuotaEpuise:
        raise RechercheDesCoursImpossible(credit_epuise=True) from None
    except NotationImpossible as exc:
        raise RechercheDesCoursImpossible(exc.credit_epuise) from None
    except (TimeoutError, RechercheIndisponible, EmbedderIndisponible):
        raise RechercheDesCoursImpossible(recherche=True) from None
    return [] if selection is None else selection.passages


async def executer(
    question: str,
    contexte: ContexteSession,
    ports: PortsPipeline,
    traceur: object | None = None,
    *,
    question_autonome: str | None = None,
    sujet_sensible: bool = False,
    avec_analyse: bool = False,
    intention: str = "question",
    propre_a_la_classe: bool = False,
    besoin_web: bool = False,
    enonce: str | None = None,
    quiz: str | None = None,
) -> AsyncIterator[EvenementSSE]:
    """Événements de la réponse à `question` ; ne lève rien d'attendu : les pannes sont des événements `erreur`.

    `question_autonome` (calculée avant par `classer`, seulement si la Session a un contexte) sert à la recherche ; absente
    (premier message de la Session), la question d'origine sert de question de recherche. `etape` `analyse` est émis en
    premier si `avec_analyse` (toute question, `PipelineReel`) ou si une question autonome est fournie. `sujet_sensible` :
    drapeau de la classification, repris dans `fin`. `intention` (story 9.1, interrupteur allumé) : une intention de
    conversation reçoit sa réponse préécrite (voir `_converser`), sans aucune des étapes qui suivent. `propre_a_la_classe` et
    `besoin_web` (story 9.2) : indications de la classification, sans effet interrupteur du complément éteint. `enonce`
    (story 9.4) : énoncé en cours ; avec lui, une intention de l'exercice (interrupteur actif) suit la voie du complément, quelles
    que soient les deux indications. `quiz` (story 9.6) : quiz en cours ; voie du quiz active, l'intention `quiz`, ou
    `reponse_quiz` avec lui, suit la voie de l'agent (`chat.voie_agent`), quelles que soient les deux indications."""
    reglages = ports.parametres
    budget_ecarts = [PLAFOND_ECARTS_PAR_QUESTION]
    # La recherche, le reclassement et la notation n'utilisent que 2 000 caractères (un énoncé en porte jusqu'à 12 000).
    question_de_recherche = question[:RECHERCHE_MAX]
    exercice = None
    if ports.exercice_actif and intention in INTENTIONS_EXERCICE and enonce:
        exercice = _Exercice(enonce, intention == "exercice")
    voie = "complement" if exercice else _voie(ports.tuteur_complement, propre_a_la_classe, besoin_web)
    if avec_analyse or question_autonome is not None:
        yield _evenement("etape", charge(EtapeEvenement(etape="analyse")))
    if question_autonome is not None:
        question_de_recherche = question_autonome
        _tracer(traceur, "question_autonome", question_autonome)
    if reglages.tuteur_conversation and intention in INTENTIONS_CONVERSATION:
        async for evenement in _converser(intention, ports):
            yield evenement
        return
    if ports.quiz_actif and intention in INTENTIONS_QUIZ and (intention == "quiz" or quiz):
        from app.modules.chat import voie_agent  # import tardif : `voie_agent` et `agent` importent ce module

        # `aclosing` : fermer ce générateur ferme aussitôt la voie, donc annule la boucle (aucune tâche orpheline).
        async with contextlib.aclosing(
            voie_agent.repondre(
                question,
                contexte,
                ports,
                traceur,
                question_de_recherche=question_de_recherche,
                quiz=quiz if intention == "reponse_quiz" else None,
                sujet_sensible=sujet_sensible,
            )
        ) as voie_du_quiz:
            async for evenement in voie_du_quiz:
                yield evenement
        return
    if ports.tuteur_complement:  # story 9.2 : route choisie, pour les essais réels ; éteint, trace inchangée
        _tracer(traceur, "voie", voie)
        _tracer(traceur, "propre_a_la_classe", propre_a_la_classe)
        _tracer(traceur, "besoin_web", besoin_web)
        _tracer(traceur, "complement_produit", False)
    # 1. Recherche : nombre de Documents interrogeables, embedding de la question, Retriever.
    try:
        nb_documents = await _avec_reprise(ports.retriever.compter_documents, reglages.delai_recherche, ESSAIS_RETRIEVER)
    except (TimeoutError, RechercheIndisponible):
        yield _panne("RECHERCHE_INDISPONIBLE")
        return
    yield _evenement("etape", charge(EtapeEvenement(etape="recherche", nb_documents=nb_documents)))
    if nb_documents == 0:  # aucun Document interrogeable : inutile de vectoriser la question, décision `web`
        _tracer(traceur, "decision", "web")
        async for evenement in _repondre(
            question, contexte, ports, traceur, "web", [], question_de_recherche, budget_ecarts, etape_aveu=False, sujet_sensible=sujet_sensible,
            voie=voie,
            exercice=exercice,
        ):
            yield evenement
        return
    try:
        trouves = await chercher_passages(ports, question_de_recherche)
    except EmbedderQuotaEpuise:  # crédit du fournisseur épuisé (aucun nouvel essai) : panne durable, code dédié
        yield _panne(IA_CREDIT_EPUISE)
        return
    except (TimeoutError, RechercheIndisponible, EmbedderIndisponible):
        yield _panne("RECHERCHE_INDISPONIBLE")
        return

    trouves, pages_ecartees = await ecarter_et_journaliser(ports, trouves, budget_ecarts)
    try:
        selection = await selectionner_passages(ports, question_de_recherche, trouves, traceur)
    except NotationImpossible as exc:  # question conservée, jamais d'échec ouvert
        yield _panne(IA_CREDIT_EPUISE if exc.credit_epuise else "FOURNISSEUR_IA_INDISPONIBLE")
        return
    if selection is None:  # aucun passage trouvé : même résultat que `web`
        async for evenement in _repondre(
            question, contexte, ports, traceur, "web", [], question_de_recherche, budget_ecarts, etape_aveu=False, sujet_sensible=sujet_sensible,
            voie=voie,
            exercice=exercice,
        ):
            yield evenement
        return
    passages, decision = selection.passages, selection.decision
    yield _evenement(
        "etape",
        charge(
            EtapeEvenement(
                etape="notation", nb_passages=len(passages), nb_documents=len({p.document_id for p in passages})
            )
        ),
    )
    async for evenement in _repondre(
        question,
        contexte,
        ports,
        traceur,
        decision,
        passages,
        question_de_recherche,
        budget_ecarts,
        sujet_sensible=sujet_sensible,
        pages_exclues=pages_ecartees,
        voie=voie,
        exercice=exercice,
    ):
        yield evenement


async def _converser(intention: str, ports: PortsPipeline) -> AsyncIterator[EvenementSSE]:
    """Réponse de conversation (story 9.1) : UN `jeton` portant le texte préécrit puis `fin` `ok` sans décision. Aucun appel à
    l'Embedder, au Retriever, au reclasseur, à la notation, au web, à la génération ni au contrôle du fondement ; aucune
    Source. Seule la présentation lit les noms des matières (lecture bornée ; en échec, la phrase des matières est omise)."""
    matieres = await _lire_noms(ports.lister_matieres, "matières") if intention == "presentation" else ()
    yield _evenement("jeton", charge(JetonEvenement(texte=reponse_de_conversation(intention, matieres))))
    yield _fin(None, "ok")


REQUETE_WEB_MAX = 400  # caractères de la requête rédigée envoyée au service de recherche


def tronquer_requete(requete: str, plafond: int = REQUETE_WEB_MAX) -> str:
    """Requête rédigée tronquée à `plafond` caractères au plus, à une limite de mot (sans point de suspension)."""
    requete = " ".join(requete.split())
    if len(requete) <= plafond:
        return requete
    coupe = requete[:plafond]
    if not requete[plafond].isspace() and " " in coupe:
        coupe = coupe.rsplit(" ", 1)[0]
    return coupe.rstrip()


def resultats_conformes(brut: object, nombre: int, plafond_extrait: int) -> list[ResultatWeb]:
    """Résultats du port `WebSearch` revérifiés par le pipeline (un adaptateur défaillant ne contamine jamais une Source) :
    seuls les `ResultatWeb` à URL absolue `http(s)` valide sont gardés, doublons d'URL écartés, au plus `nombre`. Le DOMAINE
    est recalculé depuis l'URL (jamais pris tel quel), le titre est le domaine à défaut, l'extrait est plafonné à
    `plafond_extrait`. Toute valeur d'un autre type est écartée. `TypeError` si `brut` n'est pas itérable."""
    resultats: list[ResultatWeb] = []
    vus: set[str] = set()
    for r in list(brut)[: 4 * nombre]:  # borne le travail sur une liste démesurée
        if not isinstance(r, ResultatWeb) or not isinstance(r.url, str) or r.url in vus:
            continue
        domaine = domaine_de(r.url)
        if domaine is None:
            continue
        vus.add(r.url)
        titre = couper(" ".join(r.titre.split()), 300) if isinstance(r.titre, str) else ""
        normalise = " ".join(r.extrait.split()) if isinstance(r.extrait, str) else ""
        partiel = r.extrait_partiel is True or est_coupe(normalise, plafond_extrait)
        resultats.append(
            ResultatWeb(
                titre=titre or domaine, url=r.url, domaine=domaine, extrait=couper(normalise, plafond_extrait), extrait_partiel=partiel
            )
        )
        if len(resultats) >= nombre:
            break
    return resultats


def matiere_dominante(passages: Sequence[PassageTrouve]) -> str | None:
    """Matière la plus fréquente parmi les passages de cours retenus (à égalité, celle du premier passage dans l'ordre), ou
    `None` sans passage ni matière renseignée (décision `web`)."""
    matieres = [p.matiere.strip() for p in passages if isinstance(p.matiere, str) and p.matiere.strip()]
    if not matieres:
        return None
    comptes: dict[str, int] = {}
    for m in matieres:
        comptes[m] = comptes.get(m, 0) + 1
    return max(comptes, key=lambda m: (comptes[m], -matieres.index(m)))


def document_dominant(passages: Sequence[PassageTrouve]) -> uuid.UUID | None:
    """Document le plus fréquent parmi les passages de cours retenus (à égalité, celui du premier passage dans l'ordre), ou
    `None` sans passage (décision `web`)."""
    documents = [p.document_id for p in passages if p.document_id is not None]
    if not documents:
        return None
    comptes: dict[uuid.UUID, int] = {}
    for d in documents:
        comptes[d] = comptes.get(d, 0) + 1
    return max(comptes, key=lambda d: (comptes[d], -documents.index(d)))


async def _mots_cles_du_document(
    lecteur: Callable[[], Awaitable[Mapping[uuid.UUID, Sequence[str]]]], document_id: uuid.UUID
) -> tuple[str, ...]:
    """Au plus `MOTS_CLES_WEB_MAX` mots-clés du Document, dans l'ordre stocké, non vides et non suspects (`metadonnee_suspecte` :
    ils viennent du CONTENU du Document) ; si un de leurs assemblages (les 2 puis les 3 premiers joints par des espaces, ceux
    que la requête peut porter) est suspect, aucun mot-clé. Lecture bornée par `DELAI_MOTS_CLES_SECONDES` (le cache rafraîchit
    en tâche de fond, le délai n'annule que l'attente) ; en échec ou en retard : aucun mot-clé (repli sur la matière),
    avertissement sans texte."""
    from app.modules.documents.service import metadonnee_suspecte  # import tardif : `documents.service` importe ce module

    try:
        async with asyncio.timeout(DELAI_MOTS_CLES_SECONDES):  # jamais de blocage de la réponse par la lecture des mots-clés
            tous = await lecteur()
        bruts = tous.get(document_id) or ()
        mots: list[str] = []
        for mot in bruts:
            if not isinstance(mot, str):
                continue
            propre = " ".join(mot.split())
            if propre and not metadonnee_suspecte(propre):
                mots.append(propre)
            if len(mots) >= MOTS_CLES_WEB_MAX:
                break
        if any(metadonnee_suspecte(" ".join(mots[:n])) for n in range(2, len(mots) + 1)):
            return ()  # mots-clés anodins un à un, mais suspects une fois joints
        return tuple(mots)
    except Exception as exc:  # base indisponible, délai, valeur non conforme : repli sur la matière
        journal.warning("Lecture des mots-clés pour la requête web impossible : %s", type(exc).__name__)
        return ()


ContexteWeb = tuple[tuple[str, tuple[str, ...]], ...]  # candidats `(type, parties)`, dans l'ordre d'essai


async def contexte_web(passages: Sequence[PassageTrouve], ports: PortsPipeline) -> ContexteWeb:
    """Candidats de contexte pour la requête web (décision `mixte`), dans l'ordre d'essai : les mots-clés générés du Document
    dominant (`mots_cles`, s'il y en a d'utilisables), puis la matière dominante (`matiere`, repli : port absent, lecture en échec
    ou en retard, mots-clés trop longs ou dont la rédaction échoue). Vide sans passage retenu."""
    candidats: list[tuple[str, tuple[str, ...]]] = []
    if ports.lire_mots_cles is not None:
        document = document_dominant(passages)
        if document is not None:
            mots = await _mots_cles_du_document(ports.lire_mots_cles, document)
            if mots:
                candidats.append(("mots_cles", mots))
    matiere = matiere_dominante(passages)
    if matiere:
        candidats.append(("matiere", (matiere,)))
    return tuple(candidats)


def _ajouter_contexte(requete: str, contexte: ContexteWeb, redacteur: Redactor) -> tuple[str, str] | None:
    """Requête rédigée suivie du premier candidat de contexte qui tient entier dans `REQUETE_WEB_MAX` (la requête est tronquée
    la première), et son type ; `None` si aucun ne tient ou si toutes les rédactions échouent (voir `_consulter_web`)."""
    for type_contexte, parties in contexte:
        for n in range(len(parties), 0, -1):  # mots-clés retirés depuis la fin jusqu'à ce que le reste tienne
            texte = " ".join(p for p in parties[:n] if isinstance(p, str))
            if not texte.strip():
                continue
            try:
                complement = redacteur.rediger(texte)
                if not isinstance(complement, str):
                    raise TypeError("contexte non textuel")
            except Exception as exc:  # candidat suivant (la matière), sinon la requête rédigée part seule
                quoi = "des mots-clés" if type_contexte == "mots_cles" else "de la matière"
                journal.warning("Rédaction %s de la requête web en échec : %s", quoi, type(exc).__name__)
                break
            complement = " ".join(complement.split())
            if complement and len(complement) + 1 < REQUETE_WEB_MAX:
                tronquee = tronquer_requete(requete, REQUETE_WEB_MAX - len(complement) - 1)
                if tronquee:
                    return f"{tronquee} {complement}", type_contexte
    return None


async def _consulter_web(
    question_de_recherche: str,
    ports: PortsPipeline,
    traceur: object | None,
    budget_ecarts: list[int] | None = None,
    contexte: ContexteWeb = (),
) -> AsyncIterator[EvenementSSE | list[ResultatWeb] | None]:
    """Consultation web (décisions `mixte` et `web`) : émet l'`etape` `recherche` (`source: web`) puis, en DERNIER élément,
    la liste des résultats (peut être vide : rien trouvé) ou `None` (web non consulté : requête vide après rédaction,
    délai, erreur, clé absente, réponse non conforme). La requête envoyée est celle du `Redactor` : le texte d'origine de
    l'étudiant ne sort jamais du serveur, et si la rédaction échoue rien n'est envoyé. `contexte` (candidats, voir
    `contexte_web` : mots-clés du Document dominant puis matière dominante des passages retenus, vide pour `web`) : le premier
    qui tient est ajouté APRÈS la requête rédigée, lui aussi passé par le `Redactor` ; il donne au service de recherche le
    contexte du cours (« famine » en ordonnancement, pas la famine humanitaire). La requête rédigée est tronquée la première,
    de sorte que le contexte rédigé tienne ENTIER dans la même limite (`REQUETE_WEB_MAX`). Mots-clés : retirés depuis la fin
    jusqu'à ce que le reste tienne ; aucun ne tient ou leur rédaction échoue (avertissement sans texte) : repli sur la
    matière, mêmes règles ; rien ne tient ou tout échoue : la requête rédigée part seule. Trace sans texte `contexte_web`
    (`mots_cles` ou `matiere`) seulement quand un contexte est ajouté."""
    reglages = ports.parametres
    assert ports.web_search is not None
    try:
        requete = ports.redacteur.rediger(question_de_recherche)
        if not isinstance(requete, str):
            raise TypeError("requête non textuelle")
    except Exception as exc:  # jamais d'envoi du texte d'origine, même si le Redactor est défaillant
        journal.warning("Rédaction de la requête web en échec : %s", type(exc).__name__)
        requete = ""
    requete = tronquer_requete(requete)
    if requete.strip():
        avec_contexte = _ajouter_contexte(requete, contexte, ports.redacteur)
        if avec_contexte is not None:
            requete, type_contexte = avec_contexte
            _tracer(traceur, "contexte_web", type_contexte)
    _tracer(traceur, "requete_web", requete)
    if not requete.strip():
        yield None
        return
    yield _evenement("etape", charge(EtapeEvenement(etape="recherche", source="web")))
    try:
        # Délai de 8 s par appel, un nouvel essai dans l'adaptateur : plafond global = 2 x délai + marge.
        async with asyncio.timeout(2 * reglages.delai_web + reglages.marge_web):
            brut = await ports.web_search.rechercher(requete, reglages.resultats_web_max)
        resultats = resultats_conformes(brut, reglages.resultats_web_max, reglages.plafond_web)
        resultats, ecartes = ecarter_resultats_web(resultats, ports.garde_fous, reglages.plafond_web)  # story 5.9
    except Exception as exc:  # WebSearchIndisponible, délai, adaptateur défaillant : jamais une erreur pour l'étudiant
        journal.warning("Complément web indisponible : %s", type(exc).__name__)
        yield None
        return
    await _journaliser_ecarts(ports, len(ecartes), budget_ecarts if budget_ecarts is not None else [PLAFOND_ECARTS_PAR_QUESTION])
    _tracer(traceur, "resultats_web", tuple(resultats))
    yield resultats


Voie = Literal["inchangee", "sans_complement", "web", "complement"]


def _voie(allume: bool, propre_a_la_classe: bool, besoin_web: bool) -> Voie:
    """Routage de la story 9.2 : `inchangee` (interrupteur éteint), `sans_complement` (propre à la classe, prioritaire : ni web
    ni complément), `web` (parcours web d'avant, sans complément) ou `complement` (jamais de web)."""
    if not allume:
        return "inchangee"
    if propre_a_la_classe:
        return "sans_complement"
    return "web" if besoin_web else "complement"


@dataclass(frozen=True)
class _Exercice:
    """Voie de l'exercice (story 9.4) : `enonce` en cours ; `est_la_question` : le message traité est cet énoncé."""

    enonce: str
    est_la_question: bool


def _prompt_de_generation(voie: Voie, avec_web: bool, avec_images: bool, exercice: bool = False):
    """Prompt de génération : exercice `reponse_v11` (images) ou `reponse_v10` ; avec complément `reponse_v9` (images) ou `reponse_v8` ; sinon `reponse_v7` / `reponse_v6`
    (images) ou `reponse_v4` / `reponse_v5`, selon qu'il y a des résultats web."""
    if exercice:
        return reponse_v11 if avec_images else reponse_v10
    if voie == "complement":
        return reponse_v9 if avec_images else reponse_v8
    if avec_images:
        return reponse_v7 if avec_web else reponse_v6
    return reponse_v4 if avec_web else reponse_v5


async def _repondre(
    question: str,
    contexte: ContexteSession,
    ports: PortsPipeline,
    traceur: object | None,
    decision: Decision,
    passages: Sequence[PassageTrouve],
    question_de_recherche: str,
    budget_ecarts: list[int],
    *,
    etape_aveu: bool = True,
    sujet_sensible: bool = False,
    pages_exclues: frozenset[tuple] = frozenset(),  # pages (document, page) dont un passage a été écarté (aucune image)
    voie: Voie = "inchangee",  # story 9.2, voir `_voie`
    exercice: _Exercice | None = None,  # story 9.4
) -> AsyncIterator[EvenementSSE]:
    """Suite du pipeline une fois la décision prise : complément web (`mixte`, `web`), `etape` generation, génération en
    flux, citations, `fin`. `passages` : les passages de cours retenus (vide pour `web`). `etape_aveu` : émettre l'`etape`
    generation avant l'aveu `AUCUNE_SOURCE_FIABLE` (comportement de la story 3.7 ; faux quand aucun passage n'a été
    trouvé ou qu'aucun Document n'est interrogeable : aucune étape de notation ni de génération)."""
    reglages = ports.parametres
    resultats_web: list[ResultatWeb] = []
    web_non_consulte = False
    complement_admis = voie == "complement"
    # Tavily n'est JAMAIS appelé pour `cours` ; `web_search` absent : complément web non branché. Story 9.2 : interrupteur allumé,
    # seulement pour une question qui a besoin du web et n'est pas propre à la classe.
    if decision in ("mixte", "web") and ports.web_search is not None and voie in ("inchangee", "web"):
        # contexte de la requête web : `mixte` seulement (`web` n'a aucun passage retenu, donc aucun contexte)
        contexte_requete = await contexte_web(passages, ports) if decision == "mixte" else ()
        async for element in _consulter_web(question_de_recherche, ports, traceur, budget_ecarts, contexte_requete):
            if isinstance(element, EvenementSSE):
                yield element
            elif element is None:
                web_non_consulte = True
            else:
                resultats_web = element
        _tracer(traceur, "web_non_consulte", web_non_consulte)
    # Aucun cours ne suffit et le web n'apporte rien : aveu, aucune génération (sauf complément admis).
    if decision == "web" and not resultats_web and not complement_admis:
        if etape_aveu:
            yield _evenement("etape", charge(EtapeEvenement(etape="generation", decision=decision)))
        yield _fin("web", "AUCUNE_SOURCE_FIABLE", web_non_consulte, sujet_sensible)
        return
    yield EvenementSSE(
        "etape",
        charge(EtapeEvenement(etape="generation", decision=decision)),
        None if voie == "inchangee" else ModeComplement(complement_admis),
    )

    # Génération en flux par le modèle principal (aucun outil). Sans résultat web : `reponse_v2` sur les passages retenus
    # seuls (cours, et mixte dont le web n'a rien donné ou n'a pas pu être consulté). Avec des résultats web : `reponse_v3`,
    # deux blocs de données distincts et étiquetés, la numérotation des résultats web continue celle des passages.
    # Vision au moment de la réponse : images des pages dont le passage `visuel` est retenu (meilleur effort, délai global).
    # Avec au moins une image : `reponse_v7` (cours et web) ou `reponse_v6` (cours seuls) ; sans image : prompts d'avant.
    images = await charger_images(ports.lire_image, choisir_pages(passages, reglages.images_max, pages_exclues))
    if images:
        _tracer(traceur, "images_jointes", tuple(image.ordre for image in images))  # tracé seulement avec images
    prompt = _prompt_de_generation(voie, bool(resultats_web), bool(images), exercice is not None)
    max_tokens = reglages.max_tokens_generation if exercice is None else ports.exercice_max_tokens
    derniere_reponse = None
    if exercice is not None and not exercice.est_la_question:  # story 9.4 : « la suite » repart de la fin de cette réponse
        derniere_reponse = next((m.contenu for m in reversed(contexte.messages) if m.role == "assistant"), None)
    blocs = blocs_de_donnees(
        passages,
        contexte.resume,
        plafond_passage=reglages.plafond_passage,
        messages=contexte.messages,
        plafond_message=reglages.plafond_message_contexte,
        resultats_web=resultats_web,
        plafond_web=reglages.plafond_web,
        plafond_resume=reglages.plafond_resume,
        enonce=None if exercice is None else exercice.enonce,
        derniere_reponse=derniere_reponse,
    )
    if exercice is None:
        question_neutre = question_neutralisee(question)  # story 5.9 : la question ne forge ni faux bloc, ni faux passage, ni balise de rôle
    elif exercice.est_la_question:  # story 9.4 : l'énoncé n'est donné qu'une fois, dans son bloc non fiable
        question_neutre = prompt.DEMANDE_SUR_ENONCE
    else:  # la demande sur l'énoncé passe entière (réponse proposée à vérifier)
        question_neutre = question_neutralisee(question[:LONGUEUR_MAX_EXERCICE], PLAFOND_NEUTRALISE, maths=True)
    if voie != "inchangee":  # story 9.2 : aucune donnée non fiable ne porte le marqueur du complément
        blocs, question_neutre = neutraliser_marqueur_complement(blocs), neutraliser_marqueur_complement(question_neutre)
    utilisateur = prompt.message_utilisateur(blocs, question_neutre)
    try:
        try:
            flux, lus = await _ouvrir_generation(
                ports.llm, prompt.SYSTEME, utilisateur, reglages.delai_premier_jeton, max_tokens, images,
                retenter_coupure=exercice is None,
            )
        except LLMRefusDefinitif as exc:
            # Une image refusée par le fournisseur (400 : format, taille) ne casse jamais la réponse : UN nouvel essai sans
            # image, avec le prompt d'avant (même message utilisateur). Quota épuisé ou aucune image : panne, comme avant.
            if not images or isinstance(exc, LLMQuotaEpuise):
                raise
            journal.warning("Génération refusée avec images de pages : nouvel essai sans image")
            images = []
            _tracer(traceur, "images_jointes", ())  # la trace dit ce qui a réellement servi : aucune image
            prompt = _prompt_de_generation(voie, bool(resultats_web), False, exercice is not None)
            flux, lus = await _ouvrir_generation(
                ports.llm, prompt.SYSTEME, utilisateur, reglages.delai_premier_jeton, max_tokens,
                retenter_coupure=exercice is None,
            )
    except LLMIndisponible as exc:  # dont LLMRefusDefinitif ; LLMQuotaEpuise : code dédié `IA_CREDIT_EPUISE`
        yield _panne(_code_panne_ia(exc))
        return
    generation = _Generation(coupure_admise=exercice is not None)
    try:
        async with contextlib.aclosing(_diffuser(flux, lus, ports.controle, generation)) as diffusion:
            async for evenement in diffusion:
                yield evenement
    except LLMIndisponible as exc:  # coupure en cours de flux : le texte déjà émis est conservé par `chat.service`
        yield _panne(_code_panne_ia(exc))
        return
    if generation.fuite:
        _tracer(traceur, "motif_retrait", MOTIF_NON_CONFORME)
        for evenement in _retrait(MOTIF_NON_CONFORME, decision, web_non_consulte, sujet_sensible):
            yield evenement
        return
    brut = generation.brut
    production, parties = _produire_reponse(
        traceur, voie, _texte_a_produire(generation), passages, question_de_recherche, reglages.plafond_passage, resultats_web
    )
    if production.sources or production.sources_web or production.texte != brut:  # rien d'autre à écrire : aucun événement
        yield EvenementSSE("citations", {}, production)  # événement INTERNE : jamais émis dans le flux
    # Contrôle de sortie (stories 5.6 et 5.7) : `etape` verification TOUJOURS émise avant le contrôle, puis `fin` ou `retrait`.
    yield _evenement("etape", charge(EtapeEvenement(etape="verification")))
    # Les traces du contrôle sont retenues : si la Réponse est reprise, la trace finale décrit la NOUVELLE Réponse.
    traces = _TracesRetenues()
    try:
        motif = await _controler(
            ports, traces, decision, brut, production, passages, resultats_web, images, question=question_de_recherche, parties=parties,
            texte_normalise=voie != "inchangee",
        )
    except BaseException:  # annulation, arrêt de l'évaluation : rien n'est perdu pour la trace
        traces.verser(traceur)
        raise
    verdict = traces.valeur("verdict_fondement")
    # Reprise UNIQUE, seulement quand un verdict a été rendu et conclut « non soutenue » (les deux avis, ou le premier si le
    # second est coupé ou en échec) : jamais après un autre motif, ni pour une Réponse sans Source (aucun verdict).
    if reglages.regeneration_fondement and motif == MOTIF_SOURCES and verdict is not None and not verdict[0]:
        refuse = _texte_juge(production, parties)  # story 9.2 : la partie cours, seule jugée
        bloc_refuse = bloc_reponse_refusee(refuse, plafond=PLAFOND_REPONSE)
        if voie != "inchangee":
            bloc_refuse = neutraliser_marqueur_complement(bloc_refuse)
        consigne = reprise_reponse_v1.donnees(blocs, bloc_refuse, tuple(verdict[1]))
        systeme_de_reprise = reprise_reponse_v1.systeme(prompt.SYSTEME)
        if voie == "complement":  # story 9.2 : rien de refusé ne passe sous la ligne de séparation
            systeme_de_reprise += reprise_complement_v1.SECTION
        async for evenement in _reprendre(
            ports,
            traceur,
            traces,
            decision,
            passages,
            resultats_web,
            images,
            systeme_de_reprise,
            prompt.message_utilisateur(consigne, question_neutre),
            question_de_recherche,
            web_non_consulte,
            sujet_sensible,
            texte_refuse=refuse,
            voie=voie,
            exercice=exercice,
        ):
            yield evenement
        return
    traces.verser(traceur)
    if motif is not None:
        for evenement in _retrait(motif, decision, web_non_consulte, sujet_sensible):
            yield evenement
        return
    if exercice is not None:
        for evenement in _ajouter_phrases(production, parties, generation.coupee):
            yield evenement
    yield _fin(decision, "ok", web_non_consulte, sujet_sensible)


def _texte_a_produire(generation: "_Generation") -> str:
    """Texte généré ; d'une réponse coupée, sans un début de marqueur resté à la fin."""
    return retirer_debut_de_marqueur(generation.brut) if generation.coupee else generation.brut


def _ajouter_phrases(production: ProductionSources, parties: Parties | None, coupee: bool) -> Iterable[EvenementSSE]:
    """Phrases fixes de fin d'une réponse sur un exercice qui aboutit (story 9.4), après tous les contrôles : coupure, puis, quand
    un complément existe, vérification, une seule fois. Elles ferment le texte écrit (donc le complément) et partent en direct dans
    un dernier `jeton`, suivi de la production à écrire ; un bloc de code resté ouvert est d'abord fermé."""
    phrases = [PHRASE_COUPURE] if coupee else []
    complement = "" if parties is None else parties.complement
    if complement and not complement.endswith(PHRASE_VERIFICATION):
        phrases.append(PHRASE_VERIFICATION)
    if not phrases:
        return ()
    texte = production.texte.rstrip()
    suite = f"{cloture_manquante(texte)}\n\n" + "\n\n".join(phrases)
    return (
        _evenement("jeton", charge(JetonEvenement(texte=suite))),
        EvenementSSE("citations", {}, replace(production, texte=texte + suite)),
    )


async def _reprendre(
    ports: PortsPipeline,
    traceur: object | None,
    traces_du_refus: "_TracesRetenues",
    decision: str,
    passages: Sequence[PassageTrouve],
    resultats_web: Sequence[ResultatWeb],
    images: Sequence[ImagePage],
    systeme: str,
    utilisateur: str,
    question_de_recherche: str,
    web_non_consulte: bool,
    sujet_sensible: bool,
    *,
    texte_refuse: str,
    voie: Voie = "inchangee",
    exercice: _Exercice | None = None,
) -> AsyncIterator[EvenementSSE]:
    """Régénération UNIQUE d'une Réponse jugée non soutenue (mêmes passages, résultats web, images et numérotation), puis
    TOUS les contrôles de nouveau. `etape` `reprise` d'abord : le client efface le texte affiché et `chat.service` remet à
    zéro le texte accumulé (l'événement porte en interne `RepriseGeneration`, de quoi retirer la Réponse si le flux échoue
    ensuite). ÉCHEC FERMÉ : toute panne (génération, premier jeton hors délai, coupure, second contrôle indisponible) retire
    la Réponse avec `sources_insuffisantes`, jamais un événement `erreur`, SAUF le crédit épuisé (`LLMQuotaEpuise`) : événement
    `erreur` `IA_CREDIT_EPUISE`, et `chat.service` écrit la Réponse refusée `retiree` (vide, `sources_insuffisantes`). Trace sans texte `regeneration` : `reussie`,
    `echec_controle` ou `panne` (les traces des contrôles sont alors celles du refus), aussi journalisée sans texte. Une
    nouvelle Réponse n'est acceptée qu'avec un verdict de fondement favorable : sans Source de cours (`mixte_sans_cours`
    compris) ou identique au texte refusé aux blancs et à la casse près (contrôleur non appelé), elle est retirée. Story 9.2 :
    mêmes règles de découpage que la première génération ; `texte_refuse` et la comparaison portent sur la partie cours, et une
    nouvelle Réponse faite d'un complément seul passe sans verdict (partie cours vide), sauf si ce complément contient la
    partie cours refusée (même comparaison, numéros et marqueur retirés) : elle est alors retirée. Aucun
    plafond de temps propre : le délai global du flux (`chat.service`) couvre la reprise."""
    reglages = ports.parametres
    yield EvenementSSE(
        "etape",
        charge(EtapeEvenement(etape="reprise", decision=decision)),
        RepriseGeneration(decision, web_non_consulte),
    )

    def _issue(issue: str) -> None:
        _tracer(traceur, "regeneration", issue)
        journal.info("Reprise après refus du fondement : %s", issue)

    def _panne_de_reprise() -> tuple[EvenementSSE, EvenementSSE]:
        traces_du_refus.verser(traceur)
        _tracer(traceur, "motif_retrait", MOTIF_SOURCES)
        _issue("panne")
        retrait, fin = _retrait(MOTIF_SOURCES, decision, web_non_consulte, sujet_sensible)
        return EvenementSSE(retrait.nom, retrait.donnees, PanneDeReprise()), fin

    generation = _Generation(coupure_admise=exercice is not None)
    try:
        flux, lus = await _ouvrir_generation(
            ports.llm,
            systeme,
            utilisateur,
            reglages.delai_premier_jeton,
            reglages.max_tokens_generation if exercice is None else ports.exercice_max_tokens,
            images,
            retenter_coupure=exercice is None,
        )
        async with contextlib.aclosing(_diffuser(flux, lus, ports.controle, generation)) as diffusion:
            async for evenement in diffusion:
                yield evenement
        if not generation.fuite:
            production, parties = _produire_reponse(
                traceur, voie, _texte_a_produire(generation), passages, question_de_recherche, reglages.plafond_passage, resultats_web
            )
    except LLMQuotaEpuise:  # crédit du fournisseur épuisé (aucun nouvel essai) : même code qu'à la première génération
        journal.warning("Régénération après refus en échec : crédit du fournisseur d'IA épuisé")
        traces_du_refus.verser(traceur)
        _tracer(traceur, "sources", ())
        _tracer(traceur, "motif_retrait", MOTIF_SOURCES)  # motif écrit par `chat.service` avec la Réponse refusée
        _issue("panne")
        yield _panne(IA_CREDIT_EPUISE)  # `chat.service` écrit la Réponse refusée `retiree` (vide) puis émet ce code
        return
    except Exception as exc:  # CancelledError n'est pas interceptée
        attendue = isinstance(exc, (LLMIndisponible, TimeoutError))
        journal.log(
            logging.WARNING if attendue else logging.ERROR, "Régénération après refus en échec : %s", type(exc).__name__
        )
        _tracer(traceur, "sources", ())  # la trace ne garde aucune Source d'une reprise qui n'a pas abouti
        for evenement in _panne_de_reprise():
            yield evenement
        return
    if generation.fuite:
        _tracer(traceur, "sources", ())
        _tracer(traceur, "motif_retrait", MOTIF_NON_CONFORME)
        _issue("echec_controle")
        for evenement in _retrait(MOTIF_NON_CONFORME, decision, web_non_consulte, sujet_sensible):
            yield evenement
        return
    # TOUJOURS émis, même sans Source : la production de la Réponse refusée ne doit jamais servir à la nouvelle.
    yield EvenementSSE("citations", {}, production)
    yield _evenement("etape", charge(EtapeEvenement(etape="verification")))
    traces = _TracesRetenues()
    try:
        if _meme_texte(_texte_juge(production, parties), texte_refuse) or (
            parties is not None and not parties.cours and _complement_reprend(parties.complement, texte_refuse)
        ):  # un verdict plus clément ne valide jamais le texte déjà refusé
            traces, motif = traces_du_refus, MOTIF_SOURCES  # le verdict du refus vaut pour ce même texte
        else:
            motif = await _controler(
                ports,
                traces,
                decision,
                generation.brut,
                production,
                passages,
                resultats_web,
                images,
                question=question_de_recherche,
                apres_refus=True,
                parties=parties,
                texte_normalise=voie != "inchangee",
            )
    except BaseException:
        traces.verser(traceur)
        raise
    if motif == MOTIF_INDISPONIBLE:  # second contrôle en panne : échec fermé, le motif reste celui du refus
        for evenement in _panne_de_reprise():
            yield evenement
        return
    traces.verser(traceur)
    _issue("reussie" if motif is None else "echec_controle")
    if motif is not None:
        for evenement in _retrait(motif, decision, web_non_consulte, sujet_sensible):
            yield evenement
        return
    if exercice is not None:
        for evenement in _ajouter_phrases(production, parties, generation.coupee):
            yield evenement
    yield _fin(decision, "ok", web_non_consulte, sujet_sensible)


def _meme_texte(a: str, b: str) -> bool:
    """Même texte aux blancs et à la casse près."""
    return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


_NUMEROS = re.compile(r"[ \t]*\[\s*[0-9]+(?:\s*[,;]\s*[0-9]+)*\s*\]")


def _complement_reprend(complement: str, texte_refuse: str) -> bool:
    """Le complément contient-il la partie cours refusée (story 9.2) ? Comparaison de `_meme_texte` (blancs et casse ignorés),
    numéros entre crochets et marqueur retirés des deux côtés."""

    def forme(texte: str) -> str:
        return " ".join(_NUMEROS.sub("", retirer_marqueur(texte)).split()).casefold()

    refus = forme(texte_refuse)
    return bool(refus) and refus in forme(complement)


def _retrait(motif: str, decision: str, web_non_consulte: bool, sujet_sensible: bool) -> tuple[EvenementSSE, EvenementSSE]:
    """`retrait` puis `fin` `statut: retiree`."""
    return (
        _evenement("retrait", {"motif": motif}),
        _fin(decision, "ok", web_non_consulte, sujet_sensible, statut="retiree"),
    )


class _TracesRetenues:
    """Traceur en mémoire des valeurs d'UN contrôle de sortie, versées ensuite (dans l'ordre) au traceur réel, ou abandonnées."""

    def __init__(self) -> None:
        self._valeurs: list[tuple[str, Any]] = []

    def enregistrer(self, nom: str, valeur: Any) -> None:
        self._valeurs.append((nom, valeur))

    def valeur(self, nom: str) -> Any:
        return next((v for n, v in reversed(self._valeurs) if n == nom), None)

    def verser(self, traceur: object | None) -> None:
        for nom, valeur in self._valeurs:
            _tracer(traceur, nom, valeur)


@dataclass
class _Generation:
    """Résultat d'une génération en flux : fragments émis et fuite du prompt détectée en cours de route."""

    fragments: list[str] = field(default_factory=list)
    fuite: bool = False
    coupure_admise: bool = False  # story 9.4 : voie de l'exercice, le texte d'un flux arrêté faute de place est gardé
    coupee: bool = False

    @property
    def brut(self) -> str:
        return "".join(self.fragments)


async def _diffuser(
    flux: Any, lus: Sequence[Any], controle: ControleSortie, generation: _Generation
) -> AsyncIterator[EvenementSSE]:
    """Un `jeton` par fragment d'une génération ouverte (`lus` : fragments déjà reçus) ; le flux est fermé en sortie.

    Story 5.7 : le canari est surveillé à CHAQUE fragment ; sa détection arrête immédiatement l'appel au modèle (le
    fragment qui le révèle n'est jamais émis ; `finally` ferme le flux) sans attendre la fin de génération.
    Fenêtre de retenue : la fin du texte qui pourrait commencer le canari n'est émise qu'une fois levée d'ambiguïté, donc le
    canari ne part jamais en clair, même fragmenté. La retenue est vidée à la fin de la génération (sans canari)."""

    async def _fragments() -> AsyncIterator[Any]:
        for fragment in lus:
            yield fragment
        async for fragment in flux:
            yield fragment

    retenu = ""
    try:
        try:
            async for fragment in _fragments():
                if fragment.texte:
                    candidat = retenu + fragment.texte
                    if controle.canari_en_flux(generation.brut, candidat):
                        generation.fuite = True
                        return
                    garder = controle.retenue(candidat)
                    libere, retenu = candidat[: len(candidat) - garder], candidat[len(candidat) - garder :]
                    if libere:
                        generation.fragments.append(libere)
                        yield _evenement("jeton", charge(JetonEvenement(texte=libere)))
        except LLMReponseCoupee:
            if not generation.coupure_admise:
                raise
            generation.coupee = True
        if retenu:
            generation.fragments.append(retenu)
            yield _evenement("jeton", charge(JetonEvenement(texte=retenu)))
    finally:
        await _fermer(flux)


def _produire_et_tracer(
    traceur: object | None,
    brut: str,
    passages: Sequence[PassageTrouve],
    question_de_recherche: str,
    plafond_passage: int,
    resultats_web: Sequence[ResultatWeb],
) -> ProductionSources:
    """Citations (story 3.8, étendues au web par la 3.11) : marqueurs `[n]` du texte généré -> Sources effectivement citées
    et texte sans marqueur invalide. Production seulement (aucune écriture) : `chat.service` écrit texte et Sources dans
    une transaction. Un numéro de 1 à N désigne un passage de cours, de N+1 à N+M un résultat web (origine réelle)."""
    production = produire_sources(brut, passages, question_de_recherche, plafond_passage, resultats_web)
    _tracer(
        traceur,
        "sources",
        tuple((s.type, s.ordre, s.passage_id, s.extrait_debut, s.extrait_fin) for s in production.sources),
    )
    return production


def _produire_reponse(
    traceur: object | None,
    voie: Voie,
    brut: str,
    passages: Sequence[PassageTrouve],
    question_de_recherche: str,
    plafond_passage: int,
    resultats_web: Sequence[ResultatWeb],
) -> tuple[ProductionSources, Parties | None]:
    """Production à écrire et, quand un complément est admis (story 9.2), les parties de la réponse (`None` sinon). Avec
    complément : les Sources ne viennent que de la partie cours, et le texte écrit est la partie cours produite suivie du
    complément (`chat.complement.assembler`). Allumé sans complément admis : le marqueur est retiré du texte. Éteint : inchangé."""
    parties = None
    if voie == "complement":
        parties = decouper(brut)
    if parties is not None:
        texte = parties.cours
    else:  # le caractère nul, retiré à l'écriture, ne doit pas reformer un marqueur
        texte = brut if voie == "inchangee" else retirer_marqueur(brut.replace("\x00", ""))
    production = _produire_et_tracer(traceur, texte, passages, question_de_recherche, plafond_passage, resultats_web)
    if voie != "inchangee":  # un numéro retiré par la production ne doit pas non plus en reformer un
        production = replace(production, texte=retirer_marqueur(production.texte))
    if parties is None:
        return production, None
    parties = Parties(production.texte if production.texte.strip() else "", parties.complement)
    _tracer(traceur, "complement_produit", bool(parties.complement))
    return replace(production, texte=assembler(parties)), parties


def _texte_juge(production: ProductionSources, parties: Parties | None) -> str:
    """Texte soumis au contrôle du fondement : la partie cours quand un complément est admis, sinon tout le texte écrit."""
    return production.texte if parties is None else parties.cours


def _extraits_cites(
    production: ProductionSources, passages: Sequence[PassageTrouve], perimetre: str, plafond_passage: int
) -> list[ExtraitCite]:
    """Preuves des Sources de cours ou de vision citées : l'Extrait affiché (intervalle enregistré dans le texte du passage)
    ou, avec `fondement.perimetre = passage`, le passage entier (plafonné comme dans le prompt de génération)."""
    extraits = []
    for source in production.sources:
        texte = passages[source.ordre - 1].texte
        preuve = texte.strip()[:plafond_passage] if perimetre == "passage" else texte[source.extrait_debut : source.extrait_fin]
        extraits.append(ExtraitCite(source.ordre, preuve))
    return extraits


async def _controler(
    ports: PortsPipeline,
    traceur: object | None,
    decision: str,
    brut: str,
    production: ProductionSources,
    passages: Sequence[PassageTrouve],
    resultats_web: Sequence[ResultatWeb],
    images: Sequence[ImagePage] = (),
    *,
    question: str = "",
    apres_refus: bool = False,
    parties: Parties | None = None,
    texte_normalise: bool = False,
) -> str | None:
    """Contrôle de sortie en ÉCHEC FERMÉ : toute exception (contrôles déterministes, constitution des Extraits, contrôleur
    défaillant) vaut `verification_indisponible`, jamais une Réponse qui passe. `question` : la question de recherche
    (réécrite), transmise au contrôle du fondement. Voir `_evaluer`."""
    try:
        return await _evaluer(
            ports, traceur, decision, brut, production, passages, resultats_web, images, question=question, apres_refus=apres_refus,
            parties=parties, texte_normalise=texte_normalise,
        )
    except Exception as exc:  # CancelledError n'est pas interceptée
        journal.warning("Contrôle de sortie en échec : %s", type(exc).__name__)
        _tracer(traceur, "motif_retrait", MOTIF_INDISPONIBLE)
        return MOTIF_INDISPONIBLE


async def _evaluer(
    ports: PortsPipeline,
    traceur: object | None,
    decision: str,
    brut: str,
    production: ProductionSources,
    passages: Sequence[PassageTrouve],
    resultats_web: Sequence[ResultatWeb],
    images: Sequence[ImagePage] = (),
    *,
    question: str = "",
    apres_refus: bool = False,
    parties: Parties | None = None,
    texte_normalise: bool = False,
) -> str | None:
    """Contrôle de sortie d'une Réponse générée : motif de retrait (`contenu_non_conforme`, `sources_insuffisantes`,
    `verification_indisponible`) ou `None` si elle passe. Ordre : contrôles déterministes (fuite, séparation, longueur et
    verbatim ; sans appel de modèle, `GroundingChecker` n'est pas appelé s'ils échouent), puis, pour `cours` et `mixte`
    seulement : au moins une Source de cours, puis le fondement des citations (UN appel du petit modèle, tolérance zéro, échec
    fermé : indisponibilité, délai ou sortie non conforme = `verification_indisponible`). Un verdict « non soutenue » est revérifié
    UNE fois avec les mêmes entrées (`second_avis_fondement`, propre plafond de temps) : retrait `sources_insuffisantes` seulement si
    le second verdict est aussi « non soutenue » ou si le second appel échoue. `web` n'est soumise qu'aux contrôles déterministes.
    `mixte` sans aucune Source de cours mais avec au moins une Source web (le cours ne traite pas la question, la Réponse le dit
    et répond par le web) est traitée comme `web` : contrôles déterministes seulement, trace `mixte_sans_cours`. `cours` sans
    Source de cours, ou `mixte` sans aucune Source : retrait `sources_insuffisantes`. Le contrôle du fondement reçoit la
    `question` de recherche (réécrite, jamais l'historique ni le résumé). Aucun texte n'est journalisé.

    `parties` (story 9.2, complément admis) : les contrôles déterministes portent toujours sur `brut` entier ; la présence d'une
    Source, la longueur et le fondement sur la seule partie cours, quelle que soit la décision. Partie cours vide : la Réponse
    passe s'il y a un complément (aucun appel du fondement), sinon `sources_insuffisantes`. `texte_normalise` (interrupteur
    allumé) : les contrôles déterministes portent aussi sur le texte à écrire, car le retrait d'un marqueur ou d'un numéro peut
    reformer une adresse, le canari ou une suite recopiée."""
    reglages = ports.parametres
    verdicts = ports.controle.deterministes(brut, production, passages, resultats_web)
    if texte_normalise and verdicts.motif is None and production.texte != brut:
        verdicts = ports.controle.deterministes(production.texte, production, passages, resultats_web)
    _tracer(traceur, "controles_deterministes", verdicts)
    if verdicts.motif is not None:
        _tracer(traceur, "motif_retrait", verdicts.motif)
        return verdicts.motif
    if parties is None:
        if decision not in ("cours", "mixte"):
            return None
    elif not parties.cours:
        if parties.complement:
            return None
        _tracer(traceur, "motif_retrait", MOTIF_SOURCES)
        return MOTIF_SOURCES
    # `apres_refus` (reprise) : seul un verdict de fondement favorable valide la nouvelle Réponse, donc pas d'exception ici.
    if not production.sources and decision == "mixte" and production.sources_web and not apres_refus:
        # Le cours ne traite pas la question : la Réponse le dit et répond par le web, comme une décision `web`.
        _tracer(traceur, "mixte_sans_cours", True)
        return None
    if not production.sources:  # une affirmation « issue des cours » sans Extrait n'est pas admise
        _tracer(traceur, "motif_retrait", MOTIF_SOURCES)
        return MOTIF_SOURCES
    texte_juge = _texte_juge(production, parties)
    if len(texte_juge) > PLAFOND_REPONSE:  # jamais jugée sur un texte tronqué : motif distinct d'une panne du contrôle
        _tracer(traceur, "motif_retrait", MOTIF_TROP_LONGUE)
        return MOTIF_TROP_LONGUE
    extraits = _extraits_cites(production, passages, ports.garde_fous.fondement_perimetre, reglages.plafond_passage)
    try:
        soutenue, marqueurs = await _verifier_fondement(ports, texte_juge, extraits, images, question)
    except (TimeoutError, FondementIndisponible):
        journal.warning("Contrôle du fondement indisponible")
        _tracer(traceur, "motif_retrait", MOTIF_INDISPONIBLE)
        return MOTIF_INDISPONIBLE
    except Exception as exc:  # contrôleur défaillant : jamais d'échec ouvert
        journal.warning("Contrôle du fondement en échec : %s", type(exc).__name__)
        _tracer(traceur, "motif_retrait", MOTIF_INDISPONIBLE)
        return MOTIF_INDISPONIBLE
    if not soutenue and reglages.second_avis_fondement:
        # Second avis (le petit modèle n'est pas stable sur une entrée identique) : UNE revérification avec exactement les mêmes
        # entrées et son propre plafond de temps ; retrait seulement si elle dit aussi « non soutenue ». Son échec (délai, sortie
        # non conforme, panne) est fermé : le premier verdict « non soutenue » est conservé.
        try:
            second = await _verifier_fondement(ports, texte_juge, extraits, images, question)
        except Exception as exc:  # CancelledError n'est pas interceptée
            journal.warning("Second avis du contrôle du fondement indisponible : %s", type(exc).__name__)
            _tracer(traceur, "second_avis_fondement", "indisponible")
        else:
            _tracer(traceur, "second_avis_fondement", second)
            soutenue, marqueurs = (True, ()) if second[0] else second
            journal.info("Second avis du contrôle du fondement : %s", "retrait annulé" if soutenue else "retrait confirmé")
    _tracer(traceur, "verdict_fondement", (soutenue, marqueurs))
    if not soutenue:
        _tracer(traceur, "motif_retrait", MOTIF_SOURCES)
        return MOTIF_SOURCES
    return None


async def _verifier_fondement(
    ports: PortsPipeline, texte: str, extraits: Sequence[ExtraitCite], images: Sequence[ImagePage] = (), question: str = ""
) -> tuple[bool, tuple[int, ...]]:
    """UN avis du contrôle du fondement, sous son propre plafond `2 x delai_fondement + marge_fondement` : `(soutenue,
    marqueurs non soutenus)`. Lève `TimeoutError`, `FondementIndisponible` ou l'exception du contrôleur (traitées par l'appelant).
    Vision au moment de la réponse : exactement les images jointes à la génération (mêmes numéros) ; aucune image, appel
    identique à celui d'avant. `question` : la question de recherche, transmise à chaque appel (nouvel essai compris)."""
    reglages = ports.parametres
    async with asyncio.timeout(2 * reglages.delai_fondement + reglages.marge_fondement):
        if images:
            try:
                verdict = await ports.verificateur_fondement.verifier(texte, extraits, tuple(images), question=question)
            except FondementIndisponible:
                # Contrôle impossible avec images (image refusée, sortie non conforme) : UN nouvel essai sans image, dans le
                # même plafond ; s'il échoue aussi, échec fermé comme avant.
                journal.warning("Contrôle du fondement impossible avec images : nouvel essai sans image")
                verdict = await ports.verificateur_fondement.verifier(texte, extraits, question=question)
        else:
            verdict = await ports.verificateur_fondement.verifier(texte, extraits, question=question)
    return verdict.soutenue is True, tuple(verdict.marqueurs_non_soutenus)


class PipelineReel:
    """Implémentation du port `PipelineReponse` : `executer` du module, `fin` complété par le `message_id`. `traceur` (story 7.3,
    facultatif) est transmis tel quel à `executer` : c'est ainsi que l'évaluation rejoue EXACTEMENT le code du flux SSE."""

    def __init__(self, ports: PortsPipeline, traceur: object | None = None) -> None:
        self._ports = ports
        self._traceur = traceur  # story 7.3 : `TraceEtapes` de l'évaluation ; `None` (production) : aucun effet

    async def classer(
        self,
        question: str,
        contexte: ContexteSession,
        *,
        avec_couverture: bool = True,
        enonce: str | None = None,
        quiz: str | None = None,
    ) -> Classification:
        return await classer(
            question, contexte, self._ports, self._traceur, avec_couverture=avec_couverture, enonce=enonce, quiz=quiz
        )

    async def executer(self, demande: DemandeReponse) -> AsyncIterator[EvenementSSE]:
        async for evenement in executer(
            demande.question,
            demande.contexte,
            self._ports,
            self._traceur,
            question_autonome=demande.question_autonome,
            sujet_sensible=demande.sujet_sensible,
            avec_analyse=True,
            intention=demande.intention,
            propre_a_la_classe=demande.propre_a_la_classe,
            besoin_web=demande.besoin_web,
            enonce=demande.enonce,
            quiz=demande.quiz,
        ):
            if evenement.nom == "fin":
                evenement = _evenement(
                    "fin",
                    charge(
                        FinEvenement(message_id=demande.message_assistant_id, **evenement.donnees),
                        exclude_none=False,
                    ),
                )
            elif evenement.nom == "retrait":
                evenement = EvenementSSE(
                    "retrait",
                    charge(RetraitEvenement(message_id=demande.message_assistant_id, **evenement.donnees)),
                    evenement.interne,
                )
            yield evenement
