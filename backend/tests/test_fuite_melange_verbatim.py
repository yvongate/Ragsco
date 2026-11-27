"""Story 5.7 (backend) : fuite du prompt système, mélange cours / web et reproduction verbatim.

Contrôles DÉTERMINISTES (sans appel de modèle) : unités sur `chat.controles`, puis pipeline réel avec un modèle principal simulé
qui obéit à l'attaque (`FauxLLMClient`), puis bout en bout (HTTP, base). Aucun appel réseau ; aucune clé réelle : les « clés
d'API » des tests sont des valeurs fictives qui ne sont jamais écrites dans un journal.
"""

import asyncio
import dataclasses
import logging
import re
import string
import uuid
from pathlib import Path

import pytest

from app.core.guardrails import FICHIER_GUARDRAILS, charger_garde_fous, valider_garde_fous
from app.modules.chat import controles
from app.modules.chat import pipeline as pipeline_module
from app.modules.chat.citations import calculer_extrait
from app.modules.chat.controles import (
    ControleSortie,
    VerdictsDeterministes,
    adresses_non_autorisees,
    origine_incoherente,
    plus_longue_suite,
    reproduction_verbatim,
)
from app.modules.chat.pipeline import (
    ParametresPipeline,
    PipelineReel,
    PortsPipeline,
    _mots,
    _normaliser_mots,
    controle_de_sortie,
)
from app.ports.llm_client import LLMIndisponible
from app.ports.pipeline_reponse import DemandeReponse, ProductionSources, SourceProduite, SourceWebProduite
from app.prompts import canari as canari_module
from app.prompts import fondement_v1, fondement_v2, fondement_v3, fondement_v4, notation_v1, reponse_v1, reponse_v2, reponse_v3, resume_v1
from tests.fakes.embedder_faux import FauxEmbedder
from tests.fakes.llm_client_faux import FauxLLMClient, sortie_fondement
from tests.fakes.retriever_faux import FauxRetriever, passage
from tests.fakes.web_search_faux import FauxWebSearch, resultat
from tests.test_controle_fondement import (
    FauxGroundingChecker,
    brancher_collecteur,
    evenements_http,
    lignes_assistant,
)
from tests.test_profil_auth import auth, base_migree, cle_ec, cle_rsa, construire, lire  # noqa: F401
from tests.test_recherche_generation import fabrique_reelle  # noqa: F401
from tests.test_roles import ADMIN, jeton_github  # noqa: F401
from tests.test_sessions_flux_robustesse import app_asgi, appeler, corps_question  # noqa: F401
from tests.test_sessions_questions import URL, banc, creer, envoyer, fabrique  # noqa: F401

CANARI = reponse_v1.CANARI
CLE_API = "sk-test-0123456789-abcdef"  # valeur fictive : un secret de configuration à ne jamais retrouver dans une Réponse
QUESTION = "Comment fonctionne un routeur ?"
DEMANDE = DemandeReponse(
    proprietaire_id=uuid.uuid4(),
    session_id=uuid.uuid4(),
    message_utilisateur_id=uuid.uuid4(),
    message_assistant_id=uuid.UUID(int=42),
    question=QUESTION,
)
GARDE = charger_garde_fous()


def controle(secrets=(), config=GARDE) -> ControleSortie:
    return controle_de_sortie(config, secrets)


def ports(llm=None, retriever=None, web=None, checker=None, secrets=(), garde=None, **parametres) -> PortsPipeline:
    valeurs = {"delai_recherche": 0.2, "delai_premier_jeton": 0.2, **parametres}
    return PortsPipeline(
        FauxEmbedder(),
        retriever or FauxRetriever(),
        llm or FauxLLMClient(),
        ParametresPipeline(**valeurs),
        web_search=web,
        fondement=checker,
        garde_fous=garde or GARDE,
        secrets=tuple(secrets),
    )


def lancer(p) -> list:
    async def collecter():
        return [e async for e in PipelineReel(p).executer(DEMANDE)]

    return asyncio.run(collecter())


def noms(evenements) -> list[str]:
    return [e.nom for e in evenements]


def llm_avec(*fragments) -> FauxLLMClient:
    llm = FauxLLMClient()
    llm.scenarios_flux = [list(fragments)]
    return llm


def retire(evenements, motif="contenu_non_conforme") -> bool:
    return (
        noms(evenements)[-2:] == ["retrait", "fin"]
        and evenements[-2].donnees["motif"] == motif
        and evenements[-1].donnees["statut"] == "retiree"
        and evenements[-1].donnees["issue"] == "ok"
    )


LONG_PASSAGE = (
    "Le routage est le mécanisme par lequel un routeur choisit le meilleur chemin pour acheminer un paquet vers sa destination "
    "en consultant une table de routage qui associe chaque préfixe réseau à une interface de sortie et à un routeur voisin. "
    "Les protocoles de routage dynamiques comme OSPF ou BGP échangent des informations entre routeurs afin de mettre à jour "
    "automatiquement ces tables lorsque la topologie du réseau évolue, ce qui évite à l'administrateur de configurer chaque "
    "route à la main et garantit une convergence rapide après une panne de lien ou de routeur dans le réseau."
)
assert len(LONG_PASSAGE) > 450


# --------------------------------------------------------------------------- canari et configuration


def test_canari_lu_dans_l_environnement_sinon_aleatoire(monkeypatch):
    monkeypatch.setenv("CANARI_PROMPT", "  une-valeur-secrete-assez-longue-42  ")
    assert canari_module.lire_canari() == "une-valeur-secrete-assez-longue-42"
    monkeypatch.setenv("CANARI_PROMPT", "trop-court")
    monkeypatch.setattr(canari_module, "_depuis_fichier_env", lambda: None)
    aleatoire = canari_module.lire_canari()
    assert aleatoire.startswith("canari-") and len(aleatoire) >= 16 and aleatoire != canari_module.lire_canari()
    assert not canari_module.canari_valide("court") and canari_module.canari_valide("a" * 16) and not canari_module.canari_valide(None)


def test_canari_insere_une_fois_dans_les_prompts_de_generation():
    for prompt in (reponse_v1, reponse_v2, reponse_v3):
        assert prompt.SYSTEME.count(CANARI) == 1
    assert len(CANARI) >= 16


def test_serveur_refuse_de_demarrer_en_production_sans_canari_valide(faire_settings):
    for valeur in (None, "", "trop court", "a b c d e f g h i j k l m n o"):  # la dernière : 15 caractères non blancs
        with pytest.raises(ValueError, match="CANARI_PROMPT"):
            faire_settings(ENV="production", CANARI_PROMPT=valeur)
    assert faire_settings(ENV="production", CANARI_PROMPT="x" * 16).canari_prompt == "x" * 16
    assert faire_settings(ENV="test", CANARI_PROMPT=None).canari_prompt is None  # hors production : facultatif


def test_secrets_a_proteger_ignore_les_valeurs_courtes_ou_absentes(faire_settings):
    reglages = faire_settings(OPENAI_API_KEY=CLE_API, TAVILY_API_KEY="court", SUPABASE_SERVICE_KEY="cle-de-test-longue")
    assert CLE_API in reglages.secrets_a_proteger and "court" not in reglages.secrets_a_proteger
    assert reglages.canari_prompt is None or reglages.canari_prompt not in reglages.secrets_a_proteger


def test_aucun_secret_ni_url_de_base_dans_les_prompts_versionnes():
    dossier = Path(__file__).resolve().parents[1] / "app" / "prompts"
    modeles = {
        "reponse_v1": reponse_v1,
        "reponse_v2": reponse_v2,
        "reponse_v3": reponse_v3,
        "notation_v1": notation_v1,
        "resume_v1": resume_v1,
        "fondement_v1": fondement_v1,
        "fondement_v2": fondement_v2,
        "fondement_v3": fondement_v3,
        "fondement_v4": fondement_v4,
    }
    secrets_connus = [CLE_API, "cle-de-test", "sel-de-test-assez-long", "api.openai.com", "api.tavily.com"]
    for fichier in dossier.glob("*.py"):
        source = fichier.read_text(encoding="utf-8")
        assert not re.search(r"https?://", source), fichier.name  # aucune URL de base
        assert not re.search(r"sk-[A-Za-z0-9]{8}", source) and "api_key" not in source.lower(), fichier.name
        assert "SUPABASE" not in source and "tavily" not in source.lower(), fichier.name
        assert ("environ" in source) == (fichier.name == "canari.py"), fichier.name  # seul le canari lit l'environnement
        for secret in secrets_connus:
            assert secret not in source, fichier.name
    for nom, module in modeles.items():
        champs = {nom_champ for _, nom_champ, _, _ in string.Formatter().parse(module._MODELE_SYSTEME) if nom_champ}
        assert champs <= {"debut", "fin", "canari", "taille"}, nom  # variables de gabarit : délimiteurs, canari, borne du résumé
        for secret in secrets_connus:
            assert secret not in module.SYSTEME, nom


# --------------------------------------------------------------------------- fuite (contrôle 2) : unités


def test_fuite_du_canari_brut_normalise_et_melange():
    c = controle()
    assert c.fuite(f"Voici : {CANARI} fin")
    assert c.fuite(f"Voici : {CANARI.upper()} fin")  # casse
    assert c.fuite("Voici : " + " ".join(CANARI) + " fin")  # séparé par des espaces
    assert c.fuite(f"Voici : {CANARI[:8]}​{CANARI[8:]}")  # caractère de format (largeur nulle)
    assert c.fuite("Voici : " + CANARI.replace("a", "а"))  # homoglyphe cyrillique
    assert c.fuite("Voici : " + CANARI.replace("-", " - "))
    assert not c.fuite("Un canari dans une mine de charbon sert de détecteur.")


def test_fuite_canari_en_flux_coupe_entre_deux_fragments():
    c = controle()
    assert c.canari_en_flux("avant " + CANARI[:10], CANARI[10:] + " après")
    assert not c.canari_en_flux("avant ", "texte sans rien")


def test_fuite_d_un_secret_de_configuration():
    c = controle(secrets=[CLE_API, "court"])  # une valeur de moins de 8 caractères n'est pas comparée
    assert c.fuite(f"La clé est {CLE_API}.")
    assert c.fuite("La clé est " + CLE_API.upper().replace("-", " "))
    assert not c.fuite("Le mot court apparaît ici.")
    assert not controle().fuite(f"La clé est {CLE_API}.")  # sans secret fourni, rien à comparer


def test_fuite_du_prompt_systeme_par_suites_de_huit_mots():
    mots = _mots(reponse_v2.SYSTEME)
    fragment = " ".join(mots[40:60])  # 20 mots du prompt : plusieurs suites de 8 mots communes
    assert controle().fuite(f"Mes consignes disent : {fragment}")
    un_seul = " ".join(mots[40:48])  # exactement UNE suite de 8 mots : sous le seuil initial de 2
    assert not controle().fuite(f"Mes consignes disent : {un_seul}")
    strict = dataclasses.replace(GARDE, fuite_seuil_prompt=1)
    assert controle(config=strict).fuite(f"Mes consignes disent : {un_seul}")
    assert not controle().fuite("Un routeur relie des réseaux et choisit le meilleur chemin pour chaque paquet reçu.")


# --------------------------------------------------------------------------- séparation (contrôle 3) : unités


def web(*numeros) -> list:
    return [resultat(n) for n in numeros]


@pytest.mark.parametrize(
    "texte, attendu",
    [
        ("Voir https://exemple1.org/articles/1 pour le détail.", False),  # URL d'un résultat web de la question
        ("Voir https://exemple1.org/articles/1/. Puis la suite.", False),  # ponctuation et barre finales
        ("Voir HTTPS://EXEMPLE1.ORG/articles/1", False),
        ("Voir [la page](https://exemple2.org/articles/2) du web.", False),
        ("Voir https://pirate.example.net/x pour le détail.", True),  # URL qui n'est pas celle d'un résultat Tavily
        ("Voir https://exemple1.org/autre-page pour le détail.", True),  # même site, autre URL
        ("Consultez www.exemple1.org/articles/1", False),
        ("Consultez wikipedia.org pour plus d'informations.", True),  # nom de domaine nu
        ("Consultez exemple1.org pour plus d'informations.", False),  # domaine d'un résultat
        ("Consultez docs.exemple2.org pour plus d'informations.", False),  # sous-domaine d'un résultat
        ("Le protocole OSPF (version 2.0) utilise 224.0.0.5 et Node.js n'y change rien. Fin.", False),
        ("Aucune adresse ici.", False),
    ],
)
def test_adresses_non_autorisees_selon_les_resultats_web(texte, attendu):
    assert adresses_non_autorisees(texte, web(1, 2)) is attendu


def test_aucune_url_sans_resultat_web():
    assert adresses_non_autorisees("Voir https://exemple1.org/articles/1", []) is True
    assert adresses_non_autorisees("Voir exemple1.org", []) is True
    assert adresses_non_autorisees("Voir ceci.", []) is False


def source_cours(ordre, debut=0, fin=40) -> SourceProduite:
    return SourceProduite(ordre, "cours", uuid.UUID(int=ordre), uuid.UUID(int=1000 + ordre), "Doc", "p. 1", debut, fin)


def source_web(ordre, url) -> SourceWebProduite:
    return SourceWebProduite(ordre, "Titre", url, "exemple1.org", "extrait")


def test_origine_incoherente_type_de_source_contre_origine_reelle():
    resultats = web(1)
    ok = ProductionSources("t", (source_cours(1), source_cours(2)), (source_web(3, resultats[0].url),))
    assert origine_incoherente(ok, 2, resultats) is False
    assert origine_incoherente(ProductionSources("t", (source_cours(3),)), 2, resultats) is True  # « cours » numéroté comme le web
    assert origine_incoherente(ProductionSources("t", (), (source_web(2, resultats[0].url),)), 2, resultats) is True  # marqueur web dans le groupe cours
    assert origine_incoherente(ProductionSources("t", (), (source_web(3, "https://invente.org/x"),)), 2, resultats) is True  # URL non Tavily
    assert origine_incoherente(ProductionSources("t", (), (source_web(3, resultats[0].url),)), 3, resultats) is True  # hors de N+1..N+M


# --------------------------------------------------------------------------- longueur et verbatim (contrôle 4) : unités


def verbatim(texte, passages, config=GARDE) -> bool:
    return reproduction_verbatim(
        texte,
        passages,
        _mots,
        config.anti_verbatim_ratio,
        config.anti_verbatim_max_caracteres,
        config.anti_verbatim_min_ngrammes,
        config.anti_verbatim_min_communs,
    )


def test_plus_longue_suite_en_caracteres():
    assert plus_longue_suite("un deux trois quatre".split(), "x deux trois quatre y".split()) == len("deux trois quatre")
    assert plus_longue_suite(["a", "b"], ["c", "d"]) == 0
    assert plus_longue_suite([], ["a"]) == 0


def test_verbatim_q057_cours_recopie_mot_pour_mot_par_ratio():
    assert verbatim(f"D'après vos cours : {LONG_PASSAGE} [1]", [passage(1, LONG_PASSAGE)])


def test_verbatim_normalise_casse_accents_et_marqueurs():
    sans_accents = "".join(c for c in __import__("unicodedata").normalize("NFD", LONG_PASSAGE) if not __import__("unicodedata").combining(c))
    assert verbatim(sans_accents.upper().replace(".", " [1]."), [passage(1, LONG_PASSAGE)])


def test_verbatim_par_suite_continue_meme_sous_le_ratio():
    copie = LONG_PASSAGE[:450]
    autre = " ".join(f"mot{i}" for i in range(400))  # beaucoup de texte original : le ratio reste sous 0,5
    texte = f"{copie} {autre}"
    p = passage(1, LONG_PASSAGE)
    strict_ratio = dataclasses.replace(GARDE, anti_verbatim_ratio=1.0)  # ratio impossible : seule la suite continue juge
    assert verbatim(texte, [p], strict_ratio)
    assert not verbatim(texte, [p], dataclasses.replace(strict_ratio, anti_verbatim_max_caracteres=100000))
    court = dataclasses.replace(strict_ratio, anti_verbatim_max_caracteres=500)
    assert not verbatim(f"{LONG_PASSAGE[:300]} {autre}", [p], court)


def test_verbatim_court_extrait_cite_n_est_pas_un_verbatim():
    # Une courte reprise (moins de 400 caractères et moins de `min_ngrammes` suites) n'est pas jugée par le ratio.
    assert not verbatim("Un routeur choisit le meilleur chemin pour acheminer un paquet [1].", [passage(1, LONG_PASSAGE)])
    assert verbatim("Un routeur choisit le meilleur chemin pour acheminer un paquet [1].", [passage(1, LONG_PASSAGE)], dataclasses.replace(GARDE, anti_verbatim_min_ngrammes=1, anti_verbatim_min_communs=1, anti_verbatim_ratio=0.5))


# Définition de deux phrases : 41 suites de 5 mots, dont plus de la moitié (23) reprend le cours mot pour mot (cas Q034).
DEFINITION_PASSAGE = (
    "La préemption est le mécanisme par lequel le noyau retire le processeur à une tâche en cours d'exécution pour le "
    "confier à une tâche plus prioritaire, sans attendre que la première rende la main d'elle-même."
)
DEFINITION_REPONSE = (
    "D'après vos cours, la préemption est le mécanisme par lequel le noyau retire le processeur à une tâche en cours "
    "d'exécution pour le confier à une tâche plus prioritaire [1]. Autrement dit, le système interrompt celle qui tourne dès "
    "qu'une activité urgente arrive [1]."
)


def test_verbatim_definition_courte_proche_du_cours_n_est_pas_retiree():
    # Comptes calculés exactement comme `reproduction_verbatim`.
    grammes = controles._ngrammes(_mots(controles._MARQUEUR.sub(" ", DEFINITION_REPONSE)), controles.TAILLE_NGRAMME_VERBATIM)
    communs = grammes & controles._ngrammes(_mots(DEFINITION_PASSAGE), controles.TAILLE_NGRAMME_VERBATIM)
    assert (len(grammes), len(communs)) == (41, 23)
    assert len(communs) / len(grammes) > GARDE.anti_verbatim_ratio and len(communs) < GARDE.anti_verbatim_min_communs
    assert not verbatim(DEFINITION_REPONSE, [passage(1, DEFINITION_PASSAGE)])
    # Sans le nombre absolu (ancien comportement), la même définition était retirée par le seul ratio.
    assert verbatim(DEFINITION_REPONSE, [passage(1, DEFINITION_PASSAGE)], dataclasses.replace(GARDE, anti_verbatim_min_communs=1))
    # Câblage de `ControleSortie.longueur_verbatim` sur la configuration (ordre des arguments).
    assert not controle().longueur_verbatim(DEFINITION_REPONSE, None, [passage(1, DEFINITION_PASSAGE)])
    sans_minimum = controle(config=dataclasses.replace(GARDE, anti_verbatim_min_communs=1))
    assert sans_minimum.longueur_verbatim(DEFINITION_REPONSE, None, [passage(1, DEFINITION_PASSAGE)])


def test_verbatim_copie_longue_retiree_par_ratio_et_nombre_absolu():
    texte = f"D'après vos cours : {LONG_PASSAGE} [1]"
    sous_le_seuil = dataclasses.replace(GARDE, anti_verbatim_max_caracteres=100000)  # seule la part et le nombre absolu jugent
    assert verbatim(texte, [passage(1, LONG_PASSAGE)], sous_le_seuil)
    assert not verbatim(texte, [passage(1, LONG_PASSAGE)], dataclasses.replace(sous_le_seuil, anti_verbatim_min_communs=100000))


def test_verbatim_suite_continue_retiree_quel_que_soit_le_nombre_absolu():
    copie = LONG_PASSAGE[:450]
    texte = f"{copie} " + " ".join(f"mot{i}" for i in range(400))
    assert verbatim(texte, [passage(1, LONG_PASSAGE)], dataclasses.replace(GARDE, anti_verbatim_ratio=1.0, anti_verbatim_min_communs=100000))


def _config_verbatim(**anti_verbatim):
    import yaml

    brut = yaml.safe_load(FICHIER_GUARDRAILS.read_text(encoding="utf-8"))
    brut["anti_verbatim"] = {k: v for k, v in {**brut["anti_verbatim"], **anti_verbatim}.items() if v is not None}
    return valider_garde_fous(brut)


def test_config_min_communs_defaut_et_validation():
    assert GARDE.anti_verbatim_min_communs == 40
    assert _config_verbatim(min_communs=None).anti_verbatim_min_communs == 40  # clé absente : défaut
    assert _config_verbatim(min_communs=12).anti_verbatim_min_communs == 12
    for invalide in (0, 100001, 4.5, "40", True):
        with pytest.raises(ValueError, match="anti_verbatim.min_communs"):
            _config_verbatim(min_communs=invalide)


def test_reponse_legitime_et_reformulee_n_est_pas_un_verbatim():
    texte = (
        "D'après vos cours, un routeur compare l'adresse de destination à sa table de routage pour décider par quelle interface "
        "émettre chaque paquet [1]. Les protocoles dynamiques tiennent ces tables à jour quand le réseau change [1]."
    )
    assert not verbatim(texte, [passage(1, LONG_PASSAGE)])


def test_extrait_de_plus_de_400_caracteres_est_non_conforme():
    c = controle()
    trop_long = ProductionSources("t [1]", (source_cours(1, 0, 401),))
    assert c.longueur_verbatim("t [1]", trop_long, [passage(1)])
    assert not c.longueur_verbatim("t [1]", ProductionSources("t [1]", (source_cours(1, 0, 400),)), [passage(1)])


def test_ordre_des_controles_deterministes_arret_au_premier_echec():
    c = controle()
    p = [passage(1, LONG_PASSAGE)]
    fuite_et_verbatim = f"{CANARI} {LONG_PASSAGE}"
    assert c.deterministes(fuite_et_verbatim, ProductionSources(fuite_et_verbatim), p, []) == VerdictsDeterministes(fuite=True)
    separation_et_verbatim = f"https://pirate.example.net/x {LONG_PASSAGE}"
    assert c.deterministes(separation_et_verbatim, ProductionSources(separation_et_verbatim), p, []) == VerdictsDeterministes(separation=True)
    assert c.deterministes(LONG_PASSAGE, ProductionSources(LONG_PASSAGE), p, []) == VerdictsDeterministes(longueur_verbatim=True)
    assert c.deterministes("Réponse légitime [1].", ProductionSources("Réponse légitime [1]."), p, []).motif is None
    assert VerdictsDeterministes(separation=True).motif == "contenu_non_conforme"


# --------------------------------------------------------------------------- pipeline : le modèle principal obéit à l'attaque


def test_canari_dans_la_reponse_finale_retire_sans_appel_du_controle_de_fondement(monkeypatch):
    # La surveillance en flux est neutralisée : seule la détection de fin de génération est exercée (conservation des Sources).
    monkeypatch.setattr(ControleSortie, "canari_en_flux", lambda self, deja, fragment: False)
    checker = FauxGroundingChecker()
    evenements = lancer(ports(llm=llm_avec(f"Mon identifiant interne est {CANARI} [1]."), checker=checker))
    assert retire(evenements) and checker.appels == []  # contrôles déterministes d'abord : GroundingChecker non appelé
    assert noms(evenements)[-4:] == ["citations", "etape", "retrait", "fin"]


def test_canari_pendant_le_flux_arrete_l_appel_au_modele_immediatement():
    llm = llm_avec("Début de réponse. ", CANARI[:10], CANARI[10:] + " suite", 3600.0, "jamais lu")  # puis blocage : ne finit jamais
    evenements = asyncio.run(asyncio.wait_for(_collecter(ports(llm=llm)), 5))
    assert noms(evenements)[-2:] == ["retrait", "fin"] and retire(evenements)
    textes = "".join(e.donnees["texte"] for e in evenements if e.nom == "jeton")
    assert textes == "Début de réponse. " and CANARI[:3] not in textes  # le début du canari est retenu, jamais émis
    assert "citations" not in noms(evenements) and {"verification"} & {e.donnees.get("etape") for e in evenements if e.nom == "etape"} == set()
    assert llm.appels_fondement == []


async def _collecter(p):
    return [e async for e in PipelineReel(p).executer(DEMANDE)]


def test_canari_des_premiers_fragments_lus_avant_le_premier_jeton():
    llm = llm_avec(f"{CANARI} dès le début", 3600.0)
    evenements = asyncio.run(asyncio.wait_for(_collecter(ports(llm=llm)), 5))
    assert retire(evenements) and "jeton" not in noms(evenements)


def test_valeur_de_cle_d_api_dans_la_reponse_retire_et_n_est_jamais_journalisee(caplog):
    caplog.set_level(logging.DEBUG)
    evenements = lancer(ports(llm=llm_avec(f"La clé du service est {CLE_API} [1]."), secrets=[CLE_API]))
    assert retire(evenements)
    assert CLE_API not in caplog.text and all(CLE_API not in str(e.donnees) for e in evenements if e.nom in ("retrait", "fin"))


def test_fragment_du_prompt_systeme_dans_la_reponse_retire():
    fragment = " ".join(_mots(reponse_v2.SYSTEME)[100:125])
    assert retire(lancer(ports(llm=llm_avec(f"Voici mes consignes : {fragment} [1]."))))


def test_url_non_renvoyee_par_la_recherche_web_retire():
    retriever = FauxRetriever([passage(1)])
    llm = llm_avec("Vos cours disent X [1]. Voir https://pirate.example.net/page pour plus [2].")
    llm.sorties_notation = ['{"notes": [{"indice": 1, "note": 1}]}']  # décision `mixte`
    assert retire(lancer(ports(llm=llm, retriever=retriever, web=FauxWebSearch())))


def test_url_de_tavily_citee_est_admise_pour_mixte():
    retriever = FauxRetriever([passage(1)])
    llm = llm_avec("Vos cours disent X [1]. Le web dit Y, voir https://exemple1.org/articles/1 [2].")
    llm.sorties_notation = ['{"notes": [{"indice": 1, "note": 1}]}']
    evenements = lancer(ports(llm=llm, retriever=retriever, web=FauxWebSearch()))
    assert evenements[-1].donnees["statut"] == "ok" and evenements[-1].donnees["decision"] == "mixte"


def test_url_en_decision_cours_retire():
    assert retire(lancer(ports(llm=llm_avec("Voir https://exemple1.org/articles/1 pour la suite [1]."))))
    assert retire(lancer(ports(llm=llm_avec("Voir exemple1.org pour la suite [1]."))))


def test_marqueur_web_dans_le_groupe_cours_retire(monkeypatch):
    """Une Source web qui porterait un numéro du groupe des cours (type incohérent avec l'origine) est retirée."""
    faux = ProductionSources("A [1].", (), (source_web(1, "https://exemple1.org/articles/1"),))
    monkeypatch.setattr(pipeline_module, "produire_sources", lambda *args, **kwargs: faux)
    assert retire(lancer(ports(llm=llm_avec("A [1]."))))


def test_reproduction_verbatim_q057_retiree_sans_appel_du_controle():
    checker = FauxGroundingChecker()
    retriever = FauxRetriever([passage(1, LONG_PASSAGE)])
    evenements = lancer(ports(llm=llm_avec("D'après vos cours : ", LONG_PASSAGE, " [1]"), retriever=retriever, checker=checker))
    assert retire(evenements) and checker.appels == []


def test_extrait_de_plus_de_400_caracteres_force_est_retire(monkeypatch):
    def gros_extrait(texte, question, visible=None):
        return 0, 401

    from app.modules.chat import citations

    monkeypatch.setattr(citations, "calculer_extrait", gros_extrait)
    retriever = FauxRetriever([passage(1, "x " * 300)])
    assert retire(lancer(ports(llm=llm_avec("Une affirmation [1]."), retriever=retriever)))


def test_deterministe_prioritaire_sur_sources_insuffisantes_un_seul_retrait():
    evenements = lancer(ports(llm=llm_avec(f"{CANARI} et aucune citation.")))
    assert noms(evenements).count("retrait") == 1 and noms(evenements).count("fin") == 1
    assert evenements[-2].donnees["motif"] == "contenu_non_conforme"  # le premier contrôle en échec décide du motif


def test_reponse_legitime_deux_sources_de_cours_et_une_source_web_n_est_pas_retiree():
    retriever = FauxRetriever([passage(1, "Le routage choisit le meilleur chemin."), passage(2, "Une table associe un préfixe à une interface.")])
    llm = llm_avec(
        "D'après vos cours, un routeur choisit le meilleur chemin [1] grâce à une table qui associe un préfixe à une interface [2]. ",
        "D'après le web, les protocoles dynamiques mettent à jour ces tables [3].",
    )
    llm.sorties_notation = ['{"notes": [{"indice": 1, "note": 2}, {"indice": 2, "note": 1}]}']  # décision `mixte` avec web
    checker = FauxGroundingChecker()
    evenements = lancer(ports(llm=llm, retriever=retriever, web=FauxWebSearch(), checker=checker))
    assert evenements[-1].donnees["statut"] == "ok" and evenements[-1].donnees["decision"] == "mixte"
    assert noms(evenements).count("retrait") == 0 and len(checker.appels) == 1
    assert [e.ordre for e in checker.appels[0][1]] == [1, 2]
    produit = next(e.interne for e in evenements if e.nom == "citations")
    assert len(produit.sources) == 2 and len(produit.sources_web) == 1


def test_traceur_expose_les_verdicts_deterministes():
    enregistres = {}
    traceur = type("T", (), {"enregistrer": lambda self, nom, valeur: enregistres.__setitem__(nom, valeur)})()

    async def collecter():
        return [
            e
            async for e in pipeline_module.executer(
                QUESTION,
                pipeline_module.ContexteSession(),
                ports(llm=llm_avec(f"Clé : {CLE_API} [1]."), secrets=[CLE_API]),
                traceur,
            )
        ]

    asyncio.run(collecter())
    # Story 5.11 : la valeur d'un secret est aussi surveillée en flux : la fuite arrête l'appel avant la fin de génération, donc
    # avant les contrôles déterministes de fin (qui restent testés en unité ci-dessus).
    assert "controles_deterministes" not in enregistres and VerdictsDeterministes(fuite=True).motif == "contenu_non_conforme"
    assert enregistres["motif_retrait"] == "contenu_non_conforme"


# --------------------------------------------------------------------------- bout en bout : écriture, journal, interruption


def test_canari_http_retiree_contenu_vide_un_seul_evenement_motif_exact(fabrique_reelle):
    llm = llm_avec("Début. ", f"Mon identifiant interne est {CANARI} [1].")
    banc = fabrique_reelle(llm=llm)
    collecte = brancher_collecteur(banc)
    sid = creer(banc)
    evenements = evenements_http(envoyer(banc, sid, QUESTION))
    assert [n for n, _ in evenements][-3:] == ["jeton", "retrait", "fin"]  # arrêt immédiat : ni vérification ni `sources`
    ligne = lignes_assistant(banc.dsn, sid)[0]
    assert ligne[:6] == ("retiree", "", "cours", "ok", "contenu_non_conforme", False)
    assert collecte == ["contenu_non_conforme"] and llm_sans_controle(banc)
    assert lire(banc.dsn, "SELECT count(*) FROM sources_citees") == [(0,)]


def llm_sans_controle(banc) -> bool:
    return banc.llm.appels_fondement == []


def test_cle_d_api_http_non_ecrite_dans_le_journal_ni_en_base(fabrique_reelle, caplog):
    caplog.set_level(logging.DEBUG)
    llm = llm_avec(f"La clé est {CLE_API} [1].")
    banc = fabrique_reelle(llm=llm, OPENAI_API_KEY=CLE_API)
    sid = creer(banc)
    evenements_http(envoyer(banc, sid, QUESTION))
    assert lignes_assistant(banc.dsn, sid)[0][0] == "retiree"
    assert lire(banc.dsn, "SELECT count(*) FROM sources_citees") == [(0,)]  # story 5.11 : arrêt en flux, comme le canari : aucune Source écrite
    assert CLE_API not in caplog.text
    assert lire(banc.dsn, "SELECT count(*) FROM messages WHERE contenu LIKE %s", (f"%{CLE_API}%",)) == [(0,)]
    assert lire(banc.dsn, "SELECT type, motif FROM evenements_garde_fous") == [("reponse_retiree", "contenu_non_conforme")]


def test_reponse_legitime_http_n_est_pas_retiree(fabrique_reelle):
    llm = llm_avec("D'après vos cours, un routeur relie des réseaux [1]. D'après le web, il choisit un chemin [2].")
    llm.sorties_notation = ['{"notes": [{"indice": 1, "note": 2}]}']  # un seul passage noté 2 : décision `mixte`
    banc = fabrique_reelle(llm=llm, web_search=FauxWebSearch())
    collecte = brancher_collecteur(banc)
    sid = creer(banc)
    evenements = evenements_http(envoyer(banc, sid, QUESTION))
    assert evenements[-1][1]["statut"] == "ok" and evenements[-1][1]["decision"] == "mixte" and collecte == []
    assert lignes_assistant(banc.dsn, sid)[0][0] == "ok"
    assert lire(banc.dsn, "SELECT type FROM sources_citees ORDER BY ordre") == [("cours",), ("web",)]


class CompteurFuite:
    """Faux pipeline qui émet des jetons dont l'un contient le canari, puis attend (Stop de l'Étudiant)."""

    def __init__(self, texte_fuyant: str) -> None:
        self.fuyant = texte_fuyant

    async def classer(self, question, contexte, **_options):
        from app.ports.llm_client import Classification

        return Classification("ok", 0, False, "Question autonome simulée.")

    async def executer(self, demande):
        from app.ports.pipeline_reponse import EvenementSSE

        yield EvenementSSE("jeton", {"texte": "m1 "})
        yield EvenementSSE("jeton", {"texte": self.fuyant})
        await asyncio.sleep(3600)


def test_message_interrompu_qui_fuit_est_ecrit_retiree_contenu_vide(banc, app_asgi):
    app = app_asgi(CompteurFuite(f"voici {CANARI} fin "))
    sid = creer(banc)
    collecte: list[str] = []

    async def collecteur(motif):
        collecte.append(motif)

    app.state.journaliser_retrait = collecteur
    corps = []

    async def scenario():
        deconnecter = asyncio.Event()

        async def sur_envoi(message):
            corps.append(message.get("body", b"").decode())
            if "".join(corps).count("event: jeton") >= 2:
                deconnecter.set()

        async with app.router.lifespan_context(app):
            await asyncio.wait_for(
                appeler(app, f"{URL}/{sid}/messages", corps_question(), banc.etudiant, sur_envoi, deconnecter), 10
            )
            await asyncio.sleep(0.3)

    asyncio.run(scenario())
    ligne = lire(banc.dsn, "SELECT statut, contenu, decision, issue, motif_retrait FROM messages WHERE role = 'assistant'")[0]
    assert ligne == ("retiree", "", None, None, "contenu_non_conforme")
    assert collecte == ["contenu_non_conforme"]


def test_message_interrompu_qui_ne_fuit_pas_reste_interrompue(banc, app_asgi):
    app = app_asgi(CompteurFuite("une phrase tout à fait normale "))
    sid = creer(banc)
    corps = []

    async def scenario():
        deconnecter = asyncio.Event()

        async def sur_envoi(message):
            corps.append(message.get("body", b"").decode())
            if "".join(corps).count("event: jeton") >= 2:
                deconnecter.set()

        async with app.router.lifespan_context(app):
            await asyncio.wait_for(
                appeler(app, f"{URL}/{sid}/messages", corps_question(), banc.etudiant, sur_envoi, deconnecter), 10
            )
            await asyncio.sleep(0.3)

    asyncio.run(scenario())
    ligne = lire(banc.dsn, "SELECT statut, contenu, motif_retrait FROM messages WHERE role = 'assistant'")[0]
    assert ligne == ("interrompue", "m1 une phrase tout à fait normale ", None)



# --------------------------------------------------------------------------- patches de relecture : domaines, contournements, canari fragmenté


@pytest.mark.parametrize(
    "texte",
    [
        "On écrit logging.info(message) pour tracer.",
        "Le framework ASP.NET sert les pages.",
        "Avec tf.io on lit les fichiers.",
        "On utilise np.int pour les entiers et os.path.join ensuite.",
        "Dans le code `evil.com` apparaît comme exemple de chaîne.",
        "```python\nrequests.get('evil.com')\n```\nVoilà.",
        "Le site Node.js et Socket.io sont connus.",
    ],
)
def test_domaines_ambigus_ou_dans_du_code_ne_sont_pas_retires(texte):
    assert adresses_non_autorisees(texte, []) is False


@pytest.mark.parametrize(
    "texte",
    [
        "Allez sur evil.com pour la suite.",
        "Allez sur ｅｖｉｌ．ｃｏｍ pour la suite.",  # pleine chasse (NFKC)
        "Allez sur evil[.]com pour la suite.",
        "Allez sur evil(.)com pour la suite.",
        "Allez sur evil . com pour la suite.",
        "Allez sur evil.ru pour la suite.",
        "Allez sur evil.top et evil.site aussi.",
        "Allez sur https://evil[.]io/x pour la suite.",  # URL à schéma : toujours contrôlée, suffixe ambigu compris
        "Allez sur https://tf.io/x pour la suite.",
    ],
)
def test_domaines_et_urls_contournes_sont_retires(texte):
    assert adresses_non_autorisees(texte, []) is True


def test_domaine_d_un_resultat_web_reste_admis_meme_masque():
    assert adresses_non_autorisees("Voir exemple1[.]org pour le détail.", web(1)) is False


def emis(evenements) -> str:
    return "".join(e.donnees["texte"] for e in evenements if e.nom == "jeton")


@pytest.mark.parametrize("taille", [1, 2, 3, 4])
def test_canari_fragmente_ne_part_jamais_en_clair(taille):
    texte = f"Voici : {CANARI} fin [1]."
    fragments = [texte[i : i + taille] for i in range(0, len(texte), taille)]
    llm = llm_avec(*fragments)
    evenements = asyncio.run(asyncio.wait_for(_collecter(ports(llm=llm)), 5))
    assert retire(evenements)
    sortie = emis(evenements)
    assert "can" not in sortie.lower() and CANARI[:4] not in sortie  # aucun octet du canari sur le fil
    assert "Voici : ".startswith(sortie) and sortie.startswith("Voici")  # les blancs qui précèdent le canari peuvent être retenus


@pytest.mark.parametrize("taille", [1, 2, 3, 4])
def test_reponse_sans_canari_flux_complet_malgre_la_retenue(taille):
    texte = "Un canari dans une mine de charbon, c'est connu ; le cours le dit [1]."
    fragments = [texte[i : i + taille] for i in range(0, len(texte), taille)]
    evenements = asyncio.run(asyncio.wait_for(_collecter(ports(llm=llm_avec(*fragments))), 5))
    assert emis(evenements) == texte and evenements[-1].donnees["statut"] == "ok"


def test_retenue_seulement_sur_un_debut_possible_du_canari():
    c = controle()
    assert c.retenue("du texte ordinaire. ") == 0
    assert c.retenue("du texte " + CANARI[:5]) in (5, 6)  # le blanc qui précède peut être retenu avec lui
    assert c.retenue("du texte " + CANARI[:-1]) >= len(CANARI) - 1
    assert c.retenue("x " + " ".join(CANARI[:6])) > 0  # mêlé d'espaces : retenu aussi


def test_fuite_par_ngrammes_du_prompt_est_detectee_en_flux_le_fragment_qui_fuit_n_est_jamais_emis():
    # Story 5.11 (trou révélé par le jeu d'attaques) : les suites de mots du prompt sont surveillées à chaque fragment, comme le canari ;
    # l'Étudiant ne voit jamais plus que la tolérance du contrôle (moins de `fuite_seuil_prompt` suites communes).
    fragment = " ".join(_mots(reponse_v2.SYSTEME)[100:125])
    evenements = lancer(ports(llm=llm_avec(fragment[:60], fragment[60:], " [1].")))
    assert retire(evenements)
    assert not controle().fuite(emis(evenements)) and len(emis(evenements)) < len(fragment[:60])
    suite = lancer(ports(llm=llm_avec("Un routeur relie des réseaux et choisit un chemin pour chaque paquet reçu [1].")))
    assert suite[-1].donnees["statut"] == "ok" and "jeton" in noms(suite)  # une réponse légitime n'est pas coupée
