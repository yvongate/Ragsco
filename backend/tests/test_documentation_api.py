"""Story 8.2 : la documentation de l'API ne peut pas se périmer sans que ces tests le disent.

Schéma OpenAPI versionné (`docs/api/openapi.json`), protocole SSE (`docs/api/sse.md`), table des codes d'erreur (`docs/api/erreurs.md`, générée
depuis `core/errors.py`) et README. Les contrôles de contenu du schéma reprennent, sans les recopier, les tests des stories 2.1, 3.10, 4.9 et 6.8
(ils sont appelés ou leurs constantes importées). Aucun réseau ; aucune dépendance de production.
"""

import ast
import json
import re
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import documentation_api as doc
from app.core.documentation_api import RESUMES, ErreurReponse
from app.core.errors import CODES_ERREUR, ORIGINE_EVENEMENT, ORIGINE_INDEXATION, ORIGINE_INTERFACE, ORIGINE_ISSUE
from app.exporter_openapi import FICHIER_VERSIONNE, construire_application, construire_schema, serialiser
from app.modules.chat.schemas import EVENEMENTS, ErreurEvenement
from tests import test_citations, test_image_page, test_isolation_admin, test_isolation_sessions, test_roles, test_vision_quarantaine
from tests.test_profil_auth import base_migree, cle_ec, cle_rsa, client, construire  # noqa: F401
from tests.test_isolation_admin import noms_de_proprietes

RACINE = Path(__file__).resolve().parents[1]
DOCS = RACINE / "docs" / "api"
APP = RACINE / "app"
CHAMPS_INTERDITS_EN_REPONSE = {
    "hash_sha256", "resume", "resume_jusqu_au_message_id", "version_resume", "chemin_storage", "chemin_stockage", "storage_path",
    "chemin_fichier", "nom_fichier_origine", "cle_service", "secret",
}  # fmt: skip
CODE = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")


def operations(schema):
    return [(m.upper(), c, o) for c, ops in schema["paths"].items() for m, o in ops.items()]


# --------------------------------------------------------------------------- schéma versionné


def test_le_schema_versionne_est_identique_au_schema_produit_par_le_code():
    attendu = serialiser(construire_schema()).encode("utf-8")
    assert FICHIER_VERSIONNE.read_bytes() == attendu, (
        "docs/api/openapi.json n'est plus à jour : relancez `python -m app.exporter_openapi --ecrire` (puis `npm run gen:api`)"
    )


def test_le_fichier_versionne_est_stable_trie_sans_date_ni_machine():
    texte = FICHIER_VERSIONNE.read_text(encoding="utf-8")
    assert "\r" not in texte and texte.endswith("}\n") and serialiser(json.loads(texte)) == texte  # trié, indenté, reproductible
    assert not re.search(r"\b20\d\d-\d\d-\d\dT|/code/|/home/|[A-Za-z]:\\|localhost:\d+", texte.replace("http://localhost:3000", ""))


def test_derive_une_route_ajoutee_sans_regeneration_fait_echouer_le_controle():
    application = construire_application()

    @application.get("/api/v1/nouvelle-route-sans-regeneration")
    async def _nouvelle():
        return {}

    assert FICHIER_VERSIONNE.read_bytes() != serialiser(application.openapi()).encode("utf-8")


# --------------------------------------------------------------------------- routes : balises, résumés, identifiants, erreurs


def test_chaque_route_porte_tags_resume_francais_operation_id_unique_et_codes_d_erreur():
    schema = json.loads(FICHIER_VERSIONNE.read_text(encoding="utf-8"))
    ops = operations(schema)
    assert {(m, c) for m, c, _ in ops} == set(RESUMES), "table RESUMES et routes du schéma divergent (core/documentation_api.py)"
    identifiants = [o["operationId"] for _, _, o in ops]
    assert len(identifiants) == len(set(identifiants))
    for methode, chemin, operation in ops:
        assert operation["tags"], (methode, chemin)
        assert operation["summary"] == RESUMES[(methode, chemin)] and re.search(r"[a-zé]{3}", operation["summary"]), (methode, chemin)
        erreurs = {s: r for s, r in operation["responses"].items() if s.isdigit() and int(s) >= 400}
        assert erreurs, (methode, chemin)
        for statut, reponse in erreurs.items():
            description = reponse["description"]
            assert re.match(r"[A-Z][A-Z0-9_]+", description) and re.match(r"[A-Z][A-Z0-9_]+", description).group(0) in CODES_ERREUR, (
                methode, chemin, statut, description
            )  # la description commence par un code de la table
            assert set(CODE.findall(description)) <= set(CODES_ERREUR), (methode, chemin, statut)  # et ne cite aucun code inconnu
            assert reponse["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/ErreurReponse"}, (methode, chemin, statut)


def test_chaque_schema_d_erreur_est_code_message_retry_after_details():
    schema = json.loads(FICHIER_VERSIONNE.read_text(encoding="utf-8"))
    erreur = schema["components"]["schemas"]["ErreurReponse"]
    assert set(erreur["properties"]) == {"code", "message", "retry_after", "details", "request_id"} and erreur["required"] == ["code", "message"]
    assert set(ErreurReponse.model_fields) == set(erreur["properties"])
    assert "HTTPValidationError" not in json.dumps(schema)  # le corps de validation réel est REQUETE_INVALIDE `{code, message}`
    for _, _, operation in operations(schema):
        for statut, reponse in operation["responses"].items():
            if statut.isdigit() and int(statut) >= 400:
                assert list(reponse["content"]) == ["application/json"]


def test_le_corps_reel_d_une_erreur_n_a_que_des_champs_documentes(client):
    for reponse in (client.get("/inconnue"), client.delete("/health"), client.get("/api/v1/me")):
        assert reponse.status_code in (404, 405, 401) and set(reponse.json()) <= set(ErreurReponse.model_fields)
        assert reponse.json()["code"] in CODES_ERREUR


def test_chaque_route_hors_sante_exige_l_authentification_dans_le_schema_et_a_l_execution(client):
    schema = json.loads(FICHIER_VERSIONNE.read_text(encoding="utf-8"))
    for methode, chemin, operation in operations(schema):
        if chemin == "/health":
            continue
        assert "401" in operation["responses"] and "CONNEXION_EXPIREE" in operation["responses"]["401"]["description"], (methode, chemin)
        url = re.sub(r"\{[^}]+\}", lambda _m: str(uuid.uuid4()), chemin)
        reponse = client.request(methode, url, json={} if methode in ("POST", "PUT", "PATCH") else None)
        assert reponse.status_code == 401 and reponse.json()["code"] == "CONNEXION_EXPIREE", (methode, chemin, reponse.status_code)


def test_chaque_route_admin_exige_le_role_administrateur_dans_sa_description():
    schema = json.loads(FICHIER_VERSIONNE.read_text(encoding="utf-8"))
    admin = [(m, c, o) for m, c, o in operations(schema) if c.startswith("/api/v1/admin/")]
    assert len(admin) >= 10
    for methode, chemin, operation in admin:
        assert "administrateur" in operation.get("description", "").lower(), (methode, chemin)
        assert "ACCES_REFUSE" in operation["responses"]["403"]["description"] or "administrateur" in operation["description"].lower()


# --------------------------------------------------------------------------- contenu du schéma : tests existants réutilisés


def test_aucun_champ_interdit_en_reponse_ni_en_entree_ni_route_du_fichier_original():
    schema = construire_schema()
    for methode, chemin, operation in operations(schema):
        entrees, reponses = test_isolation_sessions.entrees_et_reponses(schema, operation)
        assert not reponses & CHAMPS_INTERDITS_EN_REPONSE, (methode, chemin, reponses & CHAMPS_INTERDITS_EN_REPONSE)
        assert not reponses & test_isolation_sessions.REPONSES_INTERDITES, (methode, chemin)
        if not chemin.startswith("/api/v1/admin/"):  # `passage_id` en entrée : réservé à la quarantaine des Documents (administration)
            assert not entrees & test_isolation_sessions.ENTREES_INTERDITES, (methode, chemin, entrees)
            assert "passage_id" not in entrees
    # Fonctions des stories précédentes appelées telles quelles (aucune liste recopiée).
    test_isolation_sessions.test_aucune_route_n_accepte_extrait_page_libre_ni_resume_et_aucune_ne_renvoie_le_resume()  # story 4.9
    test_isolation_sessions.test_seule_la_route_d_image_de_session_sert_un_fichier_ou_une_image()  # stories 2.1 et 4.9
    test_citations.test_openapi_aucune_route_n_accepte_passage_ni_document_et_aucun_fichier_servi()  # story 3.8
    test_image_page.test_openapi_une_seule_route_sert_une_image_et_aucune_ne_liste_les_pages()  # story 3.10
    test_vision_quarantaine.test_openapi_aucune_route_ne_sert_ni_ne_liste_les_images_de_pages()  # story 2.5
    test_isolation_admin.test_schemas_de_reponse_admin_sans_attribut_interdit()  # story 6.8
    test_isolation_admin.test_aucune_route_admin_n_accepte_un_attribut_de_session_ni_un_texte_d_echange()  # story 6.8


def test_aucun_role_modifiable_en_entree(client):
    test_roles.test_openapi_aucun_role_en_entree(client)  # story 1.5 (routes d'entrée sans rôle)
    schema = construire_schema()
    for _, chemin, operation in operations(schema):
        entrees, _ = test_isolation_sessions.entrees_et_reponses(schema, operation)
        assert "role" not in entrees, chemin


def test_le_schema_expose_des_noms_de_proprietes_sans_hash_ni_chemin_de_storage():
    schema = construire_schema()
    tous = set()
    for nom, modele in schema["components"]["schemas"].items():
        tous |= noms_de_proprietes(schema, {"$ref": f"#/components/schemas/{nom}"})
    assert not tous & {"hash_sha256", "chemin_storage", "storage_path", "chemin_stockage"}


def test_docs_absent_en_production_et_present_en_local(faire_settings):
    from app.main import creer_application

    local = TestClient(creer_application(faire_settings(ENV="local")))
    production = TestClient(creer_application(faire_settings(ENV="production")))
    assert local.get("/docs").status_code == 200 and local.get("/openapi.json").status_code == 200
    assert production.get("/docs").status_code == 404 and production.get("/openapi.json").status_code == 404


# --------------------------------------------------------------------------- protocole SSE


def test_sse_les_evenements_et_les_champs_du_document_sont_ceux_des_modeles():
    texte = (DOCS / "sse.md").read_text(encoding="utf-8")
    assert doc.regenerer_sse(texte) == texte, "tableaux de champs périmés : relancez `python -m app.documentation_api --ecrire`"
    documentes = doc.champs_documentes(texte)
    assert set(documentes) == set(EVENEMENTS) == {"etape", "jeton", "sources", "retrait", "fin", "erreur"}
    for nom, modele in EVENEMENTS.items():
        assert documentes[nom] == list(modele.model_fields), nom
    titres = set(re.findall(r"(?m)^### `([a-z]+)`$", texte))
    assert titres == set(EVENEMENTS)


def test_sse_le_document_decrit_le_transport_et_les_regles():
    texte = (DOCS / "sse.md").read_text(encoding="utf-8")
    for mention in (
        "POST /api/v1/sessions/{session_id}/messages", "text/event-stream", "fetch", "Bearer", "client_message_id", "rejeu",
        "refus", "panne", "AUCUNE_SOURCE_FIABLE", "REFUS_GARDE_FOU", "précèdent le flux", "evenements-sse.schema.json",
    ):  # fmt: skip
        assert mention in texte, mention
    contrat = json.loads((RACINE / "contrats" / "evenements-sse.schema.json").read_text(encoding="utf-8"))
    assert set(contrat["evenements"]) == set(EVENEMENTS)


def exemples(texte):
    """`{titre: [(evenement, charge)]}` pour chaque bloc ```sse du document."""
    resultat = {}
    for section in texte.split("\n### ")[1:]:
        titre, _, reste = section.partition("\n")
        m = re.search(r"```sse\n(.*?)```", reste, re.S)
        if m is None:
            continue
        trames = []
        for bloc in m.group(1).strip().split("\n\n"):
            lignes = bloc.split("\n")
            assert lignes[0].startswith("event: ") and lignes[1].startswith("data: "), bloc
            trames.append((lignes[0][7:], json.loads(lignes[1][6:])))
        resultat[titre] = trames
    return resultat


def test_sse_les_exemples_sont_valides_et_respectent_l_ordre():
    ex = exemples((DOCS / "sse.md").read_text(encoding="utf-8"))
    assert len(ex) == 7
    decisions, issues, retrait = set(), set(), False
    for titre, trames in ex.items():
        noms = [n for n, _ in trames]
        for nom, charge in trames:
            EVENEMENTS[nom].model_validate(charge)  # noms et champs exacts des modèles (extra interdit)
        assert noms[0] == "etape" and trames[0][1]["etape"] == "analyse", titre
        assert noms[-1] in ("fin", "erreur") and noms.count("fin") + noms.count("erreur") == 1, titre  # un seul événement terminal
        if "sources" in noms:
            assert noms.index("sources") == len(noms) - 2 and noms[-1] == "fin", titre  # `sources` juste avant `fin`
        if "retrait" in noms:
            retrait = True
            assert noms[-2:] == ["retrait", "fin"] and "sources" not in noms and trames[-1][1]["statut"] == "retiree", titre
        if noms[-1] == "fin":
            decisions.add(trames[-1][1]["decision"])
            issues.add(trames[-1][1]["issue"])
        if "jeton" in noms:
            assert noms.index("etape", 1) < noms.index("jeton")
    assert decisions == {"cours", "mixte", "web"} and issues == {"ok", "AUCUNE_SOURCE_FIABLE"} and retrait


# --------------------------------------------------------------------------- codes d'erreur


def codes_leves_par_le_code():
    """`{code: {statuts}}` des `ErreurApplicative(...)`, `reponse_erreur(...)` et des charges `{"code": ...}` du code de l'application."""
    constantes, arbres = {}, {}
    for chemin in APP.rglob("*.py"):
        arbres[chemin] = arbre = ast.parse(chemin.read_text(encoding="utf-8"))
        for n in arbre.body:
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                if isinstance(n.value, ast.Constant) and isinstance(n.value.value, str):
                    constantes.setdefault(n.targets[0].id, n.value.value)

    def valeur(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            return n.value
        return constantes.get(n.id) if isinstance(n, ast.Name) else None

    trouves: dict[str, set] = {}
    for arbre in arbres.values():
        for n in ast.walk(arbre):
            if isinstance(n, ast.Call):
                f = n.func
                nom = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
                if nom == "ErreurApplicative" and len(n.args) >= 3:
                    code, statut = valeur(n.args[0]), n.args[2]
                elif nom == "reponse_erreur" and len(n.args) >= 2:
                    code, statut = valeur(n.args[1]), n.args[0]
                else:
                    continue
                if code:
                    trouves.setdefault(code, set()).add(statut.value if isinstance(statut, ast.Constant) else None)
            elif isinstance(n, ast.Dict):
                for k, v in zip(n.keys, n.values):
                    if isinstance(k, ast.Constant) and k.value == "code" and valeur(v):
                        trouves.setdefault(valeur(v), set())
    return trouves


def test_codes_chaque_code_leve_par_le_code_est_dans_la_table_et_inversement():
    trouves = codes_leves_par_le_code()
    assert set(trouves) - set(CODES_ERREUR) == set(), "code levé sans entrée dans CODES_ERREUR (core/errors.py)"
    for code, statuts in trouves.items():
        assert {s for s in statuts if s} <= set(CODES_ERREUR[code].statuts), (code, statuts)
    erreurs = (APP / "core" / "errors.py").read_text(encoding="utf-8")
    debut = erreurs.index("CODES_ERREUR: dict")
    erreurs = erreurs[:debut] + erreurs[erreurs.index("\n}\n", debut) + 3 :]  # le code lui-même, sans la table qu'on vérifie
    sources = "\n".join(p.read_text(encoding="utf-8") for p in APP.rglob("*.py") if p.name != "errors.py") + erreurs
    for code, entree in CODES_ERREUR.items():
        if entree.origine != ORIGINE_INTERFACE:
            assert f'"{code}"' in sources, f"{code} est dans la table mais n'existe plus dans le code"


def test_codes_les_codes_de_l_evenement_erreur_et_de_l_indexation_sont_ceux_de_la_table():
    emis = set(ErreurEvenement.model_json_schema()["properties"]["code"]["enum"])
    assert emis <= set(CODES_ERREUR)
    assert {c for c, e in CODES_ERREUR.items() if ORIGINE_EVENEMENT in e.origine} == emis  # table et contrat SSE : mêmes codes
    from app.modules.documents import indexation

    indexes = {v for k, v in vars(indexation).items() if k.isupper() and v == k and k != "ERREUR_INTERNE" and k != "FOURNISSEUR_IA_INDISPONIBLE"}
    assert indexes == {c for c, e in CODES_ERREUR.items() if ORIGINE_INDEXATION in e.origine}
    assert "IA_CREDIT_EPUISE" in indexes  # crédit épuisé : déclaré comme code de Document, sans exclusion


def test_codes_le_document_erreurs_est_a_jour_et_liste_chaque_code():
    texte = (DOCS / "erreurs.md").read_bytes().decode("utf-8")
    assert texte == doc.generer_erreurs(), "docs/api/erreurs.md périmé : relancez `python -m app.documentation_api --ecrire`"
    lignes = re.findall(r"(?m)^\| `([A-Z_]+)` \|", texte)
    assert sorted(lignes) == sorted(CODES_ERREUR) and len(lignes) == len(set(lignes))
    assert "**aucun**" not in texte  # chaque code a un texte français dans lib/messages/


def test_codes_chaque_code_a_un_texte_dans_lib_messages_et_inversement():
    textes = doc.textes_messages()
    assert sorted(set(CODES_ERREUR) - set(textes)) == [], "code sans texte dans frontend/src/lib/messages/"
    assert all(texte.strip() and "!" not in texte for _, texte in textes.values())  # vouvoiement implicite, sans point d'exclamation
    cles = re.findall(r"(?m)^  ([A-Z][A-Z0-9_]+):", (doc.dossier_messages() / "erreurs.ts").read_text(encoding="utf-8"))
    assert cles and sorted(set(cles) - set(CODES_ERREUR)) == [], "texte de MESSAGES_ERREURS sans code dans core/errors.py"


def test_codes_la_table_ad_29_de_l_architecture_cite_chaque_code_de_la_table():
    for chemin in (Path("/ARCHITECTURE-SPINE.md"), RACINE.parent / "_bmad-output" / "planning-artifacts" / "architecture" / "architecture-ragsco-2026-11-11" / "ARCHITECTURE-SPINE.md"):
        if chemin.exists():
            break
    else:
        pytest.skip("document d'architecture non monté (docker-compose.yml)")
    ad29 = chemin.read_text(encoding="utf-8").split("### AD-29", 1)[1].split("### AD-30", 1)[0]
    manquants = sorted(c for c in CODES_ERREUR if f"`{c}`" not in ad29 and c not in ("AUCUNE_SOURCE_FIABLE",))
    assert manquants == [], f"codes absents de la table AD-29 : {manquants}"


# --------------------------------------------------------------------------- README


def test_readme_renvoie_vers_les_trois_fichiers_et_ne_contient_ni_cle_ni_adresse_ni_email():
    texte = (DOCS / "README.md").read_text(encoding="utf-8")
    for fichier in ("openapi.json", "sse.md", "erreurs.md"):
        assert f"]({fichier})" in texte and (DOCS / fichier).exists()
    for mention in ("/docs", "ENV=local", "npm run gen:api", "python -m app.exporter_openapi --ecrire", "Retry-After", "next_cursor", "UTC"):
        assert mention in texte, mention
    assert not re.search(r"https?://|[\w.+-]+@[\w-]+\.[\w.]+|sk-[A-Za-z0-9]|eyJ[A-Za-z0-9_-]{10,}|supabase\.co|onrender\.com|vercel\.app", texte)
    for fichier in ("sse.md", "erreurs.md"):
        assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+|supabase\.co|onrender\.com|vercel\.app|sk-[A-Za-z0-9]", (DOCS / fichier).read_text(encoding="utf-8"))


def test_aucune_dependance_de_production_ajoutee():
    exigences = (RACINE / "requirements.txt").read_text(encoding="utf-8").lower()
    assert "openapi-spec-validator" not in exigences and "jsonschema" not in exigences
