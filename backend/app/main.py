"""Fabrique de l'application FastAPI."""

import asyncio
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.adapters.grounding_petit_modele import GroundingPetitModele
from app.adapters.openai_embedder import OpenAIEmbedder
from app.adapters.openai_llm_client import OpenAILLMClient
from app.adapters.redactor_deterministe import RedactorDeterministe
from app.adapters.pgvector.retriever import PgvectorRetriever
from app.adapters.openrouter_reclasseur import OpenRouterReclasseur
from app.adapters.reranker_petit_modele import RerankerPetitModele
from app.adapters.pypdf_parser import PypdfParser
from app.adapters.pypdfium_renderer import PypdfiumRenderer
from app.adapters.supabase_auth import SupabaseSessionAuth
from app.adapters.supabase_auth_admin import SupabaseAuthAdmin
from app.adapters.supabase_storage import SupabaseFileStorage
from app.adapters.tavily.web_search import TavilyWebSearch
from app.core.config import Settings, charger_configuration
from app.core.contexte import request_id_var
from app.core.deps import creer_pool, env_est_production, refuser_simules_en_production
from app.core.documentation_api import documenter_routes
from app.core.errors import installer_gestionnaires, reponse_erreur
from app.core.guardrails import charger_garde_fous, charger_limite
from app.core.jeton import VerificateurJeton
from app.core.journalisation import configurer_journaux
from app.core.limite_corps import LimiteCorpsQuestion
from app.modules.admin.router import router as routeur_admin_comptes
from app.modules.auth.router import router as routeur_auth
from app.modules.auth.router import router_admin as routeur_admin
from app.modules.documents import service as documents_service
from app.modules.documents.indexation import Indexeur
from app.modules.guardrails import service as guardrails_service
from app.modules.guardrails.middleware import LimiteIp
from app.modules.chat.pipeline import ParametresPipeline, PipelineReel, PortsPipeline, controle_de_sortie
from app.modules.chat.router import router as routeur_chat
from app.modules.documents.router import router as routeur_documents
from app.modules.sessions import service as sessions_service
from app.modules.sessions.router import router as routeur_sessions
from app.ports.auth_admin import AuthAdmin
from app.ports.document_parser import DocumentParser
from app.ports.embedder import Embedder
from app.ports.file_storage import FileStorage
from app.ports.grounding_checker import GroundingChecker
from app.ports.llm_client import LLMClient
from app.ports.redactor import Redactor
from app.ports.page_renderer import PageRenderer
from app.ports.pipeline_reponse import PipelineReponse
from app.ports.retriever import Retriever
from app.ports.session_auth import SessionAuth
from app.ports.web_search import WebSearch

journal = logging.getLogger("app.requetes")

DUREE_CACHE_SANTE_SECONDS = 300
_REQUEST_ID_VALIDE = re.compile(r"[A-Za-z0-9-]{8,64}")


class MiddlewareRequete:
    """Attribue un request_id, l'ajoute à la réponse, journalise la requête (sans query ni IP)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        entrant = dict(scope["headers"]).get(b"x-request-id", b"").decode("latin-1")
        request_id = entrant if _REQUEST_ID_VALIDE.fullmatch(entrant) else str(uuid.uuid4())
        jeton = request_id_var.set(request_id)
        debut = time.perf_counter()
        statut = 500
        demarree = False

        async def envoyer(message: Message) -> None:
            nonlocal statut, demarree
            if message["type"] == "http.response.start":
                demarree = True
                statut = message["status"]
                en_tetes = [
                    (k, v) for k, v in message.get("headers", []) if k.lower() != b"x-request-id"
                ]
                en_tetes.append((b"x-request-id", request_id.encode()))
                message = {**message, "headers": en_tetes}
            await send(message)

        try:
            await self.app(scope, receive, envoyer)
        except Exception as exc:
            journal.error("Erreur non gérée", exc_info=exc)
            if not demarree:
                statut = 500
                reponse = reponse_erreur(500, "ERREUR_INTERNE", "Erreur interne.")
                reponse.headers["x-request-id"] = request_id
                await reponse(scope, receive, send)
        finally:
            journal.info(
                "requete",
                extra={
                    "methode": scope["method"],
                    "chemin": getattr(scope.get("route"), "path", "inconnue"),
                    "statut": statut,
                    "duree_ms": round((time.perf_counter() - debut) * 1000, 1),
                },
            )
            request_id_var.reset(jeton)


def creer_application(
    settings: Settings,
    pool=None,
    verificateur: VerificateurJeton | None = None,
    session_auth: SessionAuth | None = None,
    file_storage: FileStorage | None = None,
    document_parser: DocumentParser | None = None,
    embedder: Embedder | None = None,
    indexeur: Indexeur | None = None,
    llm_client: LLMClient | None = None,
    page_renderer: PageRenderer | None = None,
    pipeline: PipelineReponse | None = None,
    retriever: Retriever | None = None,
    web_search: WebSearch | None = None,
    redactor: Redactor | None = None,
    grounding_checker: GroundingChecker | None = None,
    auth_admin: AuthAdmin | None = None,
) -> FastAPI:
    """Construit l'application.

    `pool`, `verificateur`, `session_auth`, `file_storage`, `document_parser`, `embedder`, `llm_client`,
    `page_renderer`, `pipeline` (réponses ; par défaut `PipelineReel` : `Embedder`, `Retriever` pgvector et `LLMClient`),
    `retriever`, `web_search` (complément web ; par défaut l'adaptateur de recherche web, clé `TAVILY_API_KEY`), `redactor`
    (par défaut `RedactorDeterministe`), `auth_admin` (révocation des sessions Supabase à la désactivation d'un compte, story 6.3 ;
    par défaut l'adaptateur Supabase Auth Admin, clé de service), `grounding_checker` (contrôle du fondement des citations, story 5.6 ; par défaut
    l'adaptateur du petit modèle sur `llm_client`) et `indexeur` peuvent être injectés (tests) ; un pool injecté n'est pas géré ici. Sans `indexeur` injecté, il est
    construit avec les ports ci-dessus ; `INDEXATION_AUTOMATIQUE=false` le rend inerte (aucune reprise,
    aucun balayage, aucun lancement après l'import) et les tests le pilotent directement.
    """
    refuser_simules_en_production(  # story 7.3 (AR-60) : jamais un adaptateur simulé en production
        env_est_production(settings),
        verificateur=verificateur, session_auth=session_auth, file_storage=file_storage, document_parser=document_parser,
        embedder=embedder, llm_client=llm_client, page_renderer=page_renderer, pipeline=pipeline, retriever=retriever,
        web_search=web_search, redactor=redactor, grounding_checker=grounding_checker, auth_admin=auth_admin, indexeur=indexeur,
    )
    garde_fous = charger_garde_fous()  # ValueError (message de configuration) si invalide : le serveur ne démarre pas
    pool_possede = pool is None
    session_possedee = session_auth is None
    if pool_possede:
        pool = creer_pool(settings.database_url)

    async def balayer_generations() -> None:
        """Au démarrage puis périodiquement : reclasse les messages `en_generation` orphelins en `erreur`."""
        delai = settings.generation_orpheline_secondes  # même délai que le reclassement d'une Session (délai max + marge)
        while True:
            try:
                n = await sessions_service.reclasser_generations_orphelines(pool, delai)
                if n:
                    journal.warning("Messages en génération reclassés en erreur : %d", n)
            except Exception as exc:  # jamais d'arrêt du balayage ; aucune donnée dans le journal
                journal.error("Balayage des générations en échec : %s", type(exc).__name__)
            await asyncio.sleep(settings.balayage_generations_secondes)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if pool_possede:
            # wait=False : un démarrage à froid ne doit pas échouer si la base tarde.
            await pool.open(wait=False)
        journal.info("Garde-fous : configuration chargée (version %s)", garde_fous.version)
        app.state.indexeur.demarrer()  # reprise puis balayage ; inerte si l'indexation automatique est coupée
        # Version de `vector` journalisée dans tous les cas, sans bloquer le démarrage (échec toléré).
        tache_version = asyncio.create_task(app.state.indexeur.journaliser_version_vector())
        # Story 5.10 : lecture de `cron.job` (avertissement si la purge n'est pas planifiée), sans bloquer le démarrage.
        tache_purge = asyncio.create_task(guardrails_service.verifier_planification_purge(pool))
        tache_generations = None
        if settings.indexation_automatique:  # tâches de fond ; les tests appellent le balayage directement
            tache_generations = asyncio.create_task(balayer_generations())
        try:
            yield
        finally:
            if tache_generations is not None:
                tache_generations.cancel()
                await asyncio.gather(tache_generations, return_exceptions=True)
            tache_version.cancel()
            tache_purge.cancel()
            await asyncio.gather(tache_version, tache_purge, return_exceptions=True)
            await app.state.indexeur.arreter()
            if embedder_cree is not None:
                await embedder_cree.fermer()  # client httpx partagé
            if llm_cree is not None:
                await llm_cree.fermer()  # client httpx partagé
            if web_cree is not None:
                await web_cree.fermer()  # client httpx partagé
            if reclasseur_cree is not None:
                await reclasseur_cree.fermer()  # client httpx partagé
            if pool_possede:
                await pool.close()
            if session_possedee:
                await app.state.session_auth.fermer()  # client httpx partagé
            if auth_admin_cree is not None:
                await auth_admin_cree.fermer()  # client httpx partagé
            if stockage_cree is not None:
                await stockage_cree.fermer()  # client httpx partagé

    app = FastAPI(
        title="Ragsco API",
        debug=False,  # Le mode debug de Starlette renvoie les traces d'appel au client.
        lifespan=lifespan,
        docs_url=None if settings.est_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.est_production else "/openapi.json",
    )
    app.state.settings = settings
    app.state.pool = pool
    app.state.verificateur = verificateur or VerificateurJeton(
        settings.supabase_url, settings.jwks_ttl_secondes
    )
    app.state.session_auth = session_auth or SupabaseSessionAuth(
        settings.supabase_url, settings.supabase_service_key
    )
    auth_admin_cree = None
    if auth_admin is None:
        auth_admin_cree = auth_admin = SupabaseAuthAdmin(settings.supabase_url, settings.supabase_service_key)
    app.state.auth_admin = auth_admin
    stockage_cree = None
    if file_storage is None:
        stockage_cree = file_storage = SupabaseFileStorage(
            settings.supabase_url, settings.supabase_service_key, settings.bucket_documents
        )
    app.state.file_storage = file_storage
    embedder_cree = None
    if embedder is None and (indexeur is None or pipeline is None):
        embedder_cree = embedder = OpenAIEmbedder(
            settings.embedding_cle_api,
            settings.embedding_modele,
            settings.embedding_dimension,
            settings.embedding_url_effective,
            settings.embedding_delai_secondes,
        )
    llm_cree = None
    if llm_client is None and (indexeur is None or pipeline is None):
        llm_cree = llm_client = OpenAILLMClient(
            settings.llm_cle_api,
            settings.modele_vision,
            settings.modele_petit,
            settings.llm_url_effective,
            settings.llm_delai_vision_secondes,
            settings.llm_delai_petit_secondes,
            settings.llm_description_max_caracteres,
            modele_principal=settings.modele_principal,
            delai_inactivite_flux=settings.llm_delai_inactivite_flux_secondes,
            delai_outils=settings.agent_delai_max_secondes,
        )
        llm_client.temperature_petit = settings.llm_temperature_petit
    web_cree = None
    if web_search is None and pipeline is None:
        web_cree = web_search = TavilyWebSearch(
            settings.tavily_api_key,
            settings.tavily_url_base,
            settings.web_delai_secondes,
            settings.web_extrait_plafond_caracteres,
        )
    # Reranker croisé entre la recherche et la notation : actif par défaut (`mongodb/rerank-2.5-lite`, payant) dès qu'une clé OpenRouter est présente
    # (`reranker_actif`) ; `RERANKER_MODELE=aucun` le désactive (vide = défaut, comme toute variable). Modèle renseigné sans clé : avertissement, aucun reranker.
    reclasseur_cree = None
    if pipeline is None and settings.reranker_modele.strip() and not settings.reranker_actif:
        journal.warning("Reranker croisé désactivé : OPENROUTER_API_KEY absente")
    if pipeline is None and settings.reranker_actif:
        reclasseur_cree = OpenRouterReclasseur(
            settings.openrouter_api_key,
            settings.reranker_modele.strip(),
            settings.reranker_url_base,
            settings.reranker_delai_secondes,
        )
    app.state.llm_client = llm_client  # résumé glissant (story 4.3) : petit modèle ; absent, aucun résumé n'est produit
    app.state.indexeur = indexeur or Indexeur(
        pool,
        file_storage,
        document_parser or PypdfParser(),
        embedder,
        llm_client,
        page_renderer
        or PypdfiumRenderer(settings.page_image_grand_cote_px, settings.page_image_qualite_webp),
        settings,
    )
    app.state.retriever = retriever or PgvectorRetriever(
        pool,
        settings.embedding_modele,
        settings.recherche_candidats,
        settings.rrf_constante,
        settings.hnsw_ef_search_repli,
        int(settings.recherche_delai_secondes * 900),  # statement_timeout : 90 % du délai de recherche
    )
    app.state.pipeline = pipeline or PipelineReel(
        PortsPipeline(
            embedder,
            app.state.retriever,
            llm_client,
            ParametresPipeline.depuis(settings),
            RerankerPetitModele(llm_client, settings.notation_passage_plafond_caracteres, settings.tuteur_complement),
            web_search,
            redactor or RedactorDeterministe(),
            garde_fous,
            fondement=grounding_checker or GroundingPetitModele(llm_client),
            secrets=settings.secrets_a_proteger,
            # Story 5.9 : `source_ecartee` (sans texte) à chaque passage ou résultat web écarté ; résolu à l'appel (remplaçable en test).
            journaliser_ecart=lambda: guardrails_service.journaliser(pool, "source_ecartee"),
            # Vision au moment de la réponse : image WebP d'une page (port `FileStorage`, 2 Mo au plus), refusée si un passage de
            # la page est en quarantaine ou si le Document n'est pas actif.
            lire_image=lambda document_id, page: documents_service.lire_image_pour_reponse(pool, file_storage, document_id, page),
            # Refus des questions hors cadre : noms des matières (cache de 5 minutes) injectés dans le prompt de classification.
            lister_matieres=documents_service.NomsMatieresEnCache(pool),
            # Couverture par le cours : titres des Documents actifs (titre généré, sinon nom du fichier ; même cache) dans ce prompt.
            lister_documents=documents_service.TitresDocumentsEnCache(pool),
            # Requête web contextualisée (`mixte`) : mots-clés générés des Documents actifs (même cache), repli sur la matière.
            lire_mots_cles=documents_service.MotsClesDocumentsEnCache(pool),
            reclasseur=reclasseur_cree,
            tuteur_complement=settings.tuteur_complement,  # story 9.2 : interrupteur du complément hors des cours
            tuteur_exercice=settings.tuteur_exercice,  # story 9.4 : sans effet si le complément est éteint
            exercice_max_tokens=settings.exercice_max_tokens,
            tuteur_agent=settings.tuteur_agent,  # story 9.6 : voie du quiz, sans effet sans le complément et l'exercice
            agent_appels_max=settings.agent_appels_max,
            agent_delai_max=settings.agent_delai_max_secondes,
        )
    )
    # Stories 5.6 et 5.7 : contrôle déterministe de fuite appliqué aux textes `interrompue` / `erreur` par `chat.service`, et fonction
    # d'écriture de l'événement `reponse_retiree` (`None` : `guardrails.service.journaliser` ; remplaçable par un collecteur en mémoire).
    app.state.detecteur_fuite = controle_de_sortie(
        garde_fous, settings.secrets_a_proteger, settings.tuteur_complement, settings.exercice_actif, settings.quiz_actif
    ).fuite
    app.state.journaliser_retrait = None
    app.state.limite_creation_profil = charger_limite("creation_profil_par_ip")
    # Story 5.1 : configuration des garde-fous validée ICI, avant d'accepter la moindre requête (fichier invalide : pas de démarrage).
    app.state.garde_fous = garde_fous
    app.state.sante_ok_jusqua = 0.0
    verrou_sante = asyncio.Lock()

    installer_gestionnaires(app)
    app.add_middleware(LimiteIp)  # story 5.2 : le plus près des routes, après les limites de corps ; avant tout contrôle du jeton
    app.add_middleware(LimiteCorpsQuestion, max_octets=settings.corps_question_max_octets)
    app.add_middleware(MiddlewareRequete)
    # Ajouté en dernier donc au plus près du client : les erreurs portent aussi les en-têtes CORS.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.origines_cors,
        allow_credentials=False,  # Jeton en Authorization: Bearer, jamais par cookie.
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Retry-After"],
    )

    @app.get("/health", responses={503: {"description": "SERVICE_INDISPONIBLE : base de données indisponible"}})
    async def health(request: Request):
        if time.monotonic() >= app.state.sante_ok_jusqua:
            # Verrou : des sondes simultanées ne lancent qu'un seul SELECT 1.
            async with verrou_sante:
                if time.monotonic() >= app.state.sante_ok_jusqua:
                    try:
                        async with app.state.pool.connection() as connexion:
                            await connexion.execute("SELECT 1")
                    except Exception as exc:
                        journal.error("Sonde SQL en échec", exc_info=exc)
                        return reponse_erreur(
                            503, "SERVICE_INDISPONIBLE", "Service indisponible.", 5
                        )
                    app.state.sante_ok_jusqua = time.monotonic() + DUREE_CACHE_SANTE_SECONDS
        return {"status": "ok"}

    app.include_router(routeur_auth, prefix="/api/v1")
    app.include_router(routeur_admin, prefix="/api/v1")
    app.include_router(routeur_admin_comptes, prefix="/api/v1")
    app.include_router(routeur_documents, prefix="/api/v1")
    app.include_router(routeur_sessions, prefix="/api/v1")
    app.include_router(routeur_chat, prefix="/api/v1")
    documenter_routes(app)  # story 8.2 : résumés français, étiquette de la sonde, rôle Administrateur, corps d'erreur dans le schéma

    return app


def create_app() -> FastAPI:
    """Point d'entrée uvicorn (`--factory`) : charge la configuration depuis l'environnement."""
    settings = charger_configuration()
    configurer_journaux(settings.debug)
    return creer_application(settings)
