"""Story 8.1 (backend) : `DELETE /api/v1/me` (suppression de compte), port `AuthAdmin.supprimer_utilisateur`, migration 0026 et commande
d'exploitation `python -m app.exploitation supprimer-compte`.

Aucun appel réseau : le port `AuthAdmin` est le simulateur `FauxAuthAdmin` (ou l'adaptateur Supabase sur un transport httpx simulé) ; vraie
base Postgres, requêtes de l'application par le rôle applicatif. Suite « suppression complète » AR-67 (3), partie compte.
"""

import asyncio
import io
import logging
import uuid

import httpx
import psycopg
import pytest
from psycopg.rows import dict_row

from app.adapters.supabase_auth_admin import SuppressionEchouee, SupabaseAuthAdmin
from app.core.deps import creer_pool
from app.exploitation import supprimer_compte as commande
from app.modules.auth import repository as repository_auth
from app.modules.auth import service as auth_service
from app.openapi_export import construire_schema
from app.ports.session_auth import EtatSession
from tests.fakes.auth_admin_faux import FauxAuthAdmin
from tests.test_profil_auth import SEL, auth, base_migree, cle_ec, cle_rsa, construire, lire  # noqa: F401
from tests.test_recherche_generation import fabrique_reelle  # noqa: F401
from tests.test_sessions_questions import (  # noqa: F401  (fixtures et aides réutilisées)
    EMAIL_AUTRE,
    EMAIL_ETUDIANT,
    URL,
    banc,
    creer,
    envoyer,
    fabrique,
    nb,
    profil_id,
)
from tests.test_sessions_suppression import CANARI, comptes, etat_de, peupler
from tests.test_sessions_liste import avec_question, minute  # noqa: F401

MOI = "/api/v1/me"
EMAIL_ADMIN = "prof@exemple.fr"
TABLES_VISEES = ("profils", "sessions", "messages", "sources_citees", "compteurs_profil", "schema_migrations")


@pytest.fixture
def faux(banc):
    faux = FauxAuthAdmin()
    banc.app.state.auth_admin = faux
    banc.faux = faux
    return faux


def supprimer_compte(banc, entetes=None, **kw):
    return banc.client.delete(MOI, headers=entetes if entetes is not None else banc.etudiant, **kw)


def instantane_autres_tables(dsn):
    """Empreinte de chaque table que la suppression de compte ne doit ni lire pour écrire ni modifier."""
    tables = [
        r[0]
        for r in lire(
            dsn,
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> ALL(%s) ORDER BY 1",
            (list(TABLES_VISEES),),
        )
    ]
    return {t: lire(dsn, f"SELECT count(*), md5(string_agg(x::text, ',' ORDER BY x::text)) FROM {t} x")[0] for t in tables}


def monde_de_b(banc):
    """Données de B (sessions peuplées, profil, compteur) : strictement intactes après la suppression de A."""
    sid = avec_question(banc, minute(3), "De B", entetes=banc.autre)
    peupler(banc.dsn, sid, "canari-b")
    b = profil_id(banc.dsn, EMAIL_AUTRE)
    return {
        "etat": etat_de(banc.dsn, sid),
        "profil": lire(banc.dsn, "SELECT id, email, nom, actif, role, derniere_connexion, cree_le FROM profils WHERE id = %s", (b,)),
        "compteur": lire(banc.dsn, "SELECT profil_id, nb_questions FROM compteurs_profil WHERE profil_id = %s", (b,)),
    }, (sid, b)


def relire_monde_de_b(banc, ids):
    sid, b = ids
    return {
        "etat": etat_de(banc.dsn, sid),
        "profil": lire(banc.dsn, "SELECT id, email, nom, actif, role, derniere_connexion, cree_le FROM profils WHERE id = %s", (b,)),
        "compteur": lire(banc.dsn, "SELECT profil_id, nb_questions FROM compteurs_profil WHERE profil_id = %s", (b,)),
    }


def peupler_compte_a(banc):
    """A : une session vide, une session non vide complète (tous statuts, Sources, résumé, évaluation) et un compteur par Étudiant."""
    vide = creer(banc)
    pleine = avec_question(banc, minute(1), "Titre de A")
    ids = peupler(banc.dsn, pleine)
    r = banc.client.put(f"{URL}/{pleine}/messages/{ids['ok']}/evaluation", json={"evaluation": "positive"}, headers=banc.etudiant)
    assert r.status_code == 200, r.text
    envoyer(banc, creer(banc))  # une vraie question : ligne de `compteurs_profil` et compteurs agrégés
    return vide, pleine


# --------------------------------------------------------------------------- migration 0026 et contrat de clés étrangères


def test_migration_0026_droit_delete_sur_profils_seulement(base_migree):
    dsn, _ = base_migree
    assert ("0026",) in lire(dsn, "SELECT version FROM schema_migrations ORDER BY 1")
    droits = {
        t: lire(dsn, f"SELECT has_table_privilege('ragsco_app', '{t}', 'DELETE')")[0][0]
        for t in ("profils", "sessions", "messages", "sources_citees", "compteurs_profil", "compteurs_agreges", "evenements_garde_fous")
    }
    assert droits == {
        "profils": True, "sessions": True, "messages": False, "sources_citees": False,
        "compteurs_profil": False, "compteurs_agreges": False, "evenements_garde_fous": False,
    }  # fmt: skip  (les cascades n'ont besoin d'aucun droit)
    for role in ("anon", "authenticated"):
        if lire(dsn, "SELECT count(*) FROM pg_roles WHERE rolname = %s", (role,))[0][0]:
            assert not lire(dsn, "SELECT has_table_privilege(%s, 'profils', 'DELETE')", (role,))[0][0]


def test_contrat_toutes_les_cles_vers_profils_sont_en_cascade_et_aucune_colonne_orpheline(base_migree):
    """Une table ajoutée plus tard qui référence `profils` sans `ON DELETE CASCADE` (ou qui porte `profil_id` / `proprietaire_id`
    sans clé étrangère) ferait survivre des données d'un compte supprimé : ce test échoue alors."""
    dsn, _ = base_migree
    cles = lire(
        dsn,
        "SELECT tc.table_name, kcu.column_name, rc.delete_rule FROM information_schema.table_constraints tc "
        "JOIN information_schema.referential_constraints rc ON rc.constraint_name = tc.constraint_name AND rc.constraint_schema = tc.constraint_schema "
        "JOIN information_schema.key_column_usage kcu ON kcu.constraint_name = tc.constraint_name AND kcu.constraint_schema = tc.constraint_schema "
        "JOIN information_schema.constraint_column_usage ccu ON ccu.constraint_name = tc.constraint_name AND ccu.constraint_schema = tc.constraint_schema "
        "WHERE tc.constraint_type = 'FOREIGN KEY' AND tc.table_schema = 'public' AND ccu.table_name = 'profils' ORDER BY 1, 2",
    )
    assert cles == [("compteurs_profil", "profil_id", "CASCADE"), ("sessions", "proprietaire_id", "CASCADE")], cles
    colonnes = lire(
        dsn,
        "SELECT c.table_name, c.column_name FROM information_schema.columns c WHERE c.table_schema = 'public' "
        "AND c.column_name IN ('profil_id', 'proprietaire_id') AND NOT EXISTS ("
        "  SELECT 1 FROM information_schema.table_constraints tc "
        "  JOIN information_schema.key_column_usage kcu ON kcu.constraint_name = tc.constraint_name AND kcu.constraint_schema = tc.constraint_schema "
        "  JOIN information_schema.constraint_column_usage ccu ON ccu.constraint_name = tc.constraint_name AND ccu.constraint_schema = tc.constraint_schema "
        "  WHERE tc.constraint_type = 'FOREIGN KEY' AND tc.table_name = c.table_name AND kcu.column_name = c.column_name AND ccu.table_name = 'profils'"
        ") ORDER BY 1, 2",
    )
    assert colonnes == [], colonnes


# --------------------------------------------------------------------------- suppression complète


def test_suppression_complete_de_a_sans_toucher_b_ni_les_donnees_anonymes(banc, faux):
    vide, pleine = peupler_compte_a(banc)
    avant_b, ids_b = monde_de_b(banc)
    a = profil_id(banc.dsn, EMAIL_ETUDIANT)
    assert lire(banc.dsn, "SELECT count(*) FROM compteurs_profil WHERE profil_id = %s", (a,))[0][0] == 1
    assert nb(banc.dsn, "sessions") >= 4
    autres = instantane_autres_tables(banc.dsn)
    assert autres["compteurs_agreges"][0] > 0  # des compteurs anonymes existent et doivent survivre

    r = supprimer_compte(banc)
    assert r.status_code == 204 and r.content == b""

    for table, colonne in (("profils", "id"), ("sessions", "proprietaire_id"), ("compteurs_profil", "profil_id")):
        assert lire(banc.dsn, f"SELECT count(*) FROM {table} WHERE {colonne} = %s", (a,))[0][0] == 0, table
    assert lire(banc.dsn, "SELECT count(*) FROM sessions WHERE id IN (%s, %s)", (vide, pleine))[0][0] == 0
    # B : intact (sessions, messages, sources, résumé, profil, compteur) ; seules les données de B subsistent dans les tables de contenu
    assert relire_monde_de_b(banc, ids_b) == avant_b
    assert lire(banc.dsn, "SELECT count(DISTINCT proprietaire_id) FROM sessions") == [(1,)]
    assert lire(banc.dsn, "SELECT count(*) FROM messages m LEFT JOIN sessions s ON s.id = m.session_id WHERE s.id IS NULL")[0][0] == 0
    assert lire(banc.dsn, "SELECT count(*) FROM sources_citees c LEFT JOIN messages m ON m.id = c.message_id WHERE m.id IS NULL")[0][0] == 0
    # compteurs agrégés anonymes, garde-fous, limites de débit : ni lus pour écrire ni modifiés
    assert instantane_autres_tables(banc.dsn) == autres
    assert faux.suppressions == [a] and faux.utilisateurs_supprimes == {a}
    assert faux.revocations == []


def test_compte_sans_aucune_session_se_supprime(banc, faux):
    a = profil_id(banc.dsn, EMAIL_ETUDIANT)
    assert supprimer_compte(banc).status_code == 204
    assert lire(banc.dsn, "SELECT count(*) FROM profils WHERE id = %s", (a,))[0][0] == 0
    assert faux.suppressions == [a]


def test_aucun_profil_recree_par_la_suppression_ni_par_un_second_appel(banc, faux):
    a = profil_id(banc.dsn, EMAIL_ETUDIANT)
    profils_avant = nb(banc.dsn, "profils")
    assert supprimer_compte(banc).status_code == 204
    assert supprimer_compte(banc).status_code == 204  # jeton encore valide, profil absent : termine l'étape d'authentification, rejouable
    assert nb(banc.dsn, "profils") == profils_avant - 1
    assert lire(banc.dsn, "SELECT count(*) FROM profils WHERE id = %s", (a,))[0][0] == 0
    assert faux.suppressions == [a, a] and faux.utilisateurs_supprimes == {a}  # idempotent côté Auth


def test_le_jeton_d_un_compte_supprime_est_refuse_ensuite(banc, faux):
    jeton = banc.etudiant["Authorization"].split(" ", 1)[1]

    def revoquer(_):  # Supabase révoque les jetons de l'utilisateur supprimé
        banc.app.state.session_auth.par_jeton[jeton] = EtatSession.REVOQUEE

    faux.apres_suppression = revoquer
    assert supprimer_compte(banc).status_code == 204
    for r in (
        banc.client.get(MOI, headers=banc.etudiant),
        banc.client.patch(MOI, json={"mode_affichage": "clair"}, headers=banc.etudiant),
        banc.client.post(URL, headers=banc.etudiant),
        banc.client.get(URL, headers=banc.etudiant),
        supprimer_compte(banc),
    ):
        assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE", r.text
    assert lire(banc.dsn, "SELECT count(*) FROM profils WHERE email = %s", (EMAIL_ETUDIANT,))[0][0] == 0


def test_sans_revocation_le_profil_absent_donne_quand_meme_401_sur_les_autres_routes(banc, faux):
    assert supprimer_compte(banc).status_code == 204
    for r in (banc.client.get(MOI, headers=banc.etudiant), banc.client.post(URL, headers=banc.etudiant)):
        assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"
    assert nb(banc.dsn, "profils") == 2  # ni profil recréé, ni autre profil touché


# --------------------------------------------------------------------------- étape d'authentification : échec puis réessai


def test_echec_de_l_authentification_503_donnees_deja_effacees_puis_reessai_204(banc, faux):
    peupler_compte_a(banc)
    a = profil_id(banc.dsn, EMAIL_ETUDIANT)
    faux.echec_suppression = [RuntimeError("panne Supabase"), None]
    r = supprimer_compte(banc)
    assert r.status_code == 503 and r.json()["code"] == "AUTH_INDISPONIBLE" and r.headers["retry-after"] == "5"
    assert lire(banc.dsn, "SELECT count(*) FROM profils WHERE id = %s", (a,))[0][0] == 0  # données déjà effacées
    assert lire(banc.dsn, "SELECT count(*) FROM sessions WHERE proprietaire_id = %s", (a,))[0][0] == 0
    assert faux.utilisateurs_supprimes == set()
    r = supprimer_compte(banc)  # nouvel appel : profil absent, seule l'étape d'authentification est refaite
    assert r.status_code == 204
    assert faux.suppressions == [a, a] and faux.utilisateurs_supprimes == {a}
    assert lire(banc.dsn, "SELECT count(*) FROM profils WHERE id = %s", (a,))[0][0] == 0  # rien recréé


def test_delai_depasse_de_l_authentification_donne_aussi_503(banc, faux):
    faux.echec_suppression = TimeoutError()
    r = supprimer_compte(banc)
    assert r.status_code == 503 and r.json()["code"] == "AUTH_INDISPONIBLE"


# --------------------------------------------------------------------------- tout ou rien


def test_tout_ou_rien_echec_simule_au_milieu_de_la_transaction(banc, faux, monkeypatch):
    peupler_compte_a(banc)
    avant = {t: nb(banc.dsn, t) for t in ("profils", "sessions", "messages", "sources_citees", "compteurs_profil")}

    async def echoue(*args, **kwargs):
        raise RuntimeError("panne au milieu de la transaction")

    monkeypatch.setattr(repository_auth, "supprimer_profil", echoue)  # après la suppression des sessions
    r = supprimer_compte(banc)
    assert r.status_code == 500
    assert {t: nb(banc.dsn, t) for t in avant} == avant  # rien supprimé : transaction annulée
    assert faux.suppressions == []  # l'étape d'authentification n'est jamais atteinte


# --------------------------------------------------------------------------- Administrateur, accès, forme de la requête


def test_l_administrateur_est_refuse_409_et_rien_n_est_supprime(banc, faux):
    avant = {t: nb(banc.dsn, t) for t in ("profils", "sessions", "messages")}
    r = supprimer_compte(banc, banc.admin)
    assert r.status_code == 409 and r.json()["code"] == "ADMIN_NON_SUPPRIMABLE"
    assert {t: nb(banc.dsn, t) for t in avant} == avant and faux.suppressions == []


def test_la_regle_de_l_administrateur_est_dans_auth_service(banc):
    faux = FauxAuthAdmin()

    async def corps():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            admin = lire(banc.dsn, "SELECT id FROM profils WHERE role = 'administrateur'")[0][0]
            with pytest.raises(Exception) as exc:
                await auth_service.supprimer_compte(pool, faux, admin, exiger_actif=False)  # même la commande du porteur
            assert getattr(exc.value, "code", None) == "ADMIN_NON_SUPPRIMABLE" and exc.value.statut == 409
        finally:
            await pool.close()

    asyncio.run(corps())
    assert faux.suppressions == [] and lire(banc.dsn, "SELECT count(*) FROM profils WHERE role = 'administrateur'") == [(1,)]


def test_jeton_absent_ou_invalide_401_et_compte_desactive_403_sans_suppression(banc, faux):
    avant = {t: nb(banc.dsn, t) for t in ("profils", "sessions")}
    assert supprimer_compte(banc, {}).status_code == 401
    r = supprimer_compte(banc, {"Authorization": "Bearer pas-un-jeton"})
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("UPDATE profils SET actif = false WHERE email = %s", (EMAIL_ETUDIANT,))
    r = supprimer_compte(banc)
    assert r.status_code == 403 and r.json()["code"] == "COMPTE_DESACTIVE"
    assert {t: nb(banc.dsn, t) for t in avant} == avant and faux.suppressions == []


def test_session_authentification_revoquee_401_sans_suppression(banc, faux):
    jeton = banc.etudiant["Authorization"].split(" ", 1)[1]
    banc.app.state.session_auth.par_jeton[jeton] = EtatSession.REVOQUEE
    assert supprimer_compte(banc).status_code == 401
    assert nb(banc.dsn, "profils") == 3 and faux.suppressions == []


@pytest.mark.parametrize("kw", [{"params": {"profil_id": "x"}}, {"content": b"{}"}, {"content": b"x"}])
def test_parametre_ou_corps_donne_422_sans_suppression(banc, faux, kw):
    r = banc.client.request("DELETE", MOI, headers=banc.etudiant, **kw)
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE"
    assert nb(banc.dsn, "profils") == 3 and faux.suppressions == []


def test_l_identifiant_vient_du_jeton_jamais_de_la_requete(banc, faux):
    b = profil_id(banc.dsn, EMAIL_AUTRE)
    r = banc.client.request("DELETE", f"{MOI}/{b}", headers=banc.etudiant)
    assert r.status_code in (404, 405) and nb(banc.dsn, "profils") == 3
    assert supprimer_compte(banc).status_code == 204
    assert lire(banc.dsn, "SELECT count(*) FROM profils WHERE id = %s", (b,))[0][0] == 1


# --------------------------------------------------------------------------- génération en cours


def test_generation_en_cours_arretee_session_supprimee_rien_ecrit_ni_compte(fabrique_reelle):  # noqa: F811
    from tests.test_recherche_generation import evenements_http  # noqa: PLC0415

    banc = fabrique_reelle()
    sid = creer(banc)
    a = profil_id(banc.dsn, EMAIL_ETUDIANT)

    def supprimer_le_compte_pendant_le_flux():
        # Mêmes écritures que `auth.service.supprimer_compte`, avec le rôle applicatif (droit DELETE de la migration 0026).
        with psycopg.connect(banc.dsn_app, autocommit=True) as c:
            c.execute("DELETE FROM sessions WHERE proprietaire_id = %s", (a,))
            assert c.execute("DELETE FROM profils WHERE id = %s", (a,)).rowcount == 1

    banc.llm.avant_flux = supprimer_le_compte_pendant_le_flux
    evenements = evenements_http(envoyer(banc, sid, "Question " + CANARI))
    assert "fin" not in [n for n, _ in evenements]
    assert evenements[-1] == ("erreur", {"type": "panne", "code": "SESSION_SUPPRIMEE"})
    assert comptes(banc.dsn) == (0, 0, 0) and nb(banc.dsn, "compteurs_profil") == 0
    # seule la question (comptée à l'enregistrement, avant le flux) figure : aucune erreur, matière ni Document cité pour cette génération
    assert {t for (t,) in lire(banc.dsn, "SELECT DISTINCT type FROM compteurs_agreges")} <= {"question", "session_creee"}
    assert lire(banc.dsn, "SELECT count(*) FROM profils WHERE id = %s", (a,))[0][0] == 0


# --------------------------------------------------------------------------- journaux sans identité


def test_journaux_sans_email_ni_identifiant_en_clair_ni_contenu(banc, faux, caplog):
    peupler_compte_a(banc)
    a = profil_id(banc.dsn, EMAIL_ETUDIANT)
    with caplog.at_level(logging.DEBUG):
        assert supprimer_compte(banc).status_code == 204
    pseudo = auth_service.pseudonyme_compte(a, SEL)
    lignes = [r.getMessage() for r in caplog.records if r.name.startswith("app") and "compte_supprime" in r.getMessage()]
    assert len(lignes) == 1 and pseudo in lignes[0] and "sessions=" in lignes[0]
    texte = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("app"))
    for interdit in (EMAIL_ETUDIANT, str(a), CANARI, "Titre de A", banc.etudiant["Authorization"].split(" ", 1)[1]):
        assert interdit not in texte


# --------------------------------------------------------------------------- adaptateur Supabase Auth Admin


def adaptateur(gerer, delai=5.0):
    return SupabaseAuthAdmin("http://supabase.test", "cle-service", delai=delai, transport=httpx.MockTransport(gerer))


def test_adaptateur_delete_de_l_utilisateur_avec_la_cle_de_service_et_succes_2xx():
    appels = []

    def gerer(requete):
        appels.append(requete)
        return httpx.Response(200, json={})

    async def corps():
        a = adaptateur(gerer)
        await a.supprimer_utilisateur(uid := uuid.uuid4())
        await a.fermer()
        return uid

    uid = asyncio.run(corps())
    assert len(appels) == 1 and appels[0].method == "DELETE" and appels[0].url.path == f"/auth/v1/admin/users/{uid}"
    assert appels[0].headers["authorization"] == "Bearer cle-service" and appels[0].headers["apikey"] == "cle-service"
    assert not appels[0].content  # ni corps ni `should_soft_delete`


def test_adaptateur_utilisateur_deja_absent_est_un_succes_sans_nouvel_essai():
    appels = []

    def gerer(requete):
        appels.append(1)
        return httpx.Response(404, json={"code": "user_not_found"})

    async def corps():
        a = adaptateur(gerer)
        await a.supprimer_utilisateur(uuid.uuid4())
        await a.fermer()

    asyncio.run(corps())
    assert appels == [1]


def test_adaptateur_un_nouvel_essai_au_plus_apres_une_erreur_serveur():
    reponses = [httpx.Response(502), httpx.Response(200, json={})]
    appels = []

    def gerer(requete):
        appels.append(1)
        return reponses[len(appels) - 1]

    async def corps():
        a = adaptateur(gerer)
        await a.supprimer_utilisateur(uuid.uuid4())  # réussit au second essai
        await a.fermer()

    asyncio.run(corps())
    assert len(appels) == 2

    appels.clear()
    reponses[:] = [httpx.Response(500), httpx.Response(503), httpx.Response(200)]

    async def echec():
        a = adaptateur(gerer)
        with pytest.raises(SuppressionEchouee) as exc:
            await a.supprimer_utilisateur(uuid.uuid4())
        await a.fermer()
        return exc.value.statut

    assert asyncio.run(echec()) == 503 and len(appels) == 2  # jamais plus de deux essais


def test_adaptateur_refus_definitif_sans_nouvel_essai_et_delai_de_5_secondes():
    appels = []

    def gerer(requete):
        appels.append(1)
        return httpx.Response(401)

    async def refus():
        a = adaptateur(gerer)
        with pytest.raises(SuppressionEchouee):
            await a.supprimer_utilisateur(uuid.uuid4())
        await a.fermer()

    asyncio.run(refus())
    assert appels == [1]
    assert SupabaseAuthAdmin("http://supabase.test", "cle")._delai == 5.0

    async def lent(requete):
        await asyncio.sleep(1)
        return httpx.Response(200)

    async def delai():
        a = adaptateur(lent, delai=0.05)
        with pytest.raises((TimeoutError, httpx.HTTPError)):
            await a.supprimer_utilisateur(uuid.uuid4())
        await a.fermer()

    asyncio.run(delai())


def test_le_port_et_les_simulateurs_exposent_supprimer_utilisateur_sans_bannissement():
    from app.ports.auth_admin import AuthAdmin

    assert hasattr(AuthAdmin, "supprimer_utilisateur") and hasattr(FauxAuthAdmin, "supprimer_utilisateur")
    assert not any("ban" in n.lower() for n in dir(SupabaseAuthAdmin) if not n.startswith("_"))


# --------------------------------------------------------------------------- commande d'exploitation


def lancer_commande(banc, profil, faux, sel=SEL):
    sorties: list[str] = []

    async def corps():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            return await commande.executer(pool, faux, profil, sel, sorties.append)
        finally:
            await pool.close()

    return asyncio.run(corps()), sorties


def test_commande_supprime_via_la_meme_fonction_et_n_imprime_ni_email_ni_nom(banc, caplog):
    vide, pleine = peupler_compte_a(banc)
    a = profil_id(banc.dsn, EMAIL_ETUDIANT)
    faux = FauxAuthAdmin()
    nom = lire(banc.dsn, "SELECT nom FROM profils WHERE id = %s", (a,))[0][0]
    with caplog.at_level(logging.DEBUG):
        code, sorties = lancer_commande(banc, a, faux)
    assert code == 0 and faux.utilisateurs_supprimes == {a}
    assert lire(banc.dsn, "SELECT count(*) FROM profils WHERE id = %s", (a,))[0][0] == 0
    texte = "\n".join(sorties)
    assert auth_service.pseudonyme_compte(a, SEL) in texte and "sessions_supprimees=3" in texte
    for interdit in (EMAIL_ETUDIANT, str(a), CANARI, "Titre de A", *([nom] if nom else [])):
        assert interdit not in texte
    journaux = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("app"))
    assert "suppression_compte_commande" in journaux
    for interdit in (EMAIL_ETUDIANT, str(a), CANARI, "Titre de A"):
        assert interdit not in journaux


def test_commande_refuse_l_administrateur_et_ne_charge_aucun_contenu(banc):
    admin = profil_id(banc.dsn, EMAIL_ADMIN)
    faux = FauxAuthAdmin()
    code, sorties = lancer_commande(banc, admin, faux)
    assert code == 1 and "ADMIN_NON_SUPPRIMABLE" in "\n".join(sorties) and faux.suppressions == []
    assert lire(banc.dsn, "SELECT count(*) FROM profils WHERE id = %s", (admin,)) == [(1,)]
    source = open(commande.__file__, encoding="utf-8").read()
    assert "SELECT" not in source and "FROM messages" not in source  # aucune lecture de conversation dans la commande


def test_commande_supprime_aussi_un_compte_desactive_et_est_rejouable(banc):
    a = profil_id(banc.dsn, EMAIL_ETUDIANT)
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("UPDATE profils SET actif = false WHERE id = %s", (a,))
    faux = FauxAuthAdmin()
    faux.echec_suppression = [RuntimeError("panne"), None]
    code, sorties = lancer_commande(banc, a, faux)
    assert code == 2 and "relancez" in "\n".join(sorties)  # données effacées, étape d'authentification à refaire
    code, sorties = lancer_commande(banc, a, faux)
    assert code == 0 and "donnees_effacees=non" in "\n".join(sorties) and faux.utilisateurs_supprimes == {a}


def test_commande_exige_confirmer_et_un_uuid(capsys):
    from app.exploitation.__main__ import main

    assert main(["supprimer-compte", "--profil-id", str(uuid.uuid4())]) == 2
    assert "--confirmer" in capsys.readouterr().err
    assert main(["supprimer-compte", "--profil-id", "pas-un-uuid", "--confirmer"]) == 2
    assert "uuid" in capsys.readouterr().err


def test_commande_appelle_la_fonction_du_service(monkeypatch):
    appels = []

    async def faux_service(pool, auth_admin, profil_id, *, sel="", exiger_actif=True):
        appels.append((profil_id, sel, exiger_actif))
        return auth_service.ResultatSuppression(0, True)

    monkeypatch.setattr(auth_service, "supprimer_compte", faux_service)
    pid = uuid.uuid4()
    sortie = io.StringIO()
    assert asyncio.run(commande.executer(None, None, pid, "sel", lambda t: sortie.write(t))) == 0
    assert appels == [(pid, "sel", False)]  # aucune seconde implémentation : la fonction de `auth.service`
    assert "sessions_supprimees=0" in sortie.getvalue()


# --------------------------------------------------------------------------- contrat OpenAPI


def test_contrat_openapi_de_la_suppression_de_compte():
    schema = construire_schema()
    operation = schema["paths"]["/api/v1/me"]["delete"]
    assert {"204", "401", "403", "409", "422", "503"} <= set(operation["responses"])
    assert "ADMIN_NON_SUPPRIMABLE" in operation["responses"]["409"]["description"]
    assert "AUTH_INDISPONIBLE" in operation["responses"]["503"]["description"]
    assert not operation.get("parameters") and "requestBody" not in operation
    assert set(schema["paths"]["/api/v1/me"]) == {"get", "post", "patch", "delete"}
