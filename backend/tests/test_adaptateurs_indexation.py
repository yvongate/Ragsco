"""Story 2.3 : adaptateurs `OpenAIEmbedder` (transport simulé), `PypdfParser` (vrais petits PDF) et
lecture du fichier déposé (`FileStorage.telecharger`). Aucun appel réseau réel."""

import asyncio
import json
import logging

import httpx
import pytest

from app.adapters.openai_embedder import OpenAIEmbedder
from app.adapters.pypdf_parser import PypdfParser
from app.adapters.supabase_storage import SupabaseFileStorage
from app.ports.document_parser import FichierIllisible
from app.ports.embedder import EmbedderIndisponible
from app.ports.file_storage import ErreurStockage, ObjetIntrouvable, StockageIndisponible
from tests.pdf_construit import pdf_de_pages, pdf_protege

CLE = "sk-cle-secrete-de-test-0123456789"


# --------------------------------------------------------------------------- Embedder


def reponse_embeddings(textes, dimension=4):
    return {
        "data": [
            {"index": i, "embedding": [float(i + 1)] * dimension} for i in reversed(range(len(textes)))
        ]
    }  # volontairement dans le désordre : l'adaptateur doit réordonner par `index`


def embedder(gestionnaire, delai=10.0, cle=CLE, dimension=4):
    return OpenAIEmbedder(
        cle, "modele-de-test", dimension, "https://api.exemple.test/v1/", delai,
        transport=httpx.MockTransport(gestionnaire),
    )  # fmt: skip


def test_embedder_corps_de_requete_et_ordre_des_vecteurs(caplog):
    caplog.set_level(logging.DEBUG)
    vues = []

    async def gestionnaire(requete):
        vues.append(requete)
        return httpx.Response(200, json=reponse_embeddings(json.loads(requete.content)["input"]))

    async def scenario():
        e = embedder(gestionnaire)
        try:
            return await e.vectoriser(["un texte secret", "deux"])
        finally:
            await e.fermer()

    vecteurs = asyncio.run(scenario())
    assert vecteurs == [[1.0] * 4, [2.0] * 4]
    assert len(vues) == 1
    assert str(vues[0].url) == "https://api.exemple.test/v1/embeddings"
    assert json.loads(vues[0].content) == {
        "model": "modele-de-test",
        "input": ["un texte secret", "deux"],
        "dimensions": 4,
        "encoding_format": "float",
    }
    assert vues[0].headers["authorization"] == f"Bearer {CLE}"
    assert CLE not in caplog.text and "un texte secret" not in caplog.text


def test_embedder_expose_modele_et_dimension():
    e = OpenAIEmbedder(CLE, "text-embedding-3-small", 1536)
    assert (e.modele, e.dimension) == ("text-embedding-3-small", 1536)


def test_embedder_un_seul_nouvel_essai_puis_succes(caplog):
    caplog.set_level(logging.DEBUG)
    appels = []

    async def gestionnaire(requete):
        appels.append(1)
        if len(appels) == 1:
            return httpx.Response(503, text=f"panne {CLE}")
        return httpx.Response(200, json=reponse_embeddings(["a"]))

    async def scenario():
        e = embedder(gestionnaire)
        try:
            return await e.vectoriser(["a"])
        finally:
            await e.fermer()

    assert asyncio.run(scenario()) == [[1.0] * 4]
    assert len(appels) == 2
    assert CLE not in caplog.text


@pytest.mark.parametrize("statut", [429, 500, 502, 503])
def test_embedder_deux_echecs_donnent_indisponible_apres_exactement_deux_appels(statut, caplog):
    caplog.set_level(logging.DEBUG)
    appels = []

    async def gestionnaire(requete):
        appels.append(1)
        return httpx.Response(statut, text=CLE)

    async def scenario():
        e = embedder(gestionnaire)
        try:
            await e.vectoriser(["texte"])
        finally:
            await e.fermer()

    with pytest.raises(EmbedderIndisponible) as exc:
        asyncio.run(scenario())
    assert len(appels) == 2  # un appel + un seul nouvel essai
    assert CLE not in str(exc.value) and CLE not in caplog.text


def test_embedder_erreur_reseau_reessayee_une_fois():
    appels = []

    async def gestionnaire(requete):
        appels.append(1)
        raise httpx.ConnectError(f"connexion refusée {CLE}")

    async def scenario():
        e = embedder(gestionnaire)
        try:
            await e.vectoriser(["texte"])
        finally:
            await e.fermer()

    with pytest.raises(EmbedderIndisponible) as exc:
        asyncio.run(scenario())
    assert len(appels) == 2 and CLE not in str(exc.value) and exc.value.__cause__ is None


def test_embedder_delai_depasse_par_appel(caplog):
    caplog.set_level(logging.DEBUG)
    appels = []

    async def gestionnaire(requete):
        appels.append(1)
        await asyncio.sleep(2)
        return httpx.Response(200, json=reponse_embeddings(["a"]))

    async def scenario():
        e = embedder(gestionnaire, delai=0.05)
        try:
            await e.vectoriser(["a"])
        finally:
            await e.fermer()

    with pytest.raises(EmbedderIndisponible):
        asyncio.run(scenario())
    assert len(appels) == 2  # le délai est appliqué à chaque appel, avec un seul nouvel essai


def test_embedder_refus_definitif_sans_nouvel_essai(caplog):
    caplog.set_level(logging.DEBUG)
    appels = []

    async def gestionnaire(requete):
        appels.append(1)
        return httpx.Response(401, json={"error": {"message": f"clé {CLE} invalide"}})

    async def scenario():
        e = embedder(gestionnaire)
        try:
            await e.vectoriser(["a"])
        finally:
            await e.fermer()

    with pytest.raises(EmbedderIndisponible) as exc:
        asyncio.run(scenario())
    assert len(appels) == 1 and CLE not in str(exc.value) and CLE not in caplog.text


def test_embedder_cle_absente_n_appelle_rien(caplog):
    caplog.set_level(logging.DEBUG)
    appels = []

    async def gestionnaire(requete):
        appels.append(1)
        return httpx.Response(200, json=reponse_embeddings(["a"]))

    async def scenario():
        e = embedder(gestionnaire, cle=None)
        try:
            await e.vectoriser(["a"])
        finally:
            await e.fermer()

    with pytest.raises(EmbedderIndisponible):
        asyncio.run(scenario())
    assert appels == []


@pytest.mark.parametrize(
    "corps",
    [
        {"data": []},
        {"pas": "de données"},
        {"data": [{"index": 0, "embedding": [1.0, 2.0]}]},  # mauvaise dimension
        {"data": [{"index": 0, "embedding": ["x"] * 4}]},
    ],
)
def test_embedder_reponse_invalide(corps):
    async def gestionnaire(requete):
        return httpx.Response(200, json=corps)

    async def scenario():
        e = embedder(gestionnaire)
        try:
            await e.vectoriser(["a"])
        finally:
            await e.fermer()

    with pytest.raises(EmbedderIndisponible):
        asyncio.run(scenario())


def test_embedder_liste_vide_sans_appel():
    async def scenario():
        e = embedder(lambda requete: pytest.fail("aucun appel attendu"))
        try:
            return await e.vectoriser([])
        finally:
            await e.fermer()

    assert asyncio.run(scenario()) == []


# --------------------------------------------------------------------------- lecture du fichier déposé


def stockage(gestionnaire, **kw):
    return SupabaseFileStorage(
        "http://supabase.test", "cle-service", "documents", transport=httpx.MockTransport(gestionnaire), **kw
    )


def test_telecharger_lit_le_fichier_prive_avec_la_cle_de_service():
    vues = []

    async def gestionnaire(requete):
        vues.append(requete)
        return httpx.Response(200, content=b"%PDF-contenu")

    async def scenario():
        s = stockage(gestionnaire)
        try:
            return await s.telecharger("documents/abc/1", 1000)
        finally:
            await s.fermer()

    assert asyncio.run(scenario()) == b"%PDF-contenu"
    assert vues[0].method == "GET"
    assert str(vues[0].url) == "http://supabase.test/storage/v1/object/authenticated/documents/documents/abc/1"
    assert vues[0].headers["authorization"] == "Bearer cle-service"


@pytest.mark.parametrize("statut", [400, 404])
def test_telecharger_objet_absent(statut):
    async def gestionnaire(requete):
        return httpx.Response(statut, json={"error": "not_found"})

    async def scenario():
        s = stockage(gestionnaire)
        try:
            await s.telecharger("documents/abc/1", 1000)
        finally:
            await s.fermer()

    with pytest.raises(ObjetIntrouvable):
        asyncio.run(scenario())


def test_telecharger_refus_trop_gros_et_panne():
    async def trop_gros(requete):
        return httpx.Response(200, content=b"x" * 5000)

    async def refus(requete):
        return httpx.Response(500)

    async def reseau(requete):
        raise httpx.ConnectError("injoignable")

    async def appeler(gestionnaire, taille_max=1000):
        s = stockage(gestionnaire)
        try:
            await s.telecharger("documents/abc/1", taille_max)
        finally:
            await s.fermer()

    with pytest.raises(ErreurStockage, match="plus gros"):
        asyncio.run(appeler(trop_gros))
    with pytest.raises(ErreurStockage, match="statut 500"):
        asyncio.run(appeler(refus))
    with pytest.raises(StockageIndisponible):
        asyncio.run(appeler(reseau))


# --------------------------------------------------------------------------- pypdf (vrais petits PDF)


def test_pypdf_texte_page_vide_et_ordre_des_pages():
    contenu = pdf_de_pages(["Premiere page de cours", "", "Troisieme page (avec parentheses)"])
    ouvert = PypdfParser().ouvrir(contenu)
    assert ouvert.nombre_pages == 3
    assert "Premiere page de cours" in ouvert.texte_page(1)
    assert ouvert.texte_page(2).strip() == ""  # page sans texte natif
    assert "Troisieme page (avec parentheses)" in ouvert.texte_page(3)
    with pytest.raises(ValueError):
        ouvert.texte_page(4)
    with pytest.raises(ValueError):
        ouvert.texte_page(0)


def test_pypdf_protege_par_mot_de_passe():
    with pytest.raises(FichierIllisible) as exc:
        PypdfParser().ouvrir(pdf_protege(["Texte confidentiel du cours"]))
    assert "confidentiel" not in str(exc.value)


@pytest.mark.parametrize(
    "contenu",
    [
        b"",
        b"%PDF-1.4\nce n'est pas un vrai pdf\n",
        b"PK\x03\x04 pas un pdf du tout",
        pdf_de_pages(["Texte"])[:120],  # tronqué
    ],
)
def test_pypdf_corrompu(contenu):
    with pytest.raises(FichierIllisible):
        PypdfParser().ouvrir(contenu)


def test_pypdf_sans_acces_reseau(monkeypatch):
    import socket

    def interdit(*args, **kwargs):
        raise AssertionError("accès réseau interdit")

    monkeypatch.setattr(socket.socket, "connect", interdit)
    ouvert = PypdfParser().ouvrir(pdf_de_pages(["Texte local"]))
    assert "Texte local" in ouvert.texte_page(1)
