"""Story 6.2 (backend) : liste et recherche des comptes (GET /api/v1/admin/etudiants).

Aucun appel réseau ; vraie base Postgres, requêtes de l'application par le rôle applicatif (`unaccent_immuable` comprise). La
liste ne lit que `profils` (par `auth.service`) et `compteurs_profil` ; jamais une Session ni un message.
"""

import base64
import itertools
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from app.modules.admin import service as admin_service
from app.modules.auth import service as auth_service
from app.openapi_export import construire_schema
from tests.test_profil_auth import auth, base_migree, cle_ec, cle_rsa, construire, lire  # noqa: F401
from tests.test_roles import ADMIN, jeton_github  # noqa: F401
from tests.test_sessions_questions import EMAIL_AUTRE, EMAIL_ETUDIANT, banc, creer, envoyer, fabrique, profil_id  # noqa: F401

URL = "/api/v1/admin/etudiants"
BASE = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
CHAMPS = {"id", "email", "nom", "actif", "derniere_connexion", "nb_questions", "est_administrateur"}


def semer(dsn, lignes):
    """lignes : (email, nom, derniere_connexion, actif) ; renvoie les identifiants dans l'ordre."""
    ids = []
    with psycopg.connect(dsn, autocommit=True) as c:
        for email, nom, quand, actif in lignes:
            ids.append(
                c.execute(
                    "INSERT INTO profils (id, email, nom, derniere_connexion, actif) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                    (uuid.uuid4(), email, nom, quand, actif),
                ).fetchone()[0]
            )
    return [str(i) for i in ids]


def compteur_profil(dsn, profil, n):
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute("INSERT INTO compteurs_profil (profil_id, nb_questions) VALUES (%s, %s)", (profil, n))


def lister(banc, entetes=None, **params):
    return banc.client.get(URL, headers=entetes if entetes is not None else banc.admin, params=params)


def tout_parcourir(banc, **params):
    elements, curseur = [], None
    for _ in range(40):
        r = lister(banc, **dict(params, **({"curseur": curseur} if curseur else {})))
        assert r.status_code == 200, r.text
        corps = r.json()
        elements += corps["items"]
        curseur = corps["next_cursor"]
        if curseur is None:
            return elements
    raise AssertionError("trop de pages")


def instant(valeur):
    return None if valeur is None else datetime.fromisoformat(valeur.replace("Z", "+00:00"))


def semer_dix(banc):
    """Dix comptes à dates distinctes (dont deux jamais connectés) en plus des trois comptes du banc."""
    lignes = [(f"e{i:02d}@ecole.fr", f"Nom {i}", BASE + timedelta(hours=i) if i < 8 else None, i % 4 != 0) for i in range(10)]
    return semer(banc.dsn, lignes)


# --------------------------------------------------------------------------- forme, tri par défaut, compteurs


def test_forme_des_items_ligne_de_l_administrateur_et_zero_question(banc):
    r = lister(banc)
    assert r.status_code == 200
    corps = r.json()
    assert set(corps) == {"items", "next_cursor"} and corps["next_cursor"] is None
    assert len(corps["items"]) == 3
    for item in corps["items"]:
        assert set(item) == CHAMPS
    par_email = {i["email"]: i for i in corps["items"]}
    admin = par_email["prof@exemple.fr"]
    assert admin["est_administrateur"] is True and admin["nb_questions"] == 0 and admin["actif"] is True
    assert par_email[EMAIL_ETUDIANT]["est_administrateur"] is False and par_email[EMAIL_ETUDIANT]["nb_questions"] == 0


def test_nb_questions_vient_de_compteurs_profil_et_l_administrateur_reste_a_zero(banc):
    compteur_profil(banc.dsn, profil_id(banc.dsn, EMAIL_ETUDIANT), 7)
    compteur_profil(banc.dsn, profil_id(banc.dsn, "prof@exemple.fr"), 5)  # jamais produit en pratique : la ligne reste à 0
    par_email = {i["email"]: i for i in lister(banc).json()["items"]}
    assert par_email[EMAIL_ETUDIANT]["nb_questions"] == 7
    assert par_email[EMAIL_AUTRE]["nb_questions"] == 0
    assert par_email["prof@exemple.fr"]["nb_questions"] == 0


def test_tri_par_defaut_derniere_connexion_decroissante_sans_connexion_en_dernier(banc):
    semer_dix(banc)
    items = tout_parcourir(banc, limite=4)
    dates = [instant(i["derniere_connexion"]) for i in items]
    connectes = [d for d in dates if d is not None]
    assert connectes == sorted(connectes, reverse=True)
    assert dates[: len(connectes)] == connectes  # les comptes sans connexion sont tous à la fin
    assert len(items) == 13 and len({i["id"] for i in items}) == 13


@pytest.mark.parametrize("tri,sens", list(itertools.product(["adresse", "derniere_connexion"], ["asc", "desc"])))
@pytest.mark.parametrize("limite", [1, 3, 5])
def test_pagination_sans_repetition_ni_omission_pour_chaque_tri(banc, tri, sens, limite):
    semer_dix(banc)
    tous = tout_parcourir(banc, tri=tri, sens=sens, limite=limite)
    ids = [i["id"] for i in tous]
    assert len(ids) == 13 and len(set(ids)) == 13
    une_page = lister(banc, tri=tri, sens=sens, limite=100).json()["items"]
    assert [i["id"] for i in une_page] == ids  # même ordre que d'une traite
    if tri == "adresse":
        adresses = [i["email"].lower() for i in tous]
        attendu = [e for (e,) in lire(banc.dsn, "SELECT lower(email) FROM profils ORDER BY lower(email) " + ("ASC" if sens == "asc" else "DESC") + ", id " + ("ASC" if sens == "asc" else "DESC"))]
        assert adresses == attendu
    else:
        dates = [instant(i["derniere_connexion"]) for i in tous]
        connectes = [d for d in dates if d is not None]
        assert dates[: len(connectes)] == connectes  # sans connexion toujours en dernier, dans les deux sens
        assert connectes == sorted(connectes, reverse=(sens == "desc"))


def test_curseur_stable_quand_une_connexion_met_a_jour_derniere_connexion_entre_deux_pages(banc):
    semer_dix(banc)
    page1 = lister(banc, limite=5).json()
    vus = [i["id"] for i in page1["items"]]
    with psycopg.connect(banc.dsn, autocommit=True) as c:  # une connexion d'un compte déjà vu (page 1) passe en tête
        c.execute("UPDATE profils SET derniere_connexion = now() WHERE id = %s", (vus[-1],))
        c.execute("UPDATE profils SET derniere_connexion = now() WHERE id = %s", (vus[0],))
    reste = []
    curseur = page1["next_cursor"]
    while curseur:
        page = lister(banc, limite=5, curseur=curseur).json()
        reste += [i["id"] for i in page["items"]]
        curseur = page["next_cursor"]
    assert not set(vus) & set(reste)  # aucun compte répété
    assert len(vus) + len(reste) == 13  # aucun compte omis


def test_ligne_de_l_administrateur_presente_dans_chaque_tri_et_sans_champ_de_role(banc):
    for tri in ("adresse", "derniere_connexion"):
        items = lister(banc, tri=tri).json()["items"]
        assert [i["est_administrateur"] for i in items].count(True) == 1
        assert all("role" not in i for i in items)


# --------------------------------------------------------------------------- recherche


def test_recherche_insensible_a_la_casse_et_aux_accents_sur_l_email_et_le_nom(banc):
    semer(
        banc.dsn,
        [
            ("jose@ecole.fr", "José Álvarez", BASE, True),
            ("zoe@ecole.fr", "Zoë Ñandú", BASE, True),
            ("MAJUSCULE@Ecole.FR", None, BASE, True),
        ],
    )
    assert [i["email"] for i in lister(banc, q="jose").json()["items"]] == ["jose@ecole.fr"]
    assert [i["email"] for i in lister(banc, q="JOSÉ alvarez").json()["items"]] == ["jose@ecole.fr"]  # nom entier, sans casse ni accents
    assert [i["email"] for i in lister(banc, q="ÁLVAREZ").json()["items"]] == ["jose@ecole.fr"]
    assert [i["email"] for i in lister(banc, q="nandu").json()["items"]] == ["zoe@ecole.fr"]
    assert [i["email"] for i in lister(banc, q="zoé").json()["items"]] == ["zoe@ecole.fr"]
    assert [i["email"] for i in lister(banc, q="majuscule").json()["items"]] == ["MAJUSCULE@Ecole.FR"]
    assert len(lister(banc, q="@ECOLE.fr").json()["items"]) == 3


def test_recherche_caracteres_speciaux_traites_comme_du_texte(banc):
    semer(banc.dsn, [("a_b@ecole.fr", None, BASE, True), ("axb@ecole.fr", None, BASE, True), ("100%@ecole.fr", "Cent", BASE, True), ("c\\d@ecole.fr", None, BASE, True)])
    assert [i["email"] for i in lister(banc, q="a_b").json()["items"]] == ["a_b@ecole.fr"]
    assert [i["email"] for i in lister(banc, q="100%").json()["items"]] == ["100%@ecole.fr"]
    assert lister(banc, q="%").json()["items"][0]["email"] == "100%@ecole.fr" and len(lister(banc, q="%").json()["items"]) == 1
    assert len(lister(banc, q="_").json()["items"]) == 1  # seul « a_b » contient un tiret bas
    assert [i["email"] for i in lister(banc, q="c\\d").json()["items"]] == ["c\\d@ecole.fr"]
    assert lister(banc, q="' OR 1=1 --").json()["items"] == []


def test_recherche_espaces_de_bord_retires_bornes_et_recherche_vide(banc):
    semer(banc.dsn, [("zed@ecole.fr", None, BASE, True)])
    assert [i["email"] for i in lister(banc, q="   zed  ").json()["items"]] == ["zed@ecole.fr"]
    assert len(lister(banc, q="    ").json()["items"]) == 4  # que des espaces : aucun filtre
    assert lister(banc, q="a" * 100).status_code == 200
    assert lister(banc, q="  " + "a" * 100 + "  ").status_code == 200  # 100 caractères après suppression des espaces de bord
    r = lister(banc, q="a" * 101)
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE"
    assert lister(banc, q="a\x00b").status_code == 422


def test_recherche_paginee_et_curseur_lie_a_la_recherche(banc):
    semer(banc.dsn, [(f"lot{i:02d}@ecole.fr", None, BASE + timedelta(minutes=i), True) for i in range(7)])
    tous = tout_parcourir(banc, q="lot", limite=3)
    assert len(tous) == 7 and len({i["id"] for i in tous}) == 7
    curseur = lister(banc, q="lot", limite=3).json()["next_cursor"]
    assert lister(banc, q="autre", limite=3, curseur=curseur).status_code == 422  # curseur d'une autre recherche
    assert lister(banc, q="lot", limite=3, curseur=curseur, tri="adresse").status_code == 422  # d'un autre tri
    assert lister(banc, q="lot", limite=3, curseur=curseur, sens="asc").status_code == 422  # d'un autre sens


# --------------------------------------------------------------------------- bornes et paramètres invalides


def test_bornes_de_limite_et_parametres_hors_enumeration_sans_aucune_lecture(banc, monkeypatch):
    appels = []

    async def espion(*args, **kwargs):
        appels.append(1)
        return []

    monkeypatch.setattr(auth_service, "lister_profils", espion)
    for params in (
        {"limite": 0},
        {"limite": 101},
        {"limite": "x"},
        {"tri": "email"},
        {"sens": "up"},
        {"curseur": "pas-un-curseur"},
        {"curseur": "!!!"},
        {"curseur": base64.urlsafe_b64encode(b'{"t":"adresse"}').decode()},
        {"curseur": "A" * 2000},
        {"q": "a" * 101},
    ):
        r = lister(banc, **params)
        assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE", params
    assert appels == []  # aucune lecture de profils
    assert lister(banc, limite=1).status_code == 200 and appels == [1]


def test_curseur_forge_est_refuse_sans_erreur_serveur(banc):
    def forger(**plus):
        contenu = {"t": "derniere_connexion", "s": "desc", "q": admin_service._empreinte(""), "k": "2026-01-01T00:00:00+00:00", "i": str(uuid.uuid4())}
        contenu.update(plus)
        return base64.urlsafe_b64encode(json.dumps(contenu).encode()).decode().rstrip("=")

    assert lister(banc, curseur=forger()).status_code == 200  # forme valide
    for plus in ({"k": "pas une date"}, {"k": "2026-01-01T00:00:00"}, {"k": 12}, {"i": "x"}, {"i": 5}, {"k": "9999-01-01T00:00:00+00:00"}):
        assert lister(banc, curseur=forger(**plus)).status_code == 422, plus
    assert lister(banc, curseur=base64.urlsafe_b64encode(b"[1]").decode()).status_code == 422
    assert lister(banc, curseur=base64.urlsafe_b64encode(b"\xff\xfe").decode()).status_code == 422


def test_taille_de_page_par_defaut_20_et_maximum_100(banc):
    semer(banc.dsn, [(f"m{i:03d}@ecole.fr", None, BASE + timedelta(minutes=i), True) for i in range(120)])
    p = lister(banc).json()
    assert len(p["items"]) == 20 and p["next_cursor"]
    p = lister(banc, limite=100).json()
    assert len(p["items"]) == 100 and p["next_cursor"]


# --------------------------------------------------------------------------- aucune requête par ligne, journal, accès


def test_une_seule_requete_de_totaux_et_une_de_liste_quelle_que_soit_la_taille_de_la_page(banc, monkeypatch):
    semer(banc.dsn, [(f"r{i:02d}@ecole.fr", None, BASE + timedelta(minutes=i), True) for i in range(30)])
    vues: list[str] = []
    reel = psycopg.AsyncConnection.execute

    async def compter(self, requete, *args, **kwargs):
        vues.append(str(requete))
        return await reel(self, requete, *args, **kwargs)

    monkeypatch.setattr(psycopg.AsyncConnection, "execute", compter)
    for limite in (3, 33):
        vues.clear()
        assert len(lister(banc, limite=limite).json()["items"]) == min(limite, 33)
        assert sum("compteurs_profil" in v for v in vues) == 1
        assert sum("ORDER BY" in v and "FROM profils" in v for v in vues) == 1
        assert all("sessions" not in v and "messages" not in v and "sources_citees" not in v for v in vues)


def test_journal_sans_email_ni_nom_ni_texte_de_recherche(banc, caplog):
    semer(banc.dsn, [("secret.personne@ecole.fr", "Madeleine Secrète", BASE, True)])
    with caplog.at_level(logging.DEBUG):
        assert len(lister(banc, q="Madeleine Secrète").json()["items"]) == 1
        assert lister(banc).status_code == 200
    journaux = [r for r in caplog.records if r.name == "app.admin"]
    assert [(r.nb_items, r.recherche) for r in journaux] == [(1, True), (4, False)]
    tout = "\n".join(r.getMessage() + repr(r.__dict__) for r in caplog.records if r.name.startswith("app"))
    for interdit in ("secret.personne", "Madeleine", "Secrète", "ecole.fr", EMAIL_ETUDIANT):
        assert interdit not in tout


def test_un_etudiant_recoit_403_et_sans_jeton_401(banc):
    r = lister(banc, entetes=banc.etudiant)
    assert r.status_code == 403 and r.json()["code"] == "ACCES_REFUSE"
    r = lister(banc, entetes={})
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"


def test_aucune_lecture_de_session_les_sessions_et_questions_n_apparaissent_pas(banc):
    sid = creer(banc)
    assert envoyer(banc, sid, contenu="Question canari sur le routage").status_code == 200
    corps = lister(banc)
    brut = corps.text
    assert "canari" not in brut and sid not in brut and "routage" not in brut
    assert {i["email"]: i["nb_questions"] for i in corps.json()["items"]}[EMAIL_ETUDIANT] == 1


# --------------------------------------------------------------------------- OpenAPI


def test_schema_openapi_liste_sans_contenu_et_sans_route_d_ajout_ou_de_modification_d_adresse():
    schema = construire_schema()
    chemins = {c: set(o) for c, o in schema["paths"].items() if "/admin/etudiants" in c}
    assert chemins == {"/api/v1/admin/etudiants": {"get"}, "/api/v1/admin/etudiants/{id}/acces": {"put"}}
    reponse = schema["components"]["schemas"]["CompteReponse"]
    assert set(reponse["properties"]) == CHAMPS
    assert not {"role", "contenu", "titre", "resume", "evaluation", "session_id", "message", "question"} & set(reponse["properties"])
    liste = schema["paths"]["/api/v1/admin/etudiants"]["get"]
    assert {p["name"] for p in liste["parameters"]} == {"q", "tri", "sens", "limite", "curseur"}
    assert set(schema["components"]["schemas"]["CompteListe"]["properties"]) == {"items", "next_cursor"}
