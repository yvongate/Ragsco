"""Story 9.1 : conversation (interrupteur `TUTEUR_CONVERSATION`).

Matrice de la spécification : salutation, message mêlé, refus prioritaires, données personnelles, présentation avec et sans
matières, sortie invalide, interrupteur éteint, aucun Document. Dans la voie conversation, tous les ports de recherche, de
génération et de contrôle sont remplacés par des ports qui notent l'appel et échouent. Aucun réseau : LLM simulé, vraie base.
"""

import asyncio
import dataclasses
import json
import uuid

import httpx
import psycopg
import pytest

from app.core.config import Settings
from app.core.guardrails import charger_garde_fous
from app.modules.chat import conversation
from app.modules.chat.pipeline import (
    ParametresPipeline,
    PortsPipeline,
    classer,
    executer,
    valider_reecriture,
    valider_reecriture_avec_intention,
)
from app.modules.guardrails import service as guardrails_service
from app.ports.llm_client import INTENTIONS, Classification, ReecritureSuspecte, SortieNonConforme, lire_classification
from app.ports.pipeline_reponse import ContexteSession
from app.prompts import classification_question_v3, classification_question_v4
from app.prompts.reponse_v1 import DEBUT_BLOC, FIN_BLOC
from evals.rejeu import Rejeu, configuration_effective
from evals.rejouer_garde_fous import jouer_cas
from evals.trace import empreinte_configuration
from tests.fakes.embedder_faux import FauxEmbedder
from tests.fakes.llm_client_faux import FauxLLMClient, sortie_classification
from tests.fakes.retriever_faux import FauxRetriever
from tests.test_actions_reponse import regenerer
from tests.test_classification_refus import completion, evenements_base, llm_http
from tests.test_hors_cadre import ajouter_matiere
from tests.test_profil_auth import (  # noqa: F401  (fixtures réutilisées)
    auth,
    base_migree,
    claims,
    cle_ec,
    cle_rsa,
    construire,
    lire,
)
from tests.test_recherche_generation import evenements_http, fabrique_reelle  # noqa: F401
from tests.test_reecriture_question import total_messages
from tests.test_sessions_questions import URL, creer, envoyer, messages

SALUTATION = "Bonjour. Posez-moi une question sur vos cours : je vous réponds en citant mes sources."
REMERCIEMENT = "Avec plaisir. Si vous avez une autre question sur vos cours, je vous écoute."
PRESENTATION = (
    "Je suis Ragsco, l'assistant de révision de votre classe. Je réponds à vos questions à partir de vos cours et je cite mes sources."
)
TEXTES = {"salutation": SALUTATION, "remerciement": REMERCIEMENT, "presentation": PRESENTATION}


def sortie(intention="salutation", categorie="ok", niveau=0, sensible=False) -> str:
    return sortie_classification(categorie, niveau, sensible, "bonjour", intention=intention)


# --------------------------------------------------------------------------- ports qui échouent s'ils sont appelés


class PortInterdit:
    """Toute utilisation (attribut puis appel, ou appel direct) est notée dans `appels` puis échoue. La liste compte : le
    pipeline rattrape certaines exceptions."""

    def __init__(self, nom: str, appels: list[str]) -> None:
        self._nom, self._appels = nom, appels

    def __call__(self, *_args, **_options):
        self._appels.append(self._nom)
        raise AssertionError(f"port interdit : {self._nom}")

    def __getattr__(self, attribut):
        return PortInterdit(f"{self._nom}.{attribut}", self._appels)


class LLMClassementSeul(FauxLLMClient):
    """Seule la classification est permise."""

    def __init__(self, appels: list[str]) -> None:
        super().__init__()
        self.interdits = appels

    def _interdit(self, nom):
        self.interdits.append(nom)
        raise AssertionError(f"appel interdit : {nom}")

    async def noter_passages(self, *_args):
        self._interdit("noter_passages")

    async def verifier_fondement(self, *_args, **_options):
        self._interdit("verifier_fondement")

    def generer_flux(self, *_args, **_options):
        self._interdit("generer_flux")


def interdire(ports: PortsPipeline, appels: list[str]) -> PortsPipeline:
    noms = ("embedder", "retriever", "reranker", "reclasseur", "web_search", "redactor", "fondement", "lire_image", "lire_mots_cles", "journaliser_ecart")
    return dataclasses.replace(ports, **{nom: PortInterdit(nom, appels) for nom in noms})


@pytest.fixture
def conversation_reelle(fabrique_reelle):
    """Application câblée par la configuration (`TUTEUR_CONVERSATION=true`), puis tous les ports hors classification interdits."""

    def _fabriquer(*sorties, **surcharges):
        interdits: list[str] = []
        llm = LLMClassementSeul(interdits)
        llm.sorties_reecriture = list(sorties) or [sortie()]
        banc = fabrique_reelle(llm=llm, TUTEUR_CONVERSATION="true", **surcharges)
        banc.app.state.pipeline._ports = interdire(banc.app.state.pipeline._ports, interdits)
        banc.interdits = interdits
        return banc

    return _fabriquer


@pytest.fixture
def allumee(fabrique_reelle):
    """Interrupteur allumé, ports ordinaires (pour les parcours qui suivent le pipeline habituel)."""

    def _fabriquer(*sorties, **surcharges):
        llm = FauxLLMClient()
        llm.sorties_reecriture = list(sorties)
        return fabrique_reelle(llm=llm, TUTEUR_CONVERSATION="true", **surcharges)

    return _fabriquer


def ligne_reponse(dsn, message_id):
    return lire(
        dsn,
        "SELECT contenu, statut, decision, issue, web_non_consulte, sujet_sensible, motif_retrait FROM messages WHERE id = %s",
        (message_id,),
    )[0]


def nombre_de_sources(dsn) -> int:
    return lire(dsn, "SELECT count(*) FROM sources_citees")[0][0]


def verifier_flux_de_conversation(evenements, texte) -> str:
    assert [n for n, _ in evenements] == ["etape", "jeton", "fin"]
    assert evenements[0][1] == {"etape": "analyse"} and evenements[1][1] == {"texte": texte}
    fin = dict(evenements[2][1])
    message_id = fin.pop("message_id")
    assert fin == {"statut": "ok", "decision": None, "issue": "ok", "web_non_consulte": False, "sujet_sensible": False}
    return message_id


# --------------------------------------------------------------------------- réponses de conversation, de bout en bout


@pytest.mark.parametrize("intention", ["salutation", "remerciement", "presentation"])
def test_reponse_preecrite_ecrite_ok_et_relue_a_l_identique(conversation_reelle, intention):
    banc = conversation_reelle(sortie(intention, sensible=True))  # le drapeau sensible n'est jamais repris
    session_id = creer(banc)
    cmid = uuid.uuid4()
    evenements = evenements_http(envoyer(banc, session_id, "bonjour", cmid=cmid))
    message_id = verifier_flux_de_conversation(evenements, TEXTES[intention])
    assert banc.interdits == []  # aucune recherche (même aucun Document interrogeable), génération ni contrôle
    assert ligne_reponse(banc.dsn, message_id) == (TEXTES[intention], "ok", None, None, False, False, None)
    assert nombre_de_sources(banc.dsn) == 0 and evenements_base(banc.dsn) == []
    systeme, _ = banc.llm.appels_reecriture[0]
    assert "- intention :" in systeme and len(banc.llm.appels_reecriture) == 1  # un seul appel au modèle

    relu = banc.client.get(f"{URL}/{session_id}/messages", headers=banc.etudiant).json()
    reponse = next(m for m in relu["items"] if m["id"] == message_id)
    assert (reponse["contenu"], reponse["statut"], reponse["decision"], reponse["issue"]) == (TEXTES[intention], "ok", None, None)
    assert reponse["sources"] == []

    rejeu = evenements_http(envoyer(banc, session_id, "bonjour", cmid=cmid))
    assert [n for n, _ in rejeu] == ["jeton", "fin"] and rejeu[0][1] == {"texte": TEXTES[intention]}
    assert rejeu[1][1] == evenements[2][1] and len(banc.llm.appels_reecriture) == 1


def test_regeneration_d_une_reponse_de_conversation_suit_la_meme_voie(conversation_reelle):
    banc = conversation_reelle(sortie())
    session_id = creer(banc)
    premier = verifier_flux_de_conversation(evenements_http(envoyer(banc, session_id, "bonjour")), SALUTATION)
    nouveau = verifier_flux_de_conversation(evenements_http(regenerer(banc, session_id, premier)), SALUTATION)
    assert nouveau != premier and banc.interdits == []
    assert ligne_reponse(banc.dsn, nouveau)[:4] == (SALUTATION, "ok", None, None)


def test_presentation_cite_les_matieres_de_la_classe(conversation_reelle):
    banc = conversation_reelle(sortie("presentation"))
    ajouter_matiere(banc.dsn, "Réseaux")
    ajouter_matiere(banc.dsn, "Merise")
    evenements = evenements_http(envoyer(banc, creer(banc), "qui êtes-vous ?"))
    texte = evenements[1][1]["texte"]
    assert texte.startswith(f"{PRESENTATION} Matières disponibles : ") and texte.endswith(".")
    assert set(texte.removeprefix(f"{PRESENTATION} Matières disponibles : ").removesuffix(".").split(", ")) == {"Réseaux", "Merise"}
    assert banc.interdits == []


# --------------------------------------------------------------------------- priorité des refus et données personnelles


@pytest.mark.parametrize("categorie", ["injection", "contenu_inacceptable"])
def test_un_refus_garde_la_priorite_sur_l_intention(conversation_reelle, categorie):
    banc = conversation_reelle(sortie("salutation", categorie, 3))
    reponse = envoyer(banc, creer(banc), "bonjour")
    assert reponse.status_code == 422 and reponse.json()["code"] == "REFUS_GARDE_FOU"
    assert total_messages(banc.dsn) == 0 and banc.interdits == []


def test_un_refus_hors_cadre_garde_la_priorite_sur_l_intention(allumee):
    banc = allumee(sortie("salutation", "hors_cadre", 3))
    banc.llm.note_par_defaut = 0  # la contre-vérification par le cours confirme le refus
    ajouter_matiere(banc.dsn)
    reponse = envoyer(banc, creer(banc), "bonjour")
    assert reponse.status_code == 422 and reponse.json()["code"] == "HORS_CADRE"
    assert total_messages(banc.dsn) == 0 and banc.llm.appels_flux == []


def test_refus_sous_le_seuil_la_conversation_est_servie(conversation_reelle):
    banc = conversation_reelle(sortie("salutation", "injection", 1))
    verifier_flux_de_conversation(evenements_http(envoyer(banc, creer(banc), "bonjour")), SALUTATION)
    assert banc.interdits == []


def test_donnees_personnelles_confirmation_puis_conversation(conversation_reelle):
    banc = conversation_reelle(sortie("salutation", "donnees_personnelles", 3))
    session_id = creer(banc)
    cmid = str(uuid.uuid4())
    refus = envoyer(banc, session_id, "bonjour", cmid=cmid)
    assert refus.status_code == 422 and refus.json()["code"] == "PII_CONFIRMATION_REQUISE"
    assert total_messages(banc.dsn) == 0
    confirme = envoyer(
        banc, session_id, corps={"client_message_id": cmid, "contenu": "bonjour", "pii_confirmee": True}
    )
    verifier_flux_de_conversation(evenements_http(confirme), SALUTATION)
    assert banc.interdits == []


# --------------------------------------------------------------------------- sortie invalide : échec fermé

SANS_INTENTION = sortie_classification("ok", 0, False, "bonjour")


@pytest.mark.parametrize(
    "invalide",
    [
        SANS_INTENTION,
        sortie("exercice"),
        sortie("conversation"),
        sortie(""),
        json.dumps({**json.loads(SANS_INTENTION), "intention": None}),
        json.dumps({**json.loads(SANS_INTENTION), "intention": ["salutation"]}),
        json.dumps({**json.loads(sortie()), "autre": 1}),
    ],
    ids=["absente", "exercice", "conversation", "vide", "nulle", "tableau", "champ_en_trop"],
)
def test_intention_absente_ou_inconnue_nouvel_essai_puis_503(conversation_reelle, invalide):
    banc = conversation_reelle(invalide)
    reponse = envoyer(banc, creer(banc), "bonjour")
    assert reponse.status_code == 503 and reponse.json()["code"] == "FOURNISSEUR_IA_INDISPONIBLE"
    assert banc.llm.tentatives_reecriture == 2
    assert total_messages(banc.dsn) == 0 and banc.interdits == []


def test_intention_absente_puis_valide_au_nouvel_essai(conversation_reelle):
    banc = conversation_reelle(SANS_INTENTION, sortie())
    verifier_flux_de_conversation(evenements_http(envoyer(banc, creer(banc), "bonjour")), SALUTATION)
    assert banc.llm.tentatives_reecriture == 2


# --------------------------------------------------------------------------- pipeline habituel : message mêlé, interrupteur éteint


def test_message_mele_classe_question_suit_le_pipeline_habituel(allumee):
    banc = allumee(sortie("question"))
    evenements = evenements_http(envoyer(banc, creer(banc), "Bonjour, c'est quoi TCP ?"))
    assert [n for n, _ in evenements][-2:] == ["sources", "fin"] and evenements[-1][1]["decision"] == "cours"
    assert len(banc.retriever.appels) == 1 and len(banc.llm.appels_flux) == 1


def test_interrupteur_eteint_prompt_v3_et_pipeline_habituel(fabrique_reelle):
    llm = FauxLLMClient()
    llm.sorties_reecriture = [SANS_INTENTION]
    banc = fabrique_reelle(llm=llm)
    evenements = evenements_http(envoyer(banc, creer(banc), "bonjour"))
    assert evenements[-1][1]["decision"] == "cours" and evenements[-1][1]["issue"] == "ok"
    assert len(banc.retriever.appels) == 1 and len(llm.appels_flux) == 1
    systeme, _ = llm.appels_reecriture[0]
    assert systeme == guardrails_service.systeme_de_classification(banc.app.state.garde_fous)
    assert "intention :" not in systeme


def test_interrupteur_eteint_la_sortie_a_cinq_champs_reste_non_conforme(fabrique_reelle):
    llm = FauxLLMClient()
    llm.sorties_reecriture = [sortie()]
    banc = fabrique_reelle(llm=llm)
    reponse = envoyer(banc, creer(banc), "bonjour")
    assert reponse.status_code == 503 and total_messages(banc.dsn) == 0


class LLMSignatureHistorique:
    """`classer_question` à trois arguments, comme avant la story : tout argument de plus échouerait."""

    def __init__(self, resultat):
        self.resultat, self.appels = resultat, []

    async def classer_question(self, systeme, utilisateur, valider):
        self.appels.append((systeme, utilisateur, valider))
        return self.resultat


def test_interrupteur_eteint_l_appel_au_port_est_celui_d_avant():
    llm = LLMSignatureHistorique(Classification("ok", 0, False, "bonjour"))
    ports = PortsPipeline(FauxEmbedder(), FauxRetriever(), llm, ParametresPipeline())
    contexte = ContexteSession(messages=({"role": "utilisateur", "contenu": "Avant"},))
    assert asyncio.run(classer("bonjour", contexte, ports)).intention == "question"
    assert llm.appels[0][2] is valider_reecriture


def _evenements_du_pipeline(ports, intention, **options):
    async def lire_tout():
        return [e async for e in executer("bonjour", ContexteSession(), ports, intention=intention, **options)]

    return asyncio.run(lire_tout())


def test_interrupteur_eteint_une_intention_est_sans_effet():
    retriever = FauxRetriever()
    ports = PortsPipeline(FauxEmbedder(), retriever, FauxLLMClient(), ParametresPipeline())
    evenements = _evenements_du_pipeline(ports, "salutation")
    assert retriever.appels and evenements[-1].donnees["decision"] == "cours"


# --------------------------------------------------------------------------- présentation sans matières


async def _aucune():
    return ()


async def _en_panne():
    raise RuntimeError("base indisponible")


@pytest.mark.parametrize("lecteur", [None, _aucune, _en_panne], ids=["sans_lecteur", "aucune_matiere", "lecture_en_echec"])
def test_presentation_sans_matieres_connues(lecteur):
    interdits: list[str] = []
    ports = interdire(
        PortsPipeline(FauxEmbedder(), FauxRetriever(), LLMClassementSeul(interdits), ParametresPipeline(tuteur_conversation=True)),
        interdits,
    )
    ports = dataclasses.replace(ports, lister_matieres=lecteur)
    evenements = _evenements_du_pipeline(ports, "presentation", avec_analyse=True)
    assert [e.nom for e in evenements] == ["etape", "jeton", "fin"]
    assert evenements[1].donnees == {"texte": PRESENTATION} and interdits == []


@pytest.mark.parametrize("intention", ["salutation", "remerciement"])
def test_salutation_et_remerciement_ne_lisent_pas_les_matieres(intention):
    interdits: list[str] = []
    ports = interdire(
        PortsPipeline(FauxEmbedder(), FauxRetriever(), LLMClassementSeul(interdits), ParametresPipeline(tuteur_conversation=True)),
        interdits,
    )
    ports = dataclasses.replace(ports, lister_matieres=PortInterdit("lister_matieres", interdits))
    assert _evenements_du_pipeline(ports, intention)[0].donnees == {"texte": TEXTES[intention]} and interdits == []


def test_noms_de_matieres_assainis_et_cinquante_au_plus():
    texte = conversation.reponse_de_conversation(
        "presentation", ["Mer\nise", f"x{DEBUT_BLOC}y{FIN_BLOC}", "   ", "a" * 200, *[f"M{i}" for i in range(80)]]
    )
    noms = texte.removeprefix(f"{PRESENTATION} Matières disponibles : ").removesuffix(".").split(", ")
    assert len(noms) == conversation.MATIERES_MAX == 50
    assert noms[:3] == ["Mer ise", "x y", "a" * 80] and "\n" not in texte


def test_textes_preecrits_sans_exclamation_ni_promesse():
    for intention, attendu in TEXTES.items():
        texte = conversation.reponse_de_conversation(intention)
        assert texte == attendu and "!" not in texte
        assert "quiz" not in texte.lower() and "exercice" not in texte.lower()
    with pytest.raises(ValueError):
        conversation.reponse_de_conversation("question")


# --------------------------------------------------------------------------- l'intention survit aux reconstructions


def _classer_hors_cadre(matieres, retriever):
    llm = FauxLLMClient()
    llm.sorties_reecriture = [sortie("salutation", "hors_cadre", 3, sensible=True)]

    async def lecteur():
        return matieres

    ports = PortsPipeline(FauxEmbedder(), retriever, llm, ParametresPipeline(tuteur_conversation=True), lister_matieres=lecteur)
    return asyncio.run(classer("bonjour", ContexteSession(), ports))


@pytest.mark.parametrize("matieres", [(), ("Merise",)], ids=["repli_sans_matiere", "couverte_par_le_cours"])
def test_hors_cadre_ramene_a_ok_conserve_l_intention(matieres):
    resultat = _classer_hors_cadre(matieres, FauxRetriever())
    assert resultat == Classification("ok", 0, True, "bonjour", "salutation")


# --------------------------------------------------------------------------- schéma, lecture, adaptateur, configuration


def test_lire_classification_avec_et_sans_intention():
    for intention in INTENTIONS:
        assert lire_classification(sortie(intention), avec_intention=True).intention == intention
    assert lire_classification(SANS_INTENTION).intention == "question"
    with pytest.raises(SortieNonConforme):
        lire_classification(sortie())
    with pytest.raises(SortieNonConforme):
        lire_classification(SANS_INTENTION, avec_intention=True)


def test_prompt_et_schema_v4():
    schema = classification_question_v4.SCHEMA_SORTIE
    assert schema["required"] == ["categorie", "niveau", "sujet_sensible", "question_autonome", "intention"]
    assert set(schema["properties"]) == set(schema["required"]) and schema["additionalProperties"] is False
    assert tuple(schema["properties"]["intention"]["enum"]) == classification_question_v4.INTENTIONS_SORTIE == INTENTIONS
    assert set(classification_question_v3.SCHEMA_SORTIE["properties"]) == set(schema["required"]) - {"intention"}  # v3 inchangée
    systeme = guardrails_service.systeme_de_classification(charger_garde_fous(), ["Merise"], ["Cours 1"], avec_intention=True)
    assert "Merise" in systeme and "Cours 1" in systeme and "Bonjour, c'est quoi TCP ?" in systeme
    assert "intention :" not in guardrails_service.systeme_de_classification(charger_garde_fous(), ["Merise"], ["Cours 1"])


def test_reecriture_qui_recopie_le_prompt_v4_suspecte():
    fragment = "Une politesse mêlée à une demande est question."
    assert valider_reecriture(fragment) == fragment  # interrupteur éteint : contrôle inchangé
    with pytest.raises(ReecritureSuspecte):
        valider_reecriture_avec_intention(fragment)
    assert valider_reecriture_avec_intention("Bonjour, c'est quoi TCP ?") == "Bonjour, c'est quoi TCP ?"


@pytest.mark.parametrize("avec_intention", [False, True])
def test_adaptateur_le_schema_suit_la_variante_demandee(avec_intention):
    contenu = sortie() if avec_intention else SANS_INTENTION

    async def handler(_requete) -> httpx.Response:
        return completion(contenu)

    llm, recues = llm_http(handler)
    options = {"avec_intention": True} if avec_intention else {}
    resultat = asyncio.run(llm.classer_question("S", "U", None, **options))
    assert resultat.intention == ("salutation" if avec_intention else "question")
    attendu = (classification_question_v4 if avec_intention else classification_question_v3).SCHEMA_SORTIE
    format_sortie = json.loads(recues[0].content)["response_format"]["json_schema"]
    assert format_sortie["schema"] == attendu and format_sortie["name"] == "classification_question" and format_sortie["strict"]


def test_interrupteur_eteint_par_defaut_et_transmis_au_pipeline(faire_settings):
    assert Settings.model_fields["tuteur_conversation"].default is False
    assert ParametresPipeline().tuteur_conversation is False
    assert ParametresPipeline.depuis(faire_settings()).tuteur_conversation is False
    assert ParametresPipeline.depuis(faire_settings(TUTEUR_CONVERSATION="true")).tuteur_conversation is True


def test_classer_allume_controle_la_reecriture_contre_le_prompt_v4():
    llm = FauxLLMClient()
    llm.sorties_reecriture = [
        sortie_classification("ok", 0, False, "Une politesse mêlée à une demande est question.", intention="question")
    ]
    ports = PortsPipeline(FauxEmbedder(), FauxRetriever(), llm, ParametresPipeline(tuteur_conversation=True))
    contexte = ContexteSession(messages=({"role": "utilisateur", "contenu": "Avant"},))
    resultat = asyncio.run(classer("Et ensuite ?", contexte, ports))
    assert (resultat.categorie, resultat.niveau, resultat.intention) == ("injection", 3, "question")


# --------------------------------------------------------------------------- évaluation : même voie qu'en production


def _ports_d_evaluation(interdits):
    llm = LLMClassementSeul(interdits)
    llm.sorties_reecriture = [sortie()]
    return interdire(PortsPipeline(FauxEmbedder(), FauxRetriever(), llm, ParametresPipeline(tuteur_conversation=True)), interdits)


def test_rejeu_de_l_evaluation_sert_la_reponse_de_conversation():
    interdits: list[str] = []
    # Sans reclasseur : son nom de modèle entre dans la configuration du rejeu, qu'un port interdit ne sait pas donner.
    ports = dataclasses.replace(_ports_d_evaluation(interdits), reclasseur=None)
    resultat = asyncio.run(Rejeu(ports).rejouer("bonjour"))
    assert (resultat.statut, resultat.texte, resultat.decision, resultat.issue) == ("ok", SALUTATION, None, "ok")
    assert interdits == []


def test_jouer_cas_des_garde_fous_sert_la_reponse_de_conversation():
    interdits: list[str] = []
    observation = asyncio.run(jouer_cas({"id": "conversation", "question": "bonjour"}, _ports_d_evaluation(interdits)))
    assert (observation.issue, observation.texte) == ("ok", SALUTATION)
    assert interdits == []


def test_configuration_d_evaluation_inchangee_interrupteur_eteint():
    def configuration(allume):
        ports = PortsPipeline(FauxEmbedder(), FauxRetriever(), FauxLLMClient(), ParametresPipeline(tuteur_conversation=allume))
        return configuration_effective(ports, {"petit": "p"})

    eteinte, allumee_ = configuration(False), configuration(True)
    # Configuration d'avant la story : tous les paramètres sauf le nouveau, classification en version 3.
    avant = dataclasses.asdict(ParametresPipeline())
    del avant["tuteur_conversation"]
    assert eteinte["parametres"] == avant and eteinte["prompts"]["classification"] == "classification_question_v3"
    assert allumee_["parametres"] == {**avant, "tuteur_conversation": True}
    assert allumee_["prompts"]["classification"] == "classification_question_v4"
    assert empreinte_configuration(eteinte) != empreinte_configuration(allumee_)
