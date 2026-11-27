"""Story 8.4 : `python -m app.exploitation configuration|http|bundle` (vérification de la configuration, des en-têtes et du contenu public).

Aucune requête réseau réelle : un FAUX serveur (`httpx.MockTransport`) répond aux requêtes ; le certificat est simulé ; tout `connect` de socket est interdit par
une fixture. Les secrets des tests sont des chaînes factices : on vérifie qu'elles n'apparaissent jamais dans les sorties ni dans les résumés écrits.
"""

import base64
import json
import socket
import ssl
import uuid
from argparse import Namespace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from app.exploitation import bundle, configuration, preuves, seuils, verification_http
from app.exploitation.__main__ import main
from app.exploitation.rapport import Rapport

API = "https://api.exemple.test"
FRONT = "https://front.exemple.test"
SUPABASE = "https://projetprod.supabase.co"
CONFIGURATION = seuils.charger()
CLIENT_HTTPX = httpx.Client  # avant tout remplacement par monkeypatch


@pytest.fixture(autouse=True)
def aucun_reseau(monkeypatch):
    def interdit(*_, **__):
        raise AssertionError("requête réseau réelle interdite dans les tests")

    monkeypatch.setattr(socket.socket, "connect", interdit)
    monkeypatch.setattr(socket, "create_connection", interdit)
    monkeypatch.setattr("time.sleep", lambda _s: None)


# --------------------------------------------------------------------------- faux serveur


def erreur(statut: int, code: str, **entetes) -> httpx.Response:
    return httpx.Response(statut, json={"code": code, "message": "Message.", "request_id": "r"}, headers=entetes)


class FauxServeur:
    """API et frontend factices ; `defauts` active des défauts nommés (voir chaque test)."""

    def __init__(self, *defauts: str) -> None:
        self.defauts = set(defauts)
        self.appels: list[tuple[str, str]] = []
        self.compteur_nonce = 0

    def client(self) -> httpx.Client:
        return CLIENT_HTTPX(transport=httpx.MockTransport(self.repondre), follow_redirects=False)

    def repondre(self, requete: httpx.Request) -> httpx.Response:
        self.appels.append((requete.method, str(requete.url)))
        hote, chemin = requete.url.host, requete.url.path
        if requete.url.scheme == "http":
            if "pas_de_redirection" in self.defauts:
                return httpx.Response(200, text="ok")
            return httpx.Response(308, headers={"location": str(requete.url).replace("http://", "https://", 1)})
        if hote == "api.exemple.test":
            return self.api(requete, chemin)
        if hote == "front.exemple.test":
            return self.front(requete, chemin)
        raise AssertionError(f"hôte inattendu : {hote}")

    def api(self, requete: httpx.Request, chemin: str) -> httpx.Response:
        origine = requete.headers.get("origin")
        cors: dict[str, str] = {}
        if "cors_joker" in self.defauts:
            cors = {"access-control-allow-origin": "*"}
        elif origine == FRONT:
            cors = {"access-control-allow-origin": origine, "vary": "Origin"}
        if requete.method == "OPTIONS":
            if cors:
                return httpx.Response(200, headers=cors)
            return httpx.Response(400, text="Disallowed CORS origin")
        entetes = {"server": "uvicorn/0.30.1"} if "version" in self.defauts else {}
        if chemin == "/health":
            corps = b'{"status": "ok"}' if "health_different" in self.defauts else b'{"status":"ok"}'
            return httpx.Response(200, content=corps, headers={"content-type": "application/json", **cors, **entetes})
        if chemin in ("/docs", "/redoc", "/openapi.json"):
            if "docs_ouvert" in self.defauts and chemin == "/docs":
                return httpx.Response(200, text="<html>Swagger</html>")
            return erreur(404, "NON_TROUVE")
        if chemin == "/api/v1/me":
            if requete.method == "GET":
                return erreur(401, "CONNEXION_EXPIREE") if "pas_401" not in self.defauts else httpx.Response(200, json={})
            return erreur(401, "CONNEXION_EXPIREE")
        if chemin.startswith("/api/v1/admin/"):
            return erreur(401, "CONNEXION_EXPIREE")
        if "trace" in self.defauts:
            return httpx.Response(500, text='Traceback (most recent call last):\n  File "/code/app/main.py", line 3, in x')
        return erreur(404, "NON_TROUVE")

    def csp(self) -> str:
        self.compteur_nonce += 1
        nonce = "NONCEFIXE" if "nonce_fixe" in self.defauts else f"nonce{self.compteur_nonce}"
        script = f"'self' 'nonce-{nonce}' 'strict-dynamic'" + (" 'unsafe-inline'" if "csp_unsafe_inline" in self.defauts else "")
        connexion = "'self' " + API + " " + SUPABASE + (" https://tiers.exemple.test" if "connect_src_en_trop" in self.defauts else "") + (" *" if "connect_src_large" in self.defauts else "")
        directives = [f"default-src 'self'", f"script-src {script}", f"style-src 'self' 'nonce-{nonce}'", f"connect-src {connexion}", "object-src 'none'", "base-uri 'self'"]
        if "sans_frame_ancestors" not in self.defauts:
            directives.append("frame-ancestors 'none'")
        return "; ".join(directives)

    def front(self, requete: httpx.Request, chemin: str) -> httpx.Response:
        if chemin.endswith(".map"):
            if "map_servie" in self.defauts:
                return httpx.Response(200, json={"version": 3, "sources": []}, headers={"content-type": "application/json"})
            return httpx.Response(404, text="Not found")
        if chemin.startswith("/_next/static/"):
            return httpx.Response(200, text="console.log('ok')", headers={"content-type": "text/javascript"})
        entetes = {"content-type": "text/html", "content-security-policy": self.csp(), "x-content-type-options": "nosniff", "referrer-policy": "strict-origin-when-cross-origin",
                   "permissions-policy": "camera=()", "strict-transport-security": "max-age=63072000; includeSubDomains; preload"}
        if "sans_hsts" in self.defauts:
            del entetes["strict-transport-security"]
        if "sans_csp" in self.defauts:
            del entetes["content-security-policy"]
        if "sans_nosniff" in self.defauts:
            del entetes["x-content-type-options"]
        if "sans_permissions" in self.defauts:
            del entetes["permissions-policy"]
        if "referrer_faible" in self.defauts:
            entetes["referrer-policy"] = "unsafe-url"
        reponse = httpx.Response(
            200, headers=entetes,
            text='<html><script src="/_next/static/chunks/a.js"></script><script src="/_next/static/chunks/b.js" async></script><script src="https://cdn.tiers.test/x.js"></script></html>',
        )
        if "cookie_non_securise" in self.defauts:
            reponse.headers["set-cookie"] = "session=abc; Path=/"
        return reponse


def certificat_dans(jours: int):
    return lambda hote, port: datetime.now(timezone.utc) + timedelta(days=jours)


def verifier(*defauts: str, certificat=None, supabase: str | None = SUPABASE) -> tuple[Rapport, FauxServeur]:
    serveur = FauxServeur(*defauts)
    rapport = verification_http.verifier_http(API, FRONT, supabase=supabase, configuration=CONFIGURATION, client=serveur.client(), certificat=certificat or certificat_dans(60), dormir=lambda s: None)
    return rapport, serveur


def statut(rapport: Rapport, id: str) -> str:
    trouves = [c.statut for c in rapport.controles if c.id == id]
    assert trouves, f"contrôle absent : {id}"
    return trouves[0]


def echecs(rapport: Rapport) -> list[str]:
    return [c.id for c in rapport.controles if c.statut == "echoue"]


# --------------------------------------------------------------------------- http : réussite et échecs


def test_http_tout_reussit_avec_une_douzaine_de_requetes_sans_effet():
    rapport, serveur = verifier()
    assert echecs(rapport) == [] and rapport.code_sortie == 0
    assert 15 <= rapport.donnees["requetes_envoyees"] <= 24
    assert {m for m, _ in serveur.appels} <= {"GET", "OPTIONS", "POST"}
    assert [u for m, u in serveur.appels if m == "POST"] == [f"{API}/api/v1/me"]  # corps invalide : refusé avant tout traitement
    assert not any("authorization" in str(u).lower() for _, u in serveur.appels)
    for id in ("health", "health_sans_version", "cors_origine_autorisee", "cors_origine_refusee", "cors_preflight_autorise", "cors_preflight_refuse", "docs_ferme", "redoc_ferme",
               "openapi_ferme", "route_protegee_401", "route_admin_401", "erreur_url_inconnue", "erreur_corps_invalide", "api_redirection_https", "api_certificat",
               "page_connexion", "csp_scripts_nonce", "csp_nonce_renouvele", "csp_frame_ancestors", "csp_connect_src", "hsts", "x_content_type_options", "referrer_policy",
               "front_cartes_source", "front_redirection_https", "front_certificat"):
        assert statut(rapport, id) == "reussi", id
    assert rapport.nombre("echoue") == 0 and len(rapport.rappels) == 4


def test_http_sans_authentification_ni_requete_hors_des_deux_hotes():
    _, serveur = verifier()
    hotes = {u.split("/")[2] for _, u in serveur.appels}
    assert hotes == {"api.exemple.test", "front.exemple.test"}


@pytest.mark.parametrize(
    ("defaut", "controles_echoues"),
    [
        ("cors_joker", {"cors_origine_autorisee", "cors_origine_refusee", "cors_preflight_autorise", "cors_preflight_refuse"}),
        ("docs_ouvert", {"docs_ferme"}),
        ("version", {"health_sans_version"}),
        ("health_different", {"health"}),
        ("pas_401", {"route_protegee_401"}),
        ("trace", {"erreur_url_inconnue"}),
        ("sans_hsts", {"hsts"}),
        ("sans_nosniff", {"x_content_type_options"}),
        ("referrer_faible", {"referrer_policy"}),
        ("sans_csp", {"csp_presente"}),
        ("csp_unsafe_inline", {"csp_scripts_nonce"}),
        ("nonce_fixe", {"csp_nonce_renouvele"}),
        ("sans_frame_ancestors", {"csp_frame_ancestors"}),
        ("connect_src_en_trop", {"csp_connect_src"}),
        ("connect_src_large", {"csp_connect_src"}),
        ("map_servie", {"front_cartes_source"}),
        ("pas_de_redirection", {"api_redirection_https", "front_redirection_https"}),
        ("cookie_non_securise", {"front_cookies"}),
    ],
)
def test_http_chaque_defaut_fait_echouer_le_controle_concerne(defaut, controles_echoues):
    rapport, _ = verifier(defaut)
    assert set(echecs(rapport)) == controles_echoues and rapport.code_sortie == 1


def test_http_permissions_policy_absente_avertit_sans_echouer():
    rapport, _ = verifier("sans_permissions")
    assert statut(rapport, "permissions_policy") == "avertissement" and rapport.code_sortie == 0


def test_http_supabase_non_fourni_avertit_pour_connect_src():
    rapport, _ = verifier(supabase=None)
    assert statut(rapport, "csp_connect_src") == "avertissement" and rapport.code_sortie == 0


def test_http_certificat_proche_invalide_ou_injoignable():
    assert "api_certificat" in echecs(verifier(certificat=certificat_dans(5))[0])
    assert "api_certificat" in echecs(verifier(certificat=certificat_dans(14))[0])  # strictement plus de 14 jours
    assert "api_certificat" not in echecs(verifier(certificat=certificat_dans(15))[0])

    def invalide(hote, port):
        raise ssl.SSLCertVerificationError("certificat auto-signé")

    rapport, _ = verifier(certificat=invalide)
    assert {"api_certificat", "front_certificat"} <= set(echecs(rapport))


def test_http_url_non_https_echoue_et_serveur_muet():
    serveur = FauxServeur()
    rapport = verification_http.verifier_http("http://api.exemple.test", FRONT, configuration=CONFIGURATION, client=serveur.client(), certificat=certificat_dans(60), dormir=lambda s: None)
    assert {"api_https", "api_redirection_https", "api_certificat"} <= set(echecs(rapport))

    def muet(requete):
        raise httpx.ConnectError("refusé")

    client = httpx.Client(transport=httpx.MockTransport(muet))
    rapport = verification_http.verifier_http(API, FRONT, configuration=CONFIGURATION, client=client, certificat=certificat_dans(60), dormir=lambda s: None)
    assert "health" in echecs(rapport) and "page_connexion" in echecs(rapport) and rapport.code_sortie == 1


def test_http_pause_entre_les_requetes():
    pauses: list[float] = []
    serveur = FauxServeur()
    verification_http.verifier_http(API, FRONT, supabase=SUPABASE, configuration=CONFIGURATION, client=serveur.client(), certificat=certificat_dans(60), dormir=pauses.append)
    assert len(pauses) == len(serveur.appels) - 1 and set(pauses) == {CONFIGURATION["verification_externe"]["pause_secondes"]}


def test_analyse_csp():
    d = verification_http.analyser_csp("default-src 'self'; script-src 'self' 'nonce-abc'; frame-ancestors 'none'")
    assert d["script-src"] == ["'self'", "'nonce-abc'"] and d["frame-ancestors"] == ["'none'"]


# --------------------------------------------------------------------------- http : commande, masquage, résumé daté


def arguments_http(tmp_path: Path, **plus) -> Namespace:
    base = dict(api=API, front=FRONT, supabase=SUPABASE, page_connexion="/", masquer=False, json=False, configuration=None, sortie=str(tmp_path), sans_resume=False, commit="abc1234")
    return Namespace(**{**base, **plus})


def test_commande_http_ecrit_un_resume_date_sans_adresse(tmp_path, capsys):
    serveur = FauxServeur("map_servie")
    code = verification_http.lancer(arguments_http(tmp_path), client=serveur.client(), certificat=certificat_dans(60), dormir=lambda s: None)
    sortie = capsys.readouterr().out
    assert code == 1 and "[échoué] Aucun fichier .map servi" in sortie and "Ce que ce rapport ne prouve pas" in sortie
    fichiers = list(tmp_path.glob("http-*.md"))
    assert len(fichiers) == 1
    contenu = fichiers[0].read_bytes()
    texte = contenu.decode("utf-8")
    assert b"\r" not in contenu and "Commit : abc1234" in texte and "1 échoué(s)" in texte and "front_cartes_source | échoué" in texte
    assert "exemple.test" not in texte and "supabase.co" not in texte and "https://" not in texte
    assert "Aucune limite de débit n'est sondée" in texte and "Aucune redirection OAuth" in texte and "Aucun test authentifié" in texte


def test_commande_http_masque_les_domaines_en_option(tmp_path, capsys):
    serveur = FauxServeur("connect_src_en_trop")
    verification_http.lancer(arguments_http(tmp_path, masquer=True, json=True), client=serveur.client(), certificat=certificat_dans(60), dormir=lambda s: None)
    sortie = capsys.readouterr().out
    assert "exemple.test" not in sortie and "projetprod" not in sortie and "tiers" not in sortie.replace("tiers.exemple", "") or "frontend" in sortie
    donnees = json.loads(sortie)
    assert donnees["commande"] == "http" and donnees["code_sortie"] == 1
    sans_masque = FauxServeur("connect_src_en_trop")
    verification_http.lancer(arguments_http(tmp_path, json=True, sans_resume=True), client=sans_masque.client(), certificat=certificat_dans(60), dormir=lambda s: None)
    assert "tiers.exemple.test" in capsys.readouterr().out


def test_commande_http_par_main_utilise_le_client_httpx_et_la_sonde_de_certificat(tmp_path, monkeypatch, capsys):
    serveur = FauxServeur()
    monkeypatch.setattr(verification_http.httpx, "Client", lambda **kw: serveur.client())
    monkeypatch.setattr(verification_http, "lire_expiration_certificat", certificat_dans(90))
    code = main(["http", "--api", API, "--front", FRONT, "--supabase", SUPABASE, "--sortie", str(tmp_path), "--commit", "deadbee", "--masquer"])
    sortie = capsys.readouterr()
    assert code == 0 and "Code de sortie : 0" in sortie.out and "exemple.test" not in sortie.out and "Résumé daté écrit" in sortie.err
    assert len(list(tmp_path.glob("http-*.md"))) == 1


def test_resume_et_masquage_unitaires(tmp_path):
    rapport = Rapport("essai")
    rapport.ajouter("a", "Contrôle sur api.exemple.test", "reussi", "https://api.exemple.test/x")
    rapport.ajouter("b", "Autre", "echoue", "secret-ignore")
    preuves.masquer_rapport(rapport, preuves.remplacements_hotes(api=API, frontend=FRONT))
    assert rapport.controles[0].libelle == "Contrôle sur api" and rapport.controles[0].valeur == "https://api/x"
    chemin = preuves.ecrire_resume(rapport, tmp_path, "abc1234")
    texte = chemin.read_text(encoding="utf-8")
    assert "secret-ignore" not in texte and "1 réussi(s), 1 échoué(s)" in texte and chemin.name.startswith("essai-") and chemin.suffix == ".md"
    assert preuves.commit_courant() in ("inconnu",) or preuves.commit_courant().isalnum()


# --------------------------------------------------------------------------- configuration


SENTINELLE_SERVICE = "SENTINELLE-CLE-DE-SERVICE-0123456789"
SENTINELLE_SEL = "SENTINELLE-SEL-DE-HACHAGE-0123456789"


def variables_valides(**surcharges) -> dict[str, str]:
    base = {
        "ENV": "production", "DATABASE_URL": "postgresql://ragsco_app:mot-de-passe-app-123@db.projetprod.supabase.co:5432/postgres",
        "SUPABASE_URL": SUPABASE, "SUPABASE_SERVICE_KEY": SENTINELLE_SERVICE, "CORS_ORIGINS": FRONT, "ADMIN_EMAIL": "admin@exemple.test",
        "IP_SEL": SENTINELLE_SEL, "CANARI_PROMPT": "SENTINELLE-CANARI-0123456789", "PROXY_RANG_IP": "1", "OPENAI_API_KEY": "SENTINELLE-CLE-OPENAI-0123456789",
        "NEXT_PUBLIC_API_URL": API, "NEXT_PUBLIC_SUPABASE_URL": SUPABASE, "NEXT_PUBLIC_SUPABASE_ANON_KEY": "eyJhbGciOiJIUzI1NiJ9." + base64.urlsafe_b64encode(b'{"role":"anon"}').decode().rstrip("=") + ".signature-anon",
    }
    base.update(surcharges)
    return {k: v for k, v in base.items() if v is not None}


def verifier_config(valeurs, exemple=frozenset(), **options) -> Rapport:
    return configuration.verifier_configuration(valeurs, noms_exemple=set(exemple), **options)


def tout_le_texte(rapport: Rapport) -> str:
    return rapport.en_texte() + rapport.en_json()


def test_configuration_valide_sans_echec_ni_fuite():
    rapport = verifier_config(variables_valides(), exemple={"ENV", "DATABASE_URL"}, projets_developpement=("devproj",))
    assert echecs(rapport) == [] and rapport.code_sortie == 0
    assert statut(rapport, "configuration_valide") == "reussi" and statut(rapport, "supabase_production") == "reussi" and statut(rapport, "cors_origines") == "reussi"
    assert statut(rapport, "next_public_sans_secret") == "reussi" and statut(rapport, "next_public_autorisees") == "reussi"
    texte = tout_le_texte(rapport)
    for secret in (SENTINELLE_SERVICE, SENTINELLE_SEL, "mot-de-passe-app-123", "SENTINELLE-CANARI"):
        assert secret not in texte


def test_configuration_variable_manquante_ou_invalide_par_nom_sans_valeur():
    rapport = verifier_config(variables_valides(DATABASE_URL=None, ADMIN_EMAIL="", LIMITE_IP_PAR_MINUTE="SENTINELLE-NON-NUMERIQUE"))
    lignes = " | ".join(c.valeur for c in rapport.controles if c.id.startswith("configuration_invalide"))
    assert "DATABASE_URL" in lignes and "ADMIN_EMAIL" in lignes and "LIMITE_IP_PAR_MINUTE" in lignes
    assert rapport.code_sortie == 1 and "SENTINELLE-NON-NUMERIQUE" not in tout_le_texte(rapport)
    incoherent = verifier_config(variables_valides(RESUME_SEUIL="2", RESUME_FENETRE="9"))  # combinaison dangereuse : le validateur de core/config.py la refuse
    assert any("RESUME_SEUIL" in c.valeur for c in incoherent.controles if c.statut == "echoue")


def test_configuration_ne_lit_ni_l_environnement_du_processus_ni_un_service(monkeypatch):
    monkeypatch.setenv("DEBUG", "true")
    monkeypatch.setenv("LIMITE_IP_ACTIVE", "false")
    monkeypatch.setenv("ADMIN_EMAIL", "autre@exemple.test")
    rapport = verifier_config(variables_valides())
    assert echecs(rapport) == [] and statut(rapport, "debug_inactif") == "reussi"  # l'environnement du processus n'est pas lu


@pytest.mark.parametrize(
    ("surcharge", "controle"),
    [
        ({"DEBUG": "true"}, "debug_inactif"),
        ({"CORS_ORIGINS": "*"}, "cors_origines"),
        ({"CORS_ORIGINS": FRONT + ",*"}, "cors_origines"),
        ({"CORS_ORIGINS": "http://localhost:3000"}, "cors_origines"),
        ({"CORS_ORIGINS": "https://localhost:3000"}, "cors_origines"),
        ({"CORS_ORIGINS": "http://front.exemple.test"}, "cors_origines"),
        ({"CORS_ORIGINS": FRONT + ",https://autre.exemple.test"}, "cors_origines"),
        ({"ENV": "local"}, "env_production"),
        ({"SUPABASE_URL": "http://projetprod.supabase.co"}, "supabase_production"),
        ({"SUPABASE_URL": "https://devproj.supabase.co"}, "supabase_production"),
        ({"NEXT_PUBLIC_SERVICE_KEY": "x"}, "next_public_sans_secret"),
        ({"NEXT_PUBLIC_PARTAGE": SENTINELLE_SERVICE}, "next_public_sans_secret"),
        ({"NEXT_PUBLIC_PARTAGE": "sk-proj-abcdefghijklmnopqrstuvwx"}, "next_public_sans_secret"),
        ({"NEXT_PUBLIC_AUTRE": "valeur"}, "next_public_autorisees"),
    ],
)
def test_configuration_refus(surcharge, controle):
    rapport = verifier_config(variables_valides(**surcharge), projets_developpement=("devproj",))
    assert controle in echecs(rapport) and rapport.code_sortie == 1
    texte = tout_le_texte(rapport)
    for secret in (SENTINELLE_SERVICE, SENTINELLE_SEL, "sk-proj-abcdefghij", "localhost:3000", "autre.exemple.test"):
        assert secret not in texte, secret


def test_configuration_plusieurs_origines_prevues_sont_admises_si_declarees():
    deux = FRONT + ",https://autre.exemple.test"
    assert "cors_origines" not in echecs(verifier_config(variables_valides(CORS_ORIGINS=deux), origines_prevues=(FRONT, "https://autre.exemple.test/")))
    assert "cors_origines" in echecs(verifier_config(variables_valides(CORS_ORIGINS=deux), origines_prevues=(FRONT,)))


def test_configuration_jwt_service_role_dans_une_variable_publique():
    service = "eyJhbGciOiJIUzI1NiJ9." + base64.urlsafe_b64encode(b'{"role":"service_role"}').decode().rstrip("=") + ".signature-service"
    rapport = verifier_config(variables_valides(NEXT_PUBLIC_SUPABASE_ANON_KEY=service))
    assert "next_public_sans_secret" in echecs(rapport) and service not in tout_le_texte(rapport)
    assert "next_public_sans_secret" not in echecs(verifier_config(variables_valides()))  # la clé anon reste admise


def test_configuration_avertissements_langsmith_exemple_et_variables_inconnues():
    rapport = verifier_config(variables_valides(LANGSMITH_API_KEY="lsv2_pt_0123456789abcdef0123", VARIABLE_INVENTEE="1"), exemple={"ENV", "OPENAI_API_KEY", "TAVILY_API_KEY"})
    assert statut(rapport, "langsmith_desactive") == "avertissement"
    assert statut(rapport, "variables_exemple") == "avertissement" and "TAVILY_API_KEY" in next(c.valeur for c in rapport.controles if c.id == "variables_exemple")
    assert statut(rapport, "variables_inconnues") == "avertissement" and "VARIABLE_INVENTEE" in next(c.valeur for c in rapport.controles if c.id == "variables_inconnues")
    assert "lsv2_pt_0123456789abcdef0123" not in tout_le_texte(rapport) and rapport.code_sortie == 0  # des avertissements ne font pas échouer
    assert statut(verifier_config(variables_valides(), exemple=None) if False else configuration.verifier_configuration(variables_valides(), noms_exemple=None), "variables_exemple") == "avertissement"


def test_configuration_lecture_du_fichier_et_commande(tmp_path, capsys):
    fichier = tmp_path / ".env.production.local"
    lignes = [f"{k}={v}" if " " not in v else f'{k}="{v}"' for k, v in variables_valides(DEBUG="true", CORS_ORIGINS="*").items()]
    fichier.write_text("# commentaire\nexport LANGSMITH_TRACING=false # note\n" + "\n".join(lignes) + "\n", encoding="utf-8")
    exemple = tmp_path / ".env.example"
    exemple.write_text("# x\nENV=\nDATABASE_URL=\nOPENAI_API_KEY=\n", encoding="utf-8")
    valeurs = configuration.lire_fichier_env(fichier)
    assert valeurs["DEBUG"] == "true" and valeurs["LANGSMITH_TRACING"] == "false" and valeurs["SUPABASE_SERVICE_KEY"] == SENTINELLE_SERVICE
    assert configuration.noms_de_l_exemple(exemple) == {"ENV", "DATABASE_URL", "OPENAI_API_KEY"} and configuration.noms_de_l_exemple(tmp_path / "absent") is None
    code = main(["configuration", "--fichier", str(fichier), "--exemple", str(exemple), "--projet-developpement", "devproj", "--sortie", str(tmp_path / "preuves"), "--commit", "abc1234"])
    sortie = capsys.readouterr()
    assert code == 1 and "[échoué] DEBUG inactif" in sortie.out and "[échoué] CORS_ORIGINS" in sortie.out and "Code de sortie : 1" in sortie.out
    resume = next((tmp_path / "preuves").glob("configuration-*.md")).read_text(encoding="utf-8")
    for secret in (SENTINELLE_SERVICE, SENTINELLE_SEL, "mot-de-passe-app-123"):
        assert secret not in sortie.out + sortie.err + resume
    assert "Commit : abc1234" in resume and "echoué" not in resume


def test_configuration_fichier_introuvable(tmp_path, capsys):
    assert main(["configuration", "--fichier", str(tmp_path / "absent.env"), "--sans-resume"]) == 2
    assert "illisible" in capsys.readouterr().err


# --------------------------------------------------------------------------- bundle


def faux_jwt(role: str, signature: str = "signature-factice") -> str:
    entete = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').decode().rstrip("=")
    charge = base64.urlsafe_b64encode(json.dumps({"role": role, "iss": "supabase"}).encode()).decode().rstrip("=")
    return f"{entete}.{charge}.{signature}"


SECRETS = {"SUPABASE_SERVICE_KEY": SENTINELLE_SERVICE, "IP_SEL": SENTINELLE_SEL}


def examiner(fichiers, secrets=SECRETS) -> Rapport:
    return bundle.examiner(fichiers, secrets, CONFIGURATION)


def test_bundle_propre_avec_la_seule_cle_anon():
    rapport = examiner([("(page)", "<html></html>"), ("/_next/static/chunks/a.js", f'const k="{faux_jwt("anon")}"; const u="NEXT_PUBLIC_API_URL";')])
    assert echecs(rapport) == [] and rapport.code_sortie == 0
    assert statut(rapport, "bundle_jwt") == "reussi" and statut(rapport, "bundle_secrets_exacts") == "reussi" and rapport.donnees["fichiers_examines"] == 2


@pytest.mark.parametrize(
    ("contenu", "controle", "fragment_valeur"),
    [
        (f'x="{SENTINELLE_SERVICE}"', "bundle_secrets_exacts", SENTINELLE_SERVICE),
        (f'x="{SENTINELLE_SEL}"', "bundle_secrets_exacts", SENTINELLE_SEL),
        ('x="sk-proj-abcdefghijklmnopqrstuvwxyz0123"', "bundle_motifs", "sk-proj-abcdefghij"),
        ('x="tvly-0123456789abcdefghij"', "bundle_motifs", "tvly-0123456789"),
        ('x="postgresql://u:mdp-secret@hote/db"', "bundle_motifs", "mdp-secret"),
        (f'x="{faux_jwt("service_role", "signature-secrete-xyz")}"', "bundle_jwt", "signature-secrete-xyz"),
        (f'a="{faux_jwt("anon", "signature-un-1")}"; b="{faux_jwt("anon", "signature-deux-2")}"', "bundle_jwt", "signature-deux-2"),
        ('const k = process.env.NEXT_PUBLIC_SECRET_THING;', "bundle_variables_publiques", None),
    ],
)
def test_bundle_chaque_secret_fait_echouer_sans_afficher_la_valeur(contenu, controle, fragment_valeur):
    rapport = examiner([("/_next/static/chunks/fuite.js", contenu)])
    assert controle in echecs(rapport) and rapport.code_sortie == 1
    texte = tout_le_texte(rapport)
    assert "fuite.js" in texte  # le fichier est affiché
    if fragment_valeur:
        assert fragment_valeur not in texte  # jamais la valeur
    if controle == "bundle_secrets_exacts":
        assert "SUPABASE_SERVICE_KEY" in texte or "IP_SEL" in texte
    if controle == "bundle_motifs":
        assert "cle_openai" in texte or "cle_tavily" in texte or "chaine_connexion_postgres" in texte
    if controle == "bundle_jwt" and "service_role" in contenu:
        assert "service_role" in texte


def test_bundle_mot_de_passe_de_base_cherche_dans_les_fichiers():
    secrets = motif_secrets = bundle.motifs.secrets_de_connexion({"DATABASE_URL": "postgresql://u:mot-de-passe-base-42@h/db"}, 8)
    rapport = examiner([("/_next/static/a.js", 'x="mot-de-passe-base-42"')], secrets)
    assert "bundle_secrets_exacts" in echecs(rapport) and "mot-de-passe-base-42" not in tout_le_texte(rapport) and "DATABASE_URL (mot de passe)" in tout_le_texte(rapport)
    assert motif_secrets


def test_bundle_sans_fichier_sans_secret_et_sans_jwt():
    assert "bundle_fichiers" in echecs(examiner([]))
    rapport = examiner([("a.js", "rien")], {})
    assert statut(rapport, "bundle_secrets_fournis") == "avertissement" and statut(rapport, "bundle_jwt") == "avertissement" and rapport.code_sortie == 0


def faux_front(defaut: str | None = None) -> httpx.Client:
    pages = {
        "/": '<html><script src="/_next/static/chunks/main.js"></script><link rel="preload" href="/_next/static/chunks/prefetch.js" as="script"></html>',
        "/_next/static/chunks/main.js": 'import("/_next/static/chunks/lazy.js"); const u="NEXT_PUBLIC_API_URL"',
        "/_next/static/chunks/prefetch.js": f'k="{faux_jwt("anon")}"',
        "/_next/static/chunks/lazy.js": f'x="{SENTINELLE_SERVICE}"' if defaut == "secret" else "x=1",
    }

    def repondre(requete: httpx.Request) -> httpx.Response:
        assert requete.url.host == "front.exemple.test"
        chemin = requete.url.path
        return httpx.Response(200, text=pages[chemin]) if chemin in pages else httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(repondre), follow_redirects=True)


def arguments_bundle(tmp_path: Path, **plus) -> Namespace:
    base = dict(front=FRONT, dossier=None, page_connexion="/", fichier_variables=None, masquer=False, json=False, configuration=None, sortie=str(tmp_path), sans_resume=False, commit="abc1234")
    return Namespace(**{**base, **plus})


def test_bundle_telecharge_la_page_ses_scripts_et_les_chunks_references():
    fichiers, erreurs = bundle.telecharger(faux_front(), FRONT, "/", CONFIGURATION, dormir=lambda s: None)
    assert [nom for nom, _ in fichiers] == ["(page)", "/_next/static/chunks/main.js", "/_next/static/chunks/prefetch.js", "/_next/static/chunks/lazy.js"] and erreurs == []
    assert all("exemple.test" not in nom for nom, _ in fichiers)  # chemins sans nom de domaine


def test_commande_bundle_url_reussit_puis_echoue_si_un_script_porte_un_secret(tmp_path, capsys):
    environ = {"SUPABASE_SERVICE_KEY": SENTINELLE_SERVICE, "IP_SEL": SENTINELLE_SEL}
    assert bundle.lancer(arguments_bundle(tmp_path), client=faux_front(), environ=environ, dormir=lambda s: None) == 0
    capsys.readouterr()
    code = bundle.lancer(arguments_bundle(tmp_path, json=True), client=faux_front("secret"), environ=environ, dormir=lambda s: None)
    sortie = capsys.readouterr()
    assert code == 1 and "lazy.js" in sortie.out and "SUPABASE_SERVICE_KEY" in sortie.out and SENTINELLE_SERVICE not in sortie.out + sortie.err
    resumes = sorted(tmp_path.glob("bundle-*.md"))
    assert len(resumes) >= 1
    for resume in resumes:
        texte = resume.read_text(encoding="utf-8")
        assert SENTINELLE_SERVICE not in texte and "exemple.test" not in texte and "Commit : abc1234" in texte


def test_commande_bundle_page_illisible(tmp_path, capsys):
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    assert bundle.lancer(arguments_bundle(tmp_path, sans_resume=True), client=client, environ={}, dormir=lambda s: None) == 1
    assert "[échoué] Fichiers publics examinés" in capsys.readouterr().out


def test_commande_bundle_dossier_local_et_cartes(tmp_path, capsys):
    dossier = tmp_path / "static"
    (dossier / "chunks").mkdir(parents=True)
    (dossier / "chunks" / "a.js").write_text(f'k="{SENTINELLE_SERVICE}"', encoding="utf-8")
    (dossier / "chunks" / "a.js.map").write_text('{"version":3}', encoding="utf-8")
    environ = {"SUPABASE_SERVICE_KEY": SENTINELLE_SERVICE}
    code = bundle.lancer(arguments_bundle(tmp_path, front=None, dossier=str(dossier), sans_resume=True), environ=environ)
    sortie = capsys.readouterr().out
    assert code == 1 and "chunks/a.js" in sortie and SENTINELLE_SERVICE not in sortie and "[avertissement] Aucune carte .map" in sortie
    assert bundle.lancer(arguments_bundle(tmp_path, front=None, dossier=str(tmp_path / "absent"), sans_resume=True), environ=environ) == 2


def test_commande_bundle_lit_les_secrets_d_un_fichier_de_variables(tmp_path, capsys):
    dossier = tmp_path / "static"
    dossier.mkdir()
    (dossier / "a.js").write_text(f'k="{SENTINELLE_SEL}"', encoding="utf-8")
    fichier = tmp_path / "prod.env"
    fichier.write_text(f"IP_SEL={SENTINELLE_SEL}\n", encoding="utf-8")
    code = bundle.lancer(arguments_bundle(tmp_path, front=None, dossier=str(dossier), fichier_variables=str(fichier), sans_resume=True), environ={})
    assert code == 1 and SENTINELLE_SEL not in capsys.readouterr().out


def test_motifs_et_role_du_jwt():
    assert bundle.motifs.role_du_jwt(faux_jwt("anon")) == "anon" and bundle.motifs.role_du_jwt("a.b.c") is None
    assert bundle.motifs.chercher_motifs("rien de special ici") == []
    assert bundle.motifs.secrets_depuis_variables({"IP_SEL": "court", "OPENAI_API_KEY": "x" * 20}, 8) == {"OPENAI_API_KEY": "x" * 20}
    # OpenRouter accepté en production (2026-11-24) : sa clé est protégée comme celle d'OpenAI.
    assert bundle.motifs.secrets_depuis_variables({"OPENROUTER_API_KEY": "y" * 20}, 8) == {"OPENROUTER_API_KEY": "y" * 20}


def test_aucun_secret_dans_les_fichiers_de_test_de_la_commande():
    # Les « secrets » des tests sont des sentinelles factices ; le code de la commande ne contient aucune clé réelle.
    for nom in ("motifs", "bundle", "configuration", "verification_http", "preuves"):
        contenu = (Path(__file__).resolve().parents[1] / "app" / "exploitation" / f"{nom}.py").read_text(encoding="utf-8")
        for motif in bundle.motifs.MOTIFS.values():
            if motif.pattern.startswith("postgres"):
                continue
            assert not motif.search(contenu), nom
        assert not bundle.motifs.JWT.search(contenu), nom
    assert str(uuid.uuid4())  # (garde l'import utilisé)
