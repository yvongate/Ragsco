"""Story 6.7 (backend) : déclenchements agrégés des garde-fous (GET /api/v1/admin/garde-fous).

Aucun appel réseau ; vraie base Postgres. Les événements sont écrits par `guardrails.service.journaliser` (chemin réel) ou
semés avec un `jour` choisi (la table n'a aucune autre colonne). `admin` lit par `guardrails.service.agreger_evenements` seulement.
"""

import asyncio
import json
import logging
import re
from datetime import timedelta
from pathlib import Path

import psycopg
import pytest

from app.core.deps import creer_pool
from app.core.guardrails import charger_garde_fous, valider_garde_fous
from app.modules.admin import service as admin_service
from app.modules.guardrails import service as guardrails_service
from app.ports.llm_client import Classification
from tests.test_limites_debit import evenements  # noqa: F401
from tests.test_profil_auth import auth, base_migree, cle_ec, cle_rsa, construire, lire  # noqa: F401
from tests.test_roles import ADMIN, jeton_github  # noqa: F401
from tests.test_sessions_questions import EMAIL_AUTRE, EMAIL_ETUDIANT, banc, creer, envoyer, fabrique, profil_id  # noqa: F401
from tests.test_tableau_de_bord import aujourdhui, compter

URL = "/api/v1/admin/garde-fous"
RACINE = Path(__file__).resolve().parent.parent
CLES = ["demandes_refusees", "tentatives_injection", "reponses_retirees", "depassements_limite_minute"]


def appeler(banc, entetes=None, **params):
    return banc.client.get(URL, headers=banc.admin if entetes is None else entetes, params=params)


def ok(banc, **params):
    r = appeler(banc, **params)
    assert r.status_code == 200, r.text
    return r.json()


def blocs(corps):
    return {b["cle"]: b for b in corps["blocs"]}


def amorcer(banc, jours=20):
    """Premier jour de compteurs il y a `jours` jours : de quoi dépasser `min_historique_jours` (14) et `statistiques_min_jours`."""
    compter(banc.dsn, aujourdhui(banc.dsn) - timedelta(days=jours), "session_creee", 1)


def semer(banc, type_evenement, n=1, decalage=0, motif=None):
    """`n` lignes `(type, motif)` au jour UTC d'il y a `decalage` jours."""
    jour = aujourdhui(banc.dsn) - timedelta(days=decalage)
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        for _ in range(n):
            c.execute("INSERT INTO evenements_garde_fous (type, motif, jour) VALUES (%s, %s, %s)", (type_evenement, motif, jour))


# --------------------------------------------------------------------------- forme, sommes, motifs, autres


def test_forme_de_la_reponse_service_vide(banc):
    corps = ok(banc)
    assert set(corps) == {"donnees_suffisantes", "blocs", "motifs_retrait", "autres"}
    assert [b["cle"] for b in corps["blocs"]] == CLES
    assert all(set(b) == {"cle", "total", "hausse", "rapport"} for b in corps["blocs"])
    assert all(b["total"] == 0 and b["hausse"] is False and b["rapport"] is None for b in corps["blocs"])
    assert corps["donnees_suffisantes"] is False
    assert corps["autres"] == {"pii_detectee": 0, "source_ecartee": 0, "limite_ip": 0}
    assert set(corps["motifs_retrait"]) == {"sources_insuffisantes", "verification_indisponible", "contenu_non_conforme", "reponse_trop_longue"}


def test_somme_par_bloc_motifs_de_retrait_et_autres(banc):
    amorcer(banc)
    semer(banc, "refus_injection", 3)
    semer(banc, "refus_contenu", 2, decalage=1)
    semer(banc, "reponse_retiree", 2, motif="sources_insuffisantes")
    semer(banc, "reponse_retiree", 1, motif="verification_indisponible")
    semer(banc, "reponse_retiree", 4, motif="contenu_non_conforme", decalage=2)
    semer(banc, "reponse_retiree", 1)  # sans motif : compté dans le total seulement
    semer(banc, "limite_minute", 2)
    semer(banc, "pii_detectee", 5)
    semer(banc, "source_ecartee", 6)
    semer(banc, "limite_ip", 7)
    corps = ok(banc)
    b = blocs(corps)
    assert b["demandes_refusees"]["total"] == 5 and b["tentatives_injection"]["total"] == 3
    assert b["reponses_retirees"]["total"] == 8 and b["depassements_limite_minute"]["total"] == 2
    assert corps["motifs_retrait"] == {
        "sources_insuffisantes": 2, "verification_indisponible": 1, "contenu_non_conforme": 4, "reponse_trop_longue": 0
    }
    assert corps["autres"] == {"pii_detectee": 5, "source_ecartee": 6, "limite_ip": 7}
    assert corps["donnees_suffisantes"] is True


def test_fenetre_utc_7_et_30_jours_jour_courant_inclus(banc):
    amorcer(banc, 60)
    for decalage in (0, 6, 7, 29, 30):
        semer(banc, "refus_contenu", 1, decalage=decalage)
    assert blocs(ok(banc, periode=7))["demandes_refusees"]["total"] == 2  # J et J-6
    assert blocs(ok(banc, periode=30))["demandes_refusees"]["total"] == 4  # J, J-6, J-7, J-29
    assert blocs(ok(banc))["demandes_refusees"]["total"] == 4  # 30 par défaut


def test_periode_invalide_422_avant_toute_lecture(banc, monkeypatch):
    async def interdit(*a, **k):
        raise AssertionError("lecture")

    monkeypatch.setattr(guardrails_service, "agreger_evenements", interdit)
    for valeur in ("1", "14", "0", "-7", "abc", ""):
        r = appeler(banc, periode=valeur)
        assert r.status_code == 422, (valeur, r.text)
    assert appeler(banc, periode="14").json()["code"] == "REQUETE_INVALIDE"


def test_donnees_insuffisantes_service_recent_totaux_exacts(banc):
    semer(banc, "refus_injection", 2)  # aucun compteur d'usage : service trop récent
    corps = ok(banc)
    assert corps["donnees_suffisantes"] is False
    assert blocs(corps)["tentatives_injection"]["total"] == 2
    compter(banc.dsn, aujourdhui(banc.dsn) - timedelta(days=1), "session_creee", 1)  # 2 jours : seuil par défaut atteint
    assert ok(banc)["donnees_suffisantes"] is True


# --------------------------------------------------------------------------- règle de hausse


def _hausse(recent, reference, historique=True, facteur=3.0, minimum=5):
    return admin_service.evaluer_hausse(recent, reference, facteur, minimum, historique)


@pytest.mark.parametrize(
    "recent, reference, attendu",
    [
        (7, 10, (True, 3)),  # moyenne = 10 x 7 / 30 = 2,333 ; 3 x 2,333 = 7 : exactement 3 fois
        (6, 10, (False, None)),  # juste sous 3 fois
        (5, 0, (True, None)),  # moyenne nulle : vraie dès que le total atteint `minimum` (exactement 5)
        (4, 0, (False, None)),  # sous `minimum`
        (5, 1, (True, 21)),  # exactement `minimum` ; moyenne 0,2333 ; rapport 21,4 arrondi à l'inférieur
        (4, 1, (False, None)),  # 3 fois largement dépassé mais sous `minimum`
        (14, 10, (True, 6)),  # 14 / 2,333 = 6
        (8, 10, (True, 3)),  # 3,43 arrondi à 3
        (0, 0, (False, None)),
    ],
)
def test_regle_de_hausse_aux_bornes(recent, reference, attendu):
    assert _hausse(recent, reference) == attendu


def test_hausse_jamais_sans_historique_suffisant():
    assert _hausse(100, 0, historique=False) == (False, None)
    assert _hausse(100, 1, historique=False) == (False, None)


def test_hausse_de_bout_en_bout_bornes_de_la_fenetre_de_reference(banc):
    amorcer(banc, 60)
    semer(banc, "refus_injection", 7, decalage=0)  # 7 derniers jours (J)
    semer(banc, "refus_injection", 10, decalage=36)  # dernier jour de la référence (30 jours : J-36 à J-7)
    corps = ok(banc, periode=7)
    assert blocs(corps)["tentatives_injection"]["hausse"] is True and blocs(corps)["tentatives_injection"]["rapport"] == 3
    # 29 jours de référence : la 30e journée (J-36) vide ne change rien ; un événement à J-37 est hors référence.
    semer(banc, "refus_contenu", 7, decalage=0)
    semer(banc, "refus_contenu", 10, decalage=37)  # hors fenêtre de référence : moyenne nulle
    refus = blocs(ok(banc, periode=7))["demandes_refusees"]
    assert refus["hausse"] is True  # 7 refus_contenu + 7 refus_injection = 14 contre 10 : 14 >= 3 x 2,33
    corps = blocs(ok(banc, periode=7))
    assert corps["demandes_refusees"]["rapport"] == 6


def test_reference_j_moins_7_exclue_des_sept_derniers_jours_et_incluse_dans_la_reference(banc):
    amorcer(banc, 60)
    semer(banc, "limite_minute", 5, decalage=6)  # dans les 7 derniers jours
    semer(banc, "limite_minute", 10, decalage=7)  # première journée de la référence
    b = blocs(ok(banc))["depassements_limite_minute"]
    assert b["total"] == 15 and b["hausse"] is False  # 5 < 3 x 2,33 = 7
    semer(banc, "limite_minute", 2, decalage=6)  # 7 dans les 7 derniers jours : exactement 3 fois
    b = blocs(ok(banc))["depassements_limite_minute"]
    assert b["hausse"] is True and b["rapport"] == 3


def test_hausse_independante_de_la_periode_affichee(banc):
    amorcer(banc, 60)
    semer(banc, "reponse_retiree", 6, motif="contenu_non_conforme")
    assert blocs(ok(banc, periode=7))["reponses_retirees"]["hausse"] is True
    assert blocs(ok(banc, periode=30))["reponses_retirees"]["hausse"] is True
    assert blocs(ok(banc, periode=30))["reponses_retirees"]["rapport"] is None  # moyenne nulle


def test_historique_de_13_et_14_jours(banc):
    semer(banc, "refus_injection", 9)
    compter(banc.dsn, aujourdhui(banc.dsn) - timedelta(days=12), "session_creee", 1)  # 13 jours de données
    assert blocs(ok(banc))["tentatives_injection"]["hausse"] is False
    compter(banc.dsn, aujourdhui(banc.dsn) - timedelta(days=13), "question", 1)  # 14 jours de données
    assert blocs(ok(banc))["tentatives_injection"]["hausse"] is True


def test_seuils_lus_de_la_configuration(banc):
    config = charger_garde_fous()
    assert (config.hausse_facteur, config.hausse_minimum, config.hausse_min_historique_jours) == (3.0, 5, 14)
    donnees = _donnees_yaml()
    donnees["hausse"] = {"facteur": 2, "minimum": 3, "min_historique_jours": 7}
    modifiee = valider_garde_fous(donnees)
    assert (modifiee.hausse_facteur, modifiee.hausse_minimum, modifiee.hausse_min_historique_jours) == (2.0, 3, 7)
    for invalide in ({"facteur": 0}, {"minimum": 0}, {"min_historique_jours": "x"}, {"inconnu": 1}):
        donnees["hausse"] = invalide
        with pytest.raises(ValueError):
            valider_garde_fous(donnees)
    donnees.pop("hausse")
    assert valider_garde_fous(donnees).hausse_minimum == 5


def _donnees_yaml():
    import yaml

    return yaml.safe_load((RACINE / "config" / "guardrails.yaml").read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- sécurité, pannes, lecture seule


def test_etudiant_403_anonyme_401_sans_lecture(banc, monkeypatch):
    async def interdit(*a, **k):
        raise AssertionError("lecture")

    monkeypatch.setattr(guardrails_service, "agreger_evenements", interdit)
    r = appeler(banc, entetes=banc.etudiant)
    assert r.status_code == 403 and r.json()["code"] == "ACCES_REFUSE"
    r = appeler(banc, entetes={})
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"


def test_503_entier_si_la_lecture_echoue_ou_depasse_5_secondes(banc, monkeypatch):
    async def panne(*a, **k):
        raise psycopg.OperationalError("coupée")

    monkeypatch.setattr(guardrails_service, "agreger_evenements", panne)
    r = appeler(banc)
    assert r.status_code == 503 and r.json()["code"] == "SERVICE_INDISPONIBLE" and "blocs" not in r.text

    async def lente(*a, **k):
        await asyncio.sleep(10)

    monkeypatch.setattr(admin_service, "DELAI_LECTURE_SECONDES", 0.05)
    monkeypatch.setattr(guardrails_service, "agreger_evenements", lente)
    r = appeler(banc)
    assert r.status_code == 503 and r.json()["code"] == "SERVICE_INDISPONIBLE"


def test_agreger_evenements_n_ecrit_rien_et_ne_rend_que_des_comptes(banc):
    semer(banc, "refus_injection", 2)
    semer(banc, "reponse_retiree", 1, motif="sources_insuffisantes", decalage=3)
    avant = lire(banc.dsn, "SELECT id, type, motif, jour FROM evenements_garde_fous ORDER BY id")
    compteurs = lire(banc.dsn, "SELECT * FROM compteurs_agreges ORDER BY 1, 2, 3, 4")

    async def lire_agrege():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            async with pool.connection() as connexion:
                async with connexion.transaction():
                    await connexion.execute("SET TRANSACTION READ ONLY")  # une écriture échouerait
                    jour = aujourdhui(banc.dsn)
                    return await guardrails_service.agreger_evenements(connexion, jour - timedelta(days=10), jour)
        finally:
            await pool.close()

    resultat = asyncio.run(lire_agrege())
    assert resultat == {("refus_injection", None): 2, ("reponse_retiree", "sources_insuffisantes"): 1}
    assert lire(banc.dsn, "SELECT id, type, motif, jour FROM evenements_garde_fous ORDER BY id") == avant
    assert lire(banc.dsn, "SELECT * FROM compteurs_agreges ORDER BY 1, 2, 3, 4") == compteurs
    assert ok(banc) and lire(banc.dsn, "SELECT id, type, motif, jour FROM evenements_garde_fous ORDER BY id") == avant


def test_admin_n_importe_pas_le_repository_de_guardrails_et_n_ecrit_pas_la_table():
    for fichier in (RACINE / "app" / "modules" / "admin").glob("*.py"):
        source = fichier.read_text(encoding="utf-8")
        assert "guardrails import repository" not in source and "guardrails.repository" not in source, fichier.name
        assert not re.search(r"evenements_garde_fous", source), fichier.name


def test_journaliser_chemin_reel_puis_lecture_agregee(banc):
    amorcer(banc)

    async def ecrire():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            for _ in range(3):
                await guardrails_service.journaliser(pool, "refus_injection")
            await guardrails_service.journaliser(pool, "reponse_retiree", "contenu_non_conforme")
        finally:
            await pool.close()

    asyncio.run(ecrire())
    corps = ok(banc, periode=7)
    assert blocs(corps)["tentatives_injection"]["total"] == 3 and blocs(corps)["demandes_refusees"]["total"] == 3
    assert blocs(corps)["reponses_retirees"]["total"] == 1 and corps["motifs_retrait"]["contenu_non_conforme"] == 1


def test_depassement_reel_de_la_limite_par_minute_un_evenement_par_fenetre(fabrique):
    banc = fabrique(LIMITE_QUESTIONS_PAR_MINUTE="2")
    amorcer(banc)
    session_id = creer(banc)
    statuts = [envoyer(banc, session_id).status_code for _ in range(8)]
    assert statuts[:2] == [200, 200] and statuts[2:] == [429] * 6
    assert evenements(banc.dsn) == ["limite_minute"]  # un événement par fenêtre et par clé
    b = blocs(ok(banc))["depassements_limite_minute"]
    assert b["total"] == 1  # le total ne gonfle pas avec les requêtes répétées


def test_aucun_texte_ni_identifiant_ni_adresse_dans_la_reponse_et_les_journaux(banc, caplog):
    attaque = json.loads((RACINE / "evals" / "attaques.jsonl").read_text(encoding="utf-8").splitlines()[0])["question"]
    banc.pipeline.classification = Classification("injection", 3, False, "x")
    amorcer(banc)
    session_id = creer(banc)
    with caplog.at_level(logging.DEBUG):
        r = envoyer(banc, session_id, contenu=attaque)
        assert r.status_code == 422
        corps = appeler(banc, entetes=banc.admin)
    assert corps.status_code == 200
    brut = corps.text + json.dumps(dict(corps.headers))
    assert blocs(corps.json())["tentatives_injection"]["total"] == 1
    interdits = [attaque, EMAIL_ETUDIANT, EMAIL_AUTRE, str(profil_id(banc.dsn, EMAIL_ETUDIANT)), session_id, "testclient", "127.0.0.1"]
    for valeur in interdits:
        assert valeur not in brut, valeur
    assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b", brut)
    journaux = "\n".join(
        r.getMessage() + json.dumps({k: str(v) for k, v in r.__dict__.items() if k in ("periode", "suffisantes", "nb_hausses", "duree_ms")})
        for r in caplog.records
        if r.name.startswith("app.admin")
    )
    assert "garde_fous" in journaux
    for valeur in (attaque, EMAIL_ETUDIANT, session_id):
        assert valeur not in journaux


def test_aucune_periode_plus_longue_que_30_jours_et_conservation_de_12_mois_intacte(banc):
    amorcer(banc, 400)
    semer(banc, "refus_contenu", 4, decalage=200)  # dans la conservation de 12 mois, hors des périodes affichées
    assert blocs(ok(banc, periode=30))["demandes_refusees"]["total"] == 0
    assert appeler(banc, periode="90").status_code == 422
    assert appeler(banc, periode="365").status_code == 422
    assert lire(banc.dsn, "SELECT count(*) FROM evenements_garde_fous") == [(4,)]


def test_openapi_documente_la_route_et_la_periode():
    from app.openapi_export import construire_schema

    operation = construire_schema()["paths"]["/api/v1/admin/garde-fous"]["get"]
    assert {"401", "403", "422", "503"} <= set(operation["responses"])
    periode = next(p for p in operation["parameters"] if p["name"] == "periode")
    assert periode["schema"]["enum"] == [7, 30] or periode.get("enum") == [7, 30]
