"""Story 6.4 (backend) : tableau de bord (GET /api/v1/admin/tableau-de-bord).

Aucun appel réseau ; vraie base Postgres. Les chiffres d'usage viennent de `compteurs_agreges` seulement (jamais un comptage de
`messages` ni de `sessions`) ; les Documents de `documents.service`, les comptes de `auth.service`.
"""

import ast
import asyncio
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
import pytest

from app.modules.admin import service as admin_service
from app.modules.admin.evenements import SENTINELLE
from app.modules.documents import service as documents_service
from app.openapi_export import construire_schema
from tests.test_profil_auth import auth, base_migree, cle_ec, cle_rsa, construire, lire  # noqa: F401
from tests.test_roles import ADMIN, jeton_github  # noqa: F401
from tests.test_sessions_questions import EMAIL_AUTRE, EMAIL_ETUDIANT, banc, creer, envoyer, fabrique, profil_id  # noqa: F401

URL = "/api/v1/admin/tableau-de-bord"
URL_DOCUMENTS = "/api/v1/admin/documents"
RACINE = Path(__file__).resolve().parent.parent
MODULE_ADMIN = RACINE / "app" / "modules" / "admin"


# --------------------------------------------------------------------------- aides (réutilisées par test_statistiques_usage)


def aujourdhui(dsn):
    return lire(dsn, "SELECT (now() AT TIME ZONE 'utc')::date")[0][0]


def semer_documents(dsn, docs):
    """docs : (nom, matiere, statut, importe_le, etat[, fin_le]) ; renvoie les identifiants dans l'ordre."""
    ids = []
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute("DROP INDEX IF EXISTS indexation_une_seule_en_cours")  # plusieurs `en_cours` voulus ici
        for ligne in docs:
            nom, matiere, statut, quand, etat = ligne[:5]
            fin = ligne[5] if len(ligne) > 5 else None
            c.execute("INSERT INTO matieres (nom) VALUES (%s) ON CONFLICT DO NOTHING", (matiere,))
            mid = c.execute("SELECT id FROM matieres WHERE matiere_cle(nom) = matiere_cle(%s)", (matiere,)).fetchone()[0]
            did = c.execute(
                "INSERT INTO documents (nom, nom_fichier_origine, format, taille_octets, hash_sha256, matiere_id, categorie, "
                "importe_le, etat) VALUES (%s, 'secret.pdf', 'pdf', 10, %s, %s, 'cours', %s, %s) RETURNING id",
                (nom, uuid.uuid4().hex, mid, quand, etat),
            ).fetchone()[0]
            c.execute("INSERT INTO indexation (document_id, statut, fin_le) VALUES (%s, %s, %s)", (did, statut, fin))
            ids.append(did)
    return ids


def matiere_id(dsn, nom):
    return lire(dsn, "SELECT id FROM matieres WHERE nom = %s", (nom,))[0][0]


def compter(dsn, jour, type_evenement, n, matiere=SENTINELLE, document=SENTINELLE):
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute(
            "INSERT INTO compteurs_agreges (jour_utc, type, matiere_id, document_id, n) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (jour_utc, type, matiere_id, document_id) DO UPDATE SET n = compteurs_agreges.n + EXCLUDED.n",
            (jour, type_evenement, matiere, document, n),
        )


def etat_compteurs(dsn):
    return lire(dsn, "SELECT jour_utc, type, matiere_id, document_id, n FROM compteurs_agreges ORDER BY 1, 2, 3, 4")


def lire_tableau(banc, entetes=None, **params):
    return banc.client.get(URL, headers=entetes if entetes is not None else banc.admin, params=params)


def statuts_de_la_liste(banc):
    """Nombre de lignes de `GET /admin/documents` par statut, toutes pages parcourues."""
    nb: dict[str, int] = {}
    curseur = None
    for _ in range(40):
        r = banc.client.get(URL_DOCUMENTS, headers=banc.admin, params={"cursor": curseur} if curseur else {})
        assert r.status_code == 200, r.text
        for item in r.json()["items"]:
            nb[item["statut"]] = nb.get(item["statut"], 0) + 1
        curseur = r.json()["next_cursor"]
        if curseur is None:
            return nb
    raise AssertionError("trop de pages")


def semer_jeu(banc):
    """3 indexés, 2 en cours, 1 en attente, 2 en échec, 1 en suppression (exclu)."""
    t = datetime(2026, 5, 1, 10, tzinfo=timezone.utc)
    docs = (
        [(f"Indexé {i}", "Réseaux", "termine", t + timedelta(hours=i), "actif", t + timedelta(hours=i, minutes=5)) for i in range(3)]
        + [(f"En cours {i}", "Réseaux", "en_cours", t + timedelta(days=1, hours=i), "actif") for i in range(2)]
        + [("En attente", "Systèmes", "en_attente", t + timedelta(days=2), "actif")]
        + [(f"Échec {i}", "Systèmes", "echec", t + timedelta(days=3, hours=i), "actif") for i in range(2)]
        + [("Supprimé", "Systèmes", "termine", t + timedelta(days=4), "suppression_en_cours")]
    )
    return semer_documents(banc.dsn, docs)


# --------------------------------------------------------------------------- documents


def test_documents_invariant_et_egalite_avec_la_liste_filtree_par_statut(banc):
    semer_jeu(banc)
    corps = lire_tableau(banc).json()
    d = corps["documents"]
    assert d == {"total": 8, "indexes": 3, "en_cours": 2, "en_attente": 1, "en_echec": 2}
    assert d["total"] == d["indexes"] + d["en_cours"] + d["en_attente"] + d["en_echec"]
    liste = statuts_de_la_liste(banc)
    assert (liste["termine"], liste["en_cours"], liste["en_attente"], liste["echec"]) == (
        d["indexes"], d["en_cours"], d["en_attente"], d["en_echec"]
    )


def test_service_vide_zeros_exacts_et_aucune_serie(banc):
    corps = lire_tableau(banc).json()
    assert set(corps) == {"documents", "etudiants", "sessions_creees", "questions", "serie_questions", "documents_recents"}
    assert corps["documents"] == {"total": 0, "indexes": 0, "en_cours": 0, "en_attente": 0, "en_echec": 0}
    assert corps["sessions_creees"] == 0 and corps["questions"] == {"total": 0, "sept_jours": 0, "trente_jours": 0}
    assert corps["serie_questions"] == [] and corps["documents_recents"] == []


def test_activite_recente_cinq_derniers_par_date_de_derniere_activite(banc):
    ids = semer_jeu(banc)
    recents = lire_tableau(banc).json()["documents_recents"]
    assert len(recents) == 5
    assert set(recents[0]) == {"id", "nom", "statut", "date"}
    assert [r["nom"] for r in recents] == ["Échec 1", "Échec 0", "En attente", "En cours 1", "En cours 0"]
    assert recents[0]["id"] == str(ids[7]) and recents[0]["statut"] == "echec"
    # La date de dernière activité tient compte de la fin d'indexation : un ancien Document terminé récemment remonte.
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("UPDATE indexation SET fin_le = '2026-06-01T00:00:00Z' WHERE document_id = %s", (ids[0],))
    assert lire_tableau(banc).json()["documents_recents"][0]["nom"] == "Indexé 0"
    dates = [datetime.fromisoformat(r["date"].replace("Z", "+00:00")) for r in lire_tableau(banc).json()["documents_recents"]]
    assert dates == sorted(dates, reverse=True)


# --------------------------------------------------------------------------- comptes


def test_etudiants_inscrits_et_desactives_sans_l_administrateur(banc):
    assert lire_tableau(banc).json()["etudiants"] == {"inscrits": 2, "desactives": 0}
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("UPDATE profils SET actif = false WHERE email = %s", (EMAIL_AUTRE,))
    assert lire_tableau(banc).json()["etudiants"] == {"inscrits": 2, "desactives": 1}


# --------------------------------------------------------------------------- compteurs d'usage


def test_sessions_et_questions_sommees_sur_les_compteurs_et_non_sur_les_messages(banc):
    """Contrat : « Questions » = somme des `question` de `compteurs_agreges`, sans aucun message ni aucune Session."""
    j = aujourdhui(banc.dsn)
    compter(banc.dsn, j, "question", 4)
    compter(banc.dsn, j - timedelta(days=6), "question", 3)
    compter(banc.dsn, j - timedelta(days=7), "question", 2)
    compter(banc.dsn, j - timedelta(days=29), "question", 5)
    compter(banc.dsn, j - timedelta(days=30), "question", 7)
    compter(banc.dsn, j - timedelta(days=100), "question", 11)
    compter(banc.dsn, j, "session_creee", 6)
    compter(banc.dsn, j - timedelta(days=200), "session_creee", 9)
    compter(banc.dsn, j, "erreur", 50)  # d'autres types ne comptent pas
    assert lire(banc.dsn, "SELECT count(*) FROM messages")[0][0] == 0 and lire(banc.dsn, "SELECT count(*) FROM sessions")[0][0] == 0
    corps = lire_tableau(banc).json()
    assert corps["questions"] == {"total": 32, "sept_jours": 7, "trente_jours": 14}
    assert corps["sessions_creees"] == 15


def test_sessions_creees_ne_diminue_jamais_quand_l_etudiant_supprime_ses_sessions(banc):
    sid = creer(banc)
    assert envoyer(banc, sid).status_code == 200
    avant = lire_tableau(banc).json()
    assert avant["sessions_creees"] == 1 and avant["questions"]["total"] == 1
    assert banc.client.delete(f"/api/v1/sessions/{sid}", headers=banc.etudiant).status_code in (200, 204)
    apres = lire_tableau(banc).json()
    assert apres["sessions_creees"] == 1 and apres["questions"]["total"] == 1


def test_serie_zeros_explicites_seulement_a_partir_du_premier_jour_comptabilise(banc):
    j = aujourdhui(banc.dsn)
    compter(banc.dsn, j - timedelta(days=3), "session_creee", 1)  # premier jour du service (autre type : compte aussi)
    compter(banc.dsn, j - timedelta(days=2), "question", 4)
    compter(banc.dsn, j, "question", 2)
    r = lire_tableau(banc, periode=30); assert r.status_code == 200, r.text
    serie = r.json()["serie_questions"]
    assert [(p["jour"], p["n"]) for p in serie] == [
        ((j - timedelta(days=3)).isoformat(), 0),
        ((j - timedelta(days=2)).isoformat(), 4),
        ((j - timedelta(days=1)).isoformat(), 0),
        (j.isoformat(), 2),
    ]  # aucun point avant le premier jour comptabilisé


def test_serie_de_7_et_30_jours_utc_aujourd_hui_compris(banc):
    j = aujourdhui(banc.dsn)
    compter(banc.dsn, j - timedelta(days=40), "question", 1)
    compter(banc.dsn, j - timedelta(days=7), "question", 8)
    compter(banc.dsn, j - timedelta(days=6), "question", 3)
    sept = lire_tableau(banc, periode=7).json()["serie_questions"]
    assert len(sept) == 7 and sept[0]["jour"] == (j - timedelta(days=6)).isoformat() and sept[-1]["jour"] == j.isoformat()
    assert sept[0]["n"] == 3 and sum(p["n"] for p in sept) == 3
    trente = lire_tableau(banc).json()["serie_questions"]  # 30 par défaut
    assert len(trente) == 30 and trente[0]["jour"] == (j - timedelta(days=29)).isoformat()
    assert sum(p["n"] for p in trente) == 11


@pytest.mark.parametrize("valeur", ["0", "1", "8", "15", "31", "-7", "abc", "7.5", ""])
def test_periode_invalide_422_sans_aucune_lecture(banc, valeur, monkeypatch):
    appels = []

    async def espion(*a, **k):
        appels.append(1)
        return {}

    monkeypatch.setattr(documents_service, "compter_par_statut", espion)
    r = lire_tableau(banc, periode=valeur)
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE"
    assert appels == []


# --------------------------------------------------------------------------- 503 entier, lecture seule, journaux, accès


def test_503_entier_si_une_lecture_depasse_cinq_secondes(banc, monkeypatch):
    async def lente(*a, **k):
        await asyncio.sleep(5)
        return {"termine": 0, "en_cours": 0, "en_attente": 0, "echec": 0}

    monkeypatch.setattr(admin_service, "DELAI_LECTURE_SECONDES", 0.3)
    monkeypatch.setattr(documents_service, "compter_par_statut", lente)
    r = lire_tableau(banc)
    assert r.status_code == 503 and r.json()["code"] == "SERVICE_INDISPONIBLE"
    assert set(r.json()) <= {"code", "message", "retry_after", "details", "request_id"} and "documents" not in r.json()
    assert r.headers.get("Retry-After") == "5"
    monkeypatch.undo()
    assert lire_tableau(banc).status_code == 200  # le pool n'est pas abîmé


def test_503_entier_si_une_lecture_echoue(banc, monkeypatch):
    async def casse(*a, **k):
        raise psycopg.OperationalError("secret@exemple.fr")

    monkeypatch.setattr(documents_service, "lister_activite_recente", casse)
    r = lire_tableau(banc)
    assert r.status_code == 503 and r.json()["code"] == "SERVICE_INDISPONIBLE" and "documents" not in r.json()
    assert "secret@exemple.fr" not in r.text


def test_aucune_ecriture_compteurs_inchanges_et_transaction_en_lecture_seule(banc):
    semer_jeu(banc)
    j = aujourdhui(banc.dsn)
    compter(banc.dsn, j, "question", 3)
    avant = (etat_compteurs(banc.dsn), lire(banc.dsn, "SELECT count(*) FROM compteurs_profil")[0][0])
    for _ in range(3):
        assert lire_tableau(banc).status_code == 200
    assert (etat_compteurs(banc.dsn), lire(banc.dsn, "SELECT count(*) FROM compteurs_profil")[0][0]) == avant

    async def ecrire(connexion):
        await connexion.execute("UPDATE compteurs_agreges SET n = n + 1")

    with pytest.raises(Exception) as exc:
        asyncio.run(_ecrire_dans_lecture_seule(banc, ecrire))
    assert exc.value.code == "SERVICE_INDISPONIBLE"
    assert etat_compteurs(banc.dsn) == avant[0]


async def _ecrire_dans_lecture_seule(banc, ecriture):
    from app.core.deps import creer_pool

    pool = creer_pool(banc.dsn_app)
    await pool.open()
    try:
        return await admin_service._lire_en_lecture_seule(pool, ecriture)
    finally:
        await pool.close()


def test_journaux_sans_email_ni_nom_de_document(banc, caplog):
    semer_jeu(banc)
    with caplog.at_level(logging.DEBUG):
        assert lire_tableau(banc).status_code == 200
    journaux = [r for r in caplog.records if r.name == "app.admin" and r.getMessage() == "tableau_de_bord"]
    assert len(journaux) == 1 and journaux[0].periode == 30
    tout = "\n".join(r.getMessage() + repr(r.__dict__) for r in caplog.records if r.name.startswith("app"))
    for interdit in (EMAIL_ETUDIANT, EMAIL_AUTRE, "exemple.fr", "Indexé", "Échec", "En cours", "En attente"):
        assert interdit not in tout


def test_un_etudiant_recoit_403_et_sans_jeton_401(banc):
    r = lire_tableau(banc, entetes=banc.etudiant)
    assert r.status_code == 403 and r.json()["code"] == "ACCES_REFUSE"
    r = lire_tableau(banc, entetes={})
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"


# --------------------------------------------------------------------------- confidentialité et schéma


def test_aucune_lecture_de_sessions_messages_ni_sources_par_la_route(banc, monkeypatch):
    sid = creer(banc)
    assert envoyer(banc, sid, contenu="Question canari sur le routage").status_code == 200
    vues: list[str] = []
    reel = psycopg.AsyncConnection.execute

    async def noter(self, requete, *args, **kwargs):
        vues.append(str(requete))
        return await reel(self, requete, *args, **kwargs)

    monkeypatch.setattr(psycopg.AsyncConnection, "execute", noter)
    r = lire_tableau(banc)
    assert r.status_code == 200
    controle = [v for v in vues if "ANY(" in v or "FROM" in v.upper()]
    assert controle  # des lectures ont bien eu lieu
    for v in vues:
        assert not re.search(r"\b(FROM|JOIN)\s+(sessions|messages|sources_citees|passages)\b", v), v
    assert "canari" not in r.text and sid not in r.text and "routage" not in r.text


def test_module_admin_n_importe_aucun_repository_d_un_autre_module_et_ne_lit_aucune_table_de_contenu():
    for fichier in MODULE_ADMIN.glob("*.py"):
        source = fichier.read_text(encoding="utf-8")
        for noeud in ast.walk(ast.parse(source)):
            if isinstance(noeud, ast.ImportFrom) and noeud.module:
                module = noeud.module
                assert not (module.startswith("app.modules.") and module.endswith(".repository") and module != "app.modules.admin"), (fichier, module)
                if module == "app.modules":
                    assert all(a.name != "repository" for a in noeud.names)
        for lecture in re.findall(r"(?:FROM|JOIN)\s+([a-z_]+)", source):
            assert lecture not in {"sessions", "messages", "sources_citees", "passages"}, (fichier, lecture)


def test_schema_openapi_sans_champ_de_contenu_ni_d_identite():
    schema = construire_schema()
    chemin = schema["paths"]["/api/v1/admin/tableau-de-bord"]["get"]
    assert {p["name"] for p in chemin["parameters"]} == {"periode"}
    composants = schema["components"]["schemas"]
    assert set(composants["TableauDeBord"]["properties"]) == {
        "documents", "etudiants", "sessions_creees", "questions", "serie_questions", "documents_recents"
    }
    assert set(composants["DocumentRecent"]["properties"]) == {"id", "nom", "statut", "date"}
    assert set(composants["PointJour"]["properties"]) == {"jour", "n"}
    interdits = {"email", "contenu", "titre", "resume", "evaluation", "session_id", "message_id", "profil_id", "question", "texte", "ip"}
    for nom in ("TableauDeBord", "CompteursDocuments", "CompteursEtudiants", "CompteursQuestions", "PointJour", "DocumentRecent"):
        assert not interdits & set(composants[nom]["properties"]), nom
