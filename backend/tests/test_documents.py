"""Story 2.1 (backend) : migration 0005, import sûr d'un PDF (POST /api/v1/admin/documents).

Aucun appel réseau : le port `FileStorage` est remplacé par un faux. Les requêtes de l'application
passent par le rôle applicatif `ragsco_app` (droits minimaux, RLS) sur une vraie base Postgres de test.
"""

import asyncio
import hashlib
import io
import logging
import tempfile
from pathlib import Path
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import httpx
import psycopg
import pytest
from starlette.requests import Request

from app.adapters.supabase_storage import SupabaseFileStorage
from app.core.errors import ErreurApplicative
from app.modules.documents import repository, televersement
from app.openapi_export import construire_schema
from app.ports.file_storage import ErreurStockage, StockageIndisponible
from app.storage_init import initialiser_bucket
from tests.fakes.file_storage_faux import FauxFileStorage, panne_delai
from tests.test_profil_auth import (  # noqa: F401  (fixtures réutilisées)
    auth,
    base_migree,
    claims,
    cle_ec,
    cle_rsa,
    construire,
    lire,
)
from tests.test_roles import ADMIN, jeton_github

URL = "/api/v1/admin/documents"
MIO = 1024 * 1024
LIMITE = 25 * MIO
CHAMPS = {"nom": "Cours de réseaux", "matiere": "Réseaux", "categorie": "cours"}


def pdf(marqueur: str = "a", taille: int = 200) -> bytes:
    """PDF factice : l'unicité du SHA-256 vient du marqueur."""
    contenu = b"%PDF-1.4\n" + marqueur.encode() + b"\n"
    return contenu + b"0" * max(0, taille - len(contenu))


# --------------------------------------------------------------------------- fixtures


@pytest.fixture
def env(construire, cle_ec, base_migree):
    stockage = FauxFileStorage()
    client, app = construire(ADMIN_EMAIL=ADMIN)
    app.state.file_storage = stockage
    admin = auth(jeton_github(cle_ec))
    assert client.post("/api/v1/me", headers=admin).status_code == 201
    etudiant = auth(jeton_github(cle_ec, email="etudiant@exemple.fr"))
    assert client.post("/api/v1/me", headers=etudiant).status_code == 201
    return SimpleNamespace(
        client=client,
        app=app,
        stockage=stockage,
        admin=admin,
        etudiant=etudiant,
        dsn=base_migree[0],
        dsn_app=base_migree[1],
    )


def envoyer(env, contenu=None, nom_fichier="cours.pdf", champs=None, entetes=None):
    fichier = None if contenu is None else {"fichier": (nom_fichier, contenu, "application/pdf")}
    return env.client.post(
        URL,
        headers=entetes if entetes is not None else env.admin,
        data={**CHAMPS, **(champs or {})},
        files=fichier,
    )


def nb(env, table):
    return lire(env.dsn, f"SELECT count(*) FROM {table}")[0][0]


def rien_ecrit(env):
    assert (nb(env, "documents"), nb(env, "matieres"), nb(env, "indexation")) == (0, 0, 0)
    assert env.stockage.objets == {}


# --------------------------------------------------------------------------- migration


def test_migration_0005_ne_cree_ni_passages_ni_extension_vector(base_vierge):
    import shutil

    from app.migrate import DOSSIER_PAR_DEFAUT, appliquer_migrations

    with tempfile.TemporaryDirectory() as tmp:
        for nom in sorted(p.name for p in DOSSIER_PAR_DEFAUT.glob("000[1-5]_*.sql")):
            shutil.copy(DOSSIER_PAR_DEFAUT / nom, tmp)
        appliquer_migrations(base_vierge, Path(tmp))
    assert lire(base_vierge, "SELECT count(*) FROM pg_tables WHERE tablename = 'passages'")[0][0] == 0
    assert lire(base_vierge, "SELECT count(*) FROM pg_extension WHERE extname = 'vector'")[0][0] == 0


def test_migration_0005_tables_contraintes_et_droits(base_migree):
    dsn, dsn_app = base_migree
    rls = dict(
        lire(
            dsn,
            "SELECT relname, relrowsecurity FROM pg_class "
            "WHERE relname IN ('matieres', 'documents', 'indexation')",
        )
    )
    assert rls == {"matieres": True, "documents": True, "indexation": True}
    # Fonction immuable (requise par l'index d'expression).
    assert lire(dsn, "SELECT provolatile FROM pg_proc WHERE proname = 'matiere_cle'") == [("i",)]
    # Aucune politique pour anon / authenticated : seulement le rôle applicatif.
    roles = lire(
        dsn,
        "SELECT DISTINCT unnest(roles)::text FROM pg_policies "
        "WHERE tablename IN ('matieres', 'documents', 'indexation')",
    )
    assert roles == [("ragsco_app",)]

    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute("INSERT INTO matieres (nom) VALUES ('Réseaux')")
        for variante in ("reseaux", "RÉSEAUX", "Réseaux"):
            with pytest.raises(psycopg.errors.UniqueViolation):
                c.execute("INSERT INTO matieres (nom) VALUES (%s)", (variante,))
        matiere = c.execute("SELECT id FROM matieres").fetchone()[0]

        def doc(**sur):
            valeurs = {
                "nom": "n", "nom_fichier_origine": "f.pdf", "format": "pdf", "taille_octets": 1,
                "hash_sha256": uuid.uuid4().hex, "matiere_id": matiere, "categorie": "cours",
                "etat": "actif",
            }  # fmt: skip
            valeurs.update(sur)
            colonnes = ", ".join(valeurs)
            marques = ", ".join(["%s"] * len(valeurs))
            return c.execute(
                f"INSERT INTO documents ({colonnes}) VALUES ({marques}) RETURNING id",
                tuple(valeurs.values()),
            ).fetchone()[0]

        identifiant = doc(hash_sha256="h1")
        assert lire(dsn, "SELECT version, etat FROM documents") == [(1, "actif")]
        with pytest.raises(psycopg.errors.UniqueViolation):
            doc(hash_sha256="h1")
        for sur in ({"format": "docx"}, {"categorie": "autre"}, {"etat": "supprime"}):
            with pytest.raises(psycopg.errors.CheckViolation):
                doc(**sur)
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            doc(matiere_id=uuid.uuid4())
        for categorie in ("cours", "td", "tp", "examen", "ancien_sujet", "support_complementaire"):
            doc(categorie=categorie)
        c.execute("INSERT INTO indexation (document_id) VALUES (%s)", (identifiant,))
        assert lire(
            dsn, "SELECT statut, tentative, dernier_battement, code_erreur FROM indexation"
        ) == [("en_attente", 0, None, None)]
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("UPDATE indexation SET statut = 'fini'")
        c.execute("DELETE FROM documents WHERE id = %s", (identifiant,))  # cascade
        assert lire(dsn, "SELECT count(*) FROM indexation")[0][0] == 0

    # Rôle applicatif : lecture et insertion seulement, aucun DDL.
    with psycopg.connect(dsn_app, autocommit=True) as c:
        c.execute("INSERT INTO matieres (nom) VALUES ('Maths')")
        assert c.execute("SELECT count(*) FROM matieres").fetchone()[0] == 2
        for requete in (
            "UPDATE documents SET hash_sha256 = 'x'",  # `nom` est modifiable depuis la 0009 (story 2.7a)
            "UPDATE matieres SET cree_le = now()",  # `nom` est modifiable depuis la 0009
            "DELETE FROM matieres",
            "UPDATE indexation SET document_id = gen_random_uuid()",  # colonnes de la 0006 : statut, etc. seulement
            "CREATE TABLE intrus (id int)",
            "ALTER TABLE documents ADD COLUMN x int",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(requete)


# --------------------------------------------------------------------------- import valide


def test_import_valide(env, caplog):
    caplog.set_level(logging.DEBUG)
    contenu = pdf("valide", 4 * MIO)
    r = envoyer(
        env, contenu, nom_fichier="Secret-Nom-Origine.pdf", champs={"description": " Chapitre 1 "}
    )
    assert r.status_code == 201, r.text
    corps = r.json()
    assert set(corps) == {
        "id", "nom", "format", "taille_octets", "matiere", "categorie", "description",
        "importe_le", "contenu_suspect", "statut", "progression", "code_erreur",
    }  # fmt: skip
    assert corps["nom"] == "Cours de réseaux" and corps["format"] == "pdf"
    assert corps["taille_octets"] == len(contenu)
    assert corps["matiere"] == "Réseaux" and corps["categorie"] == "cours"
    assert corps["description"] == "Chapitre 1" and corps["statut"] == "en_attente"
    assert env.stockage.objets == {f"documents/{corps['id']}/1": contenu}
    assert env.stockage.suppressions == []
    assert lire(
        env.dsn, "SELECT nom_fichier_origine, hash_sha256, version, etat, format FROM documents"
    ) == [("Secret-Nom-Origine.pdf", hashlib.sha256(contenu).hexdigest(), 1, "actif", "pdf")]
    assert lire(env.dsn, "SELECT statut, tentative FROM indexation") == [("en_attente", 0)]
    assert nb(env, "matieres") == 1
    # Journal d'import : identifiant, taille, durée ; jamais le nom de fichier d'origine.
    journal = [e for e in caplog.records if e.getMessage() == "import_document"]
    assert len(journal) == 1
    assert journal[0].document_id == corps["id"] and journal[0].taille_octets == len(contenu)
    assert hasattr(journal[0], "duree_ms")
    assert "Secret-Nom-Origine" not in caplog.text


def test_description_facultative(env):
    r = envoyer(env, pdf())
    assert r.status_code == 201 and r.json()["description"] is None
    r = envoyer(env, pdf("b"), champs={"description": "   "})
    assert r.status_code == 201 and r.json()["description"] is None


def test_extension_majuscule_ou_absente_avec_signature_pdf(env):
    assert envoyer(env, pdf("a"), nom_fichier="COURS.PDF").status_code == 201
    assert envoyer(env, pdf("b"), nom_fichier="cours").status_code == 201


def test_signature_dans_les_1024_premiers_octets(env):
    avec = b"\x00" * 1000 + b"%PDF-1.7\n" + b"0" * 100
    sans = b"\x00" * 1020 + b"%PDF-1.7\n" + b"0" * 100  # la signature dépasse l'octet 1 024
    assert envoyer(env, avec).status_code == 201
    r = envoyer(env, sans)
    assert r.status_code == 422 and r.json()["code"] == "FICHIER_REFUSE"


def test_chemin_et_nom_d_origine_nettoyes(env):
    r = envoyer(env, pdf(), nom_fichier="C:\\temp\\..\\dossier/évil\x00.pdf")
    assert r.status_code == 201
    nom = lire(env.dsn, "SELECT nom_fichier_origine FROM documents")[0][0]
    assert "/" not in nom and "\\" not in nom and "\x00" not in nom
    assert list(env.stockage.objets) == [f"documents/{r.json()['id']}/1"]


# --------------------------------------------------------------------------- taille


def test_limite_25_mo_au_octet_pres(env):
    exact = b"%PDF-1.4\n" + b"0" * (LIMITE - 9)
    assert len(exact) == LIMITE
    r = envoyer(env, exact)
    assert r.status_code == 201, r.text
    assert r.json()["taille_octets"] == LIMITE
    assert nb(env, "documents") == 1

    en_trop = b"%PDF-1.4\n" + b"1" * (LIMITE - 8)
    assert len(en_trop) == LIMITE + 1
    r = envoyer(env, en_trop)
    assert r.status_code == 413 and r.json()["code"] == "FICHIER_TROP_VOLUMINEUX"
    assert nb(env, "documents") == 1 and len(env.stockage.objets) == 1
    assert len(env.stockage.depots) == 1  # rien déposé pour le fichier refusé


def test_limite_configurable(construire, cle_ec, base_migree):
    client, app = construire(ADMIN_EMAIL=ADMIN, TAILLE_MAX_FICHIER_OCTETS=1000)
    app.state.file_storage = FauxFileStorage()
    admin = auth(jeton_github(cle_ec))
    client.post("/api/v1/me", headers=admin)

    def poster(contenu):
        return client.post(
            URL, data=CHAMPS, headers=admin, files={"fichier": ("a.pdf", contenu, "application/pdf")}
        )

    assert poster(pdf("a", 1000)).status_code == 201
    assert poster(pdf("b", 1001)).status_code == 413


def test_content_length_trop_grand_refuse_sans_lire_le_flux(env):
    r = env.client.post(
        URL,
        headers={
            **env.admin,
            "Content-Type": "multipart/form-data; boundary=XYZ",
            "Content-Length": str(LIMITE + 10 * MIO),
        },
        content=b"--XYZ--\r\n",
    )
    assert r.status_code == 413 and r.json()["code"] == "FICHIER_TROP_VOLUMINEUX"
    rien_ecrit(env)


def faux_request(blocs, entetes):
    lus = []

    async def receive():
        i = len(lus)
        lus.append(i)
        if i < len(blocs):
            return {"type": "http.request", "body": blocs[i], "more_body": i < len(blocs) - 1}
        return {"type": "http.disconnect"}

    scope = {
        "type": "http",
        "method": "POST",
        "headers": [(k.encode(), v.encode()) for k, v in entetes.items()],
    }
    return Request(scope, receive), lus


def test_lecture_arretee_des_le_depassement():
    entete = b'--B\r\nContent-Disposition: form-data; name="fichier"; filename="a.pdf"\r\n\r\n'
    blocs = [entete] + [b"x" * 1000 for _ in range(200)]
    requete, lus = faux_request(blocs, {"content-type": "multipart/form-data; boundary=B"})

    async def lire_formulaire():
        async with televersement.recevoir(requete, 2500):
            pass

    with pytest.raises(ErreurApplicative) as exc:
        asyncio.run(lire_formulaire())
    assert exc.value.code == "FICHIER_TROP_VOLUMINEUX" and exc.value.statut == 413
    assert len(lus) <= 5  # 200 blocs disponibles : la lecture s'est arrêtée au dépassement


def test_content_length_refuse_avant_toute_lecture():
    requete, lus = faux_request(
        [b"x"],
        {
            "content-type": "multipart/form-data; boundary=B",
            "content-length": str(LIMITE + 1_000_000),
        },
    )

    async def lire_formulaire():
        async with televersement.recevoir(requete, LIMITE):
            pass

    with pytest.raises(ErreurApplicative) as exc:
        asyncio.run(lire_formulaire())
    assert exc.value.statut == 413 and lus == []


# --------------------------------------------------------------------------- signature et extension


@pytest.mark.parametrize(
    ("nom_fichier", "contenu", "statut", "code"),
    [
        ("virus.exe", b"MZ\x90\x00" + b"0" * 100, 415, "FORMAT_NON_PRIS_EN_CHARGE"),
        ("image.png", b"\x89PNG\r\n\x1a\n" + b"0" * 100, 415, "FORMAT_NON_PRIS_EN_CHARGE"),
        ("vide.bin", b"", 415, "FORMAT_NON_PRIS_EN_CHARGE"),
        ("vide.pdf", b"", 415, "FORMAT_NON_PRIS_EN_CHARGE"),
        ("sans_extension", b"texte brut", 415, "FORMAT_NON_PRIS_EN_CHARGE"),
        ("cours.docx", b"PK\x03\x04" + b"0" * 100, 415, "FORMAT_NON_PRIS_EN_CHARGE"),
        ("cours.pptx", b"PK\x03\x04" + b"0" * 100, 415, "FORMAT_NON_PRIS_EN_CHARGE"),
        # Extension .pdf mais signature inconnue ou contenu tronqué avant l'en-tête : 422.
        ("faux.pdf", b"MZ\x90\x00" + b"0" * 100, 422, "FICHIER_REFUSE"),
        ("tronque.pdf", b"%PD", 422, "FICHIER_REFUSE"),
        ("tronque2.pdf", b"%PDF", 422, "FICHIER_REFUSE"),
        # Signature PDF mais extension d'un autre format : 422.
        ("trompeur.png", pdf(), 422, "FICHIER_REFUSE"),
        ("trompeur.exe", pdf(), 422, "FICHIER_REFUSE"),
        ("trompeur.docx", pdf(), 422, "FICHIER_REFUSE"),
    ],
)
def test_signature_et_extension(env, nom_fichier, contenu, statut, code):
    r = envoyer(env, contenu, nom_fichier=nom_fichier)
    assert r.status_code == statut and r.json()["code"] == code, r.text
    assert env.stockage.depots == []
    rien_ecrit(env)


def test_ordre_des_controles_taille_avant_signature(construire, cle_ec, base_migree):
    client, app = construire(ADMIN_EMAIL=ADMIN, TAILLE_MAX_FICHIER_OCTETS=100)
    app.state.file_storage = FauxFileStorage()
    admin = auth(jeton_github(cle_ec))
    client.post("/api/v1/me", headers=admin)
    r = client.post(
        URL, headers=admin, data=CHAMPS,
        files={"fichier": ("x.exe", b"MZ" + b"0" * 500, "application/octet-stream")},
    )  # fmt: skip
    assert r.status_code == 413  # taille d'abord, puis signature


# --------------------------------------------------------------------------- champs invalides


@pytest.mark.parametrize(
    "champs",
    [
        {"categorie": "autre"},
        {"categorie": ""},
        {"nom": ""},
        {"nom": "   "},
        {"nom": "x" * 201},
        {"matiere": ""},
        {"matiere": "x" * 101},
        {"description": "x" * 501},
        {"nom": "avec\x00nul"},
    ],
)
def test_champs_invalides(env, champs):
    r = envoyer(env, pdf(), champs=champs)
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE", r.text
    assert env.stockage.depots == []
    rien_ecrit(env)


def test_champ_absent_ou_fichier_absent(env):
    for retire in ("nom", "matiere", "categorie"):
        champs = {k: v for k, v in CHAMPS.items() if k != retire}
        r = env.client.post(
            URL, headers=env.admin, data=champs,
            files={"fichier": ("a.pdf", pdf(), "application/pdf")},
        )  # fmt: skip
        assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE"
    r = env.client.post(URL, headers=env.admin, data=CHAMPS, files={"autre": ("a.pdf", pdf())})
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE"
    r = env.client.post(URL, headers=env.admin, json=CHAMPS)
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE"
    assert env.stockage.depots == []
    rien_ecrit(env)


def test_description_limite_500_acceptee(env):
    r = envoyer(env, pdf(), champs={"description": "é" * 500})
    assert r.status_code == 201 and len(r.json()["description"]) == 500


def test_fichier_en_double_ou_champ_repete_refuse(env):
    r = env.client.post(
        URL, headers=env.admin, data=CHAMPS,
        files=[("fichier", ("a.pdf", pdf("a"))), ("fichier", ("b.pdf", pdf("b")))],
    )  # fmt: skip
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE"
    r = env.client.post(
        URL, headers=env.admin, data={**CHAMPS, "nom": ["un", "deux"]},
        files={"fichier": ("a.pdf", pdf())},
    )  # fmt: skip
    assert r.status_code == 422
    rien_ecrit(env)


# --------------------------------------------------------------------------- accès


def test_etudiant_refuse_sans_rien_ecrire(env):
    r = envoyer(env, pdf(), entetes=env.etudiant)
    assert r.status_code == 403 and r.json()["code"] == "ACCES_REFUSE"
    assert env.stockage.depots == []
    rien_ecrit(env)


def test_sans_jeton_ou_jeton_invalide(env):
    r = envoyer(env, pdf(), entetes={})
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"
    assert "details" not in r.json()
    r = envoyer(env, pdf(), entetes={"Authorization": "Bearer pas-un-jeton"})
    assert r.status_code == 401
    assert env.stockage.depots == []
    rien_ecrit(env)


# --------------------------------------------------------------------------- doublons


def test_doublon_sequentiel(env):
    contenu = pdf("doublon", 5000)
    premier = envoyer(env, contenu, nom_fichier="un.pdf")
    assert premier.status_code == 201
    r = envoyer(
        env, contenu, nom_fichier="deux.pdf",
        champs={"nom": "Autre nom", "matiere": "Autre matière"},
    )  # fmt: skip
    assert r.status_code == 409
    corps = r.json()
    assert corps["code"] == "DOUBLON" and corps["details"] == {"document_id": premier.json()["id"]}
    assert "request_id" in corps
    # Aucune ligne créée (Matière comprise) et aucun fichier conservé en plus du premier.
    assert (nb(env, "documents"), nb(env, "matieres"), nb(env, "indexation")) == (1, 1, 1)
    assert list(env.stockage.objets) == [f"documents/{premier.json()['id']}/1"]
    assert len(env.stockage.depots) == 1


def test_doublon_simultane(env):
    contenu = pdf("simultane", 5000)
    barriere = asyncio.Barrier(2)

    async def attendre_l_autre(_chemin):
        await asyncio.wait_for(barriere.wait(), 15)  # les deux dépôts ont lieu avant les insertions

    env.stockage.avant_depot = attendre_l_autre
    with ThreadPoolExecutor(2) as pool:
        futurs = [
            pool.submit(envoyer, env, contenu, f"copie{i}.pdf", {"nom": f"N{i}"}) for i in range(2)
        ]
        reponses = [f.result() for f in futurs]
    assert sorted(r.status_code for r in reponses) == [201, 409]
    gagnant = next(r for r in reponses if r.status_code == 201).json()["id"]
    perdant = next(r for r in reponses if r.status_code == 409).json()
    assert perdant["code"] == "DOUBLON" and perdant["details"]["document_id"] == gagnant
    assert len(env.stockage.depots) == 2  # deux dépôts…
    assert list(env.stockage.objets) == [f"documents/{gagnant}/1"]  # …un seul fichier conservé
    assert len(env.stockage.suppressions) == 1
    assert (nb(env, "documents"), nb(env, "matieres"), nb(env, "indexation")) == (1, 1, 1)


def test_matiere_concurrente(env):
    barriere = asyncio.Barrier(2)

    async def attendre_l_autre(_chemin):
        await asyncio.wait_for(barriere.wait(), 15)

    env.stockage.avant_depot = attendre_l_autre
    noms = ["Réseaux", "reseaux"]
    with ThreadPoolExecutor(2) as pool:
        futurs = [
            pool.submit(envoyer, env, pdf(f"m{i}"), "a.pdf", {"matiere": noms[i]}) for i in range(2)
        ]
        reponses = [f.result() for f in futurs]
    assert [r.status_code for r in reponses] == [201, 201], [r.text for r in reponses]
    assert nb(env, "matieres") == 1 and nb(env, "documents") == 2
    assert len({r.json()["matiere"] for r in reponses}) == 1  # même Matière renvoyée aux deux
    assert lire(env.dsn, "SELECT count(DISTINCT matiere_id) FROM documents")[0][0] == 1


def test_matiere_reutilisee_sans_casse_ni_accents(env):
    premiere = envoyer(env, pdf("1"), champs={"matiere": "Réseaux"}).json()
    seconde = envoyer(env, pdf("2"), champs={"matiere": "RESEAUX"}).json()
    assert premiere["matiere"] == seconde["matiere"] == "Réseaux"
    assert nb(env, "matieres") == 1


def test_plusieurs_envois_simultanes_ne_saturent_pas_le_pool(env):
    """6 envois en parallèle pour un pool de 5 connexions : aucune connexion n'est gardée pendant la lecture."""
    with ThreadPoolExecutor(6) as pool:
        reponses = list(pool.map(lambda i: envoyer(env, pdf(f"p{i}", 100_000)), range(6)))
    assert [r.status_code for r in reponses] == [201] * 6, [r.text for r in reponses]
    assert nb(env, "documents") == 6


# --------------------------------------------------------------------------- défaillances


@pytest.mark.parametrize(
    "panne", [ErreurStockage("refus"), panne_delai(), StockageIndisponible("x")]
)
@pytest.mark.matrice("storage.import_indisponible")
def test_storage_en_panne(env, panne):
    env.stockage.echec_depot = panne
    r = envoyer(env, pdf())
    assert r.status_code == 503 and r.json()["code"] == "SERVICE_INDISPONIBLE"
    rien_ecrit(env)


@pytest.mark.parametrize(
    ("erreur", "statut"),
    [
        (psycopg.errors.OperationalError("valeur-secrete"), 503),
        (psycopg.errors.DataError("valeur-secrete"), 500),
    ],
)
def test_echec_base_apres_depot_compensation(env, monkeypatch, caplog, erreur, statut):
    async def echec(*_a, **_k):
        raise erreur

    monkeypatch.setattr(repository, "creer_indexation", echec)
    caplog.set_level(logging.DEBUG)
    r = envoyer(env, pdf(), nom_fichier="Nom-Sensible.pdf")
    assert r.status_code == statut
    assert len(env.stockage.depots) == 1
    assert env.stockage.objets == {}  # fichier supprimé
    assert env.stockage.suppressions == env.stockage.depots
    assert (nb(env, "documents"), nb(env, "matieres"), nb(env, "indexation")) == (0, 0, 0)
    erreurs = [e for e in caplog.records if "Insertion du document en échec" in e.getMessage()]
    assert len(erreurs) == 1 and erreurs[0].levelno == logging.ERROR
    # Messages du module (le formateur JSON de production n'écrit que le type d'une exception).
    messages = " ".join(e.getMessage() for e in caplog.records if e.name == "app.documents")
    assert "valeur-secrete" not in messages and "Nom-Sensible" not in messages
    assert not any(e.name == "app.documents" and e.exc_info for e in caplog.records)


def test_echec_de_la_compensation_journalise_l_identifiant(env, monkeypatch, caplog):
    async def echec(*_a, **_k):
        raise psycopg.errors.DataError("x")

    monkeypatch.setattr(repository, "creer_indexation", echec)
    env.stockage.echec_suppression = ErreurStockage("suppression refusée")
    caplog.set_level(logging.DEBUG)
    r = envoyer(env, pdf(), nom_fichier="Nom-Sensible.pdf")
    assert r.status_code == 500
    document_id = env.stockage.depots[0].split("/")[1]
    avertissements = [
        e for e in caplog.records if e.levelno == logging.WARNING and "Compensation" in e.getMessage()
    ]
    assert len(avertissements) == 1 and document_id in avertissements[0].getMessage()
    assert avertissements[0].document_id == document_id
    assert "Nom-Sensible" not in caplog.text
    assert nb(env, "documents") == 0


def test_fichier_temporaire_supprime_dans_tous_les_cas(env, monkeypatch):
    ouverts = []
    reel = tempfile.TemporaryFile

    def espion(*a, **k):
        f = reel(*a, **k)
        ouverts.append(f)
        return f

    monkeypatch.setattr(televersement.tempfile, "TemporaryFile", espion)
    envoyer(env, pdf("ok"))  # 201
    envoyer(env, b"MZ" + b"0" * 50, nom_fichier="a.exe")  # 415
    envoyer(env, pdf("ok"))  # 409
    envoyer(env, pdf("x"), champs={"categorie": "zzz"})  # 422
    env.stockage.echec_depot = ErreurStockage("x")
    envoyer(env, pdf("y"))  # 503
    envoyer(env, pdf("z"), entetes=env.etudiant)  # 403 : le corps n'est pas lu
    assert len(ouverts) == 5 and all(f.closed for f in ouverts)


# --------------------------------------------------------------------------- OpenAPI


def test_openapi_decrit_la_route():
    schema = construire_schema()
    operation = schema["paths"][URL]["post"]
    assert set(operation["responses"]) >= {"201", "401", "403", "409", "413", "415", "422", "503"}
    corps = operation["requestBody"]["content"]["multipart/form-data"]["schema"]
    assert set(corps["properties"]) == {"fichier", "nom", "matiere", "categorie", "description"}
    reponse = schema["components"]["schemas"]["DocumentReponse"]
    assert set(reponse["properties"]) >= {"id", "statut", "importe_le", "matiere"}


# --------------------------------------------------------------------------- adaptateur Storage


def adaptateur(gestionnaire, **kw):
    return SupabaseFileStorage(
        "http://stockage.test",
        "cle-de-service-secrete",
        transport=httpx.MockTransport(gestionnaire),
        **kw,
    )


def test_adaptateur_depot_et_suppression():
    vus = []

    async def gestionnaire(request):
        await request.aread()
        vus.append(request)
        return httpx.Response(200, json={})

    async def scenario():
        a = adaptateur(gestionnaire)
        await a.deposer("documents/abc/1", io.BytesIO(b"%PDF-1" * 100000), 600000, "application/pdf")
        await a.supprimer("documents/abc/1")
        await a.fermer()

    asyncio.run(scenario())
    depot, suppression = vus
    assert depot.method == "POST" and depot.url.path == "/storage/v1/object/documents/documents/abc/1"
    assert depot.headers["x-upsert"] == "false" and depot.headers["content-length"] == "600000"
    assert depot.headers["authorization"] == "Bearer cle-de-service-secrete"
    assert len(depot.content) == 600000
    assert suppression.method == "DELETE" and suppression.url.path == depot.url.path


def test_adaptateur_erreurs_typees_sans_fuite(caplog):
    caplog.set_level(logging.DEBUG)

    def une(statut):
        async def gestionnaire(_r):
            return httpx.Response(statut, text="cle-de-service-secrete")

        return gestionnaire

    async def delai(_r):
        raise httpx.ReadTimeout("cle-de-service-secrete")

    async def scenario():
        with pytest.raises(ErreurStockage) as exc:
            await adaptateur(une(500)).deposer("c", io.BytesIO(b"x"), 1, "application/pdf")
        assert not isinstance(exc.value, StockageIndisponible)
        with pytest.raises(StockageIndisponible):
            await adaptateur(delai).deposer("c", io.BytesIO(b"x"), 1, "application/pdf")
        with pytest.raises(StockageIndisponible):
            await adaptateur(delai).supprimer("c")
        with pytest.raises(ErreurStockage):
            await adaptateur(une(403)).supprimer("c")
        await adaptateur(une(404)).supprimer("c")  # absence tolérée

    asyncio.run(scenario())
    assert "cle-de-service-secrete" not in caplog.text


def test_adaptateur_delai_global():
    async def lent(_r):
        await asyncio.sleep(5)
        return httpx.Response(200)

    async def scenario():
        with pytest.raises(StockageIndisponible):
            await adaptateur(lent, delai=0.2).deposer("c", io.BytesIO(b"x"), 1, "application/pdf")

    asyncio.run(scenario())


def test_storage_init_idempotent():
    etat = {"existe": False, "public": False}
    appels = []

    def gestionnaire(request):
        appels.append((request.method, request.url.path))
        if request.method == "GET":
            if not etat["existe"]:
                return httpx.Response(400, json={"error": "Bucket not found"})
            return httpx.Response(200, json={"id": "documents", "public": etat["public"]})
        if request.method == "POST":
            etat["existe"] = True
            return httpx.Response(200, json={"name": "documents"})
        etat["public"] = False
        return httpx.Response(200, json={})

    t = httpx.MockTransport(gestionnaire)
    assert initialiser_bucket("http://s.test", "k", "documents", t) == "cree"
    assert initialiser_bucket("http://s.test", "k", "documents", t) == "existant"
    etat["public"] = True
    assert initialiser_bucket("http://s.test", "k", "documents", t) == "rendu_prive"
    assert appels.count(("POST", "/storage/v1/bucket")) == 1

    with pytest.raises(RuntimeError):
        initialiser_bucket("http://s.test", "k", "documents", httpx.MockTransport(lambda _r: httpx.Response(500)))


# --------------------------------------------------------------------------- correctifs de revue


def faux_request_infini(entete, entetes):
    """Corps sans fin (transfert par morceaux, pas de Content-Length) : `lus` compte les lectures."""
    lus = []

    async def receive():
        lus.append(1)
        corps = entete if len(lus) == 1 else b"x" * 1000
        return {"type": "http.request", "body": corps, "more_body": True}

    scope = {
        "type": "http",
        "method": "POST",
        "headers": [(k.encode(), v.encode()) for k, v in entetes.items()],
    }
    return Request(scope, receive), lus


def test_flux_sans_fin_sans_content_length_borne_meme_pour_une_partie_ignoree():
    entete = b'--B\r\nContent-Disposition: form-data; name="fichier"; filename=""\r\n\r\n'
    requete, lus = faux_request_infini(entete, {"content-type": "multipart/form-data; boundary=B"})

    async def lire_formulaire():
        async with televersement.recevoir(requete, 1000):
            pass

    with pytest.raises(ErreurApplicative) as exc:
        asyncio.run(lire_formulaire())
    assert exc.value.statut == 413 and exc.value.code == "FICHIER_TROP_VOLUMINEUX"
    assert len(lus) < 100  # arrêt vers limite + marge d'enveloppe, pas de lecture infinie


def test_content_length_non_ascii_refuse():
    requete, lus = faux_request(
        [b"x"], {"content-type": "multipart/form-data; boundary=B", "content-length": "²"}
    )

    async def lire_formulaire():
        async with televersement.recevoir(requete, LIMITE):
            pass

    with pytest.raises(ErreurApplicative) as exc:
        asyncio.run(lire_formulaire())
    assert exc.value.statut == 422 and exc.value.code == "REQUETE_INVALIDE" and lus == []


def test_deconnexion_du_client_arret_propre():
    async def receive():
        return {"type": "http.disconnect"}

    scope = {
        "type": "http",
        "method": "POST",
        "headers": [(b"content-type", b"multipart/form-data; boundary=B")],
    }

    async def lire_formulaire():
        async with televersement.recevoir(Request(scope, receive), LIMITE):
            pass

    with pytest.raises(ErreurApplicative) as exc:
        asyncio.run(lire_formulaire())
    assert exc.value.statut == 422


def corps_brut(disposition: str) -> bytes:
    return (
        f'--B\r\nContent-Disposition: form-data; {disposition}\r\n\r\n'.encode()
        + pdf()
        + b"\r\n--B--\r\n"
    )


def test_partie_fichier_sans_nom_ou_avec_nom_vide(env):
    entetes = {**env.admin, "Content-Type": "multipart/form-data; boundary=B"}
    champs = b"".join(
        f'--B\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        for k, v in CHAMPS.items()
    )
    for disposition in ('name="fichier"', 'name="fichier"; filename=""'):
        corps = champs + corps_brut(disposition)[0:]
        r = env.client.post(URL, headers=entetes, content=corps)
        assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE", disposition
    rien_ecrit(env)


class FauxPool:
    """Pool minimal : aucune ligne n'existe en base (suffit à `importer` jusqu'au dépôt)."""

    def connection(self):
        class Contexte:
            async def __aenter__(self_):
                class Connexion:
                    async def execute(self__, *_a, **_k):
                        class Curseur:
                            async def fetchone(self___):
                                return None

                        return Curseur()

                return Connexion()

            async def __aexit__(self_, *_a):
                return False

        return Contexte()


def fichier_recu():
    from app.modules.documents.televersement import FichierRecu

    contenu = pdf("c")
    return FichierRecu(
        "a.pdf", len(contenu), hashlib.sha256(contenu).hexdigest(), contenu[:1024], io.BytesIO(contenu)
    )


def test_annulation_pendant_le_depot_nettoie_puis_relance():
    from app.modules.documents import service

    stockage = FauxFileStorage()
    stockage.echec_depot = asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(service.importer(FauxPool(), stockage, fichier_recu(), CHAMPS))
    assert stockage.suppressions == stockage.depots and len(stockage.depots) == 1


def test_compensation_jamais_a_l_aveugle(env, monkeypatch, caplog):
    async def echec(*_a, **_k):
        raise psycopg.errors.DataError("x")

    monkeypatch.setattr(repository, "creer_indexation", echec)
    caplog.set_level(logging.DEBUG)

    async def existe(*_a, **_k):
        return True  # le COMMIT a en fait abouti

    monkeypatch.setattr(repository, "document_existe", existe)
    envoyer(env, pdf("a"))
    assert env.stockage.suppressions == [] and len(env.stockage.objets) == 1

    async def muette(*_a, **_k):
        raise psycopg.errors.OperationalError("base muette")

    monkeypatch.setattr(repository, "document_existe", muette)
    envoyer(env, pdf("b"))
    assert env.stockage.suppressions == [] and len(env.stockage.objets) == 2
    avert = [e for e in caplog.records if e.levelno == logging.WARNING and "inconnu" in e.getMessage()]
    assert len(avert) == 1
    assert any(str(avert[0].document_id) in chemin for chemin in env.stockage.objets)


def test_delai_depot_proportionnel_a_la_taille():
    captures = []
    reel = asyncio.wait_for

    async def espion(aw, timeout):
        captures.append(timeout)
        return await reel(aw, timeout)

    async def ok(_r):
        await _r.aread()
        return httpx.Response(200)

    a = adaptateur(ok)
    assert a.delai_depot(1000) == pytest.approx(10, abs=0.01)
    assert a.delai_depot(25 * MIO) == 35

    async def scenario():
        import app.adapters.supabase_storage as module

        module.asyncio.wait_for = espion
        try:
            await a.deposer("c", io.BytesIO(b"x" * 10), 10, "application/pdf")
            await a.deposer("c", io.BytesIO(b"x"), 25 * MIO, "application/pdf")  # taille annoncée
        finally:
            module.asyncio.wait_for = reel

    asyncio.run(scenario())
    assert captures[0] == pytest.approx(10, abs=0.01) and captures[1] == 35


def test_storage_init_lecture_non_200_ni_404_ne_cree_pas():
    posts = []

    def gestionnaire(request):
        if request.method == "POST":
            posts.append(1)
        return httpx.Response(500)

    with pytest.raises(RuntimeError, match="500"):
        initialiser_bucket("http://s.test", "k", "documents", httpx.MockTransport(gestionnaire))
    assert posts == []
    for statut in (401, 403):
        with pytest.raises(RuntimeError, match=str(statut)):
            initialiser_bucket(
                "http://s.test", "k", "documents",
                httpx.MockTransport(lambda _r, s=statut: httpx.Response(s)),
            )  # fmt: skip
    assert posts == []
    # 404 : le bucket est créé.
    etat = []

    def absent(request):
        if request.method == "GET":
            return httpx.Response(404, json={"error": "Bucket not found"})
        etat.append(1)
        return httpx.Response(200, json={})

    assert initialiser_bucket("http://s.test", "k", "documents", httpx.MockTransport(absent)) == "cree"


def test_storage_init_reponse_200_non_json(monkeypatch, capsys):
    transport = httpx.MockTransport(lambda _r: httpx.Response(200, text="<html>"))
    with pytest.raises(RuntimeError, match="illisible"):
        initialiser_bucket("http://s.test", "k", "documents", transport)

    from app import storage_init

    def echec(*_a, **_k):
        raise RuntimeError("Réponse de Storage illisible (JSON attendu)")

    monkeypatch.setattr(storage_init, "initialiser_bucket", echec)
    monkeypatch.setattr(
        storage_init, "charger_configuration",
        lambda: SimpleNamespace(supabase_url="http://s.test", supabase_service_key="k", bucket_documents="d"),
    )  # fmt: skip
    assert storage_init.main() == 1
    assert "illisible" in capsys.readouterr().err


def test_matiere_normalisee_nfc_et_espaces(env):
    variantes = ["Réseaux", "Réseaux", "  Réseaux  ", "Réseaux  "]
    for i, nom in enumerate(variantes):
        r = envoyer(env, pdf(f"v{i}"), champs={"matiere": nom})
        assert r.status_code == 201 and r.json()["matiere"] == "Réseaux", r.text
    assert nb(env, "matieres") == 1 and nb(env, "documents") == 4
    r = envoyer(env, pdf("w"), champs={"matiere": "Systèmes   et\treseaux", "nom": "Un   nom "})
    assert r.json()["matiere"] == "Systèmes et reseaux" and r.json()["nom"] == "Un nom"


def test_cablage_par_defaut_du_stockage(faire_settings, caplog):
    from fastapi.testclient import TestClient

    from app.main import creer_application

    caplog.set_level(logging.DEBUG)
    reglages = faire_settings(BUCKET_DOCUMENTS="bucket-perso")
    app = creer_application(reglages)
    stockage = app.state.file_storage
    assert isinstance(stockage, SupabaseFileStorage)
    vus = []

    async def gestionnaire(request):
        await request.aread()
        vus.append(request)
        return httpx.Response(200)

    stockage._http = httpx.AsyncClient(transport=httpx.MockTransport(gestionnaire))
    asyncio.run(stockage.deposer("documents/x/1", io.BytesIO(b"abc"), 3, "application/pdf"))
    assert vus[0].url.path.startswith("/storage/v1/object/bucket-perso/")
    assert "cle-de-test" not in caplog.text
    fermetures = []
    reelle = stockage.fermer

    async def espion():
        fermetures.append(1)
        await reelle()

    stockage.fermer = espion
    with TestClient(app):
        assert fermetures == []
    assert fermetures == [1]  # fermé à l'arrêt du lifespan


def test_format_json_restitue_les_champs_autorises_seulement():
    import json

    from app.core.journalisation import FormatJson

    enregistrement = logging.makeLogRecord(
        {
            "msg": "import_document",
            "levelno": logging.INFO,
            "levelname": "INFO",
            "name": "app.documents",
            "document_id": "abc",
            "taille_octets": 42,
            "nom_fichier": "Secret.pdf",
        }
    )
    ligne = json.loads(FormatJson().format(enregistrement))
    assert ligne["document_id"] == "abc" and ligne["taille_octets"] == 42
    assert "nom_fichier" not in ligne and "Secret" not in json.dumps(ligne)
