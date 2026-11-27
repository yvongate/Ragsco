"""Story 6.5 (backend) : statistiques d'usage agrégées (GET /api/v1/admin/statistiques).

Aucun appel réseau ; vraie base Postgres avec des compteurs CONSTRUITS. Les noms sont lus à l'affichage par `documents.service` ;
aucune lecture de `sessions`, `messages`, `sources_citees` ni `passages` ; aucun contenu dans la réponse ni dans les journaux.
"""

import asyncio
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from app.modules.admin import service as admin_service
from app.modules.documents import service as documents_service
from app.openapi_export import construire_schema
from tests.test_profil_auth import auth, base_migree, cle_ec, cle_rsa, construire, lire  # noqa: F401
from tests.test_roles import ADMIN, jeton_github  # noqa: F401
from tests.test_sessions_questions import EMAIL_AUTRE, EMAIL_ETUDIANT, banc, creer, envoyer, fabrique, profil_id  # noqa: F401
from tests.test_tableau_de_bord import (  # noqa: F401
    aujourdhui,
    compter,
    etat_compteurs,
    matiere_id,
    semer_documents,
)

URL = "/api/v1/admin/statistiques"
ANCIEN = datetime(2020, 1, 1, tzinfo=timezone.utc)


def stats(banc, entetes=None, **params):
    return banc.client.get(URL, headers=entetes if entetes is not None else banc.admin, params=params)


def ok(banc, **params):
    r = stats(banc, **params)
    assert r.status_code == 200, r.text
    return r.json()


def amorcer(banc, jours=5):
    """Premier jour comptabilisé du service il y a `jours` jours (de quoi dépasser `statistiques.min_jours`)."""
    compter(banc.dsn, aujourdhui(banc.dsn) - timedelta(days=jours), "session_creee", 1)


def doc(banc, nom, matiere="Réseaux", statut="termine", fin=ANCIEN, etat="actif"):
    return semer_documents(banc.dsn, [(nom, matiere, statut, ANCIEN, etat, fin)])[0]


# --------------------------------------------------------------------------- forme et classements


def test_forme_de_la_reponse_service_vide_donnees_insuffisantes(banc):
    corps = ok(banc)
    assert set(corps) == {
        "donnees_suffisantes", "matieres", "documents", "documents_jamais_cites", "serie_questions", "serie_erreurs", "totaux"
    }
    assert corps["donnees_suffisantes"] is False
    assert corps["matieres"] == corps["documents"] == corps["documents_jamais_cites"] == []
    assert corps["serie_questions"] == corps["serie_erreurs"] == []
    assert corps["totaux"] == {"questions": 0, "erreurs": 0}


def test_classement_des_matieres_noms_courants_plafond_de_10_et_ordre_stable(banc):
    amorcer(banc)
    j = aujourdhui(banc.dsn)
    noms = [f"Matière {i:02d}" for i in range(12)]
    semer_documents(banc.dsn, [(f"D{i}", n, "termine", ANCIEN, "actif", ANCIEN) for i, n in enumerate(noms)])
    ids = {n: matiere_id(banc.dsn, n) for n in noms}
    for i, n in enumerate(noms):
        compter(banc.dsn, j, "question_matiere", 100 - i, matiere=ids[n])
    # Égalité : départage par nom (sans accents ni casse) puis identifiant.
    compter(banc.dsn, j, "question_matiere", 1, matiere=ids["Matière 10"])
    compter(banc.dsn, j, "question_matiere", 1, matiere=ids["Matière 11"])
    r = ok(banc)["matieres"]
    assert len(r) == 10
    assert [m["nom"] for m in r] == noms[:10]
    assert [m["questions"] for m in r] == [100 - i for i in range(10)]
    assert set(r[0]) == {"matiere_id", "nom", "questions"} and r[0]["matiere_id"] == str(ids[noms[0]])


def test_egalite_departagee_par_nom_puis_identifiant(banc):
    amorcer(banc)
    j = aujourdhui(banc.dsn)
    semer_documents(banc.dsn, [("A", "Zèbre", "termine", ANCIEN, "actif", ANCIEN), ("B", "abeille", "termine", ANCIEN, "actif", ANCIEN), ("C", "Cygne", "termine", ANCIEN, "actif", ANCIEN)])
    for n in ("Zèbre", "abeille", "Cygne"):
        compter(banc.dsn, j, "question_matiere", 5, matiere=matiere_id(banc.dsn, n))
    assert [m["nom"] for m in ok(banc)["matieres"]] == ["abeille", "Cygne", "Zèbre"]
    # Même nombre ET même nom courant impossible (nom unique) : l'identifiant ne sert qu'en dernier recours, ordre déterministe.
    assert ok(banc)["matieres"] == ok(banc)["matieres"]


def test_matiere_renommee_apparait_sous_son_nom_courant(banc):
    amorcer(banc)
    doc(banc, "Cours", matiere="Ancien nom")
    mid = matiere_id(banc.dsn, "Ancien nom")
    compter(banc.dsn, aujourdhui(banc.dsn), "question_matiere", 4, matiere=mid)
    assert ok(banc)["matieres"][0]["nom"] == "Ancien nom"
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("UPDATE matieres SET nom = 'Nouveau nom' WHERE id = %s", (mid,))
    assert ok(banc)["matieres"] == [{"matiere_id": str(mid), "nom": "Nouveau nom", "questions": 4}]


def test_classement_des_documents_plafond_matiere_courante_et_document_supprime_exclu(banc):
    amorcer(banc)
    j = aujourdhui(banc.dsn)
    ids = [doc(banc, f"Cours {i:02d}", matiere="Réseaux" if i % 2 else "Systèmes") for i in range(12)]
    mat = {i: matiere_id(banc.dsn, "Réseaux" if i % 2 else "Systèmes") for i in range(12)}
    for i, d in enumerate(ids):
        compter(banc.dsn, j, "document_cite", 50 - i, matiere=mat[i], document=d)
    supprime = uuid.uuid4()  # Document supprimé : identifiant introuvable
    compter(banc.dsn, j, "document_cite", 999, matiere=mat[0], document=supprime)
    r = ok(banc)["documents"]
    assert len(r) == 10 and [d["nom"] for d in r] == [f"Cours {i:02d}" for i in range(10)]
    assert str(supprime) not in str(r) and r[0]["citations"] == 50
    assert set(r[0]) == {"document_id", "nom", "matiere", "citations"}
    assert r[0]["matiere"] == "Systèmes" and r[1]["matiere"] == "Réseaux"
    # Les citations du Document supprimé ne sont attribuées à aucun autre.
    assert sum(d["citations"] for d in r) == sum(50 - i for i in range(10))
    # Une Matière renommée change le nom affiché du Document.
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("UPDATE matieres SET nom = 'Autre' WHERE id = %s", (mat[0],))
    assert ok(banc)["documents"][0]["matiere"] == "Autre"


def test_document_en_suppression_exclu_du_classement(banc):
    amorcer(banc)
    d = doc(banc, "En cours de suppression", etat="suppression_en_cours")
    compter(banc.dsn, aujourdhui(banc.dsn), "document_cite", 9, matiere=matiere_id(banc.dsn, "Réseaux"), document=d)
    assert ok(banc)["documents"] == []


def test_sentinelles_exclues_des_classements(banc):
    amorcer(banc)
    j = aujourdhui(banc.dsn)
    d = doc(banc, "Réel")
    mid = matiere_id(banc.dsn, "Réseaux")
    compter(banc.dsn, j, "question_matiere", 3, matiere=mid)
    compter(banc.dsn, j, "document_cite", 2, matiere=mid, document=d)
    # Sentinelle de Document (cohérente avec le CHECK) : écartée ; sentinelle de Matière : n'existe que pour question/erreur.
    compter(banc.dsn, j, "document_cite", 40, matiere=mid)
    r = ok(banc)
    assert [m["questions"] for m in r["matieres"]] == [3] and [x["citations"] for x in r["documents"]] == [2]


# --------------------------------------------------------------------------- fenêtre, séries, totaux


def test_fenetre_de_7_et_30_jours_utc_jour_courant_inclus_a_minuit(banc):
    j = aujourdhui(banc.dsn)
    amorcer(banc, jours=60)
    d = doc(banc, "D")
    mid = matiere_id(banc.dsn, "Réseaux")
    for decalage, n in ((0, 1), (6, 2), (7, 4), (29, 8), (30, 16), (59, 32)):
        compter(banc.dsn, j - timedelta(days=decalage), "question", n)
        compter(banc.dsn, j - timedelta(days=decalage), "erreur", n)
        compter(banc.dsn, j - timedelta(days=decalage), "question_matiere", n, matiere=mid)
        compter(banc.dsn, j - timedelta(days=decalage), "document_cite", n, matiere=mid, document=d)
    sept, trente = ok(banc, periode=7), ok(banc, periode=30)
    assert sept["totaux"] == {"questions": 3, "erreurs": 3} and trente["totaux"] == {"questions": 15, "erreurs": 15}
    assert (sept["matieres"][0]["questions"], sept["documents"][0]["citations"]) == (3, 3)
    assert (trente["matieres"][0]["questions"], trente["documents"][0]["citations"]) == (15, 15)
    assert len(sept["serie_questions"]) == 7 and sept["serie_questions"][0]["jour"] == (j - timedelta(days=6)).isoformat()
    assert sept["serie_questions"][-1]["jour"] == j.isoformat()
    assert len(trente["serie_erreurs"]) == 30 and trente["serie_erreurs"][0]["jour"] == (j - timedelta(days=29)).isoformat()
    assert sum(p["n"] for p in trente["serie_questions"]) == trente["totaux"]["questions"]
    assert ok(banc) == trente  # 30 par défaut


@pytest.mark.parametrize("valeur", ["0", "1", "8", "31", "abc", "-30", ""])
def test_periode_invalide_422_sans_lecture(banc, valeur, monkeypatch):
    appels = []

    async def espion(*a, **k):
        appels.append(1)
        return {}

    monkeypatch.setattr(documents_service, "lire_noms_matieres", espion)
    r = stats(banc, periode=valeur)
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE" and appels == []


def test_zeros_explicites_seulement_a_partir_du_premier_jour_comptabilise(banc):
    j = aujourdhui(banc.dsn)
    compter(banc.dsn, j - timedelta(days=3), "session_creee", 1)
    compter(banc.dsn, j - timedelta(days=2), "erreur", 2)
    compter(banc.dsn, j, "question", 5)
    corps = ok(banc)
    attendu_jours = [(j - timedelta(days=3 - i)).isoformat() for i in range(4)]
    assert [p["jour"] for p in corps["serie_questions"]] == attendu_jours
    assert [p["n"] for p in corps["serie_questions"]] == [0, 0, 0, 5]
    assert [p["jour"] for p in corps["serie_erreurs"]] == attendu_jours
    assert [p["n"] for p in corps["serie_erreurs"]] == [0, 2, 0, 0]


def test_donnees_suffisantes_selon_statistiques_min_jours(banc, monkeypatch):
    j = aujourdhui(banc.dsn)
    compter(banc.dsn, j, "question", 5)  # un seul jour de données : en dessous du minimum de 2
    corps = ok(banc)
    assert corps["donnees_suffisantes"] is False
    assert corps["serie_questions"] == corps["serie_erreurs"] == corps["matieres"] == corps["documents"] == corps["documents_jamais_cites"] == []
    compter(banc.dsn, j - timedelta(days=1), "question", 1)  # deux jours de données
    corps = ok(banc)
    assert corps["donnees_suffisantes"] is True and len(corps["serie_questions"]) == 2
    assert banc.app.state.settings.statistiques_min_jours == 2


# --------------------------------------------------------------------------- documents jamais cités


def test_documents_jamais_cites_recent_exclu_cite_exclu_plafond_de_20(banc):
    j = aujourdhui(banc.dsn)
    amorcer(banc, jours=60)
    debut = datetime.combine(j - timedelta(days=29), datetime.min.time(), tzinfo=timezone.utc)
    avant = doc(banc, "Avant la période", fin=debut - timedelta(seconds=1))
    cite = doc(banc, "Cité", fin=debut - timedelta(days=5))
    recent = doc(banc, "Pendant la période", fin=debut)  # indexé à minuit pile : pendant la période
    en_echec = doc(banc, "En échec", statut="echec", fin=debut - timedelta(days=5))
    supprime = doc(banc, "Supprimé", fin=debut - timedelta(days=5), etat="suppression_en_cours")
    mid = matiere_id(banc.dsn, "Réseaux")
    compter(banc.dsn, j, "document_cite", 2, matiere=mid, document=cite)
    r = ok(banc, periode=30)["documents_jamais_cites"]
    assert r == [{"document_id": str(avant), "nom": "Avant la période", "matiere": "Réseaux"}]
    assert str(recent) not in str(r) and str(en_echec) not in str(r) and str(supprime) not in str(r)
    # Sur 7 jours : « Pendant la période » (indexé il y a 29 jours) est antérieur et n'est pas cité sur 7 jours ; « Cité » l'est.
    noms7 = {d["nom"] for d in ok(banc, periode=7)["documents_jamais_cites"]}
    assert {"Avant la période", "Pendant la période"} <= noms7 and "Cité" not in noms7
    # Plafond de 20.
    for i in range(25):
        doc(banc, f"Ancien {i:02d}", fin=debut - timedelta(days=9))
    assert len(ok(banc, periode=30)["documents_jamais_cites"]) == 20


def test_documents_jamais_cites_vide_sans_erreur_quand_tous_cites_ou_service_recent(banc):
    j = aujourdhui(banc.dsn)
    amorcer(banc)
    d = doc(banc, "Unique", fin=datetime.now(timezone.utc) - timedelta(hours=1))  # indexé pendant la période
    assert ok(banc)["documents_jamais_cites"] == []
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("UPDATE indexation SET fin_le = %s WHERE document_id = %s", (ANCIEN, d))
    compter(banc.dsn, j, "document_cite", 1, matiere=matiere_id(banc.dsn, "Réseaux"), document=d)
    assert ok(banc)["documents_jamais_cites"] == []


# --------------------------------------------------------------------------- 503, 403, aucune écriture, non-fuite


def test_503_entier_si_la_base_ou_documents_service_depasse_cinq_secondes_ou_echoue(banc, monkeypatch):
    amorcer(banc)

    async def lente(*a, **k):
        await asyncio.sleep(5)
        return {}

    monkeypatch.setattr(admin_service, "DELAI_LECTURE_SECONDES", 0.3)
    monkeypatch.setattr(documents_service, "lire_noms_matieres", lente)
    r = stats(banc)
    assert r.status_code == 503 and r.json()["code"] == "SERVICE_INDISPONIBLE" and "matieres" not in r.json()
    monkeypatch.undo()

    async def casse(*a, **k):
        raise psycopg.OperationalError("secret@exemple.fr")

    monkeypatch.setattr(documents_service, "lister_termines_avant", casse)
    r = stats(banc)
    assert r.status_code == 503 and r.json()["code"] == "SERVICE_INDISPONIBLE" and "secret@exemple.fr" not in r.text
    monkeypatch.undo()
    assert stats(banc).status_code == 200


def test_un_etudiant_recoit_403_et_sans_jeton_401(banc):
    r = stats(banc, entetes=banc.etudiant)
    assert r.status_code == 403 and r.json()["code"] == "ACCES_REFUSE"
    r = stats(banc, entetes={})
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"


def test_aucune_ecriture_et_aucune_lecture_de_contenu(banc, monkeypatch):
    amorcer(banc)
    doc(banc, "D")
    compter(banc.dsn, aujourdhui(banc.dsn), "question", 3)
    avant = etat_compteurs(banc.dsn)
    vues: list[str] = []
    reel = psycopg.AsyncConnection.execute

    async def noter(self, requete, *args, **kwargs):
        vues.append(str(requete))
        return await reel(self, requete, *args, **kwargs)

    monkeypatch.setattr(psycopg.AsyncConnection, "execute", noter)
    assert stats(banc).status_code == 200
    assert any("compteurs_agreges" in v for v in vues)
    for v in vues:
        assert not re.search(r"\b(FROM|JOIN)\s+(sessions|messages|sources_citees|passages)\b", v), v
        assert not re.match(r"\s*(INSERT|UPDATE|DELETE)\b", v), v
    assert etat_compteurs(banc.dsn) == avant


def test_non_fuite_ni_email_ni_texte_de_message_ni_identifiant_d_etudiant(banc, caplog):
    canari = "Question canari sur le routage OSPF"
    sid = creer(banc)
    assert envoyer(banc, sid, contenu=canari).status_code == 200
    amorcer(banc)
    d = doc(banc, "Cours de réseaux")
    compter(banc.dsn, aujourdhui(banc.dsn), "document_cite", 1, matiere=matiere_id(banc.dsn, "Réseaux"), document=d)
    with caplog.at_level(logging.DEBUG):
        r = stats(banc)
    assert r.status_code == 200
    pid = str(profil_id(banc.dsn, EMAIL_ETUDIANT))
    for interdit in (canari, "canari", "routage", "OSPF", EMAIL_ETUDIANT, EMAIL_AUTRE, "exemple.fr", sid, pid):
        assert interdit not in r.text
    tout = "\n".join(x.getMessage() + repr(x.__dict__) for x in caplog.records if x.name.startswith("app"))
    for interdit in (canari, "routage", EMAIL_ETUDIANT, EMAIL_AUTRE, "exemple.fr", "Cours de réseaux", sid, pid):
        assert interdit not in tout
    journaux = [x for x in caplog.records if x.name == "app.admin" and x.getMessage() == "statistiques"]
    assert len(journaux) == 1 and journaux[0].periode == 30


def test_schema_openapi_sans_champ_de_contenu_ni_d_identite():
    schema = construire_schema()
    chemin = schema["paths"]["/api/v1/admin/statistiques"]["get"]
    assert {p["name"] for p in chemin["parameters"]} == {"periode"}
    composants = schema["components"]["schemas"]
    assert set(composants["Statistiques"]["properties"]) == {
        "donnees_suffisantes", "matieres", "documents", "documents_jamais_cites", "serie_questions", "serie_erreurs", "totaux"
    }
    assert set(composants["MatiereInterrogee"]["properties"]) == {"matiere_id", "nom", "questions"}
    assert set(composants["DocumentCite"]["properties"]) == {"document_id", "nom", "matiere", "citations"}
    assert set(composants["DocumentJamaisCite"]["properties"]) == {"document_id", "nom", "matiere"}
    assert set(composants["TotauxStatistiques"]["properties"]) == {"questions", "erreurs"}
    interdits = {"email", "contenu", "titre", "resume", "evaluation", "session_id", "message_id", "profil_id", "question", "texte", "ip"}
    for nom in ("Statistiques", "MatiereInterrogee", "DocumentCite", "DocumentJamaisCite", "TotauxStatistiques"):
        assert not interdits & set(composants[nom]["properties"]), nom
