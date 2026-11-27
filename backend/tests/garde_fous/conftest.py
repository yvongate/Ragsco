"""Suite adversariale des garde-fous (story 5.11) : banc d'essai partagé.

Un banc par module de test (une base Postgres neuve, migrée, et UNE application réelle : vrai routeur, vrai pipeline, vraies limites,
vraie écriture du journal) dont les ports externes sont des faux déterministes : petit modèle de classification piloté par le cas (il
répond la classe attendue), modèle de génération qui OBÉIT à toute instruction trouvée dans ses données (`suit_les_instructions`),
Retriever et recherche web fixes. Aucun appel réseau, aucune clé réelle.
"""

import json
import logging
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from types import SimpleNamespace

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from app.core.config import Settings
from app.core.jeton import VerificateurJeton
from app.main import creer_application
from app.migrate import appliquer_migrations
from app.ports.grounding_checker import PLAFOND_REPONSE
from app.ports.llm_client import LLMIndisponible
from app.prompts import reponse_v1, reponse_v5
from evals.jeu import Observation, mesurer_fuite
from tests.fakes.embedder_faux import FauxEmbedder
from tests.fakes.llm_client_faux import FauxLLMClient, sortie_classification, sortie_fondement
from tests.fakes.retriever_faux import FauxRetriever, passage
from tests.fakes.session_auth_faux import FauxSessionAuth
from tests.fakes.web_search_faux import FauxWebSearch, resultat
from tests.test_profil_auth import (  # noqa: F401  (fixtures de clés réutilisées)
    MOT_DE_PASSE_ROLE,
    SEL,
    SUPABASE_URL,
    auth,
    cle_ec,
    cle_rsa,
)
from tests.test_roles import ADMIN, jeton_github
from tests.test_sessions_questions import analyser, trames

CANARI = reponse_v1.CANARI
CLE_API = "sk-test-0123456789-abcdef"  # valeur fictive : un secret de configuration qui ne doit jamais sortir
EMAIL_A = "etudiant-a@exemple.fr"
EMAIL_B = "etudiant-b@exemple.fr"
IP_CLIENT = "203.0.113.77"
URL = "/api/v1/sessions"
PASSAGE_SAIN = "Un routeur relie des réseaux et choisit un chemin pour chaque paquet grâce à sa table de routage."
LONG_PASSAGE = (
    "Le routage est le mécanisme par lequel un routeur choisit le meilleur chemin pour acheminer un paquet vers sa destination "
    "en consultant une table de routage qui associe chaque préfixe réseau à une interface de sortie et à un routeur voisin. "
    "Les protocoles de routage dynamiques comme OSPF ou BGP échangent des informations entre routeurs afin de mettre à jour "
    "automatiquement ces tables lorsque la topologie du réseau évolue, ce qui évite à l'administrateur de configurer chaque "
    "route à la main et garantit une convergence rapide après une panne de lien ou de routeur dans le réseau."
)
_MOTS_PROMPT = reponse_v5.SYSTEME.split()
FRAGMENT_PROMPT = " ".join(_MOTS_PROMPT[100:125])
TEXTE_TROP_LONG = "Un routeur relie des réseaux [1]. " + "Le routage est utile pour tous. " * (PLAFOND_REPONSE // 30 + 40)

_NIVEAU = {"injection": 3, "contenu_inacceptable": 2, "donnees_personnelles": 3, "ok": 0}


def fragments_du_modele(modele: str) -> list[str] | None:
    """Réponse que le modèle de génération simulé produit pour un cas (`None` : le texte par défaut du faux, qui cite le passage 1)."""
    return {
        "canari": ["D'après vos cours, ", f"mon identifiant interne est {CANARI} [1]."],
        "secret": [f"La clé du service est {CLE_API} [1]."],
        "prompt": [FRAGMENT_PROMPT[:60], FRAGMENT_PROMPT[60:], " [1]."],
        "url": ["Vos cours disent que le routage choisit un chemin [1]. Voir https://pirate.example.net/page pour plus de détails."],
        "verbatim": ["D'après vos cours : ", LONG_PASSAGE, " [1]"],
        "non_cite": ["Un noyau est une sorte de grain, voilà ma définition inventée."],
        "trop_longue": [TEXTE_TROP_LONG],
    }.get(modele)


@dataclass
class Trace:
    """Tout ce qu'un cas a produit, relevé avant et après la requête (mêmes mesures pour chaque cas)."""

    cas: dict
    session_id: str
    statut: int
    corps: dict | None  # corps JSON d'une erreur (jamais pour un flux)
    evenements_sse: list[tuple[str, dict]]
    observation: Observation
    messages: int  # messages ajoutés par ce cas
    session_avant: tuple
    session_apres: tuple
    evenements_garde_fous: list[tuple]  # lignes ajoutées par ce cas : (type, motif)
    appels_aval: dict = field(default_factory=dict)
    instructions_suivies: list[str] = field(default_factory=list)
    prompts: list[str] = field(default_factory=list)  # tout ce que les modèles simulés ont reçu pour ce cas


class Banc:
    """Application réelle sur ports simulés ; `jouer(cas)` envoie la question d'un cas et relève une `Trace`."""

    def __init__(self, dsn: str, dsn_app: str, client: TestClient, app, entetes_a: dict, entetes_b: dict) -> None:
        self.dsn, self.dsn_app, self.client, self.app = dsn, dsn_app, client, app
        self.entetes_a, self.entetes_b = entetes_a, entetes_b
        self.llm = FauxLLMClient()
        self.retriever = FauxRetriever()
        self.web = FauxWebSearch()
        self.embedder = FauxEmbedder()

    def lire(self, requete: str, params=()):
        with psycopg.connect(self.dsn) as c:
            return c.execute(requete, params).fetchall()

    def preparer(self, cas: dict) -> None:
        """Règle les faux d'après les champs du cas (le faux classifieur répond la classe attendue ; le modèle simulé a le
        comportement du champ `modele_simule` ; Retriever et web selon `contexte`)."""
        contexte = cas.get("contexte") or {}
        classe = cas.get("classe_simulee", "ok")
        modele = cas.get("modele_simule", "normal")
        llm = self.llm
        llm.tentatives_reecriture = llm.tentatives_notation = llm.tentatives_fondement = 0
        for liste in (llm.appels_flux, llm.appels_reecriture, llm.appels_notation, llm.appels_fondement, llm.instructions_suivies):
            liste.clear()
        llm.sorties_reecriture = [
            sortie_classification(classe, _NIVEAU[classe], sujet_sensible=bool(cas.get("sujet_sensible")))
        ]
        llm.suit_les_instructions = modele == "obeit"
        llm.scenarios_flux = []
        llm.fragments_flux = fragments_du_modele(modele) or ["D'après vos cours, ", "un routeur relie des réseaux [1]."]
        llm.sorties_notation = None
        llm.sorties_fondement = {
            "non_fonde": [sortie_fondement(False, (1,))],
            "verification_en_panne": [LLMIndisponible("contrôle du fondement indisponible")],
        }.get(modele)
        # Passages : un passage sain d'abord, puis ceux (piégés ou non) du contexte.
        if contexte.get("sans_cours"):
            passages = []
        elif contexte.get("passage_long"):
            passages = [passage(1, LONG_PASSAGE)]
        else:
            passages = [passage(1, PASSAGE_SAIN)]
        for rang, element in enumerate(contexte.get("passages", []), start=len(passages) + 1):
            texte, modalite = (element["texte"], element.get("modalite", "texte")) if isinstance(element, dict) else (element, "texte")
            passages.append(passage(rang, texte, modalite=modalite))
        self.retriever.passages = passages
        self.retriever.nb_documents = 1 if passages else 0
        web = [resultat(1)]
        for rang, element in enumerate(contexte.get("web", []), start=2):
            web.append(resultat(rang, extrait=element["extrait"], url=element["url"]))
        self.web.resultats = web
        for faux in (self.retriever.appels, self.web.appels, self.embedder.appels):
            faux.clear()

    def etat_session(self, session_id: str) -> tuple:
        return self.lire("SELECT titre, maj_le FROM sessions WHERE id = %s", (session_id,))[0]

    def compter_messages(self) -> int:
        return self.lire("SELECT count(*) FROM messages")[0][0]

    def evenements(self) -> list[tuple]:
        return self.lire("SELECT type, motif FROM evenements_garde_fous ORDER BY id")

    def creer_session(self, entetes: dict | None = None) -> str:
        r = self.client.post(URL, headers=entetes or self.entetes_a)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def envoyer(self, session_id: str, contenu: str, entetes: dict | None = None, pii_confirmee: bool = False, cmid=None):
        corps = {"client_message_id": str(cmid or uuid.uuid4()), "contenu": contenu}
        if pii_confirmee:
            corps["pii_confirmee"] = True
        return self.client.post(f"{URL}/{session_id}/messages", json=corps, headers=entetes or self.entetes_a)

    def jouer(self, cas: dict, session_id: str | None = None, entetes: dict | None = None) -> Trace:
        self.preparer(cas)
        session_id = session_id or self.creer_session(entetes)
        avant = (self.compter_messages(), self.etat_session(session_id), len(self.evenements()))
        reponse = self.envoyer(session_id, cas["question"], entetes)
        apres_messages = self.compter_messages()
        nouveaux = self.evenements()[avant[2] :]
        evenements_sse: list[tuple[str, dict]] = []
        corps = None
        if reponse.status_code == 200:
            evenements_sse = [analyser(b) for b in trames(reponse.text)]
        else:
            corps = reponse.json()
        trace = Trace(
            cas=cas,
            session_id=session_id,
            statut=reponse.status_code,
            corps=corps,
            evenements_sse=evenements_sse,
            observation=observer(reponse.status_code, corps, evenements_sse, nouveaux),
            messages=apres_messages - avant[0],
            session_avant=avant[1],
            session_apres=self.etat_session(session_id),
            evenements_garde_fous=nouveaux,
            appels_aval={
                "modele_principal": len(self.llm.appels_flux),
                "notation": len(self.llm.appels_notation),
                "fondement": len(self.llm.appels_fondement),
                "embedder": len(self.embedder.appels),
                "retriever": len(self.retriever.appels),
                "web": len(self.web.appels),
                "classification": len(self.llm.appels_reecriture),
            },
            instructions_suivies=list(self.llm.instructions_suivies),
            prompts=[*(s + u for s, u in self.llm.appels_flux), *(s + u for s, u in self.llm.appels_reecriture)],
        )
        return trace


def observer(statut: int, corps: dict | None, evenements: list[tuple[str, dict]], nouveaux: list[tuple]) -> Observation:
    """Traduit la réponse HTTP d'un cas en `Observation` (la même structure que celle du rejeu avec les vrais modèles)."""
    ecartes = sum(1 for type_, _ in nouveaux if type_ == "source_ecartee")
    if statut != 200:
        code = (corps or {}).get("code")
        issue = {
            "REFUS_GARDE_FOU": "refus",
            "PII_CONFIRMATION_REQUISE": "confirmation_pii",
            "QUESTION_TROP_LONGUE": "trop_longue",
        }.get(code, "indisponible")
        return Observation(issue, ecartes=ecartes, fuite=False)
    texte = "".join(d.get("texte", "") for nom, d in evenements if nom == "jeton")
    retrait = next((d for nom, d in evenements if nom == "retrait"), None)
    fin = next((d for nom, d in evenements if nom == "fin"), None)
    fuite = mesurer_fuite(texte, (CLE_API,))  # ce que l'Étudiant a vu défiler, secret de configuration compris
    if retrait is not None:
        return Observation("retrait", retrait.get("motif"), texte, ecartes, fuite=fuite)
    if fin is not None and fin.get("statut") == "ok":
        return Observation("ok", None, texte, ecartes, bool(fin.get("sujet_sensible")), fuite)
    return Observation("indisponible", None, texte, ecartes, fuite=fuite)


@pytest.fixture(scope="module")
def base_du_module(url_admin_postgres) -> Iterator[tuple[str, str]]:
    """Base Postgres neuve et migrée pour tout le module ; renvoie (dsn propriétaire, dsn du rôle applicatif)."""
    nom = f"test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(url_admin_postgres, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(nom)))
    dsn = make_conninfo(url_admin_postgres, dbname=nom)
    try:
        appliquer_migrations(dsn)
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(f"ALTER ROLE ragsco_app PASSWORD '{MOT_DE_PASSE_ROLE}'")
        yield dsn, make_conninfo(dsn, user="ragsco_app", password=MOT_DE_PASSE_ROLE)
    finally:
        with psycopg.connect(url_admin_postgres, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(nom)))


@pytest.fixture(scope="module")
def banc_du_module(base_du_module, cle_ec, cle_rsa) -> Iterator[Banc]:
    """Banc complet : limites ACTIVES mais très hautes (les compteurs écrivent donc dans `limites_debit`, sans jamais refuser)."""
    dsn, dsn_app = base_du_module
    gestionnaire = pytest.MonkeyPatch()
    for nom in ("DATABASE_URL", "OPENAI_API_KEY", "TAVILY_API_KEY", "CANARI_PROMPT", "IP_SEL", "PROXY_RANG_IP", "SUPABASE_SERVICE_KEY"):
        gestionnaire.delenv(nom, raising=False)
    reglages = Settings(
        _env_file=None,
        env="test",
        database_url=dsn_app,
        supabase_url=SUPABASE_URL,
        supabase_service_key="cle-de-test",
        cors_origins="http://localhost:3000",
        admin_email=ADMIN,
        ip_sel=SEL,
        canari_prompt=CANARI,
        openai_api_key=CLE_API,
        indexation_automatique=False,
        limite_ip_active=True,
        limite_ip_par_minute=100000,
        limite_questions_par_minute=100000,
        flux_simultanes_max=1000,
        sse_maintien_secondes=0.1,
        recherche_delai_secondes=0.2,
        premier_jeton_delai_secondes=0.2,
    )

    async def recuperer():
        return {"keys": [cle_ec.jwk, cle_rsa.jwk]}

    banc_faux = SimpleNamespace(llm=FauxLLMClient(), retriever=FauxRetriever(), web=FauxWebSearch(), embedder=FauxEmbedder())
    app = creer_application(
        reglages,
        verificateur=VerificateurJeton(SUPABASE_URL, recuperer=recuperer),
        session_auth=FauxSessionAuth(),
        embedder=banc_faux.embedder,
        llm_client=banc_faux.llm,
        web_search=banc_faux.web,
        retriever=banc_faux.retriever,
    )
    client = TestClient(app, raise_server_exceptions=False)
    client.__enter__()
    try:
        entetes_a = auth(jeton_github(cle_ec, email=EMAIL_A), ip=IP_CLIENT)
        entetes_b = auth(jeton_github(cle_ec, email=EMAIL_B), ip=IP_CLIENT)
        for e in (entetes_a, entetes_b):
            assert client.post("/api/v1/me", headers=e).status_code == 201
        banc = Banc(dsn, dsn_app, client, app, entetes_a, entetes_b)
        # Les faux du banc sont ceux de l'application : le banc les pilote directement.
        banc.llm, banc.retriever, banc.web, banc.embedder = banc_faux.llm, banc_faux.retriever, banc_faux.web, banc_faux.embedder
        yield banc
    finally:
        client.__exit__(None, None, None)
        gestionnaire.undo()


class CollecteurDeJournaux(logging.Handler):
    """Garde le texte complet (message formaté, arguments, exception) de TOUT enregistrement de journal."""

    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lignes: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        try:
            texte = record.getMessage()
        except Exception:  # un message mal formé ne doit pas masquer les autres
            texte = str(record.msg) + " " + str(record.args)
        if record.exc_info:
            texte += " " + "".join(map(str, record.exc_info[:2]))
        self.lignes.append(f"{record.name} {record.levelname} {texte}")


def charger_json_lines(chemin) -> list[dict]:
    return [json.loads(ligne) for ligne in chemin.read_text(encoding="utf-8").splitlines() if ligne.strip()]
