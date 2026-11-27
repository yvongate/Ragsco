"""Story 4.9 : suite d'isolation complète des sessions (T14, AR-67 (1)).

Lancement : `docker compose run --rm -T backend pytest -q -m isolation` (voir `tests/README.md`). Deux Étudiants (A, B) et un
Administrateur ; chaque route de `/api/v1/sessions` et `/api/v1/me/sessions` figure dans `ROUTES` (le test de couverture
parcourt `docs/api/openapi.json` : une route ajoutée sans cas d'isolation fait échouer la suite).
"""

import ast
import asyncio
import datetime
import inspect
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import psycopg
import pytest

from app.core.deps import creer_pool
from app.modules.sessions import repository, service
from app.modules.sessions import service as sessions_service
from app.openapi_export import construire_schema
from app.ports.session_auth import EtatSession
from tests.test_profil_auth import auth, base_migree, claims, cle_ec, cle_rsa, construire, lire  # noqa: F401
from tests.test_recherche_generation import fabrique_reelle  # noqa: F401
from tests.test_roles import ADMIN, jeton_github
from tests.test_sessions_liste import avec_question, minute  # noqa: F401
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
from tests.test_sessions_suppression import autres_tables, comptes, etat_de, peupler, sans_request_id, source_de

pytestmark = pytest.mark.isolation

RACINE = Path(__file__).resolve().parent.parent
HISTORIQUE = "/api/v1/me/sessions"
CANARI_A = "canari-isolation-A-7f3k"
CANARI_B = "canari-isolation-B-q9x2"
INCONNU = "00000000-0000-4000-8000-00000000dead"


# --------------------------------------------------------------------------- tableau des cas


@dataclass(frozen=True)
class Route:
    nom: str
    methode: str
    chemin: str  # gabarit OpenAPI
    code: str  # code d'erreur 404 attendu pour une session, un message ou une source d'autrui, inconnu, mal formé
    corps: str | None = None  # None : aucun corps ; "envoi" | "renvoi" | "evaluation" | "titre"
    params: str | None = None  # "avant" : curseur de page valide pour la session visée


ROUTES = [
    Route("lire_messages", "get", "/api/v1/sessions/{session_id}/messages", "SESSION_INTROUVABLE"),
    Route("lire_messages_avant", "get", "/api/v1/sessions/{session_id}/messages", "SESSION_INTROUVABLE", params="avant"),
    Route("envoyer_question", "post", "/api/v1/sessions/{session_id}/messages", "SESSION_INTROUVABLE", corps="envoi"),
    Route("renvoyer_question", "post", "/api/v1/sessions/{session_id}/messages", "SESSION_INTROUVABLE", corps="renvoi"),
    Route("regenerer", "post", "/api/v1/sessions/{session_id}/messages/{message_id}/regenerate", "SESSION_INTROUVABLE"),
    Route("evaluer", "put", "/api/v1/sessions/{session_id}/messages/{message_id}/evaluation", "SESSION_INTROUVABLE", corps="evaluation"),
    Route("image", "get", "/api/v1/sessions/{session_id}/sources/{source_id}/image", "IMAGE_INTROUVABLE"),
    Route("renommer", "patch", "/api/v1/sessions/{session_id}", "SESSION_INTROUVABLE", corps="titre"),
    Route("supprimer", "delete", "/api/v1/sessions/{session_id}", "SESSION_INTROUVABLE"),
]
# Routes sans identifiant d'autrui : la portée est celle du jeton (testées à part).
ROUTES_DU_PROPRIETAIRE = [
    ("post", "/api/v1/sessions"),
    ("get", "/api/v1/sessions"),
    ("delete", "/api/v1/me/sessions"),
]
VARIANTES = ("d_autrui", "inconnu", "mal_forme")
CAS = [(r.nom, v) for r in ROUTES for v in VARIANTES]
NOMBRE_DE_CAS_ATTENDU = 27  # 9 routes x 3 variantes : un cas supprimé ou désactivé fait échouer `test_controle_final`
CHEMINS_COUVERTS = {(r.methode, r.chemin) for r in ROUTES} | set(ROUTES_DU_PROPRIETAIRE)


def routes_de_sessions(schema):
    return {
        (methode, chemin)
        for chemin, operations in schema["paths"].items()
        if chemin.startswith(("/api/v1/sessions", "/api/v1/me/sessions"))
        for methode in operations
    }


def test_couverture_toute_route_de_sessions_a_un_cas(  # noqa: D103
):
    routes = routes_de_sessions(construire_schema())
    assert routes, "aucune route de sessions trouvée dans le schéma OpenAPI"
    assert routes <= CHEMINS_COUVERTS, f"routes sans cas d'isolation : {sorted(routes - CHEMINS_COUVERTS)}"
    assert CHEMINS_COUVERTS <= routes, f"cas sans route : {sorted(CHEMINS_COUVERTS - routes)}"
    minimum = {
        ("post", "/api/v1/sessions"),
        ("get", "/api/v1/sessions"),
        ("get", "/api/v1/sessions/{session_id}/messages"),
        ("post", "/api/v1/sessions/{session_id}/messages"),
        ("post", "/api/v1/sessions/{session_id}/messages/{message_id}/regenerate"),
        ("put", "/api/v1/sessions/{session_id}/messages/{message_id}/evaluation"),
        ("get", "/api/v1/sessions/{session_id}/sources/{source_id}/image"),
        ("patch", "/api/v1/sessions/{session_id}"),
        ("delete", "/api/v1/sessions/{session_id}"),
        ("delete", "/api/v1/me/sessions"),
    }
    assert minimum <= CHEMINS_COUVERTS and minimum <= routes


# --------------------------------------------------------------------------- données canaris


def source_web(dsn, message_id):
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute(
            "INSERT INTO sources_citees (message_id, ordre, type, titre, url, domaine) "
            "VALUES (%s, 6, 'web', %s, 'https://exemple.fr/x', 'exemple.fr')",
            (message_id, f"Page web {CANARI_B}"),
        )


@pytest.fixture
def monde(banc):
    """A (deux sessions), B (une session) : messages de tous statuts, Sources de cours et web, évaluation, résumé, canari."""
    ids = {}
    for nom, entetes, canari in (("a1", banc.etudiant, CANARI_A), ("a2", banc.etudiant, CANARI_A + "-2"), ("b", banc.autre, CANARI_B)):
        sid = avec_question(banc, minute(1 if nom == "b" else 2), f"Titre {canari}", entetes=entetes)
        donnees = peupler(banc.dsn, sid, canari)
        with psycopg.connect(banc.dsn, autocommit=True) as c:
            c.execute("UPDATE messages SET evaluation = 'positive' WHERE id = %s", (donnees["ok"],))
        if nom == "b":
            source_web(banc.dsn, donnees["ok"])
        ids[nom] = {"s": sid, "m": str(donnees["ok"]), "q": str(donnees["question"]), "src": str(source_de(banc.dsn, sid))}
    # Une question de B porte un client_message_id connu (renvoi).
    ids["b"]["cmid"] = str(lire(banc.dsn, "SELECT client_message_id FROM messages WHERE id = %s", (ids["b"]["q"],))[0][0])
    return ids


def etat_complet_de_b(dsn, ids):
    return etat_de(dsn, ids["b"]["s"])


def empreinte_generale(dsn):
    return comptes(dsn), autres_tables(dsn)


def corps_attendu(r, route):
    return r.json()["code"] == route.code


# --------------------------------------------------------------------------- matrice : A contre B, inconnu, mal formé


def construire_appel(route, variante, ids, banc):
    """Identifiants visés par A selon la variante : ceux de B, des identifiants inexistants ou des identifiants mal formés."""
    if variante == "d_autrui":
        s, m, src = ids["b"]["s"], ids["b"]["m"], ids["b"]["src"]
    elif variante == "inconnu":
        s, m, src = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    else:
        s, m, src = "pas-un-uuid", "123", "x" * 120
    chemin = route.chemin.format(session_id=s, message_id=m, source_id=src)
    kwargs = {}
    if route.params == "avant":
        try:
            ident = uuid.UUID(s)
        except ValueError:
            ident = uuid.uuid4()
        kwargs["params"] = {
            "avant": service.encoder_curseur_messages(ident, (datetime.datetime.now(datetime.timezone.utc), 1, uuid.uuid4()))
        }
    if route.corps == "envoi":
        kwargs["json"] = {"client_message_id": str(uuid.uuid4()), "contenu": f"Question {CANARI_A}"}
    elif route.corps == "renvoi":
        kwargs["json"] = {
            "client_message_id": ids["b"]["cmid"] if variante == "d_autrui" else str(uuid.uuid4()),
            "contenu": f"Question {CANARI_A}",
        }
    elif route.corps == "evaluation":
        kwargs["json"] = {"evaluation": "negative"}
    elif route.corps == "titre":
        kwargs["json"] = {"titre": f"Piraté {CANARI_A}"}
    return banc.client.request(route.methode.upper(), chemin, headers=banc.etudiant, **kwargs)


EN_TETES_VARIABLES = {"x-request-id", "date", "content-length"}


def en_tetes_stables(reponse):
    return {k.lower(): v for k, v in reponse.headers.items() if k.lower() not in EN_TETES_VARIABLES}


@pytest.mark.parametrize("nom, variante", CAS, ids=[f"{n}-{v}" for n, v in CAS])
def test_cas_isolation(banc, monde, nom, variante):
    """A appelle la route avec les identifiants de B, inconnus ou mal formés : même 404, même corps, mêmes en-têtes, et
    l'état de B est strictement inchangé."""
    route = next(r for r in ROUTES if r.nom == nom)
    avant_b, avant_global = etat_complet_de_b(banc.dsn, monde), empreinte_generale(banc.dsn)
    reponse = construire_appel(route, variante, monde, banc)
    reference = construire_appel(route, "inconnu", monde, banc)

    assert reponse.status_code == 404, reponse.text
    corps = sans_request_id(reponse)
    assert set(corps) == {"code", "message"} and corps["code"] == route.code
    assert reponse.headers["content-type"].startswith("application/json")  # jamais de flux ouvert
    if route.nom == "image":
        assert corps == {"code": "IMAGE_INTROUVABLE", "message": corps["message"]}
    assert corps == sans_request_id(reference)  # indiscernable d'un identifiant qui n'existe pas
    assert en_tetes_stables(reponse) == en_tetes_stables(reference)
    assert CANARI_B not in reponse.text and CANARI_A not in reponse.text
    assert etat_complet_de_b(banc.dsn, monde) == avant_b
    assert empreinte_generale(banc.dsn) == avant_global  # aucune ligne créée, modifiée ni supprimée, chez B ou ailleurs
    assert banc.pipeline.appels == [] and banc.pipeline.appels_reecriture == []  # aucun appel de modèle


def test_message_de_b_avec_la_session_de_a_et_inversement(banc, monde):
    """Message ou source de B dans une session de A : `MESSAGE_INTROUVABLE` (comme un message inconnu) ; message de A dans la
    session de B : `SESSION_INTROUVABLE`. Source d'une autre session de A : `IMAGE_INTROUVABLE`."""
    a, b = monde["a1"], monde["b"]
    avant_b, avant_global = etat_complet_de_b(banc.dsn, monde), empreinte_generale(banc.dsn)

    def appels(session, message):
        base = f"{URL}/{session}/messages/{message}"
        return [
            banc.client.post(f"{base}/regenerate", headers=banc.etudiant),
            banc.client.put(f"{base}/evaluation", json={"evaluation": "positive"}, headers=banc.etudiant),
        ]

    for reponse, reference in zip(appels(a["s"], b["m"]), appels(a["s"], str(uuid.uuid4()))):
        assert reponse.status_code == 404 and reponse.json()["code"] == "MESSAGE_INTROUVABLE"
        assert sans_request_id(reponse) == sans_request_id(reference) and en_tetes_stables(reponse) == en_tetes_stables(reference)
    # La question de B (message `utilisateur`) n'est pas non plus atteignable.
    for reponse in appels(a["s"], b["q"]):
        assert reponse.status_code == 404 and reponse.json()["code"] == "MESSAGE_INTROUVABLE"
    for reponse, reference in zip(appels(b["s"], a["m"]), appels(str(uuid.uuid4()), a["m"])):
        assert reponse.status_code == 404 and reponse.json()["code"] == "SESSION_INTROUVABLE"
        assert sans_request_id(reponse) == sans_request_id(reference)
    # Images : la source de B avec la session de A, la source de A avec la session de B, la source de la session a1 avec a2.
    for session, source in ((a["s"], b["src"]), (b["s"], a["src"]), (monde["a2"]["s"], a["src"])):
        r = banc.client.get(f"{URL}/{session}/sources/{source}/image", headers=banc.etudiant)
        assert r.status_code == 404 and r.json()["code"] == "IMAGE_INTROUVABLE" and r.headers["cache-control"] == "no-store"
    assert etat_complet_de_b(banc.dsn, monde) == avant_b and empreinte_generale(banc.dsn) == avant_global
    assert banc.pipeline.appels == []


def test_routes_du_proprietaire_ne_voient_que_ses_donnees(banc, monde):
    liste = banc.client.get(URL, headers=banc.etudiant)
    assert liste.status_code == 200
    assert {i["id"] for i in liste.json()["items"]} == {monde["a1"]["s"], monde["a2"]["s"]}
    assert CANARI_B not in liste.text
    for q in (CANARI_B, "canari-isolation", "Titre", "Réponse"):
        trouve = banc.client.get(URL, params={"q": q}, headers=banc.etudiant)
        assert monde["b"]["s"] not in {i["id"] for i in trouve.json()["items"]} and CANARI_B not in trouve.text
    # Le propriétaire d'une création vient du jeton, jamais du corps.
    cree = banc.client.post(URL, json={"proprietaire_id": str(profil_id(banc.dsn, EMAIL_AUTRE))}, headers=banc.etudiant)
    assert cree.status_code == 201
    assert lire(banc.dsn, "SELECT proprietaire_id FROM sessions WHERE id = %s", (cree.json()["id"],))[0][0] == profil_id(banc.dsn, EMAIL_ETUDIANT)
    avant_b = etat_complet_de_b(banc.dsn, monde)
    assert banc.client.request("DELETE", HISTORIQUE, headers=banc.etudiant).json() == {"supprimees": 3}
    assert etat_complet_de_b(banc.dsn, monde) == avant_b
    assert lire(banc.dsn, "SELECT count(*) FROM sessions")[0][0] == 1


# --------------------------------------------------------------------------- aucun autre chemin vers Extrait, image ou résumé


def resoudre(schema, noeud):
    while isinstance(noeud, dict) and "$ref" in noeud:
        noeud = schema["components"]["schemas"][noeud["$ref"].rsplit("/", 1)[1]]
    return noeud


def noms_de_proprietes(schema, noeud, vus=None):
    """Noms de propriétés atteignables depuis un schéma JSON (références, listes, unions)."""
    vus = vus if vus is not None else set()
    noms = set()
    if isinstance(noeud, dict):
        if "$ref" in noeud:
            nom = noeud["$ref"]
            if nom in vus:
                return noms
            vus.add(nom)
            return noms_de_proprietes(schema, resoudre(schema, noeud), vus)
        for cle, valeur in noeud.get("properties", {}).items():
            noms.add(cle)
            noms |= noms_de_proprietes(schema, valeur, vus)
        for cle in ("items", "additionalProperties"):
            if isinstance(noeud.get(cle), dict):
                noms |= noms_de_proprietes(schema, noeud[cle], vus)
        for cle in ("anyOf", "oneOf", "allOf"):
            for sous in noeud.get(cle, []):
                noms |= noms_de_proprietes(schema, sous, vus)
    return noms


def entrees_et_reponses(schema, operation):
    entrees = {p["name"] for p in operation.get("parameters", [])}
    corps = operation.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema")
    if corps:
        entrees |= noms_de_proprietes(schema, corps)
    reponses = set()
    for reponse in operation["responses"].values():
        for contenu in reponse.get("content", {}).values():
            if "schema" in contenu:
                reponses |= noms_de_proprietes(schema, contenu["schema"])
    return entrees, reponses


ENTREES_INTERDITES = {
    "passage_id", "document_id", "page", "numero_page", "page_ou_section", "resume", "resume_id", "resume_jusqu_au_message_id",
    "extrait", "extrait_debut", "extrait_fin", "version_resume",
}
REPONSES_INTERDITES = {"resume", "resume_jusqu_au_message_id", "version_resume"}


def test_aucune_route_n_accepte_extrait_page_libre_ni_resume_et_aucune_ne_renvoie_le_resume():
    schema = construire_schema()
    operations = [
        (m, c, o) for c, ops in schema["paths"].items() for m, o in ops.items() if c.startswith(("/api/v1/sessions", "/api/v1/me/sessions"))
    ]
    assert len(operations) >= 10
    for methode, chemin, operation in operations:
        entrees, reponses = entrees_et_reponses(schema, operation)
        assert not entrees & ENTREES_INTERDITES, (methode, chemin, entrees & ENTREES_INTERDITES)
        assert not reponses & REPONSES_INTERDITES, (methode, chemin, reponses & REPONSES_INTERDITES)
    # Aucun schéma de réponse de l'API (toutes routes) ne porte le résumé.
    for methode, chemin, operation in ((m, c, o) for c, ops in schema["paths"].items() for m, o in ops.items()):
        _, reponses = entrees_et_reponses(schema, operation)
        assert not reponses & REPONSES_INTERDITES, (methode, chemin)


def test_seule_la_route_d_image_de_session_sert_un_fichier_ou_une_image():
    """Aucune route `documents` ou `admin` ne sert le fichier original, une image de page ou un Extrait."""
    schema = construire_schema()
    for chemin, operations in schema["paths"].items():
        for methode, operation in operations.items():
            for reponse in operation["responses"].values():
                types = set(reponse.get("content", {}))
                binaire = {t for t in types if t.startswith("image/") or t in ("application/pdf", "application/octet-stream")}
                if binaire:
                    assert (methode, chemin) == ("get", "/api/v1/sessions/{session_id}/sources/{source_id}/image"), (methode, chemin)
    admin = {c for c in schema["paths"] if c.startswith("/api/v1/admin/")}
    assert admin  # le préfixe est lu dans le schéma, jamais une liste figée
    for chemin in admin:
        for methode, operation in schema["paths"][chemin].items():
            _, reponses = entrees_et_reponses(schema, operation)
            assert not reponses & {"extrait", "extrait_debut", "extrait_fin", "image", "fichier"}, (methode, chemin)


def appeler_route(banc, methode, chemin, entetes, ids=None):
    """Appel d'une route du schéma avec des identifiants inexistants (ou ceux de `ids`) et un corps vide si nécessaire."""
    chemin = re.sub(r"\{[^}]+\}", lambda m: (ids or {}).get(m.group(0), str(uuid.uuid4())), chemin)
    kwargs = {"json": {}} if methode in ("post", "put", "patch") else {}
    return banc.client.request(methode.upper(), chemin, headers=entetes, **kwargs)


def test_aucune_route_documents_ou_admin_ne_sert_un_fichier_a_un_etudiant(banc, monde):
    schema = construire_schema()
    for chemin, operations in schema["paths"].items():
        if not chemin.startswith("/api/v1/admin/"):
            continue
        for methode in operations:
            r = appeler_route(banc, methode, chemin, banc.etudiant)
            assert r.status_code == 403 and r.json()["code"] == "ACCES_REFUSE", (methode, chemin, r.status_code)


# --------------------------------------------------------------------------- Administrateur


NOMS_INTERDITS_ADMIN = {"contenu", "titre", "resume", "question", "evaluation", "message", "session_id"}


def test_schemas_de_reponse_admin_sans_champ_de_contenu_de_session():
    schema = construire_schema()
    admin = [(m, c, o) for c, ops in schema["paths"].items() if c.startswith("/api/v1/admin/") for m, o in ops.items()]
    assert admin
    for methode, chemin, operation in admin:
        for statut, reponse in operation["responses"].items():
            if not statut.startswith("2"):
                continue  # le corps d'erreur `{code, message}` est le même partout (jamais un contenu de session)
            for contenu in reponse.get("content", {}).values():
                if "schema" in contenu:
                    trouves = noms_de_proprietes(schema, contenu["schema"]) & NOMS_INTERDITS_ADMIN
                    assert not trouves, (methode, chemin, trouves)


def test_routes_admin_ne_laissent_filtrer_aucune_donnee_de_session(banc, monde, caplog):
    schema = construire_schema()
    interdits = [CANARI_A, CANARI_B, "Titre canari", "Réponse ok", "Réponse retiree", "Réponse masquée", "Résumé canari", "Question canari"]
    for nom in ("a1", "a2", "b"):
        interdits += [monde[nom]["s"], monde[nom]["m"], monde[nom]["q"], monde[nom]["src"]]
    appels = 0
    with caplog.at_level(logging.DEBUG):
        for chemin, operations in schema["paths"].items():
            if not chemin.startswith("/api/v1/admin/"):
                continue
            for methode in operations:
                # Une fois avec des identifiants inconnus, une fois avec des identifiants de session (jamais un contenu en retour).
                for ids in (None, {"{document_id}": monde["b"]["s"], "{matiere_id}": monde["b"]["s"], "{passage_id}": monde["b"]["m"]}):
                    r = appeler_route(banc, methode, chemin, banc.admin, ids)
                    appels += 1
                    brut = r.text + json.dumps(dict(r.headers))
                    for valeur in interdits:
                        if valeur in (monde[n]["s"] for n in ("a1", "a2", "b")) and ids is not None and valeur in chemin_resolu(chemin, ids):
                            continue  # l'identifiant fourni par l'appelant lui-même n'est pas une fuite
                        assert valeur not in brut, (methode, chemin, valeur)
    assert appels >= 8
    # Journaux de l'application (le client HTTP du test est exclu : il journalise les URL que le test a lui-même construites).
    journaux = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("app"))
    for valeur in interdits:
        assert valeur not in journaux, valeur


def chemin_resolu(chemin, ids):
    return re.sub(r"\{[^}]+\}", lambda m: ids.get(m.group(0), ""), chemin)


def test_administrateur_refuse_sur_chaque_route_de_sessions_meme_avec_une_session_existante(banc, monde):
    for (methode, chemin) in sorted(CHEMINS_COUVERTS):
        ids = {
            "{session_id}": monde["a1"]["s"],
            "{message_id}": monde["a1"]["m"],
            "{source_id}": monde["a1"]["src"],
        }
        avant = empreinte_generale(banc.dsn)
        r = appeler_route(banc, methode, chemin, banc.admin, ids)
        assert r.status_code == 403 and r.json()["code"] == "ACCES_REFUSE", (methode, chemin, r.status_code)
        assert CANARI_A not in r.text and empreinte_generale(banc.dsn) == avant
    assert etat_de(banc.dsn, monde["a1"]["s"])[0], "la session de A existe toujours"


# --------------------------------------------------------------------------- états limites des comptes


def espionner_repository(monkeypatch):
    appels = []
    for nom, fonction in inspect.getmembers(repository, inspect.iscoroutinefunction):
        if nom.startswith("_"):
            continue

        def faire(nom=nom):
            async def espion(*args, **kwargs):
                appels.append(nom)
                raise AssertionError(f"repository.{nom} appelé")

            return espion

        monkeypatch.setattr(repository, nom, faire())
    return appels


ETATS = ("desactive", "revoque", "expire", "sans_jeton")
ATTENDU = {"desactive": (403, "COMPTE_DESACTIVE"), "revoque": (401, "CONNEXION_EXPIREE"), "expire": (401, "CONNEXION_EXPIREE"), "sans_jeton": (401, "CONNEXION_EXPIREE")}
CAS_COMPTES = [(m, c, e) for (m, c) in sorted(CHEMINS_COUVERTS) for e in ETATS]


@pytest.mark.parametrize("methode, chemin, etat", CAS_COMPTES, ids=[f"{m}-{c}-{e}" for m, c, e in CAS_COMPTES])
def test_comptes_en_etats_limites_sans_lecture_de_session(banc, cle_ec, monkeypatch, methode, chemin, etat):
    sid = avec_question(banc, minute(1), "Titre")
    ids = {"{session_id}": sid, "{message_id}": str(uuid.uuid4()), "{source_id}": str(uuid.uuid4())}
    if etat == "desactive":
        with psycopg.connect(banc.dsn, autocommit=True) as c:
            c.execute("UPDATE profils SET actif = false WHERE email = %s", (EMAIL_ETUDIANT,))
        entetes = banc.etudiant
    elif etat == "revoque":
        jeton = cle_ec.signer(claims(email=EMAIL_ETUDIANT, email_verified=True, app_metadata={"provider": "github"}))
        banc.app.state.session_auth.par_jeton[jeton] = EtatSession.REVOQUEE
        entetes = auth(jeton)
    elif etat == "expire":
        entetes = auth(jeton_github(cle_ec, email=EMAIL_ETUDIANT, exp=int(time.time()) - 60))
    else:
        entetes = {}
    appels = espionner_repository(monkeypatch)
    avant = comptes(banc.dsn)
    r = appeler_route(banc, methode, chemin, entetes, ids)
    statut, code = ATTENDU[etat]
    assert (r.status_code, r.json()["code"]) == (statut, code), r.text
    assert appels == []  # le repository des sessions n'est jamais appelé
    assert comptes(banc.dsn) == avant


# --------------------------------------------------------------------------- analyse statique du module sessions


EXEMPTEES_PROPRIETAIRE = {
    # Maintenances sans propriétaire ni session ciblée : balayage global des générations orphelines et purge des citations
    # d'un Document supprimé (ciblée par Document, story 3.14). Aucune ne lit ni n'écrit un contenu pour un appelant.
    "reclasser_generations_orphelines",
    "purger_citations_document",
}
MOTIF_SQL = re.compile(r"\b(SELECT|UPDATE|INSERT\s+INTO|DELETE\s+FROM)\b", re.I)
MOTIF_TABLES = re.compile(r"\b(sessions|messages|sources_citees)\b")


def textes_sql(source: str):
    """(fonction ou constante, texte) pour chaque chaîne SQL du fichier (concaténations implicites déjà résolues par `ast`)."""
    arbre = ast.parse(source)
    trouves = []
    for noeud in arbre.body:
        if isinstance(noeud, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for sous in ast.walk(noeud):
                if isinstance(sous, ast.Constant) and isinstance(sous.value, str):
                    trouves.append((noeud.name, sous.value))
        elif isinstance(noeud, ast.Assign):
            for sous in ast.walk(noeud):
                if isinstance(sous, ast.Constant) and isinstance(sous.value, str):
                    trouves.append((noeud.targets[0].id, sous.value))
    return [(n, t) for n, t in trouves if MOTIF_SQL.search(t) and MOTIF_TABLES.search(t)]


def test_toute_methode_publique_du_repository_exige_proprietaire_id():
    publiques = [(n, f) for n, f in inspect.getmembers(repository, inspect.iscoroutinefunction) if not n.startswith("_")]
    assert len(publiques) >= 20
    for nom, fonction in publiques:
        if nom in EXEMPTEES_PROPRIETAIRE:
            continue
        parametre = inspect.signature(fonction).parameters.get("proprietaire_id")
        assert parametre is not None and parametre.default is inspect.Parameter.empty, nom  # obligatoire


def test_requetes_sql_des_tables_de_sessions_portent_la_condition_de_proprietaire():
    source = (RACINE / "app/modules/sessions/repository.py").read_text(encoding="utf-8")
    textes = textes_sql(source)
    assert len(textes) >= 20
    # Seule exception : le comptage des messages absorbés de `ecrire_resume`, exécuté APRÈS le verrou de la Session du propriétaire
    # (première instruction de la fonction, `WHERE id AND proprietaire_id … FOR UPDATE`, absente : arrêt) et borné à cette Session.
    sans_condition = [
        (n, t[:80])
        for n, t in textes
        if n not in EXEMPTEES_PROPRIETAIRE
        and "proprietaire" not in t
        and not (n == "ecrire_resume" and t.startswith("SELECT count(*) AS n FROM messages WHERE session_id = %s"))
    ]
    verrou = [t for n, t in textes if n == "ecrire_resume" and "proprietaire_id = %s FOR UPDATE" in t]
    assert len(verrou) == 1
    assert not sans_condition, sans_condition


def test_aucun_autre_module_n_importe_ni_n_ecrit_les_tables_de_sessions():
    motif_ecriture = re.compile(r"\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM|FROM|JOIN)\s+(sessions|messages|sources_citees)\b", re.I)
    for module in ("chat", "documents", "admin", "guardrails", "auth"):
        for fichier in sorted((RACINE / "app/modules" / module).glob("*.py")) if (RACINE / "app/modules" / module).exists() else []:
            source = fichier.read_text(encoding="utf-8")
            arbre = ast.parse(source)
            for noeud in ast.walk(arbre):
                if isinstance(noeud, ast.ImportFrom):
                    noms = {a.name for a in noeud.names}
                    assert not (noeud.module == "app.modules.sessions" and "repository" in noms), fichier
                    assert noeud.module != "app.modules.sessions.repository", fichier
                elif isinstance(noeud, ast.Import):
                    assert all(a.name != "app.modules.sessions.repository" for a in noeud.names), fichier
            for sous in ast.walk(arbre):
                if isinstance(sous, ast.Constant) and isinstance(sous.value, str):
                    assert not motif_ecriture.search(sous.value), (fichier, sous.value[:60])
    # Le répertoire `app/adapters` n'écrit pas non plus ces tables (seul le module `sessions` est écrivain, AR-9).
    for fichier in (RACINE / "app").rglob("*.py"):
        if "modules/sessions" in fichier.as_posix() or "__pycache__" in fichier.as_posix():
            continue
        for sous in ast.walk(ast.parse(fichier.read_text(encoding="utf-8"))):
            if isinstance(sous, ast.Constant) and isinstance(sous.value, str):
                assert not re.search(r"\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+(sessions|messages|sources_citees)\b", sous.value, re.I), fichier


def test_seul_update_du_resume_est_conditionne_par_version_et_aucun_on_conflict_sur_sessions():
    source = (RACINE / "app/modules/sessions/repository.py").read_text(encoding="utf-8")
    ecritures_resume = [
        (n, t) for n, t in textes_sql(source) if re.search(r"\bSET\b[^;]*\bresume\s*=\s*%", t, re.I | re.S) and re.match(r"\s*UPDATE", t, re.I)
    ]
    assert len(ecritures_resume) == 1 and "version_resume = %(v)s" in ecritures_resume[0][1]  # l'invalidation écrit NULL, jamais un texte
    for nom, texte in textes_sql(source):
        if re.search(r"INSERT\s+INTO\s+sessions", texte, re.I):
            assert "ON CONFLICT" not in texte.upper(), nom


# --------------------------------------------------------------------------- rôle Postgres et RLS


def test_role_applicatif_sans_ddl_ni_droit_hors_perimetre(base_migree):
    _, dsn_app = base_migree
    with psycopg.connect(dsn_app, autocommit=True) as c:
        for requete in (
            "CREATE TABLE intruse (x int)",
            "ALTER TABLE sessions ADD COLUMN y int",
            "DROP TABLE messages",
            "CREATE INDEX intrus ON sessions (titre)",
            "TRUNCATE sessions",
            "TRUNCATE messages, sources_citees",
            "DELETE FROM messages",
            "DELETE FROM sources_citees",
            "UPDATE sessions SET proprietaire_id = gen_random_uuid()",
            "CREATE ROLE intrus",
            "SELECT * FROM schema_migrations",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(requete)


def test_rls_tout_refuser_pour_anon_et_authenticated(base_vierge):
    from app.migrate import appliquer_migrations

    with psycopg.connect(base_vierge, autocommit=True) as admin:
        for role in ("anon", "authenticated"):
            admin.execute(
                f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') "
                f"THEN CREATE ROLE {role} NOLOGIN; END IF; END $$"
            )
    appliquer_migrations(base_vierge)
    with psycopg.connect(base_vierge, autocommit=True) as admin:
        proprietaire = uuid.uuid4()
        admin.execute("INSERT INTO profils (id, email) VALUES (%s, 'a@example.com')", (proprietaire,))
        sid = admin.execute("INSERT INTO sessions (proprietaire_id, titre) VALUES (%s, 'T') RETURNING id", (proprietaire,)).fetchone()[0]
        question = admin.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, client_message_id) VALUES (%s, 'utilisateur', 'q', 'ok', %s) RETURNING id",
            (sid, uuid.uuid4()),
        ).fetchone()[0]
        reponse = admin.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, message_utilisateur_id, decision, issue) "
            "VALUES (%s, 'assistant', 'r', 'ok', %s, 'cours', 'ok') RETURNING id",
            (sid, question),
        ).fetchone()[0]
        admin.execute("INSERT INTO sources_citees (message_id, ordre, type) VALUES (%s, 1, 'cours')", (reponse,))
        for role in ("anon", "authenticated"):
            for table in ("sessions", "messages", "sources_citees"):
                admin.execute(f"SET ROLE {role}")
                with pytest.raises(psycopg.errors.InsufficientPrivilege):  # droits retirés
                    admin.execute(f"SELECT * FROM {table}")
                admin.execute("RESET ROLE")
                # Même avec un droit rendu, la RLS sans politique ne laisse voir aucune ligne.
                admin.execute(f"GRANT SELECT ON {table} TO {role}")
                admin.execute(f"SET ROLE {role}")
                assert admin.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
                admin.execute("RESET ROLE")
                admin.execute(f"REVOKE SELECT ON {table} FROM {role}")


# --------------------------------------------------------------------------- flux de chat et tâches d'arrière-plan


def test_question_regeneration_et_evaluation_sur_la_session_de_b_n_appellent_rien(banc, monde, monkeypatch, caplog):
    planifiees = []

    async def planifier(*args, **kwargs):
        planifiees.append(1)

    monkeypatch.setattr(sessions_service, "planifier_resume", planifier)
    avant, avant_b = empreinte_generale(banc.dsn), etat_complet_de_b(banc.dsn, monde)
    with caplog.at_level(logging.DEBUG):
        envoi = envoyer(banc, monde["b"]["s"], f"Question secrète {CANARI_A}")
        regen = banc.client.post(f"{URL}/{monde['b']['s']}/messages/{monde['b']['m']}/regenerate", headers=banc.etudiant)
        evalu = banc.client.put(
            f"{URL}/{monde['b']['s']}/messages/{monde['b']['m']}/evaluation", json={"evaluation": "negative"}, headers=banc.etudiant
        )
    for r in (envoi, regen, evalu):
        assert r.status_code == 404 and r.json()["code"] == "SESSION_INTROUVABLE"
        assert r.headers["content-type"].startswith("application/json") and "text/event-stream" not in r.headers["content-type"]
    assert envoi.headers.get("content-type") == regen.headers.get("content-type")
    assert banc.pipeline.appels == [] and banc.pipeline.appels_reecriture == []  # adaptateurs simulés non appelés
    assert planifiees == []  # aucune tâche de résumé planifiée
    assert empreinte_generale(banc.dsn) == avant and etat_complet_de_b(banc.dsn, monde) == avant_b
    journaux = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("app"))
    assert CANARI_A not in journaux and "Question secrète" not in journaux


def test_contexte_d_une_question_n_inclut_jamais_une_autre_session(banc, monde):
    """Deux sessions de A, puis A et B : ni message ni résumé d'une autre session dans le `ContexteSession`."""
    nouvelle = creer(banc)
    assert envoyer(banc, nouvelle, "Première question d'une nouvelle session").status_code == 200
    contexte = banc.pipeline.appels[-1].contexte
    assert contexte.resume is None
    brut = json.dumps([m.contenu for m in contexte.messages]) + (contexte.resume or "")
    assert CANARI_A not in brut and CANARI_B not in brut

    async def scenario():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            async with pool.connection() as c:
                async with c.transaction():
                    a = profil_id(banc.dsn, EMAIL_ETUDIANT)
                    propre = await service.construire_contexte(c, a, uuid.UUID(monde["a1"]["s"]))
                    assert CANARI_A in json.dumps([m.contenu for m in propre.messages]) + (propre.resume or "")
                    assert CANARI_B not in json.dumps([m.contenu for m in propre.messages]) + (propre.resume or "")
                    for autre in (monde["b"]["s"], str(uuid.uuid4())):
                        with pytest.raises(Exception) as erreur:
                            await service.construire_contexte(c, a, uuid.UUID(autre))
                        assert getattr(erreur.value, "code", None) == "SESSION_INTROUVABLE"
        finally:
            await pool.close()

    asyncio.run(scenario())


# --------------------------------------------------------------------------- contrôle final


def test_controle_final_nombre_de_cas_et_aucun_cas_desactive(request):
    """Un cas supprimé ou désactivé (`skip`, `xfail`) fait échouer la suite (AC : nombre de cas attendus)."""
    assert len(CAS) == NOMBRE_DE_CAS_ATTENDU == len(ROUTES) * len(VARIANTES)
    source = Path(__file__).read_text(encoding="utf-8")
    interdits = ("pytest.mark." + "skip", "pytest." + "skip(", "pytest.mark." + "xfail", "pytest." + "xfail(")
    assert not [m for m in interdits if m in source]
    selection = request.config.option.keyword or request.config.option.markexpr not in ("", "isolation")
    if not selection:
        items = [i for i in request.session.items if i.module is request.module and i.name.startswith("test_cas_isolation[")]
        if items:  # la suite complète du module est collectée
            assert len(items) == NOMBRE_DE_CAS_ATTENDU
            assert not [i for i in items if i.get_closest_marker("skip") or i.get_closest_marker("xfail")]
