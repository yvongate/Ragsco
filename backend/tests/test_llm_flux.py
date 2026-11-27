"""Story 3.2 : génération en flux de l'adaptateur OpenAI de `LLMClient` (httpx simulé, aucun réseau)."""

import asyncio
import json

import httpx
import pytest

from app.adapters.openai_llm_client import OpenAILLMClient
from app.ports.llm_client import FragmentReponse, LLMIndisponible, LLMQuotaEpuise, LLMRefusDefinitif, Usage

CLE = "cle-de-test-secrete"
SYSTEME = "Consignes SECRETES-SYSTEME"
UTILISATEUR = "Question SECRETE-QUESTION"


def ligne(contenu=None, usage=None, choix=True, fin=None) -> bytes:
    choice: dict = {"delta": {"content": contenu} if contenu is not None else {}}
    if fin:
        choice["finish_reason"] = fin
    morceau: dict = {"choices": [choice] if choix else []}
    if usage:
        morceau["usage"] = usage
    return b"data: " + json.dumps(morceau).encode() + b"\n\n"


FLUX_OK = [
    b": maintien\n\n",
    ligne(""),  # premier morceau sans texte (rôle)
    ligne("Bonjour"),
    ligne(" vous"),
    ligne(None, fin="stop"),
    ligne(choix=False, usage={"prompt_tokens": 120, "completion_tokens": 7, "total_tokens": 127}),
    b"data: [DONE]\n\n",
]


def client(handler=None, **options) -> tuple[OpenAILLMClient, list[httpx.Request]]:
    recues: list[httpx.Request] = []

    def repondre(requete: httpx.Request) -> httpx.Response:
        recues.append(requete)
        return handler(requete)

    transport = httpx.MockTransport(repondre) if handler else None
    return (
        OpenAILLMClient(
            options.pop("cle", CLE), "vision", "petit", transport=transport, modele_principal="principal", **options
        ),
        recues,
    )


async def lire(llm: OpenAILLMClient) -> list[FragmentReponse]:
    return [fragment async for fragment in llm.generer_flux(SYSTEME, UTILISATEUR)]


def reponse_flux(morceaux, statut=200) -> httpx.Response:
    return httpx.Response(statut, content=b"".join(morceaux), headers={"content-type": "text/event-stream"})


def test_flux_nominal_fragments_et_usage():
    llm, recues = client(lambda r: reponse_flux(FLUX_OK))
    fragments = asyncio.run(lire(llm))
    assert [f.texte for f in fragments] == ["Bonjour", " vous", ""]
    assert fragments[-1].usage == Usage(120, 7) and all(f.usage is None for f in fragments[:-1])
    (requete,) = recues
    corps = json.loads(requete.content)
    assert corps["model"] == "principal" and corps["stream"] is True
    assert corps["stream_options"] == {"include_usage": True}
    assert "tools" not in corps and "tool_choice" not in corps and "functions" not in corps  # aucun outil
    assert [m["role"] for m in corps["messages"]] == ["system", "user"]
    assert corps["messages"][0]["content"] == SYSTEME and corps["messages"][1]["content"] == UTILISATEUR
    assert requete.headers["authorization"] == f"Bearer {CLE}"
    assert str(requete.url) == "https://api.openai.com/v1/chat/completions"


def test_flux_sans_usage():
    llm, _ = client(lambda r: reponse_flux([ligne("Salut", fin="stop"), b"data: [DONE]\n\n"]))
    assert asyncio.run(lire(llm)) == [FragmentReponse(texte="Salut")]


def test_url_de_base_configurable_et_flux_vide_mais_complet():
    llm = OpenAILLMClient(CLE, "v", "p", url_base="http://fournisseur.test/v1/", transport=httpx.MockTransport(
        lambda r: reponse_flux([ligne(None, fin="stop"), b"data: [DONE]\n\n"])
    ))  # fmt: skip
    asyncio.run(lire(llm))  # aucune exception : flux vide mais complet (c'est le pipeline qui juge)


@pytest.mark.parametrize("fin", ["length", "content_filter", None, "tool_calls"])
def test_fin_anormale_texte_livre_puis_erreur(fin):
    """`length`, `content_filter` ou absence de `finish_reason` : le texte reçu est livré, puis `LLMIndisponible`."""
    llm, _ = client(lambda r: reponse_flux([ligne("Début"), ligne(" tronqué", fin=fin), b"data: [DONE]\n\n"]))
    recus: list[str] = []

    async def lire_partiel():
        async for fragment in llm.generer_flux(SYSTEME, UTILISATEUR):
            recus.append(fragment.texte)

    with pytest.raises(LLMIndisponible) as exc:
        asyncio.run(lire_partiel())
    assert not isinstance(exc.value, LLMRefusDefinitif)
    assert recus == ["Début", " tronqué"]


@pytest.mark.parametrize("statut", [429, 402, 403])
@pytest.mark.parametrize("code", ["insufficient_quota", "billing_hard_limit_reached", "billing_not_active"])
def test_quota_ou_facturation_sans_nouvel_essai(statut, code):
    llm, recues = client(lambda r: httpx.Response(statut, json={"error": {"code": code, "type": "x", "message": "m"}}))
    with pytest.raises(LLMQuotaEpuise):
        asyncio.run(lire(llm))
    assert len(recues) == 1  # un seul essai : le nouvel essai est celui du pipeline


def test_quota_par_le_type_d_erreur():
    llm, _ = client(lambda r: httpx.Response(429, json={"error": {"type": "insufficient_quota", "code": None}}))
    with pytest.raises(LLMQuotaEpuise):
        asyncio.run(lire(llm))


@pytest.mark.parametrize("statut, corps", [
    (429, {"error": {"code": "rate_limit_exceeded"}}),  # limite de débit : indisponible, pas quota
    (500, {}), (503, "pas du json"), (401, {"error": {"code": "invalid_api_key"}}), (400, {}),
])  # fmt: skip
def test_erreurs_transitoires_et_refus_definitifs(statut, corps):
    llm, recues = client(lambda r: httpx.Response(statut, json=corps) if isinstance(corps, dict) else httpx.Response(statut, text=corps))
    with pytest.raises(LLMIndisponible) as exc:
        asyncio.run(lire(llm))
    assert not isinstance(exc.value, LLMQuotaEpuise) and len(recues) == 1
    definitif = statut in (400, 401, 403)  # refus définitifs : jamais de nouvel essai ; 429 débit et 5xx : possible
    assert isinstance(exc.value, LLMRefusDefinitif) is definitif
    assert CLE not in str(exc.value) and "SECRET" not in str(exc.value)


def test_retry_after_respecte_et_borne():
    llm, _ = client(lambda r: httpx.Response(429, headers={"retry-after": "1.5"}, json={"error": {"code": "rate"}}))
    with pytest.raises(LLMIndisponible) as exc:
        asyncio.run(lire(llm))
    assert exc.value.attente == 1.5
    llm, _ = client(lambda r: httpx.Response(503, headers={"retry-after": "3600"}))
    with pytest.raises(LLMIndisponible) as exc:
        asyncio.run(lire(llm))
    assert exc.value.attente == 2.0  # plafond de l'attente
    llm, _ = client(lambda r: httpx.Response(500))
    with pytest.raises(LLMIndisponible) as exc:
        asyncio.run(lire(llm))
    assert exc.value.attente == 0.0


def test_client_de_generation_dedie_avec_attente_de_pool_bornee():
    llm = OpenAILLMClient(CLE, "v", "p", delai_inactivite_flux=12.0)
    assert llm._http_flux is not llm._http  # noqa: SLF001  (l'indexation ne prive pas le premier jeton)
    delai = llm._http_flux.timeout  # noqa: SLF001
    assert (delai.pool, delai.connect, delai.read) == (5.0, 10.0, 12.0)


def test_cle_absente_sans_appel():
    llm, recues = client(lambda r: reponse_flux(FLUX_OK), cle=None)
    with pytest.raises(LLMRefusDefinitif):
        asyncio.run(lire(llm))
    assert recues == []


def test_flux_coupe_avant_la_fin_apres_des_fragments():
    llm, _ = client(lambda r: reponse_flux([ligne("Début"), ligne(" de réponse")]))  # pas de [DONE]
    recus: list[str] = []

    async def lire_partiel():
        async for fragment in llm.generer_flux(SYSTEME, UTILISATEUR):
            recus.append(fragment.texte)

    with pytest.raises(LLMIndisponible):
        asyncio.run(lire_partiel())
    assert recus == ["Début", " de réponse"]  # le texte déjà reçu a été livré avant la panne


class FluxQuiCasse(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield ligne("Début")
        raise httpx.ReadError("coupure réseau")


def test_coupure_reseau_en_cours_de_flux():
    llm, _ = client(lambda r: httpx.Response(200, stream=FluxQuiCasse()))
    recus: list[str] = []

    async def lire_partiel():
        async for fragment in llm.generer_flux(SYSTEME, UTILISATEUR):
            recus.append(fragment.texte)

    with pytest.raises(LLMIndisponible):
        asyncio.run(lire_partiel())
    assert recus == ["Début"]


def test_fragment_illisible():
    llm, _ = client(lambda r: reponse_flux([b"data: {pas du json\n\n"]))
    with pytest.raises(LLMIndisponible):
        asyncio.run(lire(llm))


def test_erreur_reseau_a_l_ouverture():
    def echouer(requete):
        raise httpx.ConnectError("injoignable")

    llm, _ = client(echouer)
    with pytest.raises(LLMIndisponible) as exc:
        asyncio.run(lire(llm))
    assert "injoignable" not in str(exc.value)


def test_aucun_texte_ni_cle_dans_les_journaux(caplog):
    llm, _ = client(lambda r: httpx.Response(429, json={"error": {"code": "insufficient_quota", "message": UTILISATEUR}}))
    with caplog.at_level("DEBUG"), pytest.raises(LLMQuotaEpuise):
        asyncio.run(lire(llm))
    journal = "".join(r.getMessage() + str(vars(r)) for r in caplog.records)
    assert "SECRET" not in journal and CLE not in journal


def test_annulation_pendant_le_flux_ferme_proprement():
    """Un `asyncio.timeout` du pipeline sur le premier fragment annule l'attente sans fuite de tâche."""

    class Lent(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            await asyncio.sleep(3600)

    llm = OpenAILLMClient(CLE, "v", "p", transport=Lent(), modele_principal="m")

    async def essayer():
        try:
            async with asyncio.timeout(0.05):
                async for _ in llm.generer_flux(SYSTEME, UTILISATEUR):
                    pass
        except TimeoutError:
            return "delai"

    assert asyncio.run(essayer()) == "delai"


def test_les_appels_existants_ne_sont_pas_casses():
    """`decrire_page` et `classifier` gardent leur signature (modèle principal et délai de flux facultatifs)."""
    llm = OpenAILLMClient(CLE, "vision", "petit")  # constructeur historique, sans les nouveaux paramètres
    assert llm._modele_principal  # noqa: SLF001


@pytest.mark.parametrize("statut, appels", [(400, 1), (401, 1), (403, 1), (429, 2), (503, 2)])
def test_classifier_refus_definitif_sans_nouvel_essai_transitoire_avec_nouvel_essai(statut, appels):
    attentes: list[float] = []

    async def attente(secondes):
        attentes.append(secondes)

    llm, recues = client(lambda r: httpx.Response(statut, headers={"retry-after": "1"}), attente=attente)
    with pytest.raises(LLMIndisponible):
        asyncio.run(llm.classifier("texte"))
    assert len(recues) == appels
    assert attentes == ([1.0] if appels == 2 else [])  # Retry-After respecté (borné) avant le nouvel essai
