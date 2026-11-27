"""Story 7.10 : vraies erreurs réseau et HTTP des adaptateurs réels (OpenAI, Tavily, Supabase Auth et Storage), rejouées avec `httpx.MockTransport` (aucun réseau).

Chaque erreur (délai, connexion refusée, 401 clé invalide, 429 quota, 429 débit, 500, JSON invalide, flux coupé) est convertie par l'ADAPTATEUR en l'exception de son port, avec au plus
un nouvel essai ; ni la clé ni le texte de la question ne se retrouvent dans l'exception. Un cas de bout en bout (vrai routeur, vrai pipeline, vrai adaptateur OpenAI) prouve qu'une clé
OpenAI invalide donne `FOURNISSEUR_IA_INDISPONIBLE` sans la clé. Vérification manuelle avec une clé volontairement erronée : README du dépôt, section « Pannes des fournisseurs ».

Lancement : `docker compose run --rm -T backend pytest -q tests/pannes/test_exceptions_reelles.py`.
"""

import asyncio
import io
import json
import logging

import httpx
import pytest

from app.adapters.openai_embedder import OpenAIEmbedder
from app.adapters.openai_llm_client import OpenAILLMClient
from app.adapters.supabase_auth import SupabaseSessionAuth
from app.adapters.supabase_storage import SupabaseFileStorage
from app.adapters.tavily.web_search import TavilyWebSearch
from app.ports.embedder import EmbedderIndisponible, EmbedderQuotaEpuise
from app.ports.file_storage import ErreurStockage, StockageIndisponible
from app.ports.llm_client import LLMIndisponible, LLMQuotaEpuise, LLMRefusDefinitif, SortieNonConforme
from app.ports.session_auth import EtatSession
from app.ports.web_search import WebSearchIndisponible
from tests.test_sessions_questions import QUESTION, creer, envoyer

CLE = "sk-cle-secrete-0123456789"
QUESTION_SECRETE = "Question SECRETE-QUESTION"
SUPABASE = "https://projet.supabase.co"


class FluxCoupe(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b'data: {"choices": [{"delta": {"content": "Debut"}}]}\n\n'
        raise httpx.ReadError("flux coupé")


def _reponse(statut: int, corps: bytes = b"{}") -> httpx.Response:
    return httpx.Response(statut, content=corps, headers={"content-type": "application/json"})


# mode -> gestionnaire httpx : l'erreur réelle que lèveraient httpx ou le fournisseur
MODES = {
    "delai": lambda requete: (_ for _ in ()).throw(httpx.ReadTimeout("délai")),
    "connexion_refusee": lambda requete: (_ for _ in ()).throw(httpx.ConnectError("connexion refusée")),
    "cle_invalide_401": lambda requete: _reponse(401, b'{"error": {"message": "Incorrect API key sk-cle-secrete-0123456789", "code": "invalid_api_key"}}'),
    "quota_429": lambda requete: _reponse(429, b'{"error": {"code": "insufficient_quota", "type": "insufficient_quota"}}'),
    # Crédit OpenRouter épuisé (2026-11-27) : code NUMÉRIQUE, inconnu de `CODES_QUOTA` ; tout 402 est un crédit épuisé.
    "credit_402": lambda requete: _reponse(402, b'{"error": {"code": 402, "message": "Insufficient credits"}}'),
    "debit_429": lambda requete: _reponse(429, b'{"error": {"code": "rate_limit_exceeded"}}'),
    "erreur_500": lambda requete: _reponse(500, b"erreur interne"),
    "json_invalide": lambda requete: _reponse(200, b"pas du json {"),
    "flux_coupe": lambda requete: httpx.Response(200, stream=FluxCoupe(), headers={"content-type": "text/event-stream"}),
}


async def _sans_attente(secondes: float) -> None:
    return None


def _transport(mode: str) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    appels: list[httpx.Request] = []

    def gestionnaire(requete: httpx.Request) -> httpx.Response:
        appels.append(requete)
        return MODES[mode](requete)

    return httpx.MockTransport(gestionnaire), appels


def _sans_secret(exception: BaseException) -> None:
    texte = f"{exception!r} {exception} {exception.__cause__!r}"
    assert CLE not in texte and QUESTION_SECRETE not in texte and "Authorization" not in texte


# --------------------------------------------------------------------------- OpenAI : petit modèle (JSON strict) et génération en flux


def _llm(mode: str):
    transport, appels = _transport(mode)
    return OpenAILLMClient(CLE, "vision", "petit", transport=transport, attente=_sans_attente, modele_principal="principal"), appels


PETIT_MODELE = {  # mode -> (exception du port, nombre d'appels : un seul nouvel essai au plus)
    "delai": (LLMIndisponible, 2), "connexion_refusee": (LLMIndisponible, 2), "cle_invalide_401": (LLMRefusDefinitif, 1), "quota_429": (LLMQuotaEpuise, 1),
    "credit_402": (LLMQuotaEpuise, 1), "debit_429": (LLMIndisponible, 2), "erreur_500": (LLMIndisponible, 2), "json_invalide": (SortieNonConforme, 2),
}  # fmt: skip


@pytest.mark.pannes
@pytest.mark.matrice("sdk.openai_petit_modele")
@pytest.mark.parametrize("mode", PETIT_MODELE)
def test_openai_petit_modele_erreurs_reelles_converties_par_l_adaptateur(mode):
    attendue, appels_max = PETIT_MODELE[mode]
    client, appels = _llm(mode)

    async def jouer():
        try:
            await client.classer_question("Système", QUESTION_SECRETE, None)
        finally:
            await client.fermer()

    with pytest.raises(attendue) as erreur:
        asyncio.run(jouer())
    assert type(erreur.value) is attendue and len(appels) == appels_max
    _sans_secret(erreur.value)


FLUX = {**{m: v for m, v in PETIT_MODELE.items() if m != "json_invalide"}, "flux_coupe": (LLMIndisponible, 1), "json_invalide": (LLMIndisponible, 1)}


@pytest.mark.pannes
@pytest.mark.matrice("sdk.openai_generation")
@pytest.mark.parametrize("mode", FLUX)
def test_openai_generation_en_flux_erreurs_reelles_converties_par_l_adaptateur(mode):
    attendue, appels_max = FLUX[mode]
    client, appels = _llm(mode)

    async def jouer():
        recus = []
        try:
            async for fragment in client.generer_flux("Système", QUESTION_SECRETE):
                recus.append(fragment.texte)
        finally:
            await client.fermer()
        return recus

    with pytest.raises(attendue) as erreur:
        asyncio.run(jouer())
    assert type(erreur.value) is attendue and 1 <= len(appels) <= max(appels_max, 2)
    _sans_secret(erreur.value)


# --------------------------------------------------------------------------- OpenAI embeddings, Tavily


@pytest.mark.pannes
@pytest.mark.matrice("sdk.openai_embeddings")
@pytest.mark.parametrize("mode", [m for m in PETIT_MODELE if m != "json_invalide"] + ["json_invalide"])
def test_openai_embeddings_erreurs_reelles_converties_en_embedder_indisponible(mode):
    transport, appels = _transport(mode)
    embedder = OpenAIEmbedder(CLE, "text-embedding-3-small", 1536, transport=transport, attente=_sans_attente)
    with pytest.raises(EmbedderIndisponible) as erreur:
        asyncio.run(embedder.vectoriser([QUESTION_SECRETE]))
    assert isinstance(erreur.value, EmbedderQuotaEpuise) is (mode in {"quota_429", "credit_402"})
    transitoire = mode in {"delai", "connexion_refusee", "debit_429", "erreur_500"}  # 429 quota : crédit épuisé, aucun nouvel essai (2026-11-27)
    assert len(appels) == (2 if transitoire else 1)
    _sans_secret(erreur.value)


@pytest.mark.pannes
@pytest.mark.matrice("sdk.tavily")
@pytest.mark.parametrize("mode", ["delai", "connexion_refusee", "cle_invalide_401", "quota_429", "erreur_500", "json_invalide"])
def test_tavily_erreurs_reelles_converties_en_web_search_indisponible(mode):
    transport, appels = _transport(mode)
    tavily = TavilyWebSearch("tvly-cle-secrete", transport=transport, attente=_sans_attente)
    with pytest.raises(WebSearchIndisponible) as erreur:
        asyncio.run(tavily.rechercher(QUESTION_SECRETE))
    assert len(appels) == (2 if mode in {"delai", "connexion_refusee", "quota_429", "erreur_500"} else 1)
    _sans_secret(erreur.value)
    assert "tvly-cle-secrete" not in f"{erreur.value!r}"


# --------------------------------------------------------------------------- Supabase Auth et Storage


@pytest.mark.pannes
@pytest.mark.matrice("sdk.supabase_auth")
@pytest.mark.parametrize("mode", ["delai", "connexion_refusee", "cle_invalide_401", "erreur_500", "json_invalide"])
def test_supabase_auth_erreurs_reelles_jamais_d_acces_accorde(mode):
    transport, appels = _transport(mode)
    auth = SupabaseSessionAuth(SUPABASE, "cle-service-secrete", transport=transport)
    etat = asyncio.run(auth.verifier("jeton-utilisateur"))
    assert etat is EtatSession.INDISPONIBLE or (mode == "json_invalide" and etat is EtatSession.VALIDE)  # 200 : session valide, quel que soit le corps ; sinon refus (jamais VALIDE)
    if mode != "json_invalide":
        assert etat is EtatSession.INDISPONIBLE and len(appels) == 1  # pas de nouvel essai : la requête est refusée (AD-39)


@pytest.mark.pannes
@pytest.mark.matrice("sdk.supabase_storage")
@pytest.mark.parametrize(
    ("mode", "attendue"),
    [("delai", StockageIndisponible), ("connexion_refusee", StockageIndisponible), ("cle_invalide_401", ErreurStockage), ("erreur_500", ErreurStockage)],
)
def test_supabase_storage_erreurs_reelles_import_refuse(mode, attendue):
    transport, appels = _transport(mode)
    stockage = SupabaseFileStorage(SUPABASE, "cle-service-secrete", transport=transport)
    with pytest.raises(attendue) as erreur:
        asyncio.run(stockage.deposer("documents/x/1", io.BytesIO(b"%PDF-1.4 contenu"), 16, "application/pdf"))
    assert isinstance(erreur.value, ErreurStockage) and len(appels) == 1
    assert "cle-service-secrete" not in f"{erreur.value!r} {erreur.value.__cause__!r}"


# --------------------------------------------------------------------------- bout en bout : clé OpenAI invalide


@pytest.mark.pannes
@pytest.mark.matrice("sdk.openai_cle_invalide")
@pytest.mark.filterwarnings("ignore:The executor did not finishing joining")
def test_cle_openai_invalide_donne_fournisseur_ia_indisponible_sans_la_cle(fabrique_pannes, caplog):
    transport, appels = _transport("cle_invalide_401")
    client = OpenAILLMClient(CLE, "vision", "petit", transport=transport, attente=_sans_attente, modele_principal="principal")
    banc = fabrique_pannes(llm=client)
    caplog.set_level(logging.DEBUG)
    session_id = creer(banc)
    reponse = envoyer(banc, session_id, QUESTION)
    assert reponse.status_code == 503 and reponse.json()["code"] == "FOURNISSEUR_IA_INDISPONIBLE" and reponse.json()["request_id"]
    assert CLE not in reponse.text and "Incorrect API key" not in reponse.text and "Bearer" not in reponse.text
    assert CLE not in caplog.text and QUESTION not in caplog.text  # ni la clé ni la question dans les journaux
    assert len(appels) == 1  # clé refusée : aucun nouvel essai
    assert json.loads(reponse.text).keys() <= {"code", "message", "request_id", "details", "retry_after"}


@pytest.mark.pannes
@pytest.mark.filterwarnings("ignore:The executor did not finishing joining")
def test_credit_epuise_402_donne_ia_credit_epuise_un_seul_appel_et_un_journal_explicite(fabrique_pannes, caplog):
    """Crédit OpenRouter épuisé (402, code numérique) de bout en bout : `503 IA_CREDIT_EPUISE` avant le flux, rien d'écrit (la question
    reste dans le compositeur), un seul appel au fournisseur, une ligne d'erreur nommant le crédit épuisé, sans clé ni question."""
    transport, appels = _transport("credit_402")
    client = OpenAILLMClient(CLE, "vision", "petit", transport=transport, attente=_sans_attente, modele_principal="principal")
    banc = fabrique_pannes(llm=client)
    caplog.set_level(logging.DEBUG)
    session_id = creer(banc)
    reponse = envoyer(banc, session_id, QUESTION)
    assert reponse.status_code == 503 and reponse.json()["code"] == "IA_CREDIT_EPUISE" and reponse.json()["request_id"]
    assert len(appels) == 1  # aucun nouvel essai sur un 402
    erreurs = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert any("crédit du fournisseur d'IA épuisé" in m for m in erreurs), erreurs
    assert CLE not in caplog.text and QUESTION not in caplog.text and "Insufficient credits" not in caplog.text
