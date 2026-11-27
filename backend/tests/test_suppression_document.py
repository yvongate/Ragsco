"""Story 2.8 (backend) : migration 0010, `DELETE /api/v1/admin/documents/{id}`, purge de Storage par préfixe,
reprise par le balayage, course avec une indexation en cours.

Aucun appel réseau : mêmes faux que les stories 2.3 à 2.7. Les requêtes de l'application passent par le rôle
applicatif `ragsco_app` sur une vraie base Postgres de test.
"""

import asyncio
import json
import logging
import time
import uuid

import httpx
import psycopg
import pytest

from app.adapters.supabase_storage import SupabaseFileStorage
from app.core.deps import creer_pool
from app.modules.documents import service
from app.modules.documents.indexation import Indexeur, chemin_page
from app.modules.documents.service import chemin_original
from app.openapi_export import construire_schema
from app.ports.file_storage import ErreurStockage
from tests.fakes.document_parser_faux import FauxDocumentParser
from tests.fakes.embedder_faux import FauxEmbedder
from tests.fakes.file_storage_faux import panne_delai
from tests.fakes.llm_client_faux import FauxLLMClient
from tests.fakes.page_renderer_faux import FauxPageRenderer
from tests.test_detail_modification_quarantaine import detail, modifier, passage, passages_de  # noqa: F401
from tests.test_documents import CHAMPS, URL, envoyer, env, pdf  # noqa: F401  (fixtures réutilisées)
from tests.test_indexation import (  # noqa: F401  (fixtures réutilisées)
    VECTEUR_SQL,
    _document_proprietaire,
    banc,
    creer_document,
    etat,
    executer,
    indexer,
    texte_page,
)
from tests.test_profil_auth import (  # noqa: F401  (fixtures réutilisées)
    auth,
    base_migree,
    claims,
    cle_ec,
    cle_rsa,
    construire,
    lire,
)
from tests.test_relance_indexation import avec_pool, relancer, semer  # noqa: F401


def supprimer(env, document_id, entetes=None):
    return env.client.delete(
        f"{URL}/{document_id}", headers=entetes if entetes is not None else env.admin
    )


def garnir_storage(env, document_id, nb_pages=3):
    """Original et images de pages d'un Document dans le faux Storage."""
    env.stockage.objets[chemin_original(document_id)] = pdf(str(document_id))
    for numero in range(1, nb_pages + 1):
        env.stockage.objets[chemin_page(document_id, numero)] = b"image"


def sous_prefixe(env, document_id):
    return sorted(c for c in env.stockage.objets if c.startswith(f"documents/{document_id}/"))


def indexeur_de_test(env, pool=None, **surcharges):
    """Indexeur branché sur le faux Storage de l'environnement (celui de l'application visait le vrai)."""
    reglages = env.app.state.settings.model_copy(update=surcharges)
    return Indexeur(
        pool or env.app.state.pool, env.stockage, FauxDocumentParser(), FauxEmbedder(), FauxLLMClient(),
        FauxPageRenderer(), reglages,
    )  # fmt: skip


@pytest.fixture
def indexeur(env):
    env.app.state.indexeur = indexeur_de_test(env)
    return env.app.state.indexeur


def lignes(dsn, document_id):
    """(documents, indexation, passages) restants pour ce Document."""
    return tuple(
        lire(dsn, f"SELECT count(*) FROM {table} WHERE {col} = %s", (document_id,))[0][0]
        for table, col in (("documents", "id"), ("indexation", "document_id"), ("passages", "document_id"))
    )


# --------------------------------------------------------------------------- migration 0010


def test_migration_0010_droits_et_limites(base_migree):
    dsn, dsn_app = base_migree
    with psycopg.connect(dsn, autocommit=True) as c:
        document_id = _document_proprietaire(c)
        c.execute("INSERT INTO matieres (nom) VALUES ('Autre')")
    assert ("0014",) in lire(dsn, "SELECT version FROM schema_migrations ORDER BY 1")
    with psycopg.connect(dsn_app, autocommit=True) as c:
        c.execute("UPDATE documents SET etat = 'suppression_en_cours' WHERE id = %s", (document_id,))
        for interdit in (
            "UPDATE documents SET hash_sha256 = 'z'",
            "UPDATE documents SET version = 2",
            "UPDATE documents SET format = 'pdf'",
            "UPDATE documents SET nom_fichier_origine = 'z'",
            "DELETE FROM matieres",
            # `DELETE FROM profils` est accordé depuis la migration 0026 (suppression de compte, story 8.1) : retiré d'ici.
            # `DELETE FROM limites_debit` est accordé depuis la migration 0021 (purge opportuniste, story 5.2) : retiré d'ici.
            "UPDATE indexation SET document_id = gen_random_uuid()",
            "UPDATE passages SET texte = 'z'",
            "TRUNCATE documents",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(interdit)
        c.execute("DELETE FROM indexation WHERE document_id = %s", (document_id,))
        c.execute("DELETE FROM documents WHERE id = %s", (document_id,))
    assert lire(dsn, "SELECT count(*) FROM documents")[0][0] == 0
    assert lire(dsn, "SELECT count(*) FROM matieres")[0][0] == 2  # les Matières sont conservées


# --------------------------------------------------------------------------- suppression complète


def test_suppression_complete_passages_indexation_fichier_images(env, indexeur):
    document_id = semer(env, statut="termine", tentative=1)
    for page in (1, 2):
        passage(env.dsn, document_id, tentative=1, quarantaine=page == 2, page=page)
    garnir_storage(env, document_id)
    autre = semer(env, statut="termine", tentative=1)
    passage(env.dsn, autre, tentative=1, quarantaine=False)
    garnir_storage(env, autre, nb_pages=1)

    r = supprimer(env, document_id)
    assert r.status_code == 204 and r.content == b""
    assert lignes(env.dsn, document_id) == (0, 0, 0)
    assert sous_prefixe(env, document_id) == []
    # L'autre Document n'est pas touché.
    assert lignes(env.dsn, autre) == (1, 1, 1) and len(sous_prefixe(env, autre)) == 2
    assert lire(env.dsn, "SELECT count(*) FROM matieres")[0][0] == 1  # la Matière est conservée
    assert detail(env, document_id).status_code == 404
    assert detail(env, autre).status_code == 200


@pytest.mark.parametrize("statut", ["en_attente", "en_cours", "termine", "echec"])
def test_suppression_quel_que_soit_le_statut(env, indexeur, statut):
    document_id = semer(env, statut=statut, tentative=1)
    garnir_storage(env, document_id, nb_pages=2)
    assert supprimer(env, document_id).status_code == 204
    assert lignes(env.dsn, document_id) == (0, 0, 0)
    assert sous_prefixe(env, document_id) == []


def test_document_sans_image_ni_passage_et_fichier_deja_absent(env, indexeur):
    document_id = semer(env, statut="en_attente", tentative=0)  # rien dans Storage : fichier déjà supprimé
    assert supprimer(env, document_id).status_code == 204
    assert lignes(env.dsn, document_id) == (0, 0, 0)


def test_purge_images_orphelines_d_une_indexation_echouee(env, indexeur):
    """Images de pages d'un Document `echec` (conservées par 2.5a) : emportées par la purge de préfixe."""
    document_id = semer(env, statut="echec", tentative=3, code_erreur="VISION_INDISPONIBLE")
    garnir_storage(env, document_id, nb_pages=12)
    env.stockage.objets[f"documents/{document_id}/pages/999"] = b"orpheline"
    voisin = uuid.uuid4()
    env.stockage.objets[f"documents/{voisin}/1"] = b"autre"
    assert supprimer(env, document_id).status_code == 204
    assert sous_prefixe(env, document_id) == []
    assert list(env.stockage.objets) == [f"documents/{voisin}/1"]


def test_hash_de_nouveau_importable_apres_suppression(env, indexeur):
    contenu = pdf("reimport")
    premier = envoyer(env, contenu)
    assert premier.status_code == 201
    ancien = premier.json()["id"]
    doublon = envoyer(env, contenu)
    assert doublon.status_code == 409 and doublon.json()["code"] == "DOUBLON"
    assert supprimer(env, ancien).status_code == 204
    assert lire(env.dsn, "SELECT count(*) FROM documents")[0][0] == 0
    nouveau = envoyer(env, contenu)
    assert nouveau.status_code == 201 and nouveau.json()["id"] != ancien
    assert sous_prefixe(env, ancien) == []


# --------------------------------------------------------------------------- effets de la transaction 1 et 2


def test_apres_les_transactions_1_et_2_le_document_est_invisible_et_passages_supprimes(env, indexeur):
    document_id = semer(env, statut="termine", tentative=1)
    p = passage(env.dsn, document_id, tentative=1)
    garnir_storage(env, document_id)
    env.stockage.echec_suppression = panne_delai()
    assert supprimer(env, document_id).status_code == 204  # 204 : transactions 1 et 2 réussies
    # Le Storage a échoué : la ligne reste, mais elle est invisible et sans passage ni indexation.
    assert lire(env.dsn, "SELECT etat FROM documents WHERE id = %s", (document_id,)) == [("suppression_en_cours",)]
    assert lignes(env.dsn, document_id) == (1, 0, 0)
    assert len(sous_prefixe(env, document_id)) == 4

    assert document_id not in {d["id"] for d in env.client.get(URL, headers=env.admin).json()["items"]}
    assert detail(env, document_id).status_code == 404
    assert modifier(env, document_id, {"nom": "x"}).status_code == 404
    assert relancer(env, document_id).status_code == 404
    assert env.client.get(f"{URL}/{document_id}/passages-en-quarantaine", headers=env.admin).status_code == 404
    for methode, suffixe in (("post", "/autoriser"), ("delete", "")):
        r = getattr(env.client, methode)(f"{URL}/{document_id}/passages/{p}{suffixe}", headers=env.admin)
        # la ligne `indexation` a disparu (transaction 2) : le Document est introuvable pour les décisions
        assert r.status_code == 404 and r.json()["code"] == "DOCUMENT_INTROUVABLE"
    # Les Matières ne comptent plus ce Document.
    assert env.client.get("/api/v1/admin/matieres", headers=env.admin).json()[0]["nb_documents"] == 0


def test_echec_storage_journalise_sans_donnee_sensible_puis_reprise_par_le_balayage(env, indexeur, caplog):
    caplog.set_level(logging.DEBUG)
    document_id = semer(env, statut="termine", tentative=1)
    garnir_storage(env, document_id)
    env.stockage.echec_suppression = ErreurStockage("SECRET-URL-https://x.test/cle=abc")
    assert supprimer(env, document_id).status_code == 204
    assert lignes(env.dsn, document_id)[0] == 1
    texte = "\n".join(f"{e.getMessage()} {getattr(e, 'document_id', '')}" for e in caplog.records)
    assert "Purge Storage en échec" in texte and str(document_id) in texte
    assert "SECRET" not in texte and "cle=abc" not in texte

    # Storage rétabli : le balayage périodique termine la suppression (ligne `documents` comprise).
    env.stockage.echec_suppression = None

    async def scenario(pool):
        await indexeur_de_test(env, pool).balayer()

    avec_pool(env.dsn_app, scenario)
    assert lignes(env.dsn, document_id) == (0, 0, 0)
    assert sous_prefixe(env, document_id) == []


def test_echec_de_la_liste_storage_reste_en_suppression(env, indexeur):
    document_id = semer(env, statut="echec", tentative=1)
    garnir_storage(env, document_id)
    env.stockage.echec_liste = panne_delai()
    assert supprimer(env, document_id).status_code == 204
    assert lignes(env.dsn, document_id)[0] == 1 and detail(env, document_id).status_code == 404
    env.stockage.echec_liste = None

    async def scenario(pool):
        await indexeur_de_test(env, pool).reprendre_suppressions()

    avec_pool(env.dsn_app, scenario)
    assert lignes(env.dsn, document_id) == (0, 0, 0) and sous_prefixe(env, document_id) == []


def test_reprise_au_demarrage_par_la_boucle_de_balayage(env, indexeur):
    document_id = semer(env, statut="termine", tentative=1)
    garnir_storage(env, document_id)
    env.stockage.echec_suppression = panne_delai()
    assert supprimer(env, document_id).status_code == 204
    env.stockage.echec_suppression = None

    async def scenario(pool):
        idx = indexeur_de_test(env, pool, indexation_automatique=True, indexation_balayage_secondes=60)
        idx.demarrer()  # premier tour immédiat : « au démarrage »
        try:
            fin = time.monotonic() + 10
            while time.monotonic() < fin and lignes(env.dsn, document_id)[0] == 1:
                await asyncio.sleep(0.05)
        finally:
            await idx.arreter()

    avec_pool(env.dsn_app, scenario)
    assert lignes(env.dsn, document_id) == (0, 0, 0) and sous_prefixe(env, document_id) == []


def test_reprise_apres_arret_entre_les_transactions_1_et_2(env, indexeur):
    """Arrêt du processus après la transaction 1 : passages et indexation encore là, la reprise les supprime."""
    document_id = semer(env, statut="en_cours", tentative=1)
    passage(env.dsn, document_id, tentative=1, quarantaine=False)
    garnir_storage(env, document_id)
    with psycopg.connect(env.dsn, autocommit=True) as c:
        c.execute("UPDATE documents SET etat = 'suppression_en_cours' WHERE id = %s", (document_id,))

    async def scenario(pool):
        await indexeur_de_test(env, pool).balayer()

    avec_pool(env.dsn_app, scenario)
    assert lignes(env.dsn, document_id) == (0, 0, 0) and sous_prefixe(env, document_id) == []


# --------------------------------------------------------------------------- idempotence, erreurs d'accès


def test_delete_idempotent_et_reprend_ou_la_suppression_s_est_arretee(env, indexeur):
    document_id = semer(env, statut="termine", tentative=1)
    garnir_storage(env, document_id)
    env.stockage.echec_suppression = panne_delai()
    assert supprimer(env, document_id).status_code == 204
    assert supprimer(env, document_id).status_code == 204  # toujours `suppression_en_cours` : idempotent
    assert lignes(env.dsn, document_id)[0] == 1
    env.stockage.echec_suppression = None
    assert supprimer(env, document_id).status_code == 204  # reprend la purge et supprime la ligne
    assert lignes(env.dsn, document_id) == (0, 0, 0) and sous_prefixe(env, document_id) == []
    r = supprimer(env, document_id)  # ligne disparue : identifiant inconnu
    assert r.status_code == 404 and r.json()["code"] == "DOCUMENT_INTROUVABLE"


def test_identifiant_inconnu_404_et_identifiant_invalide_422(env, indexeur):
    r = supprimer(env, uuid.uuid4())
    assert r.status_code == 404 and r.json()["code"] == "DOCUMENT_INTROUVABLE"
    assert supprimer(env, "pas-un-uuid").status_code == 422


def test_etudiant_403_et_anonyme_401_rien_n_est_supprime(env, indexeur):
    document_id = semer(env, statut="termine", tentative=1)
    garnir_storage(env, document_id)
    r = supprimer(env, document_id, entetes=env.etudiant)
    assert r.status_code == 403 and r.json()["code"] == "ACCES_REFUSE"
    assert env.client.delete(f"{URL}/{document_id}").status_code == 401
    assert lignes(env.dsn, document_id)[0] == 1 and len(sous_prefixe(env, document_id)) == 4
    assert lire(env.dsn, "SELECT etat FROM documents WHERE id = %s", (document_id,)) == [("actif",)]


def test_openapi_decrit_la_suppression():
    schema = construire_schema()
    operation = schema["paths"][f"{URL}/{{document_id}}"]["delete"]
    assert set(operation["responses"]) >= {"204", "401", "403", "404", "503"}
    assert "content" not in operation["responses"]["204"]
    assert "DOCUMENT_INTROUVABLE" in operation["responses"]["404"]["description"]


# --------------------------------------------------------------------------- créneau d'indexation et course


def test_la_suppression_libere_le_creneau_en_cours_et_la_file_continue(banc):
    bloque = creer_document(banc, statut="en_cours", tentative=1, battement=None)
    suivant = creer_document(banc, statut="en_attente")
    banc.parseur.pages = ["des mots pour un passage"]

    async def scenario(indexeur, pool):
        await service.poser_suppression(pool, bloque)
        assert await indexeur.achever_suppression(bloque)
        await indexeur.traiter_file()  # l'index unique partiel n'est plus occupé

    executer(banc, scenario)
    assert lignes(banc.dsn, bloque) == (0, 0, 0)
    assert etat(banc, suivant)[0] == "termine"


def test_suppression_pendant_l_indexation_aucun_passage_residuel_jamais_termine(banc, monkeypatch):
    banc.parseur.pages = [texte_page(n) for n in range(1, 7)]
    document_id = creer_document(banc)
    terminaisons = []
    vraie = service.terminer_indexation

    async def espion(pool, doc, tentative):
        resultat = await vraie(pool, doc, tentative)
        terminaisons.append(resultat)
        return resultat

    monkeypatch.setattr(service, "terminer_indexation", espion)
    suppression = {}

    async def scenario(indexeur, pool):
        async def supprimer_en_parallele():
            await service.poser_suppression(pool, document_id)
            return await indexeur.achever_suppression(document_id)

        async def au_vol():
            # Au 3e lot : la suppression part pendant que la tâche écrit ses lots.
            if len(banc.embedder.appels) == 3:
                suppression["tache"] = asyncio.create_task(supprimer_en_parallele())
            await asyncio.sleep(0)

        banc.embedder.avant_appel = au_vol
        await indexeur.traiter_file()
        return await suppression["tache"]

    termine = executer(banc, scenario, PASSAGE_TAILLE_JETONS=10, PASSAGE_RECOUVREMENT_JETONS=0, EMBEDDING_LOT_TAILLE=1)
    assert termine is True
    assert lignes(banc.dsn, document_id) == (0, 0, 0)  # aucun passage résiduel, plus de ligne
    assert terminaisons == []  # jamais `termine` : la tâche abandonne avant d'appeler la terminaison
    assert [c for c in banc.stockage.objets if f"documents/{document_id}/" in c] == []  # aucune image orpheline
    assert len(banc.embedder.appels) <= 5  # arrêtée au plus deux lots après le déclenchement (au 3e)


def test_le_verrou_serialise_un_lot_en_cours_et_la_transaction_1(banc):
    """Un lot (FOR SHARE) en cours : la transaction 1 l'attend ; le passage écrit par le lot est ensuite
    supprimé par la transaction 2 (aucun passage résiduel)."""
    document_id = creer_document(banc, statut="en_cours", tentative=1)

    async def scenario(indexeur, pool):
        lot = await psycopg.AsyncConnection.connect(banc.dsn, autocommit=False)
        try:
            await lot.execute(
                "SELECT 1 FROM documents d JOIN indexation i ON i.document_id = d.id WHERE d.id = %s "
                "FOR SHARE OF d, i",
                (document_id,),
            )
            tache = asyncio.create_task(service.poser_suppression(pool, document_id))
            await asyncio.sleep(0.5)
            assert not tache.done()  # la suppression attend la fin du lot
            await lot.execute(
                "INSERT INTO passages (document_id, modalite, page, texte, embedding, modele_embedding, "
                f"dimension, tentative) VALUES (%s, 'texte', 1, 't', {VECTEUR_SQL}, 'm', 1536, 1)",
                (document_id,),
            )
            await lot.commit()
            await asyncio.wait_for(tache, 10)
        finally:
            await lot.close()

    executer(banc, scenario)
    assert lire(banc.dsn, "SELECT etat FROM documents WHERE id = %s", (document_id,)) == [("suppression_en_cours",)]
    assert lignes(banc.dsn, document_id) == (1, 0, 0)


def test_tache_non_arretee_a_temps_la_ligne_est_conservee_puis_reprise(banc):
    banc.parseur.pages = [texte_page(1), texte_page(2)]
    document_id = creer_document(banc)

    async def scenario(indexeur, pool):
        indexeur._delai_arret = 0.2  # 30 s en production
        liberer = asyncio.Event()

        async def lent():
            await liberer.wait()  # appel qui ne rend pas la main : la tâche ne peut pas s'arrêter

        banc.embedder.avant_appel = lent
        tache = asyncio.create_task(indexeur.traiter_file())
        while not banc.embedder.appels:
            await asyncio.sleep(0.01)
        await service.poser_suppression(pool, document_id)
        assert await indexeur.achever_suppression(document_id) is False
        assert lignes(banc.dsn, document_id)[0] == 1  # ligne conservée
        assert chemin_original(document_id) in banc.stockage.objets  # rien purgé
        liberer.set()
        await tache  # la tâche voit l'abandon (zéro ligne écrite) et s'arrête
        assert await indexeur.achever_suppression(document_id) is True

    executer(banc, scenario, PASSAGE_TAILLE_JETONS=10, PASSAGE_RECOUVREMENT_JETONS=0, EMBEDDING_LOT_TAILLE=1)
    assert lignes(banc.dsn, document_id) == (0, 0, 0)
    assert [c for c in banc.stockage.objets if f"documents/{document_id}/" in c] == []


# --------------------------------------------------------------------------- adaptateur Storage : pagination


def test_storage_liste_paginee_et_purge_de_prefixe():
    vues = []

    async def gestionnaire(requete):
        vues.append(requete)
        if "/object/list/" in str(requete.url):
            decalage = json.loads(requete.content)["offset"]
            noms = [{"name": str(n)} for n in range(decalage, min(decalage + 1000, 1003))]
            return httpx.Response(200, json=noms)
        return httpx.Response(200, json={})

    async def scenario():
        s = SupabaseFileStorage(
            "https://projet.exemple.test", "cle-service-de-test", "documents", transport=httpx.MockTransport(gestionnaire)
        )
        try:
            return await s.lister("documents/d/pages")
        finally:
            await s.fermer()

    chemins = asyncio.run(scenario())
    assert len(chemins) == 1003 and chemins[0] == "documents/d/pages/0" and chemins[-1] == "documents/d/pages/1002"
    assert [json.loads(v.content)["offset"] for v in vues] == [0, 1000]


def test_storage_liste_ignore_les_sous_dossiers_et_suppression_nosuchkey_toleree():
    """Supabase rend un sous-dossier avec `id: null` et signale un objet absent par `400 NoSuchKey` (bug du 2026-11-22)."""
    supprimes = []

    async def gestionnaire(requete):
        if "/object/list/" in str(requete.url):
            return httpx.Response(200, json=[{"name": "original.pdf", "id": "a1"}, {"name": "pages", "id": None}])
        supprimes.append(requete.url.path)
        return httpx.Response(400, json={"statusCode": "404", "error": "not_found", "message": "Object not found", "code": "NoSuchKey"})

    async def scenario():
        s = SupabaseFileStorage(
            "https://projet.exemple.test", "cle-service-de-test", "documents", transport=httpx.MockTransport(gestionnaire)
        )
        try:
            chemins = await s.lister("documents/d")
            await s.supprimer("documents/d/original.pdf")  # objet déjà absent : aucune erreur
            return chemins
        finally:
            await s.fermer()

    assert asyncio.run(scenario()) == ["documents/d/original.pdf"]
    assert len(supprimes) == 1


def test_storage_suppression_400_autre_que_nosuchkey_reste_une_erreur():
    async def gestionnaire(requete):
        return httpx.Response(400, json={"statusCode": "400", "error": "invalid", "message": "Bad request"})

    async def scenario():
        s = SupabaseFileStorage(
            "https://projet.exemple.test", "cle-service-de-test", "documents", transport=httpx.MockTransport(gestionnaire)
        )
        try:
            await s.supprimer("documents/d/original.pdf")
        finally:
            await s.fermer()

    with pytest.raises(ErreurStockage):
        asyncio.run(scenario())


# --------------------------------------------------------------------------- relectures 2.8


def test_reimport_d_un_fichier_en_cours_de_suppression_409_sans_fantome(env, indexeur):
    contenu = pdf("fantome")
    ancien = envoyer(env, contenu).json()["id"]
    env.stockage.echec_suppression = panne_delai()
    assert supprimer(env, ancien).status_code == 204  # reste `suppression_en_cours`
    r = envoyer(env, contenu)
    corps = r.json()
    assert r.status_code == 409 and corps["code"] == "DOCUMENT_EN_SUPPRESSION"
    assert not corps.get("details") and ancien not in r.text  # aucun identifiant vers un fantôme
    assert lire(env.dsn, "SELECT count(*) FROM documents")[0][0] == 1
    env.stockage.echec_suppression = None
    assert supprimer(env, ancien).status_code == 204
    assert envoyer(env, contenu).status_code == 201  # la purge terminée, le hash est de nouveau libre


def test_purge_dont_les_passes_s_epuisent_leve_et_conserve_la_ligne(env, indexeur):
    """Un objet qui réapparaît à chaque passe : préfixe jamais vide -> erreur, la ligne n'est pas supprimée."""
    document_id = semer(env, statut="termine", tentative=1)
    garnir_storage(env, document_id, nb_pages=2)

    async def sans_effet(chemin):
        env.stockage.suppressions.append(chemin)  # la suppression « réussit » mais l'objet reste

    env.stockage.supprimer = sans_effet
    with pytest.raises(ErreurStockage, match="non vide"):
        asyncio.run(service.purger_prefixe(env.stockage, document_id))
    assert supprimer(env, document_id).status_code == 204
    assert lignes(env.dsn, document_id)[0] == 1  # ligne conservée, le balayage réessaiera
    assert len(sous_prefixe(env, document_id)) == 3


def test_liste_storage_limite_atteinte_leve_au_lieu_de_tronquer(monkeypatch):
    from app.adapters import supabase_storage

    monkeypatch.setattr(supabase_storage, "LISTE_MAX_TOTAL", 2000)

    async def gestionnaire(requete):
        decalage = json.loads(requete.content)["offset"]
        return httpx.Response(200, json=[{"name": str(n)} for n in range(decalage, decalage + 1000)])

    async def scenario():
        s = SupabaseFileStorage(
            "https://projet.exemple.test", "cle-service-de-test", "documents", transport=httpx.MockTransport(gestionnaire)
        )
        try:
            await s.lister("documents/d")
        finally:
            await s.fermer()

    with pytest.raises(ErreurStockage, match="limite"):
        asyncio.run(scenario())


def test_achever_ne_declare_pas_supprime_une_ligne_qui_existe_encore(env, indexeur, caplog):
    caplog.set_level(logging.INFO)
    document_id = semer(env, statut="termine", tentative=1)  # `actif` : la suppression n'a pas été posée

    async def scenario(pool):
        return await service.achever_suppression(pool, env.stockage, document_id)

    assert avec_pool(env.dsn_app, scenario) is False
    assert lignes(env.dsn, document_id)[0] == 1
    assert "document_supprime" not in [r.getMessage() for r in caplog.records]
    # Ligne déjà absente : succès.
    inconnu = uuid.uuid4()

    async def absent(pool):
        return await service.achever_suppression(pool, env.stockage, inconnu)

    assert avec_pool(env.dsn_app, absent) is True


def test_echec_de_la_transaction_2_erreur_puis_nouveau_delete_reprend(env, indexeur, monkeypatch):
    document_id = semer(env, statut="termine", tentative=1)
    passage(env.dsn, document_id, tentative=1, quarantaine=False)
    garnir_storage(env, document_id)
    vraie = service.supprimer_donnees_du_document

    async def en_panne(connexion, doc):
        raise psycopg.OperationalError("base muette")

    monkeypatch.setattr(service, "supprimer_donnees_du_document", en_panne)
    assert supprimer(env, document_id).status_code == 503
    # Transaction 1 validée, transaction 2 annulée : invisible mais passages et indexation encore là.
    assert lire(env.dsn, "SELECT etat FROM documents WHERE id = %s", (document_id,)) == [("suppression_en_cours",)]
    assert lignes(env.dsn, document_id) == (1, 1, 1)
    assert detail(env, document_id).status_code == 404
    monkeypatch.setattr(service, "supprimer_donnees_du_document", vraie)
    assert supprimer(env, document_id).status_code == 204
    assert lignes(env.dsn, document_id) == (0, 0, 0) and sous_prefixe(env, document_id) == []


def test_le_battement_d_un_document_en_suppression_pose_l_abandon(banc):
    document_id = creer_document(banc, statut="en_cours", tentative=1)

    async def scenario(indexeur, pool):
        assert await service.battre(pool, document_id, 1) is True
        with psycopg.connect(banc.dsn, autocommit=True) as c:
            c.execute("UPDATE documents SET etat = 'suppression_en_cours' WHERE id = %s", (document_id,))
        assert await service.battre(pool, document_id, 1) is False
        abandon = asyncio.Event()
        await asyncio.wait_for(indexeur._battre(document_id, 1, abandon), 5)  # rend la main après avoir posé l'abandon
        return abandon.is_set()

    assert executer(banc, scenario, INDEXATION_BATTEMENT_SECONDES=0.01) is True
