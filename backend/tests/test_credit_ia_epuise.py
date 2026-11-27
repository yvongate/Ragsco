"""Crédit du fournisseur d'IA épuisé (2026-11-27, spec `spec-credit-ia-epuise-402.md`) : tout `402` (OpenRouter répond
`{"error": {"code": 402}}`, code numérique) est un crédit épuisé, sans nouvel essai, propagé jusqu'au code `IA_CREDIT_EPUISE`
(événement `erreur`, `503` avant le flux, `code_erreur` d'indexation) avec une ligne d'erreur explicite dans le journal, sans
question ni clé. Le reclassement en `402` est seulement journalisé (la réponse continue sans lui). Un `429` de débit garde son
comportement (nouvel essai puis `FOURNISSEUR_IA_INDISPONIBLE`). Aucun appel réseau : `httpx.MockTransport` et faux adaptateurs.
"""

import asyncio
import logging

import httpx
import pytest

from app.adapters.openai_embedder import OpenAIEmbedder
from app.adapters.openai_llm_client import OpenAILLMClient
from app.adapters.openrouter_reclasseur import OpenRouterReclasseur
from app.adapters.reranker_petit_modele import RerankerPetitModele
from app.adapters.simules.reclasseur import FauxReclasseur
from app.ports.embedder import EmbedderIndisponible, EmbedderQuotaEpuise
from app.ports.llm_client import LLMIndisponible, LLMQuotaEpuise
from app.ports.reclasseur import ReclasseurIndisponible
from app.ports.reranker import RerankerIndisponible, RerankerQuotaEpuise
from tests.fakes.retriever_faux import passage
from tests.test_indexation import banc, creer_document, etat, indexer, texte_page  # noqa: F401  (fixture réutilisée)
from tests.test_profil_auth import base_migree  # noqa: F401  (fixture réutilisée)

CLE = "sk-or-cle-SECRETE-402"
QUESTION = "Comment fonctionne un routeur QUESTION-SECRETE ?"
CORPS_402 = {"error": {"code": 402, "message": "Insufficient credits. Add more using https://openrouter.ai/settings/credits"}}
CREDIT = "crédit du fournisseur d'IA épuisé"
PANNE_CREDIT = ("erreur", {"type": "panne", "code": "IA_CREDIT_EPUISE"})


async def _sans_attente(_secondes: float) -> None:
    return None


def _transport(reponse: httpx.Response | None = None, fabrique=None) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    appels: list[httpx.Request] = []

    def gerer(requete: httpx.Request) -> httpx.Response:
        appels.append(requete)
        return fabrique() if fabrique else reponse

    return httpx.MockTransport(gerer), appels


def _llm(transport) -> OpenAILLMClient:
    return OpenAILLMClient(CLE, "vision", "petit", transport=transport, attente=_sans_attente, modele_principal="principal")


def _journal_explicite(caplog) -> None:
    erreurs = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert any(CREDIT in m for m in erreurs), erreurs
    tout = caplog.text + " ".join(str(vars(r)) for r in caplog.records)
    assert CLE not in tout and QUESTION not in tout and "Insufficient credits" not in tout


# --------------------------------------------------------------------------- adaptateurs : tout 402 est un crédit épuisé


@pytest.mark.parametrize(
    "corps",
    [CORPS_402, {"error": {"code": "payment_required"}}, "pas du json"],
    ids=["openrouter_code_numerique", "code_inconnu", "corps_illisible"],
)
def test_petit_modele_402_quel_que_soit_le_corps_quota_sans_nouvel_essai(corps, caplog):
    caplog.set_level(logging.DEBUG)
    reponse = httpx.Response(402, json=corps) if isinstance(corps, dict) else httpx.Response(402, text=corps)
    transport, appels = _transport(reponse)
    with pytest.raises(LLMQuotaEpuise) as erreur:
        asyncio.run(_llm(transport).classer_question("Système", QUESTION, None))
    assert len(appels) == 1 and CLE not in str(erreur.value) and QUESTION not in str(erreur.value)
    _journal_explicite(caplog)


def test_generation_en_flux_402_quota_sans_nouvel_essai(caplog):
    caplog.set_level(logging.DEBUG)
    transport, appels = _transport(httpx.Response(402, json=CORPS_402))

    async def lire():
        return [f async for f in _llm(transport).generer_flux("Système", QUESTION)]

    with pytest.raises(LLMQuotaEpuise):
        asyncio.run(lire())
    assert len(appels) == 1
    _journal_explicite(caplog)


def test_vision_et_classification_d_indexation_402_sans_nouvel_essai():
    transport, appels = _transport(httpx.Response(402, json=CORPS_402))
    llm = _llm(transport)
    with pytest.raises(LLMQuotaEpuise):
        asyncio.run(llm.decrire_page(b"image"))
    with pytest.raises(LLMQuotaEpuise):
        asyncio.run(llm.classifier("un passage"))
    assert len(appels) == 2  # un appel chacun


def test_debit_429_sans_code_de_quota_inchange_nouvel_essai_puis_indisponible():
    transport, appels = _transport(httpx.Response(429, json={"error": {"code": "rate_limit_exceeded"}}))
    with pytest.raises(LLMIndisponible) as erreur:
        asyncio.run(_llm(transport).classer_question("Système", QUESTION, None))
    assert not isinstance(erreur.value, LLMQuotaEpuise) and len(appels) == 2


@pytest.mark.parametrize(
    "reponse",
    [httpx.Response(402, json=CORPS_402), httpx.Response(429, json={"error": {"code": "insufficient_quota"}})],
    ids=["credit_402", "quota_openai_429"],
)
def test_embeddings_credit_epuise_sans_nouvel_essai(reponse, caplog):
    caplog.set_level(logging.DEBUG)
    transport, appels = _transport(reponse)
    embedder = OpenAIEmbedder(CLE, "text-embedding-3-small", 1536, transport=transport, attente=_sans_attente)
    with pytest.raises(EmbedderQuotaEpuise):
        asyncio.run(embedder.vectoriser([QUESTION]))
    assert len(appels) == 1
    _journal_explicite(caplog)


def test_embeddings_429_de_debit_toujours_reessaye():
    transport, appels = _transport(httpx.Response(429, json={"error": {"code": "rate_limit_exceeded"}}))
    embedder = OpenAIEmbedder(CLE, "text-embedding-3-small", 1536, transport=transport, attente=_sans_attente)
    with pytest.raises(EmbedderIndisponible) as erreur:
        asyncio.run(embedder.vectoriser([QUESTION]))
    assert not isinstance(erreur.value, EmbedderQuotaEpuise) and len(appels) == 2


# 403 : crédit épuisé seulement s'il porte un code de quota ; sinon refus ordinaire (sans nouvel essai, sans ligne « crédit »).
CORPS_403_QUOTA = {"error": {"code": "insufficient_quota"}}
CORPS_403_REFUS = {"error": {"code": "forbidden", "message": "Accès refusé"}}


def test_petit_modele_403_avec_code_de_quota_credit_epuise(caplog):
    caplog.set_level(logging.DEBUG)
    transport, appels = _transport(httpx.Response(403, json=CORPS_403_QUOTA))
    with pytest.raises(LLMQuotaEpuise):
        asyncio.run(_llm(transport).classer_question("Système", QUESTION, None))
    assert len(appels) == 1
    _journal_explicite(caplog)


def test_petit_modele_403_sans_code_de_quota_refus_ordinaire(caplog):
    caplog.set_level(logging.DEBUG)
    transport, appels = _transport(httpx.Response(403, json=CORPS_403_REFUS))
    with pytest.raises(LLMIndisponible) as erreur:
        asyncio.run(_llm(transport).classer_question("Système", QUESTION, None))
    assert not isinstance(erreur.value, LLMQuotaEpuise) and len(appels) == 1
    assert not any(CREDIT in r.getMessage() for r in caplog.records)


def test_embeddings_403_avec_code_de_quota_credit_epuise(caplog):
    caplog.set_level(logging.DEBUG)
    transport, appels = _transport(httpx.Response(403, json=CORPS_403_QUOTA))
    embedder = OpenAIEmbedder(CLE, "text-embedding-3-small", 1536, transport=transport, attente=_sans_attente)
    with pytest.raises(EmbedderQuotaEpuise):
        asyncio.run(embedder.vectoriser([QUESTION]))
    assert len(appels) == 1
    _journal_explicite(caplog)


def test_embeddings_403_sans_code_de_quota_refus_ordinaire(caplog):
    caplog.set_level(logging.DEBUG)
    transport, appels = _transport(httpx.Response(403, json=CORPS_403_REFUS))
    embedder = OpenAIEmbedder(CLE, "text-embedding-3-small", 1536, transport=transport, attente=_sans_attente)
    with pytest.raises(EmbedderIndisponible) as erreur:
        asyncio.run(embedder.vectoriser([QUESTION]))
    assert not isinstance(erreur.value, EmbedderQuotaEpuise) and len(appels) == 1
    assert not any(CREDIT in r.getMessage() for r in caplog.records)


def test_reranker_petit_modele_propage_le_quota():
    class LLMSansCredit:
        async def noter_passages(self, *_args):
            raise LLMQuotaEpuise("quota")

    with pytest.raises(RerankerQuotaEpuise) as erreur:
        asyncio.run(RerankerPetitModele(LLMSansCredit()).noter(QUESTION, [passage(1)]))
    assert isinstance(erreur.value, RerankerIndisponible) and QUESTION not in str(erreur.value)


def test_reclasseur_402_journal_explicite_sans_nouvel_essai(caplog):
    caplog.set_level(logging.DEBUG)
    transport, appels = _transport(httpx.Response(402, json=CORPS_402))
    reclasseur = OpenRouterReclasseur(CLE, "mongodb/rerank-2.5-lite", "https://openrouter.test/api/v1", transport=transport)
    with pytest.raises(ReclasseurIndisponible) as erreur:
        asyncio.run(reclasseur.reclasser(QUESTION, ["texte 1", "texte 2"], 1))
    assert str(erreur.value) == "statut 402" and len(appels) == 1
    _journal_explicite(caplog)


# --------------------------------------------------------------------------- pipeline : code `IA_CREDIT_EPUISE`, question conservée


def test_pipeline_embedding_de_la_question_credit_epuise():
    from tests.test_notation_decision import faire_ports, lancer

    faux = faire_ports()
    faux.embedder.echec = EmbedderQuotaEpuise("quota")
    evenements = lancer(faux)
    assert evenements[-1] == PANNE_CREDIT and len(faux.embedder.appels) == 1 and faux.llm.appels_flux == []


def test_pipeline_notation_credit_epuise_un_seul_appel():
    from tests.test_notation_decision import faire_ports, lancer, llm_notation

    llm = llm_notation(LLMQuotaEpuise("quota"))
    evenements = lancer(faire_ports(llm=llm))
    assert evenements[-1] == PANNE_CREDIT and llm.tentatives_notation == 1 and llm.appels_flux == []


def test_pipeline_generation_credit_epuise_un_seul_appel():
    from tests.fakes.llm_client_faux import FauxLLMClient
    from tests.test_recherche_generation import faire_ports, lancer, resume

    llm = FauxLLMClient()
    llm.scenarios_flux = [[LLMQuotaEpuise("quota")]]
    assert resume(lancer(faire_ports(llm=llm)))[-1] == PANNE_CREDIT and len(llm.appels_flux) == 1


def test_pipeline_reclasseur_402_la_reponse_continue_sans_reclassement():
    from tests.test_reclasseur import faire_ports, lancer

    faux = faire_ports(reclasseur=FauxReclasseur(panne=ReclasseurIndisponible("statut 402")))
    evenements = lancer(faux)
    assert evenements[-1][0] == "fin" and evenements[-1][1]["statut"] == "ok"
    assert "erreur" not in [nom for nom, _ in evenements]
    assert len(faux.reranker.appels[0][1]) == 20  # tous les passages notés, ordre RRF


# --------------------------------------------------------------------------- indexation : message d'administration dédié


def test_indexation_vision_credit_epuise_code_dedie(banc):
    banc.parseur.pages = [texte_page(1), texte_page(2)]
    banc.llm.echec_vision = LLMQuotaEpuise("quota")
    document_id = creer_document(banc)
    indexer(banc)
    statut, _, code, _, _, nb_passages = etat(banc, document_id)
    assert (statut, code, nb_passages) == ("echec", "IA_CREDIT_EPUISE", 0)
    assert len(banc.llm.appels_vision) == 1  # aucun nouvel essai, page suivante jamais traitée


def test_indexation_classification_credit_epuise_code_dedie(banc):
    banc.parseur.pages = [texte_page(1)]

    async def sans_credit(_texte):
        raise LLMQuotaEpuise("quota")

    banc.llm.classifier = sans_credit
    document_id = creer_document(banc)
    indexer(banc)
    assert etat(banc, document_id)[2] == "IA_CREDIT_EPUISE"


def test_indexation_embeddings_credit_epuise_code_dedie(banc):
    banc.parseur.pages = [texte_page(1)]
    banc.embedder.echec = EmbedderQuotaEpuise("quota")
    document_id = creer_document(banc)
    indexer(banc)
    statut, _, code, _, _, nb_passages = etat(banc, document_id)
    assert (statut, code, nb_passages) == ("echec", "IA_CREDIT_EPUISE", 0)
