"""Story 2.2a (backend) : liste paginée des Documents et liste des Matières (lecture seule)."""

import base64
import itertools
import json
import logging
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from app.modules.documents import service
from app.openapi_export import construire_schema
from tests.test_documents import env  # noqa: F401  (fixture réutilisée)
from tests.test_profil_auth import (  # noqa: F401
    base_migree,
    cle_ec,
    cle_rsa,
    construire,
    lire,
)

URL = "/api/v1/admin/documents"
URL_MATIERES = "/api/v1/admin/matieres"
BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)
# Ordre du cycle de vie : en_attente, en_cours, termine, echec.
RANG_STATUT = {"en_attente": 0, "en_cours": 1, "termine": 2, "echec": 3}


def semer(env, docs, matieres=()):
    """docs : (nom, matiere, statut, importe_le, etat) ; renvoie les identifiants dans l'ordre."""
    ids = []
    with psycopg.connect(env.dsn, autocommit=True) as c:
        # Story 2.3 : l'index unique partiel interdit plusieurs indexations `en_cours`. Ces tests de liste
        # affichent volontairement beaucoup de lignes `en_cours` : l'index, étranger au tri, est retiré ici.
        c.execute("DROP INDEX IF EXISTS indexation_une_seule_en_cours")
        for nom in matieres:
            c.execute("INSERT INTO matieres (nom) VALUES (%s) ON CONFLICT DO NOTHING", (nom,))
        for nom, matiere, statut, quand, etat in docs:
            c.execute("INSERT INTO matieres (nom) VALUES (%s) ON CONFLICT DO NOTHING", (matiere,))
            mid = c.execute(
                "SELECT id FROM matieres WHERE matiere_cle(nom) = matiere_cle(%s)", (matiere,)
            ).fetchone()[0]
            did = c.execute(
                "INSERT INTO documents (nom, nom_fichier_origine, format, taille_octets, hash_sha256, "
                "matiere_id, categorie, importe_le, etat) "
                "VALUES (%s, 'secret.pdf', 'pdf', 10, %s, %s, 'cours', %s, %s) RETURNING id",
                (nom, uuid.uuid4().hex, mid, quand, etat),
            ).fetchone()[0]
            c.execute("INSERT INTO indexation (document_id, statut) VALUES (%s, %s)", (did, statut))
            ids.append(str(did))
    return ids


def sans_accent(texte):
    return "".join(
        c for c in unicodedata.normalize("NFD", texte) if not unicodedata.combining(c)
    ).lower()


def doc(i, nom=None, matiere="Maths", statut="termine", quand=None, etat="actif"):
    return (nom or f"Doc {i:03d}", matiere, statut, quand or BASE + timedelta(minutes=i), etat)


def lister(env, entetes=None, **params):
    return env.client.get(URL, headers=entetes if entetes is not None else env.admin, params=params)


def tout_parcourir(env, **params):
    """Parcourt toutes les pages ; renvoie la liste des éléments."""
    elements, curseur = [], None
    for _ in range(20):
        p = dict(params, **({"cursor": curseur} if curseur else {}))
        r = lister(env, **p)
        assert r.status_code == 200, r.text
        corps = r.json()
        assert len(corps["items"]) <= 20
        elements += corps["items"]
        curseur = corps["next_cursor"]
        if curseur is None:
            return elements
    raise AssertionError("trop de pages")


def test_liste_vide(env):
    r = lister(env)
    assert r.status_code == 200 and r.json() == {"items": [], "next_cursor": None}


def test_defaut_recent_d_abord_et_pagination(env):
    ids = semer(env, [doc(i) for i in range(45)])
    r = lister(env)
    corps = r.json()
    assert len(corps["items"]) == 20 and corps["next_cursor"]
    assert set(corps["items"][0]) == {
        "id", "nom", "format", "taille_octets", "matiere", "categorie", "description",
        "importe_le", "contenu_suspect", "statut", "progression", "code_erreur",
    }  # fmt: skip
    tous = tout_parcourir(env)
    assert [d["id"] for d in tous] == ids[::-1]
    assert "secret" not in r.text


@pytest.mark.parametrize(
    ("tri", "sens"),
    list(itertools.product(["nom", "matiere", "importe_le", "statut"], ["asc", "desc"])),
)
def test_pagination_stable_pour_chaque_tri_avec_egalites(env, tri, sens):
    matieres = ["Réseaux", "reseaux2", "Algèbre", "Zoologie", "Maths"]
    statuts = ["en_attente", "en_cours", "termine", "echec"]
    docs = [
        doc(
            i,
            nom=("Même nom" if i % 3 == 0 else f"nom {i % 7}"),
            matiere=matieres[i % 5],
            statut=statuts[i % 4],
            quand=BASE + timedelta(minutes=i % 4),  # nombreuses égalités d'horodatage
        )
        for i in range(47)
    ]
    ids = semer(env, docs)
    tous = tout_parcourir(env, tri=tri, sens=sens)
    assert len(tous) == 47 and {d["id"] for d in tous} == set(ids)
    cle = {
        "nom": lambda d: sans_accent(d["nom"]),
        "matiere": lambda d: sans_accent(d["matiere"]),
        "importe_le": lambda d: d["importe_le"],
        "statut": lambda d: RANG_STATUT[d["statut"]],
    }[tri]
    cles = [cle(d) for d in tous]
    assert cles == sorted(cles, reverse=(sens == "desc"))
    # Égalités départagées par l'identifiant dans le même sens.
    for a, b in zip(tous, tous[1:]):
        if cle(a) == cle(b):
            assert (a["id"] < b["id"]) == (sens == "asc")


def test_tri_statut_suit_le_cycle_de_vie_avec_pagination(env):
    ordre = ["en_attente", "en_cours", "termine", "echec"]
    semer(env, [doc(i, statut=ordre[i % 4]) for i in range(45)])
    for sens in ("asc", "desc"):
        statuts = [d["statut"] for d in tout_parcourir(env, tri="statut", sens=sens)]
        attendu = [s for s in ordre for _ in range(statuts.count(s))]
        assert len(statuts) == 45
        assert statuts == (attendu if sens == "asc" else attendu[::-1])


def test_tri_nom_ignore_casse_et_accents(env):
    semer(env, [doc(1, nom="école"), doc(2, nom="Zèbre"), doc(3, nom="alpha"), doc(4, nom="Été")])
    noms = [d["nom"] for d in tout_parcourir(env, tri="nom", sens="asc")]
    assert noms == ["alpha", "école", "Été", "Zèbre"]


def test_exclut_suppression_en_cours(env):
    semer(env, [doc(1), doc(2, etat="suppression_en_cours"), doc(3)])
    assert [d["nom"] for d in lister(env).json()["items"]] == ["Doc 003", "Doc 001"]


@pytest.mark.parametrize("q", ["réseaux", "RESEAUX", "Réseaux", "  reseaux  "])
def test_recherche_casse_accents_nom_et_matiere(env, q):
    semer(
        env,
        [
            doc(1, nom="Cours de réseaux", matiere="Maths"),
            doc(2, nom="Autre", matiere="Réseaux"),
            doc(3, nom="Sans rapport", matiere="Maths"),
        ],
    )
    assert {d["nom"] for d in lister(env, q=q).json()["items"]} == {"Cours de réseaux", "Autre"}


def test_recherche_caracteres_speciaux_litteraux(env):
    semer(
        env,
        [
            doc(1, nom="100% sûr"),
            doc(2, nom="a_b"),
            doc(3, nom="axb"),
            doc(4, nom="c\\d"),
            doc(5, nom="cd"),
            doc(6, nom="Autre"),
        ],
    )

    def noms(q):
        return {d["nom"] for d in lister(env, q=q).json()["items"]}

    assert noms("%") == {"100% sûr"}
    assert noms("_") == {"a_b"}
    assert noms("a_b") == {"a_b"}
    assert noms("\\") == {"c\\d"}
    assert noms("c\\d") == {"c\\d"}
    assert noms("%%") == set()
    assert len(lister(env, q="").json()["items"]) == 6
    assert len(lister(env, q="   ").json()["items"]) == 6


def test_recherche_invalide(env):
    assert lister(env, q="x" * 101).status_code == 422
    assert lister(env, q="a\x00b").status_code == 422


def test_recherche_et_pagination_combinees(env):
    semer(env, [doc(i, nom=f"Réseau {i}") for i in range(30)] + [doc(99, nom="Autre")])
    assert len(tout_parcourir(env, q="RESEAU")) == 30


def test_q_compacte_les_espaces_internes(env):
    semer(env, [doc(1, nom="Cours de réseaux")])
    assert len(lister(env, q="cours   de\treseaux").json()["items"]) == 1


def brut_en_curseur(brut: bytes) -> str:
    return base64.urlsafe_b64encode(brut).decode().rstrip("=")


def forger(**champs):
    contenu = {
        "t": "importe_le", "s": "desc", "q": service._empreinte(""),
        "k": BASE.isoformat(), "i": str(uuid.uuid4()),
    }  # fmt: skip
    contenu.update(champs)
    return brut_en_curseur(json.dumps(contenu).encode())


def test_curseur_invalide_ou_altere(env):
    semer(env, [doc(i) for i in range(25)])
    bon = lister(env).json()["next_cursor"]
    invalides = [
        "n'importe quoi", "!!!", "A", bon[:-3], bon + "AAAA", bon[::-1], "e30", "W10",
        "eyJ0IjoibWVjIn0", "x" * 5000, "é",
    ]  # fmt: skip
    for c in invalides:
        r = lister(env, cursor=c)
        assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE", c
    # Curseur d'un autre tri ou d'un autre sens.
    assert lister(env, cursor=bon, tri="nom").status_code == 422
    assert lister(env, cursor=bon, sens="asc").status_code == 422
    # Types et valeurs internes falsifiés.
    assert lister(env, cursor=forger()).status_code == 200
    for mauvais in (
        forger(i="pas-un-uuid"), forger(k="pas une date"), forger(k="2026-01-01T00:00:00"),
        forger(k=5), forger(i=None), forger(t=3),
    ):  # fmt: skip
        assert lister(env, cursor=mauvais).status_code == 422
    r = lister(env, cursor=forger(t="nom", s="asc", k="a\x00b"), tri="nom", sens="asc")
    assert r.status_code == 422


def test_curseurs_forges_robustes(env):
    semer(env, [doc(1)])
    # JSON valide dont la clé est un substitut isolé (séquence d'échappement JSON, pas Python).
    surrogat = (
        r'{"t": "nom", "s": "asc", "q": "' + service._empreinte("") + r'", "k": "\ud800", "i": "'
        + str(uuid.uuid4()) + '"}'
    )
    forges = [
        brut_en_curseur(b"[" * 3000),  # RecursionError
        brut_en_curseur(surrogat.encode()),
        brut_en_curseur(b"\xff\xfe"),  # UTF-8 invalide
        forger(k="0001-01-01T00:00:00+00:00"),
        forger(k="9999-12-31T23:59:59+00:00"),
        forger(k="1999-12-31T23:59:59+00:00"),
        forger(k="2026-01-01T00:00:00+99:00"),
        forger(q=5),
        forger(q="00000000"),
    ]
    for c in forges:
        r = lister(env, cursor=c)
        assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE", c[:40]
    assert lister(env, cursor=forges[1], tri="nom", sens="asc").status_code == 422
    for k in (10**400, True, 4, -1, "1", 1.5):
        contenu = {
            "t": "statut", "s": "asc", "q": service._empreinte(""), "k": k, "i": str(uuid.uuid4())
        }  # fmt: skip
        c = brut_en_curseur(json.dumps(contenu).encode())
        assert lister(env, cursor=c, tri="statut", sens="asc").status_code == 422, k


def test_curseur_lie_a_la_recherche(env):
    semer(env, [doc(i, nom=f"Réseau {i}") for i in range(25)])
    c = lister(env, q="réseau").json()["next_cursor"]
    assert lister(env, q="autre", cursor=c).status_code == 422
    assert lister(env, cursor=c).status_code == 422
    assert lister(env, q="  réseau ", cursor=c).status_code == 200  # même q normalisé


@pytest.mark.parametrize("tri", ["nom", "matiere"])
def test_curseur_avec_noms_de_200_emoji(env, tri):
    emoji = "\U0001f600"
    docs = [
        doc(i, nom=emoji * 199 + chr(97 + i % 26), matiere=emoji * 99 + chr(97 + i % 26))
        for i in range(27)
    ]
    ids = semer(env, docs)
    for sens in ("asc", "desc"):
        tous = tout_parcourir(env, tri=tri, sens=sens)
        assert {d["id"] for d in tous} == set(ids) and len(tous) == 27
    assert len(lister(env, tri=tri).json()["next_cursor"]) <= service.LONGUEUR_MAX_CURSEUR


@pytest.mark.parametrize("params", [{}, {"tri": "nom"}])
@pytest.mark.parametrize("total", [20, 21, 40])
def test_frontieres_de_page(env, params, total):
    semer(env, [doc(i) for i in range(total)])
    premiere = lister(env, **params).json()
    assert len(premiere["items"]) == 20
    if total == 20:
        assert premiere["next_cursor"] is None
        return
    assert premiere["next_cursor"]
    seconde = lister(env, cursor=premiere["next_cursor"], **params).json()
    assert len(seconde["items"]) == total - 20 and seconde["next_cursor"] is None
    assert len({d["id"] for d in premiere["items"] + seconde["items"]}) == total


@pytest.mark.parametrize(
    "params", [{"tri": "hash"}, {"tri": "nom_fichier_origine"}, {"sens": "up"}, {"tri": ""}]
)
def test_tri_ou_sens_invalide(env, params):
    r = lister(env, **params)
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE"


def test_sens_par_defaut_selon_le_tri(env):
    semer(env, [doc(1, nom="b"), doc(2, nom="a")])
    assert [d["nom"] for d in lister(env, tri="nom").json()["items"]] == ["a", "b"]
    assert [d["nom"] for d in lister(env, sens="asc").json()["items"]] == ["b", "a"]


def test_matieres(env):
    assert env.client.get(URL_MATIERES, headers=env.admin).json() == []
    semer(
        env,
        [doc(1, matiere="Zoologie")],
        matieres=["école", "Algèbre", "Biologie", "Sans document"],
    )
    r = env.client.get(URL_MATIERES, headers=env.admin)
    assert r.status_code == 200
    assert [m["nom"] for m in r.json()] == ["Algèbre", "Biologie", "école", "Sans document", "Zoologie"]
    assert all(set(m) == {"id", "nom", "nb_documents"} for m in r.json())
    assert {m["nom"]: m["nb_documents"] for m in r.json()} == {
        "Algèbre": 0, "Biologie": 0, "école": 0, "Sans document": 0, "Zoologie": 1,
    }  # fmt: skip


@pytest.mark.parametrize("url", [URL, URL_MATIERES])
def test_acces(env, url):
    r = env.client.get(url, headers=env.etudiant)
    assert r.status_code == 403 and r.json()["code"] == "ACCES_REFUSE"
    r = env.client.get(url)
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"
    assert env.client.get(url, headers={"Authorization": "Bearer faux"}).status_code == 401


def test_lecture_seule_et_journal_sans_donnee_sensible(env, caplog):
    semer(env, [doc(1, nom="Nom-Confidentiel")])
    avant = lire(env.dsn, "SELECT count(*) FROM documents")[0][0]
    caplog.set_level(logging.DEBUG)
    assert lister(env, q="Confidentiel").status_code == 200
    assert lire(env.dsn, "SELECT count(*) FROM documents")[0][0] == avant
    # Journaux de l'application (le client de test journalise lui-même son URL).
    messages = " ".join(e.getMessage() for e in caplog.records if e.name.startswith("app."))
    assert "Confidentiel" not in messages and "Nom-Confidentiel" not in caplog.text
    assert any(e.getMessage() == "liste_documents" for e in caplog.records)


def test_encodage_decodage_curseur():
    ident = uuid.uuid4()
    quand = BASE + timedelta(microseconds=123456)
    c = service._encoder_curseur("importe_le", "desc", "q", quand, ident)
    assert service._decoder_curseur(c, "importe_le", "desc", "q") == (quand, ident)


def test_openapi_routes_et_aucun_service_de_fichier():
    schema = construire_schema()
    liste = schema["paths"][URL]["get"]
    assert {p["name"] for p in liste["parameters"]} == {"tri", "sens", "q", "cursor"}
    assert set(liste["responses"]) >= {"200", "401", "403", "422"}
    assert "get" in schema["paths"][URL_MATIERES]
    assert "422" not in schema["paths"][URL_MATIERES]["get"]["responses"]
    liste_schema = schema["components"]["schemas"]["DocumentListe"]
    assert set(liste_schema["properties"]) == {"items", "next_cursor"}
    for chemin, operations in schema["paths"].items():
        if "/admin/documents" in chemin or "/admin/matieres" in chemin:
            assert set(operations) <= {"get", "post", "patch", "delete"}
            # Stories 2.4a et 2.7a : relance, détail, modification, quarantaine ; aucune route ne sert le fichier.
            assert chemin in (
                URL,
                URL_MATIERES,
                URL + "/{document_id}",
                URL + "/{document_id}/indexation",
                URL + "/{document_id}/passages-en-quarantaine",
                URL + "/{document_id}/passages/{passage_id}",
                URL + "/{document_id}/passages/{passage_id}/autoriser",
                URL_MATIERES + "/{matiere_id}",
            )
            if chemin.endswith("/indexation"):
                assert set(operations) == {"post"}
    texte = str(schema["components"]["schemas"]["DocumentReponse"])
    for interdit in ("hash", "nom_fichier", "chemin"):
        assert interdit not in texte
