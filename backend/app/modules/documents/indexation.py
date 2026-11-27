"""Tâche d'indexation en arrière-plan : texte natif et vision d'un PDF -> passages vectorisés (stories 2.3, 2.5a).

Aucun SQL ici : chaque écriture passe par une fonction de `documents.service`, seul écrivain d'`indexation`
et de `passages`. Déroulement d'un Document :

1. Prise conditionnelle `en_attente` -> `en_cours` (tentative + 1). Une seule indexation `en_cours` en base
   (index unique partiel) : une prise perdante laisse son Document `en_attente`, et le gagnant enchaîne la file.
2. Lecture du fichier (`FileStorage`), ouverture (`DocumentParser`), `nb_pages` enregistré, plafond de pages.
3. Page par page : texte natif découpé sans jamais traverser une page ; page rendue en WebP (`PageRenderer`,
   une page en mémoire à la fois) et déposée sous `documents/<id>/pages/<n>` (écrasement) ; description par la
   vision (`LLMClient`) en passage `visuel` (seul passage d'une page sans texte natif) ; classification de CHAQUE
   passage avant insertion (échec fermé : sortie non conforme = quarantaine, petit modèle indisponible =
   `echec`) ; vectorisation (`Embedder`) par lots bornés ; passages, `pages_traitees`, taille des images et
   `contenu_suspect` écrits dans UNE transaction (verrou `FOR SHARE`, tentative courante).
4. Fin en UNE transaction (`termine`, suppression des passages des autres tentatives, `contenu_suspect`
   recalculé) puis, au mieux, suppression des images au-delà du nombre de pages ; ou `echec` avec un code
   (passages de la tentative supprimés dans la même transaction). Le fichier original n'est jamais supprimé. Crédit du
   fournisseur d'IA épuisé (vision, classification ou embeddings, aucun nouvel essai) : code `IA_CREDIT_EPUISE`.
5. Après `termine` (couverture par le cours, 2026-11-24) : UN appel du petit modèle sur le début du Document (texte natif et
   descriptions de la vision des premières pages, plafonné) produit titre, résumé et mots-clés (`service.generer_metadonnees`,
   prompt `metadonnees_document_v1`), recalculés à chaque réindexation. Tâche de fond au mieux, HORS du créneau d'indexation (le
   Document suivant n'attend pas) ; suivie par Document : `arreter_document` (suppression) et `arreter` l'annulent sans l'attendre
   longuement. Échec ou sortie non conforme : métadonnées nulles, l'indexation reste réussie, avertissement sans texte.

Un battement est écrit toutes les 30 s. Une tentative dépassée (reprise, suppression) ne peut plus rien
écrire : la tâche s'arrête sans autre écriture. Aucun texte de document, nom de fichier ni clé dans les journaux.
"""

import asyncio
import contextlib
import io
import logging
import math
import time
import uuid
from collections.abc import Callable

from psycopg import Error as ErreurPostgres
from psycopg_pool import AsyncConnectionPool

from app.core.config import Settings
from app.modules.documents import decoupage, repository, service
from app.modules.documents.service import chemin_original
from app.ports.document_parser import DocumentParser, FichierIllisible
from app.ports.embedder import Embedder, EmbedderQuotaEpuise, ErreurEmbedder
from app.ports.file_storage import FileStorage, ObjetIntrouvable, StockageIndisponible
from app.ports.llm_client import ErreurLLM, LLMClient, LLMQuotaEpuise, SortieNonConforme
from app.ports.page_renderer import ErreurRendu, PageRenderer

journal = logging.getLogger("app.indexation")

LONGUEUR_MAX_MESSAGE = 200
DELAI_ARRET_SECONDES = 30.0  # attente maximale de l'arrêt de la tâche d'un Document supprimé
TYPE_MIME_IMAGE = "image/webp"
MARGE_METADONNEES_SECONDES = 4.0  # au-delà des deux essais du petit modèle (Retry-After borné compris)


def chemin_page(document_id: uuid.UUID, numero: int) -> str:
    """Image de la page `numero` : bucket privé, jamais d'URL publique ni signée."""
    return f"documents/{document_id}/pages/{numero}"

AUCUN_TEXTE = "AUCUN_TEXTE"
FICHIER_ILLISIBLE = "FICHIER_ILLISIBLE"
NOMBRE_PAGES_EXCEDE = "NOMBRE_PAGES_EXCEDE"
FOURNISSEUR_IA_INDISPONIBLE = "FOURNISSEUR_IA_INDISPONIBLE"
IA_CREDIT_EPUISE = "IA_CREDIT_EPUISE"  # crédit du fournisseur épuisé (vision, classification, embeddings) : recharger puis relancer
VISION_INDISPONIBLE = "VISION_INDISPONIBLE"
INDEXATION_DELAI_DEPASSE = "INDEXATION_DELAI_DEPASSE"
ERREUR_INTERNE = "ERREUR_INTERNE"
STOCKAGE_INDISPONIBLE = "STOCKAGE_INDISPONIBLE"


class _EchecIndexation(Exception):
    """Échec à code connu : le Document passe en `echec` avec ce code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _Abandon(Exception):
    """La tentative n'est plus la courante (reprise, suppression) : arrêt sans autre écriture."""


def _message_sur(exc: BaseException) -> str:
    """Message d'exception tronqué, sans valeur de base de données (le détail SQL peut citer des lignes)."""
    if isinstance(exc, ErreurPostgres):
        return f"{type(exc).__name__} (SQLSTATE {exc.sqlstate})"
    return f"{type(exc).__name__}: {str(exc)[:LONGUEUR_MAX_MESSAGE]}"


class Indexeur:
    """Pilote l'indexation d'une instance du backend : tâche de file, battement, reprise, balayage.

    `horloge` (monotone, en secondes) sert à mesurer le délai maximal ; les tests y injectent une horloge
    pilotable. `declencher()`, `reprendre()` et `balayer()` sont aussi appelables directement par les tests.
    """

    def __init__(
        self,
        pool: AsyncConnectionPool,
        stockage: FileStorage,
        parseur: DocumentParser,
        embedder: Embedder,
        llm: LLMClient,
        rendeur: PageRenderer,
        reglages: Settings,
        horloge: Callable[[], float] = time.monotonic,
        delai_arret_secondes: float = DELAI_ARRET_SECONDES,
    ) -> None:
        self._pool = pool
        self._stockage = stockage
        self._parseur = parseur
        self._embedder = embedder
        self._llm = llm
        self._rendeur = rendeur
        self._r = reglages
        self._horloge = horloge
        self._delai_arret = delai_arret_secondes
        # Document -> (signal d'abandon, tâche terminée) de la tâche d'indexation de CE processus.
        self._courantes: dict[uuid.UUID, tuple[asyncio.Event, asyncio.Event]] = {}
        self._suppressions: set[uuid.UUID] = set()  # suppressions en cours d'achèvement dans ce processus
        self._tache: asyncio.Task | None = None
        self._balayage: asyncio.Task | None = None
        self._metadonnees: dict[uuid.UUID, asyncio.Task] = {}  # Document -> génération des métadonnées en cours (tâche de fond)

    # ------------------------------------------------------------------ cycle de vie

    @property
    def actif(self) -> bool:
        return self._r.indexation_automatique

    def demarrer(self) -> None:
        """Au démarrage de l'application : reprise immédiate puis balayage périodique."""
        if self.actif and self._balayage is None:
            self._balayage = asyncio.create_task(self._boucle_balayage())

    async def arreter(self) -> None:
        """Arrêt propre : balayage et tâche en cours sont annulés. Une indexation interrompue reste
        `en_cours` : le balayage d'une instance suivante la reprendra (battement périmé)."""
        taches = [t for t in (self._balayage, self._tache, *self._metadonnees.values()) if t is not None]
        for tache in taches:
            tache.cancel()
        for tache in taches:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await tache
        self._balayage = self._tache = None
        self._metadonnees.clear()

    def declencher(self) -> None:
        """Lance la tâche de file si aucune ne tourne dans ce processus (appelé après le `201` de l'import)."""
        if not self.actif:
            return
        if self._tache is not None and not self._tache.done():
            return
        self._tache = asyncio.create_task(self._file_protegee())

    async def attendre_metadonnees(self) -> None:
        """Attend la fin des générations de métadonnées en cours (utile aux tests)."""
        while self._metadonnees:
            await asyncio.gather(*list(self._metadonnees.values()), return_exceptions=True)

    async def attendre(self) -> None:
        """Attend la fin de la tâche de file en cours (utile aux tests)."""
        if self._tache is not None:
            await asyncio.shield(self._tache)

    # ------------------------------------------------------------------ reprise et balayage

    async def reprendre(self) -> None:
        """Repasse `en_attente` les indexations au battement périmé (Documents non `actif` ignorés)."""
        repris, abandonnes = await service.reprendre_indexations_perimees(
            self._pool,
            self._r.indexation_battement_perime_secondes,
            self._r.indexation_tentatives_max,
        )
        for document_id in repris:
            journal.warning(
                "Indexation reprise après battement périmé",
                extra={"document_id": str(document_id)},
            )
        for document_id in abandonnes:
            journal.error(
                "Indexation abandonnée : plafond de reprises atteint",
                extra={"document_id": str(document_id), "code_erreur": ERREUR_INTERNE},
            )

    async def balayer(self) -> None:
        """Un tour de balayage : reprise, puis lancement de la file si des Documents attendent."""
        await self.reprendre()
        if await service.existe_en_attente(self._pool):
            self.declencher()
        await self.reprendre_suppressions()

    # ------------------------------------------------------------------ suppression (story 2.8)

    async def arreter_document(self, document_id: uuid.UUID) -> bool:
        """Demande l'arrêt de la tâche qui indexe ce Document dans ce processus et attend son arrêt (30 s au
        plus, la tâche s'arrêtant entre deux pages). Vrai si aucune tâche ne tourne ou si elle s'est arrêtée. La génération des
        métadonnées de ce Document est annulée sans être attendue (elle n'écrit rien sur un Document non actif)."""
        metadonnees = self._metadonnees.pop(document_id, None)
        if metadonnees is not None:
            metadonnees.cancel()
        courante = self._courantes.get(document_id)
        if courante is None:
            return True
        abandon, terminee = courante
        abandon.set()
        try:
            await asyncio.wait_for(terminee.wait(), self._delai_arret)
        except TimeoutError:
            return False
        return True

    async def achever_suppression(self, document_id: uuid.UUID, rejouer: bool = False) -> bool:
        """Fin d'une suppression (arrêt de la tâche, purge Storage, ligne `documents`) ; `rejouer` rejoue la
        transaction 2 d'abord (reprise). Une seule à la fois par Document dans ce processus."""
        if document_id in self._suppressions:
            return False
        self._suppressions.add(document_id)
        try:
            if rejouer:
                return await service.reprendre_suppression(
                    self._pool, self._stockage, document_id, self.arreter_document
                )
            return await service.achever_suppression(
                self._pool, self._stockage, document_id, self.arreter_document
            )
        finally:
            self._suppressions.discard(document_id)

    async def reprendre_suppressions(self) -> None:
        """Reprend les Documents `suppression_en_cours` (démarrage et balayage) jusqu'au succès."""
        for document_id in await service.documents_en_suppression(self._pool):
            try:
                await self.achever_suppression(document_id, rejouer=True)
            except Exception as exc:  # base indisponible : prochain tour
                journal.warning("Reprise de suppression en échec : %s", _message_sur(exc))

    async def _boucle_balayage(self) -> None:
        while True:
            try:
                await self.balayer()
            except Exception as exc:  # base indisponible, etc. : on réessaie au tour suivant
                journal.warning("Balayage de l'indexation en échec : %s", _message_sur(exc))
            await asyncio.sleep(self._r.indexation_balayage_secondes)

    async def journaliser_version_vector(self) -> None:
        """Journalise la version de `vector` ; un échec de lecture n'est jamais bloquant."""
        try:
            version = await service.version_vector(self._pool)
        except Exception as exc:
            journal.warning("Version de l'extension vector illisible : %s", _message_sur(exc))
            return
        if version is None:
            journal.error("Extension vector absente de la base : indexation impossible")
        else:
            journal.info("Extension vector installée", extra={"version_vector": version})

    # ------------------------------------------------------------------ file

    async def _file_protegee(self) -> None:
        try:
            await self.traiter_file()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # jamais d'exception perdue : le balayage relancera la file
            journal.error("Tâche d'indexation interrompue : %s", _message_sur(exc))

    async def traiter_file(self) -> None:
        """Enchaîne le Document `en_attente` le plus ancien jusqu'à épuisement de la file."""
        while True:
            document_id = await service.prochain_document_en_attente(self._pool)
            if document_id is None:
                return
            try:
                tentative = await service.prendre_indexation(self._pool, document_id)
            except repository.PriseConcurrente:
                # Une autre indexation tourne (autre instance) : elle enchaînera la file.
                journal.info(
                    "Prise perdante, Document laissé en attente",
                    extra={"document_id": str(document_id)},
                )
                return
            if tentative is None:
                continue  # pris ailleurs ou plus actif entre-temps : on regarde le suivant
            await self._traiter(document_id, tentative)

    async def _traiter(self, document_id: uuid.UUID, tentative: int) -> None:
        contexte = {"document_id": str(document_id), "tentative": tentative}
        journal.info("Indexation commencée", extra=contexte)
        debut = time.perf_counter()
        abandon = asyncio.Event()
        terminee = asyncio.Event()
        self._courantes[document_id] = (abandon, terminee)
        battements = asyncio.create_task(self._battre(document_id, tentative, abandon))
        try:
            nb_passages, nb_pages = await self._executer(document_id, tentative, abandon)
            if not await service.terminer_indexation(self._pool, document_id, tentative):
                raise _Abandon
            await self._supprimer_images_en_trop(document_id, nb_pages)
            self._lancer_metadonnees(document_id)  # tâche de fond : le créneau d'indexation est libéré tout de suite
            journal.info(
                "Indexation terminée",
                extra={
                    **contexte,
                    "nb_passages": nb_passages,
                    "duree_ms": round((time.perf_counter() - debut) * 1000, 1),
                },
            )
        except _Abandon:
            journal.warning("Tentative dépassée : arrêt sans autre écriture", extra=contexte)
        except _EchecIndexation as echec:
            await self._arreter(battements)  # plus de battement une fois l'échec décidé
            await self._echouer(document_id, tentative, echec.code)
        except asyncio.CancelledError:
            raise  # arrêt du serveur : l'indexation reste `en_cours`, la reprise s'en charge
        except Exception as exc:
            journal.error("Indexation en erreur interne : %s", _message_sur(exc), extra=contexte)
            await self._arreter(battements)
            await self._echouer(document_id, tentative, ERREUR_INTERNE)
        finally:
            try:
                await self._arreter(battements)
            finally:
                self._courantes.pop(document_id, None)
                terminee.set()

    @staticmethod
    async def _arreter(tache: asyncio.Task) -> None:
        tache.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await tache

    async def _echouer(self, document_id: uuid.UUID, tentative: int, code: str) -> None:
        contexte = {"document_id": str(document_id), "tentative": tentative, "code_erreur": code}
        try:
            ecrit = await service.echouer_indexation(self._pool, document_id, tentative, code)
        except Exception as exc:
            # Base muette : l'indexation reste `en_cours`, le battement se périme et la reprise la relance.
            journal.error("Passage à `echec` impossible : %s", _message_sur(exc), extra=contexte)
            return
        if ecrit:
            journal.warning("Indexation en échec", extra=contexte)
        else:
            journal.warning("Tentative dépassée : échec non écrit", extra=contexte)

    async def _battre(self, document_id: uuid.UUID, tentative: int, abandon: asyncio.Event) -> None:
        while True:
            await asyncio.sleep(self._r.indexation_battement_secondes)
            try:
                if not await service.battre(self._pool, document_id, tentative):
                    abandon.set()
                    return
            except Exception as exc:  # incident passager : le prochain battement réessaie
                journal.warning("Battement en échec : %s", _message_sur(exc))

    # ------------------------------------------------------------------ pipeline

    def _delai_maximal(self, nb_pages: int) -> float:
        return (
            self._r.indexation_delai_base_secondes
            + self._r.indexation_delai_par_page_secondes * nb_pages
        )

    async def _executer(
        self, document_id: uuid.UUID, tentative: int, abandon: asyncio.Event
    ) -> tuple[int, int]:
        """Exécute le pipeline sous un délai TOTAL réel (`asyncio.timeout`) : un appel qui ne rend jamais la
        main (lecture, ouverture, extraction, vectorisation) ne garde pas l'unique créneau `en_cours`.

        Le délai de départ est celui de base ; il est recalculé (base + par page) dès que le nombre de pages
        est connu. Au dépassement : `INDEXATION_DELAI_DEPASSE`. Un appel bloquant dans un fil (pypdf) ne peut
        pas être interrompu : l'attente est abandonnée, le fil finit seul.
        """
        limite = asyncio.timeout(self._r.indexation_delai_base_secondes)
        debut_boucle = asyncio.get_running_loop().time()
        try:
            async with limite:
                return await self._pipeline(document_id, tentative, abandon, limite, debut_boucle)
        except TimeoutError:
            if limite.expired():
                raise _EchecIndexation(INDEXATION_DELAI_DEPASSE) from None
            raise

    async def _lire_fichier(self, document_id: uuid.UUID) -> bytes:
        """Lit le fichier : un seul nouvel essai si Storage est indisponible, puis `STOCKAGE_INDISPONIBLE` ;
        objet absent : `FICHIER_ILLISIBLE`."""
        for essai in (1, 2):
            try:
                return await self._stockage.telecharger(
                    chemin_original(document_id), self._r.taille_max_fichier_octets
                )
            except ObjetIntrouvable:
                raise _EchecIndexation(FICHIER_ILLISIBLE) from None
            except StockageIndisponible:
                if essai == 2:
                    raise _EchecIndexation(STOCKAGE_INDISPONIBLE) from None
        raise AssertionError("inatteignable")  # pragma: no cover

    async def _pipeline(
        self,
        document_id: uuid.UUID,
        tentative: int,
        abandon: asyncio.Event,
        limite: "asyncio.Timeout",
        debut_boucle: float,
    ) -> tuple[int, int]:
        """Lit, extrait, rend, décrit, classe, vectorise et écrit ; renvoie (passages écrits, nombre de pages)."""
        debut = self._horloge()
        delai = self._r.indexation_delai_base_secondes  # affiné quand le nombre de pages est connu

        def controler() -> None:
            if abandon.is_set():
                raise _Abandon
            if self._horloge() - debut > delai:
                raise _EchecIndexation(INDEXATION_DELAI_DEPASSE)

        contenu = await self._lire_fichier(document_id)
        controler()
        try:
            ouvert = await asyncio.to_thread(self._parseur.ouvrir, contenu)
        except FichierIllisible:
            raise _EchecIndexation(FICHIER_ILLISIBLE) from None
        nb_pages = ouvert.nombre_pages
        delai = self._delai_maximal(nb_pages)
        limite.reschedule(debut_boucle + delai)
        if not await service.enregistrer_nb_pages(self._pool, document_id, tentative, nb_pages):
            raise _Abandon
        if nb_pages > self._r.indexation_pages_max:
            raise _EchecIndexation(NOMBRE_PAGES_EXCEDE)  # avant toute vectorisation

        try:
            rendu = await asyncio.to_thread(self._rendeur.ouvrir, contenu)
        except ErreurRendu:
            raise _EchecIndexation(FICHIER_ILLISIBLE) from None
        ecrits = 0
        en_vol: list[asyncio.Future] = []  # fils de rendu lancés : jamais de fermeture pdfium pendant l'un d'eux
        try:
            for numero in range(1, nb_pages + 1):
                controler()
                try:
                    brut = await asyncio.to_thread(ouvert.texte_page, numero)
                except FichierIllisible:
                    raise _EchecIndexation(FICHIER_ILLISIBLE) from None
                # NUL et substituts isolés : refusés par Postgres. Page sans texte natif : le seul passage
                # de la page sera sa description par la vision.
                texte = decoupage.assainir(brut).strip()
                candidats = [
                    (passage, "texte")
                    for passage in decoupage.decouper(
                        texte,
                        self._r.passage_taille_jetons,
                        self._r.passage_recouvrement_jetons,
                        self._r.passage_longueur_max_caracteres,
                    )
                ]
                # Une page à la fois en mémoire : l'image est libérée avant la page suivante.
                controler()  # ni rendu, ni dépôt, ni appel payant après suppression ou dépassement
                image = await self._rendre_page(rendu, numero, en_vol)
                controler()
                await self._deposer_image(document_id, numero, image)
                controler()
                description = await self._decrire(image)
                controler()
                if description:
                    candidats.append((description, "visuel"))
                ecrits += await self._ecrire_page(
                    document_id, tentative, numero, candidats, len(image), controler
                )
        finally:
            # pdfium n'est pas thread-safe : sur délai total ou annulation pendant `rendre_page` (fil que rien
            # n'interrompt), on attend la fin du fil AVANT de fermer le document.
            en_attente = [f for f in en_vol if not f.done()]
            if en_attente:
                await asyncio.shield(asyncio.wait(en_attente))
            rendu.fermer()
        if ecrits == 0:
            raise _EchecIndexation(AUCUN_TEXTE)  # aucune page n'a produit ni texte ni description
        return ecrits, nb_pages

    async def _rendre_page(self, rendu, numero: int, en_vol: list) -> bytes:
        """Rend la page dans un fil protégé de l'annulation (`shield`) : le fil continue jusqu'à sa fin, et
        l'appelant l'attend avant de fermer le document (voir `_pipeline`)."""
        tache = asyncio.ensure_future(asyncio.to_thread(rendu.rendre_page, numero))
        tache.add_done_callback(lambda t: t.cancelled() or t.exception())  # exception relue : jamais « non récupérée »
        en_vol.append(tache)
        try:
            return await asyncio.shield(tache)
        except ErreurRendu:
            raise _EchecIndexation(FICHIER_ILLISIBLE) from None

    async def _deposer_image(self, document_id: uuid.UUID, numero: int, image: bytes) -> None:
        """Dépose l'image (écrasement du même chemin) ; un seul nouvel essai si Storage est indisponible."""
        for essai in (1, 2):
            try:
                await self._stockage.deposer(
                    chemin_page(document_id, numero),
                    io.BytesIO(image),
                    len(image),
                    TYPE_MIME_IMAGE,
                    ecraser=True,
                )
                return
            except StockageIndisponible:
                if essai == 2:
                    raise _EchecIndexation(STOCKAGE_INDISPONIBLE) from None

    async def _decrire(self, image: bytes) -> str:
        """Description de la page par la vision ; indisponibilité ou sortie non conforme après le nouvel essai
        (déjà joué par l'adaptateur) : `VISION_INDISPONIBLE`, tout le Document échoue."""
        try:
            description = await self._llm.decrire_page(image)
        except LLMQuotaEpuise:  # crédit épuisé (aucun nouvel essai) : code dédié, message d'administration clair
            raise _EchecIndexation(IA_CREDIT_EPUISE) from None
        except ErreurLLM:  # LLMIndisponible ou SortieNonConforme
            raise _EchecIndexation(VISION_INDISPONIBLE) from None
        return decoupage.assainir(description)[: self._r.llm_description_max_caracteres].strip()

    async def _est_suspect(self, texte: str) -> bool:
        """Classe un passage avant insertion. Échec fermé : tout ce qui n'est pas `ok` (dont une sortie non
        conforme) met le passage en quarantaine ; un petit modèle indisponible fait échouer le Document, jamais
        d'insertion d'un passage non classé."""
        try:
            return await self._llm.classifier(texte) != "ok"
        except SortieNonConforme:
            return True
        except LLMQuotaEpuise:
            raise _EchecIndexation(IA_CREDIT_EPUISE) from None
        except ErreurLLM:
            raise _EchecIndexation(FOURNISSEUR_IA_INDISPONIBLE) from None

    def _lancer_metadonnees(self, document_id: uuid.UUID) -> None:
        """Lance (au mieux) la génération des métadonnées en tâche de fond, suivie par Document ; une génération précédente du même
        Document est annulée (l'écriture est de toute façon gardée par la tentative d'indexation)."""
        precedente = self._metadonnees.pop(document_id, None)
        if precedente is not None:
            precedente.cancel()
        tache = asyncio.create_task(self._generer_metadonnees(document_id))
        self._metadonnees[document_id] = tache

        def _fin(t: asyncio.Task) -> None:
            if self._metadonnees.get(document_id) is t:
                del self._metadonnees[document_id]

        tache.add_done_callback(_fin)

    async def _generer_metadonnees(self, document_id: uuid.UUID) -> None:
        """Après `termine` : métadonnées générées (titre, résumé, mots-clés). Au mieux, jamais bloquant : plafond = pire cas de
        l'adaptateur (deux essais du petit modèle) + marge ; toute erreur laisse les métadonnées nulles."""
        try:
            await service.generer_metadonnees(
                self._pool, self._llm, document_id, 2 * self._r.llm_delai_petit_secondes + MARGE_METADONNEES_SECONDES
            )
        except Exception as exc:  # jamais d'échec de l'indexation pour des métadonnées (CancelledError propagée)
            journal.warning("Métadonnées du document non générées : %s", type(exc).__name__, extra={"document_id": str(document_id)})

    async def _supprimer_images_en_trop(self, document_id: uuid.UUID, nb_pages: int) -> None:
        """Après `termine` : supprime les images des pages au-delà du nombre de pages actuel (document plus
        court qu'à l'indexation précédente). Au mieux : un échec de Storage est journalisé, jamais bloquant."""
        prefixe = f"documents/{document_id}/pages"
        try:
            for chemin in await self._stockage.lister(prefixe):
                numero = chemin.rsplit("/", 1)[-1]
                if numero.isdigit() and int(numero) > nb_pages:
                    await self._stockage.supprimer(chemin)
        except Exception as exc:
            journal.warning(
                "Nettoyage des images de pages impossible : %s",
                type(exc).__name__,
                extra={"document_id": str(document_id)},
            )

    async def _ecrire_page(
        self,
        document_id: uuid.UUID,
        tentative: int,
        numero: int,
        candidats: list[tuple[str, str]],
        taille_image: int,
        controler: Callable[[], None],
    ) -> int:
        """Classe chaque passage (texte, modalité), les vectorise (par lots bornés) puis les écrit AVEC
        l'incrément de `pages_traitees`, la taille de l'image et le signalement, dans une seule transaction.
        Une page sans aucun passage compte comme traitée."""
        suspects: list[bool] = []
        for texte, _ in candidats:
            controler()
            suspects.append(await self._est_suspect(texte))
        passages = [texte for texte, _ in candidats]
        vecteurs: list[list[float]] = []
        taille_lot = self._r.embedding_lot_taille
        for debut in range(0, len(passages), taille_lot):
            lot = passages[debut : debut + taille_lot]
            controler()
            try:
                recus = await self._embedder.vectoriser(lot)
            except EmbedderQuotaEpuise:
                raise _EchecIndexation(IA_CREDIT_EPUISE) from None
            except ErreurEmbedder:
                raise _EchecIndexation(FOURNISSEUR_IA_INDISPONIBLE) from None
            controler()
            if (
                len(recus) != len(lot)
                or any(len(v) != self._embedder.dimension for v in recus)
                or not all(math.isfinite(x) for v in recus for x in v)
            ):
                # Réponse de forme inattendue, NaN ou infini : faute du fournisseur, pas erreur interne.
                raise _EchecIndexation(FOURNISSEUR_IA_INDISPONIBLE)
            vecteurs.extend(recus)
        controler()
        ecrit = await service.ecrire_passages(
            self._pool,
            document_id,
            tentative,
            self._embedder.modele,
            self._embedder.dimension,
            [
                (numero, texte, vecteur, modalite, suspect)
                for (texte, modalite), vecteur, suspect in zip(candidats, vecteurs, suspects)
            ],
            compter_page=True,
            taille_image=taille_image,
        )
        if not ecrit:
            raise _Abandon
        return len(passages)
