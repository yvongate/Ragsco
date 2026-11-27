"""Story 2.3 (compléments de revue) : réponses d'embeddings invalides, attente `Retry-After`, lecture Storage."""

import asyncio

import httpx
import pytest

from app.adapters.openai_embedder import OpenAIEmbedder
from app.ports.embedder import EmbedderIndisponible
from app.ports.file_storage import ErreurStockage, ObjetIntrouvable, StockageIndisponible
from tests.test_adaptateurs_indexation import CLE, reponse_embeddings, stockage


def vectoriser(gestionnaire, textes=("a",), attente=None, dimension=4):
    pauses: list[float] = []

    async def pause(secondes):
        pauses.append(secondes)

    async def scenario():
        e = OpenAIEmbedder(
            CLE, "modele-de-test", dimension, "https://api.exemple.test/v1",
            transport=httpx.MockTransport(gestionnaire), attente=attente or pause,
        )  # fmt: skip
        try:
            return await e.vectoriser(list(textes))
        finally:
            await e.fermer()

    return asyncio.run(scenario()), pauses


# --------------------------------------------------------------------------- vecteurs NaN / infinis


@pytest.mark.parametrize("valeur", ["NaN", "Infinity", "-Infinity", "1e999"])
def test_vecteur_non_fini_refuse_comme_echec_fournisseur(valeur):
    corps = ('{"data":[{"index":0,"embedding":[%s,1,1,1]}]}' % valeur).encode()

    async def gestionnaire(requete):
        return httpx.Response(200, content=corps)

    with pytest.raises(EmbedderIndisponible):  # mappé en FOURNISSEUR_IA_INDISPONIBLE par l'Indexeur
        vectoriser(gestionnaire)


# --------------------------------------------------------------------------- index de la réponse


@pytest.mark.parametrize(
    "indices",
    [[0, 0], [1, 2], [0, 2], [1, 0, 0], ["0", "1"], [0.0, 1.0], [True, False]],
)
def test_index_de_la_reponse_doivent_former_zero_a_n_moins_un(indices):
    n = len(indices)
    corps = {"data": [{"index": i, "embedding": [1.0] * 4} for i in indices]}

    async def gestionnaire(requete):
        return httpx.Response(200, json=corps)

    with pytest.raises(EmbedderIndisponible):
        vectoriser(gestionnaire, textes=["t"] * n)


def test_index_corrects_dans_le_desordre_acceptes():
    async def gestionnaire(requete):
        return httpx.Response(200, json=reponse_embeddings(["a", "b", "c"]))

    vecteurs, _ = vectoriser(gestionnaire, textes=["a", "b", "c"])
    assert vecteurs == [[1.0] * 4, [2.0] * 4, [3.0] * 4]


# --------------------------------------------------------------------------- Retry-After avant le second essai


def _gestionnaire_puis_succes(statut, entetes):
    appels = []

    async def gestionnaire(requete):
        appels.append(1)
        if len(appels) == 1:
            return httpx.Response(statut, headers=entetes)
        return httpx.Response(200, json=reponse_embeddings(["a"]))

    return gestionnaire


@pytest.mark.parametrize(
    ("statut", "entetes", "attendu"),
    [
        (429, {"Retry-After": "1"}, [1.0]),
        (429, {"Retry-After": "0.5"}, [0.5]),
        (503, {"Retry-After": "120"}, [2.0]),  # plafonné à 2 s
        (500, {"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}, []),  # date HTTP : ignorée
        (429, {"Retry-After": "-3"}, []),
        (503, {}, []),  # sans en-tête : pas d'attente
    ],
)
def test_attente_retry_after_plafonnee_avant_le_second_essai(statut, entetes, attendu):
    vecteurs, pauses = vectoriser(_gestionnaire_puis_succes(statut, entetes))
    assert vecteurs == [[1.0] * 4]
    assert pauses == attendu


def test_pas_d_attente_apres_le_dernier_essai():
    async def gestionnaire(requete):
        return httpx.Response(429, headers={"Retry-After": "1"})

    pauses = []

    async def pause(secondes):
        pauses.append(secondes)

    with pytest.raises(EmbedderIndisponible):
        vectoriser(gestionnaire, attente=pause)
    assert pauses == [1.0]  # une seule attente, entre les deux essais


# --------------------------------------------------------------------------- lecture Storage


def lire_objet(gestionnaire):
    async def scenario():
        s = stockage(gestionnaire)
        try:
            return await s.telecharger("documents/abc/1", 1000)
        finally:
            await s.fermer()

    return asyncio.run(scenario())


def test_400_avec_corps_not_found_est_un_objet_absent():
    async def gestionnaire(requete):
        return httpx.Response(
            400, json={"statusCode": "404", "error": "not_found", "message": "Object not found"}
        )

    with pytest.raises(ObjetIntrouvable):
        lire_objet(gestionnaire)


@pytest.mark.parametrize("corps", [{"message": "Invalid JWT"}, {"error": "bad_request"}])
def test_autre_400_est_une_erreur_de_stockage_pas_une_absence(corps):
    async def gestionnaire(requete):
        return httpx.Response(400, json=corps)

    with pytest.raises(ErreurStockage) as exc:
        lire_objet(gestionnaire)
    assert not isinstance(exc.value, (ObjetIntrouvable, StockageIndisponible))


@pytest.mark.parametrize("statut", [429, 500, 503])
def test_indisponibilite_du_storage_a_la_lecture(statut):
    async def gestionnaire(requete):
        return httpx.Response(statut)

    with pytest.raises(StockageIndisponible):
        lire_objet(gestionnaire)
