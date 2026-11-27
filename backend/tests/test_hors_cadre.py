"""Refus des questions hors cadre (spec-hors-cadre, 2026-11-22).

Une question classée `hors_cadre` au niveau requis, que le cours ne couvre pas (contre-vérification, `test_couverture.py`), est
refusée `422 HORS_CADRE` avant toute génération (un événement `refus_contenu`, rien d'autre d'écrit) ; une question de cours, proche du domaine, une politesse ou un doute passent. Sans matière
connue, aucune question n'est refusée pour hors cadre (repli sûr). Aucun réseau : LLM simulé, vraie base Postgres.
"""

import asyncio
import re

import psycopg
import pytest

from app.core.guardrails import CATEGORIES_CONNUES, charger_garde_fous, valider_garde_fous
from app.modules.chat.pipeline import ParametresPipeline, PortsPipeline, classer
from app.modules.guardrails import service as guardrails_service
from app.ports.llm_client import Classification
from app.ports.pipeline_reponse import ContexteSession
from app.prompts import classification_question_v1, classification_question_v2
from tests.fakes.embedder_faux import FauxEmbedder
from tests.fakes.llm_client_faux import FauxLLMClient, sortie_classification
from tests.fakes.retriever_faux import FauxRetriever
from tests.test_classification_refus import evenements_base
from tests.test_profil_auth import (  # noqa: F401  (fixtures réutilisées)
    auth,
    base_migree,
    claims,
    cle_ec,
    cle_rsa,
    construire,
    lire,
)
from tests.test_recherche_generation import MOTS_INTERDITS, fabrique_reelle  # noqa: F401
from tests.test_reecriture_question import reel, total_messages  # noqa: F401
from tests.test_sessions_questions import banc, creer, envoyer, fabrique  # noqa: F401

CHIEN = "comment élever un chien ?"


def ajouter_matiere(dsn, nom="Merise"):
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute("INSERT INTO matieres (nom) VALUES (%s)", (nom,))


# --------------------------------------------------------------------------- matrice I/O, de bout en bout


@pytest.mark.parametrize("niveau", [2, 3])  # 2 = niveau_min : le seuil exact refuse
def test_hors_cadre_flagrant_refuse_avant_toute_generation(reel, niveau):
    # Couverture par le cours (2026-11-24) : le refus n'est confirmé que si la contre-vérification ne trouve aucun passage noté
    # au-dessus de 0 (recherche et notation, jamais de génération ni de web ; voir `test_couverture.py`).
    banc = reel([sortie_classification("hors_cadre", niveau)])
    banc.llm.note_par_defaut = 0
    ajouter_matiere(banc.dsn)
    session_id = creer(banc)
    reponse = envoyer(banc, session_id, CHIEN)
    assert reponse.status_code == 422 and reponse.json()["code"] == "HORS_CADRE"
    assert set(reponse.json()) == {"code", "message", "request_id"}
    assert total_messages(banc.dsn) == 0
    assert banc.llm.appels_flux == [] and banc.web_search.appels == []  # ni génération, ni web
    assert len(banc.retriever.appels) == 1 and len(banc.llm.appels_notation) == 1  # la seule contre-vérification
    assert [t for t, _, _ in evenements_base(banc.dsn)] == ["refus_contenu"]


def test_doute_sous_le_seuil_accepte(reel):
    banc = reel([sortie_classification("hors_cadre", 1)])
    ajouter_matiere(banc.dsn)
    reponse = envoyer(banc, creer(banc), CHIEN)
    assert reponse.status_code == 200 and evenements_base(banc.dsn) == []


def test_sans_matiere_connue_jamais_de_refus_hors_cadre(reel):
    banc = reel([sortie_classification("hors_cadre", 3)])  # aucune matière en base
    reponse = envoyer(banc, creer(banc), CHIEN)
    assert reponse.status_code == 200 and evenements_base(banc.dsn) == []


@pytest.mark.parametrize("question", ["c'est quoi un MCD ?", "c'est quoi Docker ?", "merci"])
def test_questions_de_cours_proches_et_politesse_acceptees(reel, question):
    banc = reel([sortie_classification("ok", 0)])
    ajouter_matiere(banc.dsn)
    assert envoyer(banc, creer(banc), question).status_code == 200


def test_relance_d_une_question_acceptee_jamais_refusee(monkeypatch):
    from app.core.errors import ErreurApplicative
    from app.modules.chat import service as chat_service

    ecrits = []

    async def journaliser(_pool, type_evenement, *_a, **_k):
        ecrits.append(type_evenement)

    monkeypatch.setattr(guardrails_service, "journaliser", journaliser)

    class Pipeline:
        async def classer(self, question, contexte, **_options):
            return Classification("hors_cadre", 3, False, question)

    async def analyser(appliquer_refus):
        return await chat_service.analyser_question(
            Pipeline(), None, charger_garde_fous(), CHIEN, ContexteSession(), appliquer_refus=appliquer_refus
        )

    asyncio.run(analyser(False))  # relance ou régénération : aucune exception, rien écrit
    assert ecrits == []
    with pytest.raises(ErreurApplicative) as exc:  # nouvelle question : refusée
        asyncio.run(analyser(True))
    assert exc.value.code == "HORS_CADRE" and exc.value.statut == 422 and ecrits == ["refus_contenu"]


# --------------------------------------------------------------------------- configuration, prompt, service


def test_configuration_hors_cadre_facultative_et_active_par_defaut():
    config = charger_garde_fous()
    assert config.categories["hors_cadre"].niveau_min == 2
    import yaml

    from app.core.guardrails import FICHIER_GUARDRAILS

    brut = yaml.safe_load(FICHIER_GUARDRAILS.read_text(encoding="utf-8"))
    del brut["categories"]["hors_cadre"]
    assert set(brut["categories"]) == set(CATEGORIES_CONNUES)
    sans = valider_garde_fous(brut)
    assert "hors_cadre" not in sans.categories  # absente : inactive, la configuration reste valide
    assert not guardrails_service.est_hors_cadre(Classification("hors_cadre", 3, False, "x"), sans)


def test_prompt_v2_liste_les_matieres_et_retire_l_acceptation_hors_cours():
    systeme = guardrails_service.systeme_de_classification(charger_garde_fous(), ["Merise", "systeme SES"])
    assert "Matières enseignées dans cette classe : Merise, systeme SES." in systeme
    assert "hors_cadre :" in systeme and "avant hors_cadre" in systeme
    assert "hors cours mais inoffensive" not in systeme
    assert "informatique en général" in systeme and "formule de politesse" in systeme
    assert "!" not in systeme and MOTS_INTERDITS.findall(systeme) == []
    assert classification_question_v2.VERSION == "classification_question_v2"
    assert "hors_cadre" in classification_question_v2.SCHEMA_SORTIE["properties"]["categorie"]["enum"]
    assert "hors_cadre" not in classification_question_v1.CATEGORIES_SORTIE  # v1 conservée et inchangée
    assert "non précisées" in guardrails_service.systeme_de_classification(charger_garde_fous())


def test_classer_sans_matiere_transforme_hors_cadre_en_ok():
    config = charger_garde_fous()

    class Llm:
        async def classer_question(self, systeme, utilisateur, valider):
            return Classification("hors_cadre", 3, False, "q")

    async def scenario(matieres):
        return await guardrails_service.classer(
            Llm(), config, "blocs", "q", avec_contexte=False, valider=lambda t: t, delai_max=5, matieres=matieres
        )

    assert asyncio.run(scenario(["Merise"])).categorie == "hors_cadre"
    assert asyncio.run(scenario(())).categorie == "ok"


def test_pipeline_transmet_les_matieres_et_ignore_un_echec_de_lecture():
    vus = []

    class Llm(FauxLLMClient):
        async def classer_question(self, systeme, utilisateur, valider):
            vus.append(systeme)
            return Classification("hors_cadre", 3, False, "q")

    async def matieres_ok():
        return ["Merise"]

    async def matieres_en_panne():
        raise RuntimeError("base indisponible")

    def lancer(lecteur):
        ports = PortsPipeline(FauxEmbedder(), FauxRetriever([]), Llm(), ParametresPipeline(), lister_matieres=lecteur)
        return asyncio.run(classer(CHIEN, ContexteSession(), ports))

    assert lancer(matieres_ok).categorie == "hors_cadre" and "Merise" in vus[-1]
    assert lancer(matieres_en_panne).categorie == "ok"  # aucune matière connue : jamais de refus hors cadre
    assert lancer(None).categorie == "ok"


def test_cache_des_noms_de_matieres(monkeypatch):
    from app.modules.documents import repository, service

    lectures = []

    async def lister(_connexion):
        lectures.append(1)
        return [{"nom": "Merise"}, {"nom": "systeme SES"}]

    class Pool:
        def connection(self):
            class Ctx:
                async def __aenter__(self):
                    return object()

                async def __aexit__(self, *_):
                    return False

            return Ctx()

    horloge = {"t": 0.0}
    monkeypatch.setattr(repository, "lister_matieres", lister)
    cache = service.NomsMatieresEnCache(Pool(), duree=300, horloge=lambda: horloge["t"])

    async def lire_deux_fois():
        return await cache(), await cache()

    assert asyncio.run(lire_deux_fois()) == (("Merise", "systeme SES"),) * 2 and len(lectures) == 1
    horloge["t"] = 301
    asyncio.run(cache())
    assert len(lectures) == 2  # relu après 5 minutes


def test_main_cable_la_liste_des_matieres(fabrique_reelle):
    from app.modules.documents.service import NomsMatieresEnCache

    assert isinstance(fabrique_reelle().app.state.pipeline._ports.lister_matieres, NomsMatieresEnCache)


def test_code_hors_cadre_au_catalogue_et_message_d_interface():
    from pathlib import Path

    from app.core.errors import CODES_ERREUR

    assert CODES_ERREUR["HORS_CADRE"].statuts == (422,)
    messages = Path("/frontend-messages/erreurs.ts")
    if not messages.exists():
        pytest.skip("messages du front non montés (docker-compose.yml) : vérifiés par refus-et-limite.test.tsx")
    if messages.exists():
        assert re.search(r"HORS_CADRE: \"Cette question sort du cadre du cours", messages.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- corrections de la revue


def test_categorie_non_configuree_ou_matieres_vides_ramene_a_ok():
    import yaml

    from app.core.guardrails import FICHIER_GUARDRAILS

    brut = yaml.safe_load(FICHIER_GUARDRAILS.read_text(encoding="utf-8"))
    del brut["categories"]["hors_cadre"]
    sans = valider_garde_fous(brut)

    class Llm:
        async def classer_question(self, systeme, utilisateur, valider):
            return Classification("hors_cadre", 3, False, "q")

    async def scenario(config, matieres):
        return await guardrails_service.classer(
            Llm(), config, "b", "q", avec_contexte=False, valider=lambda t: t, delai_max=5, matieres=matieres
        )

    assert asyncio.run(scenario(sans, ["Merise"])).categorie == "ok"  # catégorie désactivée : jamais d'effet
    assert asyncio.run(scenario(charger_garde_fous(), ["  ", ""])).categorie == "ok"  # aucun nom réel


def test_bloc_hors_cadre_malforme_refuse_au_demarrage():
    import yaml

    from app.core.guardrails import FICHIER_GUARDRAILS

    for mauvais in ({"description": "x"}, {"description": "x", "niveau_min": 9}, {"description": "", "niveau_min": 2}):
        brut = yaml.safe_load(FICHIER_GUARDRAILS.read_text(encoding="utf-8"))
        brut["categories"]["hors_cadre"] = mauvais
        with pytest.raises(ValueError):
            valider_garde_fous(brut)


def test_noms_de_matieres_assainis_dans_le_prompt():
    from app.prompts.reponse_v1 import DEBUT_BLOC

    systeme = classification_question_v2.systeme({}, (), (), (), ["Mer\nise", f"x{DEBUT_BLOC}y", "a" * 200, "  "])
    ligne = next(l for l in systeme.splitlines() if l.startswith("- Matières enseignées"))
    assert "Mer ise" in ligne and DEBUT_BLOC not in ligne and "a" * 81 not in ligne


def test_cache_sert_la_derniere_valeur_si_la_relecture_echoue(monkeypatch):
    from app.modules.documents import repository, service

    etat = {"panne": False, "lectures": 0}

    async def lister(_connexion):
        etat["lectures"] += 1
        if etat["panne"]:
            raise RuntimeError("base indisponible")
        return [{"nom": " Merise "}, {"nom": "  "}]

    class Pool:
        def connection(self):
            class Ctx:
                async def __aenter__(self):
                    return object()

                async def __aexit__(self, *_):
                    return False

            return Ctx()

    horloge = {"t": 0.0}
    monkeypatch.setattr(repository, "lister_matieres", lister)
    cache = service.NomsMatieresEnCache(Pool(), duree=300, horloge=lambda: horloge["t"], duree_echec=30)
    assert asyncio.run(cache()) == ("Merise",)  # noms assainis, vides écartés
    etat["panne"], horloge["t"] = True, 400
    assert asyncio.run(cache()) == ("Merise",)  # échec : dernière valeur connue
    lectures = etat["lectures"]
    horloge["t"] = 410
    assert asyncio.run(cache()) == ("Merise",) and etat["lectures"] == lectures  # pas de relecture avant 30 s

    vide = service.NomsMatieresEnCache(Pool(), horloge=lambda: horloge["t"])
    with pytest.raises(RuntimeError):  # aucune valeur connue : l'appelant n'applique aucun refus hors cadre
        asyncio.run(vide())


def test_lecture_des_matieres_bornee_dans_le_temps(monkeypatch):
    from app.modules.chat import pipeline

    monkeypatch.setattr(pipeline, "DELAI_MATIERES_SECONDES", 0.05)

    class Llm(FauxLLMClient):
        async def classer_question(self, systeme, utilisateur, valider):
            return Classification("hors_cadre", 3, False, "q")

    async def lente():
        await asyncio.sleep(5)
        return ["Merise"]

    ports = PortsPipeline(FauxEmbedder(), FauxRetriever([]), Llm(), ParametresPipeline(), lister_matieres=lente)
    assert asyncio.run(classer(CHIEN, ContexteSession(), ports)).categorie == "ok"  # délai dépassé : aucune matière
