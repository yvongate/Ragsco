"""Story 4.5 (backend) : `PATCH /api/v1/sessions/{id}` (renommer une session)."""

import uuid

import psycopg
import pytest

from app.modules.sessions import service
from app.openapi_export import construire_schema
from tests.test_sessions_liste import avec_question, fixer, maj_de, minute  # noqa: F401
from tests.test_sessions_questions import (  # noqa: F401  (fixtures et aides réutilisées)
    EMAIL_AUTRE,
    EMAIL_ETUDIANT,
    URL,
    banc,
    creer,
    envoyer,
    fabrique,
)
from tests.test_profil_auth import auth, base_migree, claims, cle_ec, cle_rsa, construire, lire  # noqa: F401


def renommer(banc, sid, titre, entetes=None, **corps):
    charge = corps if corps else {"titre": titre}
    return banc.client.patch(f"{URL}/{sid}", json=charge, headers=entetes or banc.etudiant)


def titre_de(dsn, sid):
    return lire(dsn, "SELECT titre FROM sessions WHERE id = %s", (sid,))[0][0]


def sans_request_id(reponse):
    return {k: v for k, v in reponse.json().items() if k != "request_id"}


def poser_compteur_d_ecritures(dsn):
    """Compte tout UPDATE de `sessions` (même une écriture qui ne change rien)."""
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute("CREATE TABLE ecritures (n int)")
        c.execute("GRANT INSERT ON ecritures TO PUBLIC")
        c.execute(
            "CREATE FUNCTION compter() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN INSERT INTO ecritures VALUES (1); RETURN NEW; END $$"
        )
        c.execute("CREATE TRIGGER compte_maj BEFORE UPDATE ON sessions FOR EACH ROW EXECUTE FUNCTION compter()")


def ecritures(dsn):
    return lire(dsn, "SELECT count(*) FROM ecritures")[0][0]


def test_renommage_repond_200_et_ne_touche_pas_maj_le(banc):
    sid = avec_question(banc, minute(5), "Ancien")
    avant = maj_de(banc.dsn, sid)
    r = renommer(banc, sid, "Nouveau titre")
    assert r.status_code == 200, r.text
    corps = r.json()
    assert set(corps) == {"id", "titre", "cree_le", "maj_le"} and corps["titre"] == "Nouveau titre" and corps["id"] == sid
    assert titre_de(banc.dsn, sid) == "Nouveau titre"
    assert maj_de(banc.dsn, sid) == avant  # la session ne change pas de rang
    assert corps["maj_le"] == avant.isoformat().replace("+00:00", "Z") or corps["maj_le"].startswith(avant.isoformat()[:19])


@pytest.mark.parametrize(
    "brut, attendu",
    [
        ("  Réseaux  ", "Réseaux"),
        ("a\nb\tc\r\nd", "a b c d"),
        ("a    b      c", "a b c"),
        ("<img src=x onerror=alert(1)>", "<img src=x onerror=alert(1)>"),
        ("**gras**", "**gras**"),
        ("é" * 80, "é" * 80),
        ("😀" * 80, "😀" * 80),
        ("  " + "x" * 40 + "\n\n" + "y" * 39 + "  ", "x" * 40 + " " + "y" * 39),
    ],
)
def test_normalisation_acceptee(banc, brut, attendu):
    sid = avec_question(banc, minute(1), "Ancien")
    r = renommer(banc, sid, brut)
    assert r.status_code == 200, r.text
    assert r.json()["titre"] == attendu and titre_de(banc.dsn, sid) == attendu


@pytest.mark.parametrize("brut", ["", "   ", "\n\t \r\n", "x" * 81, "é" * 81, "😀" * 81, "a" * 40 + "\n" * 5 + "b" * 41])
def test_normalisation_refusee_sans_ecriture(banc, brut):
    sid = avec_question(banc, minute(1), "Ancien")
    r = renommer(banc, sid, brut)
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "REQUETE_INVALIDE" and r.json()["details"] == {"champ": "titre"}
    assert titre_de(banc.dsn, sid) == "Ancien"


@pytest.mark.parametrize(
    "invisible", ["​", "⁠", "ㅤ", "⠀", "‮", "\x07", "\x1b", "\x7f", "‍", "﻿", "­"]
)
def test_titre_compose_d_invisibles_refuse_et_invisibles_retires(banc, invisible):
    sid = avec_question(banc, minute(1), "Ancien")
    r = renommer(banc, sid, invisible * 5)
    assert r.status_code == 422 and r.json()["details"] == {"champ": "titre"}
    assert titre_de(banc.dsn, sid) == "Ancien"
    r = renommer(banc, sid, f"A{invisible}B C")
    attendu = "A‍B C" if invisible == "‍" else "AB C"  # ZWJ conservé entre deux caractères visibles
    assert r.status_code == 200 and r.json()["titre"] == attendu


def test_titre_trop_long_avant_normalisation_422_et_gros_corps_refuse(banc):
    sid = avec_question(banc, minute(1), "Ancien")
    assert renommer(banc, sid, "x" * 501).status_code == 422
    assert renommer(banc, sid, " " * 400 + "ok").status_code == 200  # 402 caractères bruts, 2 après normalisation
    entetes = {**banc.etudiant, "Content-Type": "application/json"}
    gros = banc.client.patch(f"{URL}/{sid}", content=b'{"titre": "' + b"x" * (3 * 1024 * 1024) + b'"}', headers=entetes)
    assert gros.status_code == 422 and gros.json()["code"] == "REQUETE_INVALIDE"
    assert titre_de(banc.dsn, sid) == "ok"


def test_renommage_concurrent_vers_le_meme_titre_renvoie_la_valeur_reelle():
    import asyncio

    from app.modules.sessions import repository

    ancien = {"id": "i", "titre": "Ancien", "cree_le": 1, "maj_le": 2}
    reel = {"id": "i", "titre": "Nouveau", "cree_le": 1, "maj_le": 2}

    class Curseur:
        def __init__(self, ligne):
            self.ligne = ligne

        async def fetchone(self):
            return self.ligne

    class Connexion:
        def __init__(self, premiere):
            self.premiere = premiere
            self.requetes = []

        async def execute(self, sql, params=None):
            self.requetes.append(sql)
            return Curseur(self.premiere if len(self.requetes) == 1 else reel)

    connexion = Connexion(ancien)  # instantané périmé de l'instruction : titre différent de celui demandé
    assert asyncio.run(repository.renommer_session(connexion, uuid.uuid4(), uuid.uuid4(), "Nouveau")) == reel
    assert len(connexion.requetes) == 2
    connexion = Connexion(reel)  # cas normal : pas de relecture
    assert asyncio.run(repository.renommer_session(connexion, uuid.uuid4(), uuid.uuid4(), "Nouveau")) == reel
    assert len(connexion.requetes) == 1


def test_titre_avec_octet_nul_retire(banc):
    sid = avec_question(banc, minute(1), "Ancien")
    r = renommer(banc, sid, "a\x00b")
    assert r.status_code == 200 and titre_de(banc.dsn, sid) == "ab"  # caractère de contrôle retiré
    assert renommer(banc, sid, "\x00\x00").status_code == 422


def test_normaliser_titre_unitaire():
    assert service.normaliser_titre("  a \n b ") == "a b"
    with pytest.raises(Exception):
        service.normaliser_titre("   ")


@pytest.mark.parametrize(
    "corps",
    [
        {"titre": "T", "proprietaire_id": str(uuid.uuid4())},
        {"titre": "T", "maj_le": "2020-01-01T00:00:00Z"},
        {},
        {"titre": None},
        {"titre": 5},
    ],
)
def test_champ_inconnu_manquant_ou_mal_type_422(banc, corps):
    sid = avec_question(banc, minute(1), "Ancien")
    r = banc.client.patch(f"{URL}/{sid}", json=corps, headers=banc.etudiant)
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE", r.text
    assert titre_de(banc.dsn, sid) == "Ancien"


def test_titre_identique_repond_200_sans_ecriture(banc):
    sid = avec_question(banc, minute(1), "Identique")
    poser_compteur_d_ecritures(banc.dsn)
    r = renommer(banc, sid, "  Identique ")
    assert r.status_code == 200 and r.json()["titre"] == "Identique"
    assert ecritures(banc.dsn) == 0
    renommer(banc, sid, "Autre")
    assert ecritures(banc.dsn) == 1


def test_titre_automatique_jamais_ecrase_apres_renommage(banc):
    sid = creer(banc)
    assert renommer(banc, sid, "Mon titre").status_code == 200
    r = envoyer(banc, sid, "Une première question assez longue pour un titre automatique")
    assert r.status_code == 200, r.text
    assert titre_de(banc.dsn, sid) == "Mon titre"
    r = envoyer(banc, sid, "Une question suivante")
    assert r.status_code == 200 and titre_de(banc.dsn, sid) == "Mon titre"


def test_titre_automatique_pose_si_nul(banc):
    sid = creer(banc)
    envoyer(banc, sid, "Première question")
    assert titre_de(banc.dsn, sid) == "Première question"


@pytest.mark.parametrize("identifiant", ["inconnu", "123", "00000000-0000-0000-0000-000000000000", "x" * 200])
def test_404_identique_pour_inconnue_et_mal_formee(banc, identifiant):
    r = banc.client.patch(f"{URL}/{identifiant}", json={"titre": "T"}, headers=banc.etudiant)
    assert r.status_code == 404 and r.json()["code"] == "SESSION_INTROUVABLE"
    reference = banc.client.patch(f"{URL}/{uuid.uuid4()}", json={"titre": "T"}, headers=banc.etudiant)
    assert sans_request_id(r) == sans_request_id(reference)


def test_idor_session_d_autrui_404_et_inchangee(banc):
    sid_b = avec_question(banc, minute(3), "Secret de B", entetes=banc.autre)
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        avant = c.execute("SELECT * FROM sessions WHERE id = %s", (sid_b,)).fetchone()
    poser_compteur_d_ecritures(banc.dsn)
    r = renommer(banc, sid_b, "Piraté")
    inconnue = renommer(banc, str(uuid.uuid4()), "Piraté")
    assert r.status_code == 404 and r.json()["code"] == "SESSION_INTROUVABLE"
    assert sans_request_id(r) == sans_request_id(inconnue)
    assert "Secret" not in r.text
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        assert c.execute("SELECT * FROM sessions WHERE id = %s", (sid_b,)).fetchone() == avant
    assert ecritures(banc.dsn) == 0
    # A ne peut pas non plus lire la session de B ; B peut renommer la sienne.
    assert banc.client.get(f"{URL}/{sid_b}/messages", headers=banc.etudiant).status_code == 404
    assert renommer(banc, sid_b, "B renomme", entetes=banc.autre).status_code == 200


def test_administrateur_desactive_et_sans_jeton(banc):
    sid = avec_question(banc, minute(1), "Ancien")
    r = renommer(banc, sid, "T", entetes=banc.admin)
    assert r.status_code == 403 and r.json()["code"] == "ACCES_REFUSE"
    r = banc.client.patch(f"{URL}/{sid}", json={"titre": "T"})
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("UPDATE profils SET actif = false WHERE email = %s", (EMAIL_ETUDIANT,))
    r = renommer(banc, sid, "T")
    assert r.status_code == 403 and r.json()["code"] == "COMPTE_DESACTIVE"
    assert titre_de(banc.dsn, sid) == "Ancien"


def test_la_session_garde_son_rang_dans_la_liste(banc):
    a = avec_question(banc, minute(1), "A")
    b = avec_question(banc, minute(2), "B")
    renommer(banc, a, "A renommée")
    items = banc.client.get(URL, headers=banc.etudiant).json()["items"]
    assert [i["id"] for i in items] == [b, a] and items[1]["titre"] == "A renommée"


def test_contrat_openapi_du_renommage():
    schema = construire_schema()
    operation = schema["paths"]["/api/v1/sessions/{session_id}"]["patch"]
    assert {"200", "401", "403", "404", "422", "503"} <= set(operation["responses"])
    entree = schema["components"]["schemas"]["RenommageEntree"]
    assert set(entree["properties"]) == {"titre"} and entree.get("additionalProperties") is False
