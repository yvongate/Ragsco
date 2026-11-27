"""Banc des tests de pannes (story 7.10) : l'application RÉELLE (vrai routeur, vrai pipeline, vraie base Postgres de test) branchée sur les simulateurs de ports,
exécutée dans une boucle à HORLOGE SIMULÉE (`horloge.BoucleVirtuelle`) : les délais d'AD-39 (5, 8, 10, 15, 20 s) sont les VRAIS réglages par défaut et se franchissent
instantanément. Aucun appel réseau."""

import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.jeton import VerificateurJeton
from app.main import creer_application
from tests.fakes.embedder_faux import FauxEmbedder
from tests.fakes.llm_client_faux import FauxLLMClient
from tests.fakes.retriever_faux import FauxRetriever
from tests.fakes.session_auth_faux import FauxSessionAuth
from tests.fakes.web_search_faux import FauxWebSearch
from tests.pannes.horloge import BoucleVirtuelle
from tests.test_profil_auth import SEL, SUPABASE_URL, auth, base_migree, cle_ec, cle_rsa  # noqa: F401
from tests.test_roles import ADMIN, jeton_github  # noqa: F401

EMAIL = "etudiant@exemple.fr"


@pytest.fixture
def fabrique_pannes(base_migree, cle_ec, cle_rsa, faire_settings):
    """`fabrique_pannes(llm=, embedder=, retriever=, web_search=, session_auth=, **surcharges)` : banc complet (client, application, faux ports, boucles)."""
    clients: list[TestClient] = []

    def _fabriquer(llm=None, embedder=None, retriever=None, web_search=None, session_auth=None, **surcharges):
        boucles: list[BoucleVirtuelle] = []

        def boucle() -> BoucleVirtuelle:
            boucles.append(BoucleVirtuelle())
            return boucles[-1]

        async def jwks():
            return {"keys": [cle_ec.jwk, cle_rsa.jwk]}

        faux = SimpleNamespace(
            llm=llm or FauxLLMClient(), embedder=embedder or FauxEmbedder(), retriever=retriever or FauxRetriever(),
            web_search=web_search or FauxWebSearch([]), session_auth=session_auth or FauxSessionAuth(),
        )  # fmt: skip
        reglages = faire_settings(DATABASE_URL=surcharges.pop("database_url", base_migree[1]), SUPABASE_URL=SUPABASE_URL, IP_SEL=SEL, ADMIN_EMAIL=ADMIN, **surcharges)
        app = creer_application(
            reglages, verificateur=VerificateurJeton(SUPABASE_URL, recuperer=jwks), session_auth=faux.session_auth,
            embedder=faux.embedder, llm_client=faux.llm, retriever=faux.retriever, web_search=faux.web_search,
        )  # fmt: skip
        client = TestClient(app, raise_server_exceptions=False, backend_options={"loop_factory": boucle})
        client.__enter__()
        clients.append(client)
        entetes = auth(jeton_github(cle_ec, email=EMAIL))
        assert client.post("/api/v1/me", headers=entetes).status_code == 201
        return SimpleNamespace(client=client, app=app, dsn=base_migree[0], dsn_app=base_migree[1], etudiant=entetes, boucles=boucles, debut=time.monotonic(), **vars(faux))

    yield _fabriquer
    for client in clients:
        client.__exit__(None, None, None)
