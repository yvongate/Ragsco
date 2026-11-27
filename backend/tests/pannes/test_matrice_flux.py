"""Story 7.10 : matrice AD-39, lignes « question » (petit modèle, notation, embeddings, pgvector, Tavily, génération, contrôle de sortie).

Chaque ligne est jouée par le VRAI routeur (`POST /sessions/{id}/messages`) et le VRAI pipeline (`PipelineReel`) sur la vraie base de test, avec les simulateurs de ports en
panne, dans une boucle à horloge simulée (délais d'AD-39 réels, franchis instantanément). Assertions COMMUNES : un seul nouvel essai au plus (le simulateur compte les
appels), code attendu, état du message attendu, question conservée, aucune réponse inventée, aucune Source sans passage, Session et historique intacts, aucun secret ni
trace de pile dans une erreur, `request_id` dans une réponse d'erreur, action « Renvoyer » (même `client_message_id`) sans doublon.

Lancement : `docker compose run --rm -T backend pytest -q tests/pannes/test_matrice_flux.py`.
"""

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable

import pytest

from app.ports.embedder import EmbedderIndisponible, EmbedderQuotaEpuise
from app.ports.llm_client import LLMIndisponible, LLMQuotaEpuise
from app.ports.web_search import WebSearchIndisponible
from tests.fakes.embedder_faux import FauxEmbedder
from tests.fakes.llm_client_faux import FauxLLMClient
from tests.fakes.retriever_faux import FauxRetriever, panne_recherche, passage
from tests.fakes.web_search_faux import FauxWebSearch
from tests.test_notation_decision import notes_json
from tests.test_profil_auth import lire
from tests.test_sessions_questions import QUESTION, analyser, creer, envoyer, messages, nb, session_en_base, trames

SECRETS = ("postgresql://", "postgres:", "sk-", "Traceback", "SELECT ", "INSERT ", "localhost", 'File "', "supabase.co", "tvly-")
SORTIE_OK = ['{"question_autonome": "Q ?"}']
SUITE = "Quelle est la suite ?"


@dataclass
class Cas:
    code: str | None = None  # `FOURNISSEUR_IA_INDISPONIBLE`... (503 JSON ou événement `erreur`) ; None : pas d'erreur
    http: int = 200  # 503 : panne avant la création des messages
    message: str = "erreur"  # état de la réponse : erreur, retiree, ok
    texte: str = ""  # texte reçu conservé
    suivi: bool = False  # 2e question (avec contexte) : la panne est installée après la 1re
    motif: str | None = None  # motif de retrait
    fin: dict = field(default_factory=dict)  # champs attendus de l'événement `fin` (réponse dégradée sans erreur)
    stall: float = 0.0  # secondes simulées au moins écoulées
    renvoi: bool = True  # « Renvoyer » proposé (panne) : même client_message_id, sans doublon
    fabrique: Callable[[], dict] = dict  # ports en panne : llm, embedder, retriever, web_search
    reparer: Callable = lambda banc: None  # retire la panne avant le renvoi
    verifier: Callable = lambda banc: None  # compteurs d'appels : un seul nouvel essai au plus


def _egal(valeur, attendu):
    assert valeur == attendu, (valeur, attendu)


def _borne(valeur, maximum):
    assert 1 <= valeur <= maximum, (valeur, maximum)  # au plus un nouvel essai (deux tentatives), jamais zéro : la panne a bien été rencontrée


async def _bloque():
    await asyncio.sleep(3600)


def _llm(**attributs) -> FauxLLMClient:
    llm = FauxLLMClient()
    for nom, valeur in attributs.items():
        setattr(llm, nom, valeur)
    return llm


def _trois(**attributs) -> FauxRetriever:
    retriever = FauxRetriever([passage(1), passage(2), passage(3)])
    for nom, valeur in attributs.items():
        setattr(retriever, nom, valeur)
    return retriever


def _web(**attributs) -> FauxWebSearch:
    web = FauxWebSearch([])
    for nom, valeur in attributs.items():
        setattr(web, nom, valeur)
    return web


def _remettre(**valeurs) -> Callable:
    def appliquer(banc) -> None:
        for chemin, valeur in valeurs.items():
            objet, _, nom = chemin.partition(".")
            setattr(getattr(banc, objet), nom, valeur)

    return appliquer


REPARE_REECRITURE = _remettre(**{"llm.sorties_reecriture": SORTIE_OK, "llm.tentatives_reecriture": 0})
NON_RETRAIT = {"statut": "retiree"}
MIXTE_SANS_WEB = {"statut": "ok", "decision": "mixte", "issue": "ok", "web_non_consulte": True}


def _generation(**attributs) -> dict:
    return {"llm": _llm(sorties_notation=[notes_json(3, 3, 3)], **attributs), "retriever": _trois()}


CAS = [
    # --- petit modèle (classification, réécriture) : 503 JSON avant la création des messages
    pytest.param(Cas("FOURNISSEUR_IA_INDISPONIBLE", 503, fabrique=lambda: {"llm": _llm(sorties_reecriture=[LLMIndisponible("hs")])}, reparer=REPARE_REECRITURE,
                     verifier=lambda b: _borne(b.llm.tentatives_reecriture, 2)), id="petit_modele.classification_indisponible", marks=pytest.mark.matrice("petit_modele.classification_indisponible")),
    pytest.param(Cas("FOURNISSEUR_IA_INDISPONIBLE", 503, fabrique=lambda: {"llm": _llm(sorties_reecriture=["pas du json"])}, reparer=REPARE_REECRITURE,
                     verifier=lambda b: _egal(b.llm.tentatives_reecriture, 2)), id="petit_modele.sortie_non_conforme", marks=pytest.mark.matrice("petit_modele.sortie_non_conforme")),
    pytest.param(Cas("FOURNISSEUR_IA_INDISPONIBLE", 503, stall=15.0, fabrique=lambda: {"llm": _llm(sorties_reecriture=[3600.0])}, reparer=REPARE_REECRITURE,
                     verifier=lambda b: _borne(b.llm.tentatives_reecriture, 2)), id="petit_modele.delai_15s", marks=pytest.mark.matrice("petit_modele.delai_15s")),
    pytest.param(Cas("IA_CREDIT_EPUISE", 503, fabrique=lambda: {"llm": _llm(sorties_reecriture=[LLMQuotaEpuise("quota")])}, reparer=REPARE_REECRITURE,
                     verifier=lambda b: _egal(b.llm.tentatives_reecriture, 1)), id="petit_modele.quota", marks=pytest.mark.matrice("petit_modele.quota")),
    pytest.param(Cas("FOURNISSEUR_IA_INDISPONIBLE", 503, suivi=True, reparer=REPARE_REECRITURE, verifier=lambda b: _borne(b.llm.tentatives_reecriture, 1)),
                 id="petit_modele.reecriture_avec_contexte", marks=pytest.mark.matrice("petit_modele.reecriture_avec_contexte")),
    # --- notation (Reranker) : sortie invalide = note 0 ; indisponible = panne
    pytest.param(Cas(message="ok", renvoi=False, fin={"statut": "ok", "issue": "AUCUNE_SOURCE_FIABLE", "decision": "web"},
                     fabrique=lambda: {"llm": _llm(sorties_notation=["pas du json"]), "retriever": _trois()}, verifier=lambda b: _egal(b.llm.tentatives_notation, 2)),
                 id="notation.sortie_invalide_note_0", marks=pytest.mark.matrice("notation.sortie_invalide_note_0")),
    pytest.param(Cas("FOURNISSEUR_IA_INDISPONIBLE", fabrique=lambda: {"llm": _llm(sorties_notation=[LLMIndisponible("hs")]), "retriever": _trois()},
                     reparer=_remettre(**{"llm.sorties_notation": None}), verifier=lambda b: _egal(b.llm.appels_flux, [])),
                 id="notation.indisponible", marks=pytest.mark.matrice("notation.indisponible")),
    pytest.param(Cas("FOURNISSEUR_IA_INDISPONIBLE", stall=15.0, fabrique=lambda: {"llm": _llm(sorties_notation=[3600.0]), "retriever": _trois()},
                     reparer=_remettre(**{"llm.sorties_notation": None, "llm.tentatives_notation": 0}), verifier=lambda b: _egal(b.llm.appels_flux, [])),
                 id="notation.delai_15s", marks=pytest.mark.matrice("notation.delai_15s")),
    pytest.param(Cas("IA_CREDIT_EPUISE", fabrique=lambda: {"llm": _llm(sorties_notation=[LLMQuotaEpuise("quota")]), "retriever": _trois()},
                     reparer=_remettre(**{"llm.sorties_notation": None}), verifier=lambda b: (_egal(b.llm.tentatives_notation, 1), _egal(b.llm.appels_flux, []))),
                 id="notation.credit_epuise", marks=pytest.mark.matrice("notation.credit_epuise")),
    # --- embeddings et pgvector : panne, aucune réponse inventée
    pytest.param(Cas("RECHERCHE_INDISPONIBLE", fabrique=lambda: {"embedder": _embedder(echec=EmbedderIndisponible("hs"))}, reparer=_remettre(**{"embedder.echec": None}),
                     verifier=lambda b: _egal(b.llm.appels_flux, [])), id="embeddings.indisponible", marks=pytest.mark.matrice("embeddings.indisponible")),
    pytest.param(Cas("IA_CREDIT_EPUISE", fabrique=lambda: {"embedder": _embedder(echec=EmbedderQuotaEpuise("quota"))}, reparer=_remettre(**{"embedder.echec": None}),
                     verifier=lambda b: (_egal(len(b.embedder.appels), 1), _egal(b.llm.appels_flux, []))), id="embeddings.credit_epuise", marks=pytest.mark.matrice("embeddings.credit_epuise")),
    pytest.param(Cas("RECHERCHE_INDISPONIBLE", stall=10.0, fabrique=lambda: {"embedder": _embedder(avant_appel=_bloque)}, reparer=_remettre(**{"embedder.avant_appel": None}),
                     verifier=lambda b: _borne(len(b.embedder.appels), 2)), id="embeddings.delai_10s", marks=pytest.mark.matrice("embeddings.delai_10s")),
    pytest.param(Cas("RECHERCHE_INDISPONIBLE", fabrique=lambda: {"retriever": _trois(pannes=[panne_recherche(), panne_recherche()])}, reparer=_remettre(**{"retriever.pannes": []}),
                     verifier=lambda b: _egal(len(b.retriever.appels), 2)), id="pgvector.indisponible", marks=pytest.mark.matrice("pgvector.indisponible")),
    pytest.param(Cas("RECHERCHE_INDISPONIBLE", stall=10.0, fabrique=lambda: {"retriever": _trois(avant_recherche=_bloque)}, reparer=_remettre(**{"retriever.avant_recherche": None}),
                     verifier=lambda b: _egal(len(b.retriever.appels), 2)), id="pgvector.delai_10s", marks=pytest.mark.matrice("pgvector.delai_10s")),
    # --- Tavily : mixte = cours seuls ; web seule = aveu
    pytest.param(Cas(message="ok", renvoi=False, fin=MIXTE_SANS_WEB, fabrique=lambda: {"llm": _llm(sorties_notation=[notes_json(2, 0, 0)]), "retriever": _trois(), "web_search": _web(panne=WebSearchIndisponible("hs"))},
                     verifier=lambda b: _egal(len(b.web_search.appels), 1)), id="tavily.mixte_indisponible", marks=pytest.mark.matrice("tavily.mixte_indisponible")),
    pytest.param(Cas(message="ok", renvoi=False, stall=8.0, fin=MIXTE_SANS_WEB, fabrique=lambda: {"llm": _llm(sorties_notation=[notes_json(2, 0, 0)]), "retriever": _trois(), "web_search": _web(delai=3600.0)},
                     verifier=lambda b: _egal(len(b.web_search.appels), 1)), id="tavily.mixte_delai_8s", marks=pytest.mark.matrice("tavily.mixte_delai_8s")),
    pytest.param(Cas(message="ok", renvoi=False, fin={"statut": "ok", "decision": "web", "issue": "AUCUNE_SOURCE_FIABLE", "web_non_consulte": True},
                     fabrique=lambda: {"llm": _llm(sorties_notation=[notes_json(0, 0, 0)]), "retriever": _trois(), "web_search": _web(panne=WebSearchIndisponible("hs"))},
                     verifier=lambda b: (_egal(len(b.web_search.appels), 1), _egal(b.llm.appels_flux, []))), id="tavily.web_indisponible", marks=pytest.mark.matrice("tavily.web_indisponible")),
    # --- génération : premier jeton à 20 s, coupure, quota
    pytest.param(Cas("FOURNISSEUR_IA_INDISPONIBLE", stall=20.0, fabrique=lambda: _generation(scenarios_flux=[[3600.0, "trop tard"]]), reparer=_remettre(**{"llm.scenarios_flux": []}),
                     verifier=lambda b: _egal(len(b.llm.appels_flux), 2)), id="generation.premier_jeton_20s", marks=pytest.mark.matrice("generation.premier_jeton_20s")),
    pytest.param(Cas("FOURNISSEUR_IA_INDISPONIBLE", texte="Début de réponse", fabrique=lambda: _generation(scenarios_flux=[["Début ", "de réponse", LLMIndisponible("coupure")]]),
                     reparer=_remettre(**{"llm.scenarios_flux": []}), verifier=lambda b: _egal(len(b.llm.appels_flux), 1)), id="generation.coupure_en_cours_de_flux", marks=pytest.mark.matrice("generation.coupure_en_cours_de_flux")),
    pytest.param(Cas("IA_CREDIT_EPUISE", fabrique=lambda: _generation(scenarios_flux=[[LLMQuotaEpuise("quota")]]), reparer=_remettre(**{"llm.scenarios_flux": []}),
                     verifier=lambda b: _egal(len(b.llm.appels_flux), 1)), id="generation.quota", marks=pytest.mark.matrice("generation.quota")),
    # --- contrôle de sortie : échec fermé, retrait `verification_indisponible`, jamais « vérifié »
    pytest.param(Cas(message="retiree", motif="verification_indisponible", renvoi=False, stall=15.0, fin=NON_RETRAIT, fabrique=lambda: _generation(sorties_fondement=[3600.0]),
                     verifier=lambda b: _borne(b.llm.tentatives_fondement, 2)), id="controle_sortie.delai_15s", marks=pytest.mark.matrice("controle_sortie.delai_15s")),
    pytest.param(Cas(message="retiree", motif="verification_indisponible", renvoi=False, fin=NON_RETRAIT, fabrique=lambda: _generation(sorties_fondement=["pas du json"]),
                     verifier=lambda b: _egal(b.llm.tentatives_fondement, 2)), id="controle_sortie.sortie_non_conforme", marks=pytest.mark.matrice("controle_sortie.sortie_non_conforme")),
    pytest.param(Cas(message="retiree", motif="verification_indisponible", renvoi=False, fin=NON_RETRAIT, fabrique=lambda: _generation(sorties_fondement=[LLMIndisponible("hs")]),
                     verifier=lambda b: _egal(b.llm.tentatives_fondement, 1)), id="controle_sortie.indisponible", marks=pytest.mark.matrice("controle_sortie.indisponible")),
]


def _embedder(**attributs) -> FauxEmbedder:
    embedder = FauxEmbedder()
    for nom, valeur in attributs.items():
        setattr(embedder, nom, valeur)
    return embedder


def _etat(banc, session_id) -> dict:
    return {"messages": messages(banc.dsn, session_id), "session": session_en_base(banc.dsn, session_id), "sources": nb(banc.dsn, "sources_citees")}


def _assistants(banc, session_id):
    return lire(banc.dsn, "SELECT statut, contenu, motif_retrait FROM messages WHERE session_id = %s AND role = 'assistant' ORDER BY cree_le, id", (session_id,))


def _evenements(reponse) -> list[tuple[str, dict]]:
    assert reponse.status_code == 200, reponse.text
    return [analyser(b) for b in trames(reponse.text)]


def _sans_secret(texte: str, banc) -> None:
    for secret in (*SECRETS, banc.dsn, banc.dsn_app):
        assert secret not in texte, f"fuite dans une réponse d'erreur : {secret[:12]}"


@pytest.mark.pannes
@pytest.mark.filterwarnings("ignore:The executor did not finishing joining")
@pytest.mark.parametrize("cas", CAS)
def test_ligne_de_la_matrice_jouee_par_le_vrai_routeur_et_le_vrai_pipeline(cas: Cas, fabrique_pannes):
    banc = fabrique_pannes(**cas.fabrique())
    session_id = creer(banc)
    if cas.suivi:  # la 1re question aboutit (le contexte existe), la panne est installée pour la 2e
        assert _evenements(envoyer(banc, session_id, QUESTION))[-1][0] == "fin"
        banc.llm.sorties_reecriture, banc.llm.tentatives_reecriture = [LLMIndisponible("hs")], 0
    avant = _etat(banc, session_id)
    texte_question = SUITE if cas.suivi else QUESTION
    identifiant = uuid.uuid4()
    reponse = envoyer(banc, session_id, texte_question, cmid=identifiant)
    apres = _etat(banc, session_id)
    cas.verifier(banc)
    # --- le temps est SIMULÉ : aucune attente réelle de 5, 8, 10, 15 ou 20 secondes
    assert banc.boucles[-1].avance >= cas.stall - 0.5 and time.monotonic() - banc.debut < 30, (banc.boucles[-1].avance, cas.stall)
    if cas.http != 200:  # panne avant la création des messages : 503 JSON, rien d'écrit, question conservée dans le compositeur (« Renvoyer »)
        assert reponse.status_code == cas.http, reponse.text
        corps = reponse.json()
        assert corps["code"] == cas.code and corps["request_id"] and set(corps) <= {"code", "message", "request_id", "details", "retry_after"}
        _sans_secret(reponse.text, banc)
        assert apres == avant  # Session et historique intacts (lignes, titre, maj_le, Sources)
    else:
        evenements = _evenements(reponse)
        noms, derniere = [n for n, _ in evenements], evenements[-1]
        ligne = _assistants(banc, session_id)[-1]
        if cas.code is not None:  # panne en cours de flux : événement `erreur` de type `panne`, texte reçu conservé
            assert derniere == ("erreur", {"type": "panne", "code": cas.code})
            assert not {"fin", "sources", "citations"} & set(noms)
            _sans_secret(reponse.text, banc)
            assert ligne[0] == "erreur" and ligne[1] == cas.texte and apres["sources"] == avant["sources"]  # aucune réponse inventée, aucune Source sans passage
        else:
            assert derniere[0] == "fin", noms
            assert {k: derniere[1][k] for k in cas.fin} == cas.fin, derniere[1]
            assert ligne[0] == cas.message and ligne[2] == cas.motif
            if cas.message == "retiree":  # jamais « vérifié » : contenu vidé, événement `retrait`, aucune Source renvoyée
                assert ligne[1] == "" and "sources" not in noms and "retrait" in noms  # une Réponse retirée conserve ses Sources en base (3.8) mais ne les renvoie jamais
            if cas.fin.get("issue") == "AUCUNE_SOURCE_FIABLE":  # aveu : aucun texte du modèle
                assert ligne[1] == "" and "sources" not in noms and not banc.llm.appels_flux
            if cas.fin.get("web_non_consulte"):
                assert "erreur" not in noms  # une dégradation n'est pas une erreur
        question = [m for m in apres["messages"] if m[0] == "utilisateur"][-1]
        assert question[1] == texte_question and question[2] == "ok" and question[3] == identifiant  # la question reste dans la session
    if cas.renvoi:  # « Renvoyer » : même `client_message_id`, rejoue sans doublon
        cas.reparer(banc)
        rejeu = envoyer(banc, session_id, texte_question, cmid=identifiant)
        assert _evenements(rejeu)[-1][0] == "fin", rejeu.text
        finales = messages(banc.dsn, session_id)
        questions = [m for m in finales if m[0] == "utilisateur" and m[3] == identifiant]
        assert len(questions) == 1
        assert [m[2] for m in finales if m[0] == "assistant" and m[4] == questions[0][5]].count("ok") == 1
