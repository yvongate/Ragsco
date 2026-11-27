"""Story 2.4a (backend) : migration 0007, progression de l'indexation, plafond de reprises, liste et import
avec `progression` et `code_erreur`, relance `POST /api/v1/admin/documents/{id}/indexation`.

Aucun appel réseau : mêmes faux que la story 2.3. Les requêtes de l'application passent par le rôle applicatif
`ragsco_app` sur une vraie base Postgres de test.
"""

import asyncio
import uuid

import psycopg
import pytest

from app.core.deps import creer_pool
from app.core.errors import ErreurApplicative
from app.modules.documents import service
from app.openapi_export import construire_schema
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

COLONNES = "pages_total, pages_traitees, reprises"


def relancer(env, document_id, entetes=None):
    return env.client.post(
        f"{URL}/{document_id}/indexation", headers=entetes if entetes is not None else env.admin
    )


def semer(env, statut="echec", tentative=1, etat_document="actif", **colonnes) -> uuid.UUID:
    """Document avec indexation dans l'état voulu ; `colonnes` : pages_total, pages_traitees, reprises,
    code_erreur."""
    with psycopg.connect(env.dsn, autocommit=True) as c:
        # L'index unique partiel (une seule indexation `en_cours`) est étranger à ces tests : retiré ici.
        c.execute("DROP INDEX IF EXISTS indexation_une_seule_en_cours")
        document_id = _document_proprietaire(c, statut=statut, tentative=tentative)
        if etat_document != "actif":
            c.execute("UPDATE documents SET etat = %s WHERE id = %s", (etat_document, document_id))
        for nom, valeur in colonnes.items():
            c.execute(f"UPDATE indexation SET {nom} = %s WHERE document_id = %s", (valeur, document_id))
    return document_id


def suivi(dsn, document_id):
    return lire(
        dsn,
        f"SELECT statut, tentative, code_erreur, {COLONNES} FROM indexation WHERE document_id = %s",
        (document_id,),
    )[0]


def avec_pool(dsn_app, scenario):
    async def principal():
        pool = creer_pool(dsn_app)
        await pool.open(wait=True)
        try:
            return await scenario(pool)
        finally:
            await pool.close()

    return asyncio.run(principal())


@pytest.fixture
def declenchements(env):
    """Remplace l'indexeur par un faux qui compte les déclenchements de la tâche."""
    appels = []
    env.app.state.indexeur.declencher = lambda: appels.append(1)
    return appels


# --------------------------------------------------------------------------- migration


def test_migration_0007_colonnes_contraintes_et_droits(base_migree):
    dsn, dsn_app = base_migree
    colonnes = dict(
        (nom, (type_, nul, defaut))
        for nom, type_, nul, defaut in lire(
            dsn,
            "SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns "
            "WHERE table_name = 'indexation' AND column_name IN ('pages_total', 'pages_traitees', 'reprises')",
        )
    )
    assert colonnes == {
        "pages_total": ("integer", "YES", None),
        "pages_traitees": ("integer", "NO", "0"),
        "reprises": ("integer", "NO", "0"),
    }
    assert ("0014",) in lire(dsn, "SELECT version FROM schema_migrations ORDER BY 1")

    with psycopg.connect(dsn, autocommit=True) as c:
        _document_proprietaire(c)
        for requete in (
            "UPDATE indexation SET pages_traitees = -1",
            "UPDATE indexation SET reprises = -1",
            "UPDATE indexation SET pages_total = 3, pages_traitees = 4",
        ):
            with pytest.raises(psycopg.errors.CheckViolation):
                c.execute(requete)
        c.execute("UPDATE indexation SET pages_traitees = 5")  # `pages_total` inconnu : pas de borne
        c.execute("UPDATE indexation SET pages_total = 5")
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("UPDATE indexation SET pages_total = 4")  # inférieur aux pages traitées

    with psycopg.connect(dsn_app, autocommit=True) as c:
        c.execute("UPDATE indexation SET pages_total = 9, pages_traitees = 2, reprises = 1")
        assert c.execute("SELECT pages_total, pages_traitees, reprises FROM indexation").fetchone() == (9, 2, 1)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE indexation SET document_id = gen_random_uuid()")


# --------------------------------------------------------------------------- progression


def test_progression_croissante_page_sans_texte_comptee_et_termine_complet(banc):
    banc.parseur.pages = [texte_page(1), texte_page(2), "", texte_page(4), texte_page(5)]
    banc.llm.descriptions = {3: ""}  # la page 3 n'a ni texte natif ni description : aucun passage
    document_id = creer_document(banc)
    vues = []

    async def observer():
        vues.append(lire(banc.dsn, f"SELECT {COLONNES} FROM indexation")[0][:2])

    banc.embedder.avant_appel = observer
    indexer(banc, PASSAGE_TAILLE_JETONS=500, EMBEDDING_LOT_TAILLE=16)

    # `pages_total` est connu dès la première vectorisation ; une page est comptée une fois écrite.
    # La page 3 (sans texte) est comptée sans vectorisation : 0, 1, puis 3 avant le 3e appel.
    assert vues == [(5, 0), (5, 1), (5, 3), (5, 4)]
    assert suivi(banc.dsn, document_id) == ("termine", 1, None, 5, 5, 0)


def test_progression_ecrite_dans_la_transaction_des_passages(banc):
    """Une page ne compte que si ses passages sont écrits : échec de vectorisation page 2 -> aucune page
    comptée au-delà de la page 1, puis tout est annulé par l'échec."""
    banc.parseur.pages = [texte_page(1), texte_page(2)]
    document_id = creer_document(banc)
    from tests.fakes.embedder_faux import panne_fournisseur

    banc.embedder.echec = panne_fournisseur()
    banc.embedder.echec_des = 2
    indexer(banc, PASSAGE_TAILLE_JETONS=500)
    statut, _, code, total, traitees, _ = suivi(banc.dsn, document_id)
    assert (statut, code, total, traitees) == ("echec", "FOURNISSEUR_IA_INDISPONIBLE", 2, 1)
    assert lire(banc.dsn, "SELECT count(*) FROM passages") == [(0,)]  # passages de la page 1 supprimés


def test_prise_remet_la_progression_a_zero(env):
    document_id = semer(env, statut="en_attente", tentative=3, pages_total=9, pages_traitees=4, reprises=1)

    async def scenario(pool):
        return await service.prendre_indexation(pool, document_id)

    assert avec_pool(env.dsn_app, scenario) == 4
    assert suivi(env.dsn, document_id) == ("en_cours", 4, None, None, 0, 1)


def test_ecriture_refusee_pour_tentative_ancienne_ou_document_non_actif(env):
    ancien = semer(env, statut="en_cours", tentative=2, pages_total=3)
    suppression = semer(env, statut="en_cours", tentative=1, pages_total=3, etat_document="suppression_en_cours")
    vecteur = [0.5] * 1536

    async def scenario(pool):
        return [
            await service.ecrire_passages(pool, ancien, 1, "m", 1536, [(1, "t", vecteur)], compter_page=True),
            await service.ecrire_passages(pool, suppression, 1, "m", 1536, [(1, "t", vecteur)], compter_page=True),
            await service.ecrire_passages(pool, ancien, 2, "m", 1536, [(1, "t", vecteur)], compter_page=True),
        ]

    assert avec_pool(env.dsn_app, scenario) == [False, False, True]
    assert lire(env.dsn, "SELECT document_id, count(*) FROM passages GROUP BY 1") == [(ancien, 1)]
    assert suivi(env.dsn, ancien)[4] == 1  # seule l'écriture de la tentative courante compte
    assert suivi(env.dsn, suppression)[4] == 0


def test_pages_total_ecrit_seulement_pour_la_tentative_courante_en_cours_et_actif(env):
    courant = semer(env, statut="en_cours", tentative=2)
    termine = semer(env, statut="termine", tentative=2)
    suppression = semer(env, statut="en_cours", tentative=1, etat_document="suppression_en_cours")

    async def scenario(pool):
        return [
            await service.enregistrer_nb_pages(pool, courant, 1, 7),  # tentative ancienne
            await service.enregistrer_nb_pages(pool, termine, 2, 7),  # statut autre que `en_cours`
            await service.enregistrer_nb_pages(pool, suppression, 1, 7),  # Document non `actif`
            await service.enregistrer_nb_pages(pool, courant, 2, 7),
        ]

    assert avec_pool(env.dsn_app, scenario) == [False, False, False, True]
    assert suivi(env.dsn, courant)[3] == 7
    assert suivi(env.dsn, termine)[3] is None and suivi(env.dsn, suppression)[3] is None
    nb_pages = lire(env.dsn, "SELECT nb_pages FROM documents WHERE id = ANY(%s)", ([termine, suppression],))
    assert nb_pages == [(None,), (None,)]


# --------------------------------------------------------------------------- plafond de reprises


def _perime(dsn, document_id, tentative, reprises):
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute(
            "UPDATE indexation SET statut = 'en_cours', tentative = %s, reprises = %s, "
            "dernier_battement = now() - interval '10 minutes' WHERE document_id = %s",
            (tentative, reprises, document_id),
        )


def test_plafond_compte_les_reprises_et_non_la_tentative(env):
    document_id = semer(env, statut="en_attente", tentative=0)

    async def scenario(pool):
        resultats = []
        # Tentative déjà élevée (relances manuelles passées) mais aucune reprise : simple reprise.
        _perime(env.dsn, document_id, tentative=10, reprises=0)
        resultats.append(await service.reprendre_indexations_perimees(pool, 300, 3))
        resultats.append(suivi(env.dsn, document_id))
        _perime(env.dsn, document_id, tentative=11, reprises=1)
        await service.reprendre_indexations_perimees(pool, 300, 3)
        resultats.append(suivi(env.dsn, document_id))
        _perime(env.dsn, document_id, tentative=12, reprises=2)  # troisième reprise consécutive : échec
        resultats.append(await service.reprendre_indexations_perimees(pool, 300, 3))
        resultats.append(suivi(env.dsn, document_id))
        return resultats

    repris, premier, second, abandon, dernier = avec_pool(env.dsn_app, scenario)
    assert repris == ([document_id], []) and premier[:3] == ("en_attente", 10, None) and premier[5] == 1
    assert second[:3] == ("en_attente", 11, None) and second[5] == 2
    assert abandon == ([], [document_id])
    assert dernier[:3] == ("echec", 12, "ERREUR_INTERNE")  # tentative jamais diminuée


def test_relance_et_fin_termine_remettent_les_reprises_a_zero(env, declenchements):
    document_id = semer(env, statut="echec", tentative=3, code_erreur="ERREUR_INTERNE", reprises=2)
    assert relancer(env, document_id).status_code == 202
    assert suivi(env.dsn, document_id) == ("en_attente", 3, None, None, 0, 0)

    termine = semer(env, statut="en_cours", tentative=2, pages_total=4, pages_traitees=2, reprises=2)

    async def scenario(pool):
        return await service.terminer_indexation(pool, termine, 2)

    assert avec_pool(env.dsn_app, scenario) is True
    assert suivi(env.dsn, termine) == ("termine", 2, None, 4, 4, 0)


def test_ancien_zombie_sans_effet_apres_relance(env, declenchements):
    document_id = semer(env, statut="echec", tentative=1, code_erreur="ERREUR_INTERNE", pages_total=3)
    assert relancer(env, document_id).status_code == 202
    vecteur = [0.5] * 1536

    async def scenario(pool):
        nouvelle = await service.prendre_indexation(pool, document_id)
        zombie = [
            await service.ecrire_passages(pool, document_id, 1, "m", 1536, [(1, "t", vecteur)], compter_page=True),
            await service.battre(pool, document_id, 1),
            await service.terminer_indexation(pool, document_id, 1),
            await service.echouer_indexation(pool, document_id, 1, "ERREUR_INTERNE"),
        ]
        return nouvelle, zombie

    nouvelle, zombie = avec_pool(env.dsn_app, scenario)
    assert nouvelle == 2 > 1 and zombie == [False] * 4  # la tentative n'a jamais diminué
    assert suivi(env.dsn, document_id)[:2] == ("en_cours", 2)
    assert lire(env.dsn, "SELECT count(*) FROM passages") == [(0,)]


# --------------------------------------------------------------------------- relance


@pytest.mark.matrice("vision.page_en_echec")
def test_relance_d_un_document_en_echec(env, declenchements):
    document_id = semer(
        env, statut="echec", tentative=2, code_erreur="FICHIER_ILLISIBLE", pages_total=8, pages_traitees=3
    )
    r = relancer(env, document_id)
    assert r.status_code == 202, r.text
    corps = r.json()
    assert corps["id"] == str(document_id) and corps["statut"] == "en_attente"
    assert corps["progression"] is None and corps["code_erreur"] is None
    assert set(corps) == {
        "id", "nom", "format", "taille_octets", "matiere", "categorie", "description",
        "importe_le", "contenu_suspect", "statut", "progression", "code_erreur",
    }  # fmt: skip
    # Tentative jamais diminuée ; progression remise à zéro par la relance.
    assert suivi(env.dsn, document_id) == ("en_attente", 2, None, None, 0, 0)
    assert declenchements == [1]  # la tâche reprend la file


@pytest.mark.parametrize("statut", ["en_attente", "en_cours"])
def test_relance_refusee_hors_echec_sans_effet(env, declenchements, statut):
    document_id = semer(env, statut=statut, tentative=1, pages_total=4, pages_traitees=2)
    avant = suivi(env.dsn, document_id)
    r = relancer(env, document_id)
    assert r.status_code == 409 and r.json()["code"] == "INDEXATION_NON_RELANCABLE", r.text
    assert suivi(env.dsn, document_id) == avant and declenchements == []


def test_relance_document_introuvable_ou_non_actif(env, declenchements):
    suppression = semer(env, statut="echec", code_erreur="ERREUR_INTERNE", etat_document="suppression_en_cours")
    for identifiant in (uuid.uuid4(), suppression):
        r = relancer(env, identifiant)
        assert r.status_code == 404 and r.json()["code"] == "DOCUMENT_INTROUVABLE", r.text
    assert suivi(env.dsn, suppression)[0] == "echec" and declenchements == []
    assert relancer(env, "pas-un-uuid").status_code == 422


def test_double_relance_simultanee_une_seule_transition(env):
    document_id = semer(env, statut="echec", tentative=1, code_erreur="ERREUR_INTERNE")

    async def scenario(pool):
        return await asyncio.gather(
            service.relancer_indexation(pool, document_id),
            service.relancer_indexation(pool, document_id),
            return_exceptions=True,
        )

    resultats = avec_pool(env.dsn_app, scenario)
    reussies = [r for r in resultats if isinstance(r, dict)]
    refusees = [r for r in resultats if isinstance(r, ErreurApplicative)]
    assert len(reussies) == 1 and len(refusees) == 1
    assert (refusees[0].statut, refusees[0].code) == (409, "INDEXATION_NON_RELANCABLE")
    assert suivi(env.dsn, document_id)[:3] == ("en_attente", 1, None)


def test_relance_puis_indexation_repart_avec_une_tentative_superieure(banc):
    banc.parseur.pages = [texte_page(1)]
    document_id = creer_document(banc, statut="echec", tentative=1)
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("UPDATE indexation SET code_erreur = 'ERREUR_INTERNE'")

    async def scenario(indexeur, pool):
        await service.relancer_indexation(pool, document_id)
        await indexeur.traiter_file()

    executer(banc, scenario)
    assert etat(banc, document_id)[:3] == ("termine", 2, None)


def test_relance_acces_etudiant_et_sans_jeton(env, declenchements):
    document_id = semer(env, statut="echec", code_erreur="ERREUR_INTERNE")
    r = relancer(env, document_id, env.etudiant)
    assert r.status_code == 403 and r.json()["code"] == "ACCES_REFUSE"
    assert relancer(env, document_id, {}).status_code == 401
    assert suivi(env.dsn, document_id)[0] == "echec" and declenchements == []


# --------------------------------------------------------------------------- liste et import


def test_liste_expose_progression_et_code_erreur(env):
    en_cours = semer(env, statut="en_cours", pages_total=40, pages_traitees=12)
    lecture = semer(env, statut="en_cours")  # PDF pas encore lu
    echec = semer(env, statut="echec", code_erreur="AUCUN_TEXTE")
    termine = semer(env, statut="termine", pages_total=3, pages_traitees=3)
    attente = semer(env, statut="en_attente")
    with psycopg.connect(env.dsn, autocommit=True) as c:
        c.execute("DROP INDEX IF EXISTS indexation_une_seule_en_cours")
    r = env.client.get(URL, headers=env.admin)
    assert r.status_code == 200, r.text
    items = {item["id"]: item for item in r.json()["items"]}
    assert items[str(en_cours)]["progression"] == {"pages_total": 40, "pages_traitees": 12}
    assert items[str(lecture)]["progression"] == {"pages_total": None, "pages_traitees": 0}
    assert items[str(echec)]["code_erreur"] == "AUCUN_TEXTE" and items[str(echec)]["progression"] is None
    for autre in (termine, attente):
        assert items[str(autre)]["progression"] is None and items[str(autre)]["code_erreur"] is None
    assert items[str(en_cours)]["statut"] == "en_cours"
    for item in items.values():  # aucun champ interne
        assert not {"hash_sha256", "chemin", "nom_fichier_origine", "tentative", "reprises"} & set(item)


def test_import_renvoie_progression_et_code_erreur_nuls(env, declenchements):
    r = envoyer(env, pdf("import-2-4a"))
    assert r.status_code == 201, r.text
    assert r.json()["progression"] is None and r.json()["code_erreur"] is None
    assert declenchements == [1]


# --------------------------------------------------------------------------- OpenAPI


def test_openapi_relance_et_codes_d_erreur():
    schema = construire_schema()
    chemin = schema["paths"][f"{URL}/{{document_id}}/indexation"]
    assert set(chemin) == {"post"}
    assert set(chemin["post"]["responses"]) >= {"202", "401", "403", "404", "409"}
    assert "DOCUMENT_INTROUVABLE" in chemin["post"]["responses"]["404"]["description"]
    assert "INDEXATION_NON_RELANCABLE" in chemin["post"]["responses"]["409"]["description"]
    reponse = schema["components"]["schemas"]["DocumentReponse"]["properties"]
    assert {"progression", "code_erreur"} <= set(reponse)
    texte = str(schema["components"]["schemas"]["DocumentReponse"])
    for interdit in ("hash", "nom_fichier", "chemin", "tentative", "reprises"):
        assert interdit not in texte
    # Aucune route ne sert le fichier original.
    assert [p for p in schema["paths"] if "fichier" in p or "telecharg" in p or p.endswith("/1")] == []
