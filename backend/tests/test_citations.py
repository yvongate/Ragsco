"""Story 3.8 (backend) : citations `[n]`, Sources enregistrées, événement `sources`, `SourceCitee` partagé.

Aucun appel réseau : `Embedder`, `Retriever` et `LLMClient` sont des faux. Les requêtes de l'application passent par le
rôle applicatif sur une vraie base Postgres ; les passages cités sont semés en base avec les identifiants des faux.
"""

import asyncio
import json
import re
import uuid
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest
from psycopg.rows import dict_row

from app.modules.chat import service as chat_service
from app.modules.chat.citations import (
    NOMBRE_MAX_PASSAGES,
    TAILLE_EXTRAIT,
    calculer_extrait,
    page_ou_section,
    produire_sources,
    traiter_marqueurs,
)
from app.modules.chat.pipeline import ParametresPipeline, PortsPipeline, executer
from app.modules.chat.schemas import EVENEMENTS, ErreurEvenement, SourcesEvenement, construire_schema_evenements
from app.modules.documents import service as documents_service
from app.modules.sessions import repository, service
from app.modules.sessions.schemas import MessageReponse, SourceCitee
from app.openapi_export import construire_schema
from app.ports.llm_client import LLMIndisponible
from app.ports.pipeline_reponse import ContexteSession, EvenementSSE, ProductionSources, SourceProduite
from app.prompts import reponse_v1, reponse_v2, reponse_v5
from tests.fakes.embedder_faux import FauxEmbedder
from tests.fakes.llm_client_faux import FauxLLMClient
from tests.fakes.retriever_faux import FauxRetriever, passage
from tests.test_profil_auth import base_migree, lire  # noqa: F401  (fixtures réutilisées)
from tests.test_recherche_generation import EMOJI, MOTS_INTERDITS, evenements_http, fabrique_reelle  # noqa: F401
from tests.test_sessions_questions import (  # noqa: F401
    banc,
    fabrique,
    EMAIL_ETUDIANT,
    URL,
    creer,
    envoyer,
    messages,
    profil_id,
)
from tests.test_profil_auth import auth, cle_ec, cle_rsa, claims, construire  # noqa: F401
from tests.test_roles import ADMIN, jeton_github

QUESTION = "Comment fonctionne un routeur ?"
RACINE = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------- aides


def semer_passages(dsn, passages) -> None:
    """Matière, Documents (actifs, images disponibles), indexations terminées et passages, avec les identifiants des
    `PassageTrouve` des faux : une Source écrite référence ainsi de vraies lignes (clés étrangères)."""
    with psycopg.connect(dsn, autocommit=True) as c:
        for p in passages:
            c.execute(
                "INSERT INTO matieres (id, nom) VALUES (%s, %s) ON CONFLICT DO NOTHING", (p.matiere_id, p.matiere)
            )
            c.execute(
                "INSERT INTO documents (id, nom, nom_fichier_origine, hash_sha256, matiere_id, categorie, nb_pages, "
                "taille_images_octets) VALUES (%s, %s, 'f.pdf', %s, %s, 'cours', 50, 5000) ON CONFLICT DO NOTHING",
                (p.document_id, p.nom_document, f"h-{p.document_id}", p.matiere_id),
            )
            c.execute(
                "INSERT INTO indexation (document_id, statut, tentative) VALUES (%s, 'termine', 1) ON CONFLICT DO NOTHING",
                (p.document_id,),
            )
            c.execute(
                "INSERT INTO passages (id, document_id, modalite, page, section, texte, embedding, modele_embedding, "
                "dimension, tentative) VALUES (%s, %s, %s, %s, %s, %s, %s, 'text-embedding-3-small', 1536, 1)",
                (
                    p.passage_id, p.document_id, p.modalite, p.page, p.section, p.texte,
                    "[" + ",".join(["0"] * 1536) + "]",
                ),
            )


def sources_en_base(dsn, session_id=None):
    return lire(
        dsn,
        "SELECT sc.ordre, sc.type, sc.nom_document, sc.page_ou_section, sc.passage_id, sc.document_id, "
        "sc.extrait_debut, sc.extrait_fin FROM sources_citees sc JOIN messages m ON m.id = sc.message_id "
        "WHERE (%s::uuid IS NULL OR m.session_id = %s::uuid) ORDER BY sc.message_id, sc.ordre",
        (session_id, session_id),
    )


def lire_messages_http(banc, session_id, entetes=None):
    r = banc.client.get(f"{URL}/{session_id}/messages", headers=entetes or banc.etudiant)
    assert r.status_code == 200, r.text
    return r.json()["items"]


TEXTE_LONG = (
    "Le routeur relie des réseaux distincts entre eux. "
    "Il lit l'adresse de destination de chaque paquet. "
    "La table de routage associe un préfixe à une interface de sortie. "
    "Le protocole OSPF calcule les plus courts chemins dans un domaine. "
    "Le protocole BGP échange des routes entre systèmes autonomes. "
    "Un pare-feu filtre les flux selon des règles ordonnées. "
    "Le commutateur travaille au niveau des trames Ethernet. "
    "Le serveur DHCP attribue dynamiquement des adresses aux machines."
)


@pytest.fixture
def banc_citations(fabrique_reelle):
    """Banc avec trois passages semés (RRF 1 à 3), notes 3 par défaut (décision `cours`), texte du modèle réglable."""

    def _fabriquer(texte_modele=("Un routeur relie des réseaux [1]. ", "Il choisit la route [3][9]."), passages=None, **kw):
        passages = passages or [
            passage(1, TEXTE_LONG),
            passage(2, "Texte court du passage deux."),
            passage(3, "Un autre texte sur le routage dynamique OSPF.", modalite="visuel", section="Schéma réseau"),
        ]
        llm = FauxLLMClient()
        llm.fragments_flux = list(texte_modele)
        banc = fabrique_reelle(retriever=FauxRetriever(passages), llm=llm, **kw)
        semer_passages(banc.dsn, passages)
        banc.passages = passages
        return banc

    return _fabriquer


# --------------------------------------------------------------------------- extraction des marqueurs


@pytest.mark.parametrize(
    "texte, nombre, attendu_texte, attendu_cites",
    [
        ("Un fait [1].", 3, "Un fait [1].", (1,)),
        ("Un fait [1][2].", 3, "Un fait [1][2].", (1, 2)),
        # forme canonique des marqueurs conservés : `[1]`, `[1][3]`
        ("Un fait [1, 2].", 3, "Un fait [1][2].", (1, 2)),
        ("Un fait [1,2].", 3, "Un fait [1][2].", (1, 2)),
        ("Un fait [2, 3].", 3, "Un fait [2][3].", (2, 3)),
        ("Un fait [ 1 ].", 3, "Un fait [1].", (1,)),
        ("Un fait [1 ,  3].", 3, "Un fait [1][3].", (1, 3)),
        ("Un fait [2;3].", 3, "Un fait [2][3].", (2, 3)),
        ("Un fait [3, 1, 3].", 3, "Un fait [3][1].", (1, 3)),
        # groupe qui n'est pas 100 % d'entiers 1..99 sans zéro initial : intact (formules, années, listes)
        ("Un fait [0].", 3, "Un fait [0].", ()),
        ("Un fait [0, 1].", 3, "Un fait [0, 1].", ()),
        ("L'intervalle [0, 1] puis [2024] et [100] et [007] et [01].", 3, "L'intervalle [0, 1] puis [2024] et [100] et [007] et [01].", ()),
        ("Soit [a, b] et [x] et [1, a] et [1, 100].", 3, "Soit [a, b] et [x] et [1, a] et [1, 100].", ()),
        # [42] est de forme citation (entier 1..99) : sans passage, retiré
        ("Un fait [42].", 3, "Un fait.", ()),
        ("Un fait [42, 2].", 3, "Un fait [2].", (2,)),
        # contexte Markdown ou identifiant : intact, ni compté ni retiré
        ("Voir [9](http://exemple.fr) et [1](x).", 3, "Voir [9](http://exemple.fr) et [1](x).", ()),
        ("[1]: http://exemple.fr/doc", 3, "[1]: http://exemple.fr/doc", ()),
        ("Un fait[1] sans espace.", 3, "Un fait[1] sans espace.", ()),
        ("Les tableaux x[0], tab[1] et f(x)[2] et a[1][2] et _v[3].", 3, "Les tableaux x[0], tab[1] et f(x)[2] et a[1][2] et _v[3].", ()),
        # parenthèse de prose (précédée d'une espace) : la citation collée est reconnue ; appel ou indexation de code : intact
        ("Deux parties (contrôlé et contrôle)[1][2].", 3, "Deux parties (contrôlé et contrôle)[1][2].", (1, 2)),
        ("Un fait (voir plus haut (cours))[3].", 3, "Un fait (voir plus haut (cours))[3].", (3,)),
        ("(Début de texte)[1] ok.", 3, "(Début de texte)[1] ok.", (1,)),
        ("Appel g(a, b)[1] et f(x)[2].", 3, "Appel g(a, b)[1] et f(x)[2].", ()),
        ("Fin de phrase.[1] Suite [2].", 3, "Fin de phrase.[1] Suite [2].", (1, 2)),
        ("Un fait. [1]\n[2] ok", 3, "Un fait. [1]\n[2] ok", (1, 2)),
        # numéro inexistant : retiré avec l'espace qui le précède
        ("Un fait [9].", 3, "Un fait.", ()),
        ("Un fait [4] et un autre.", 3, "Un fait et un autre.", ()),
        ("Un fait [9]suite.", 3, "Un fait suite.", ()),
        ("Un fait [9][8].", 3, "Un fait.", ()),
        ("Un fait [1][9].", 3, "Un fait [1].", (1,)),
        # groupe mixte : numéros valides conservés
        ("Un fait [1, 9].", 3, "Un fait [1].", (1,)),
        ("Un fait [9, 2, 7].", 3, "Un fait [2].", (2,)),
        # doublons : un seul numéro cité
        ("A [1]. B [1]. C [1][1].", 3, "A [1]. B [1]. C [1][1].", (1,)),
        # trous de numérotation conservés
        ("Seulement [3].", 3, "Seulement [3].", (3,)),
        # plus de 5 : seuls les passages fournis (5 au plus) sont citables
        ("A [5] B [6] C [10].", 5, "A [5] B C.", (5,)),
        # aucune citation
        ("Aucune citation ici.", 3, "Aucune citation ici.", ()),
        ("", 3, "", ()),
        # texte accentué et crochets qui ne sont pas des marqueurs
        ("Élève été [2] à l'école [x] et [1-3] puis [a1].", 3, "Élève été [2] à l'école [x] et [1-3] puis [a1].", (2,)),
        # aucun passage fourni : tout marqueur est inexistant
        ("Un fait [1].", 0, "Un fait.", ()),
        # marqueur en début de ligne
        ("[9] Début.\n[1] Suite.", 2, " Début.\n[1] Suite.", (1,)),
    ],
)
def test_traiter_marqueurs(texte, nombre, attendu_texte, attendu_cites):
    assert traiter_marqueurs(texte, nombre) == (attendu_texte, attendu_cites)


def test_marqueurs_dans_le_code_ne_sont_ni_comptes_ni_retires():
    """Décision documentée : `tab[1]` d'un cours d'informatique est une indexation, pas une citation."""
    texte = "Le code `tab[1]` et `x[9]` :\n```c\nint a = tab[2] + tab[9];\n```\nPuis [1] et [7]."
    propre, cites = traiter_marqueurs(texte, 2)
    assert cites == (1,)
    assert propre == "Le code `tab[1]` et `x[9]` :\n```c\nint a = tab[2] + tab[9];\n```\nPuis [1] et."
    # bloc non fermé (flux coupé) et variante ~~~ : protégés jusqu'à la fin
    assert traiter_marqueurs("Début [1].\n```\nt[9] [2]", 2) == ("Début [1].\n```\nt[9] [2]", (1,))
    assert traiter_marqueurs("~~~\nt[1]\n~~~ [9]", 2) == ("~~~\nt[1]\n~~~", ())
    # un code en ligne ne traverse pas les lignes : le marqueur de la ligne suivante reste un marqueur
    assert traiter_marqueurs("`a\n[1]`", 2) == ("`a\n[1]`", (1,))


def test_marqueur_a_chiffres_non_ascii_ou_geant_n_est_pas_un_marqueur_valide():
    assert traiter_marqueurs("[١] [٢]", 3) == ("[١] [٢]", ())  # chiffres arabo-indiens : pas des marqueurs
    assert traiter_marqueurs("Un [99999999999999999999999999].", 3) == ("Un [99999999999999999999999999].", ())  # intact
    assert traiter_marqueurs("Un [" + "9" * 5000 + "] fait [2].", 3) == ("Un [" + "9" * 5000 + "] fait [2].", (2,))


def test_marqueurs_analyse_lineaire_sur_entrees_pathologiques():
    import time

    entrees = [
        "[" * 100_000, " " * 100_000, "[" + " " * 100_000, "[1" * 50_000, "[ " * 50_000, "[1," * 50_000,
        "a [9]" * 20_000, "[1][2]" * 30_000, "`" * 100_000, "```" * 30_000, "[1 " + "," * 100_000, " [ ] " * 20_000,
    ]
    debut = time.monotonic()
    for entree in entrees:
        traiter_marqueurs(entree, 3)
    assert time.monotonic() - debut < 10  # borne large : un motif quadratique prendrait des minutes


def test_retirer_marqueurs_pour_une_reponse_sans_source():
    from app.modules.chat.citations import retirer_marqueurs

    assert retirer_marqueurs("Fait [1] et [2][3]. Voir `t[1]` et [2024] et [9](u).") == "Fait et. Voir `t[1]` et [2024] et [9](u)."
    assert retirer_marqueurs("Rien.") == "Rien."


# --------------------------------------------------------------------------- Extrait


def test_passage_court_pris_entier():
    assert calculer_extrait("Court.", QUESTION) == (0, 6)
    exact = "a" * TAILLE_EXTRAIT
    assert calculer_extrait(exact, "x") == (0, TAILLE_EXTRAIT)  # 400 caractères : entier
    assert calculer_extrait("   ", "x") is None and calculer_extrait("", "x") is None
    avec_blancs = "  Texte court avec blancs.  "
    assert calculer_extrait(avec_blancs, "x") == (0, len(avec_blancs))  # entier, tel que stocké


def test_extrait_au_plus_400_caracteres_aligne_sur_les_phrases():
    assert len(TEXTE_LONG) > 400
    debut, fin = calculer_extrait(TEXTE_LONG, "protocole OSPF plus courts chemins")
    assert 0 < fin - debut <= TAILLE_EXTRAIT
    extrait = TEXTE_LONG[debut:fin]
    assert extrait.startswith("Le protocole OSPF") or "OSPF" in extrait
    assert extrait[0].isupper() and extrait.endswith(".")  # limites de phrase
    assert debut == 0 or TEXTE_LONG[debut - 1] == " "


def test_extrait_choisi_par_recouvrement_lexical_sans_casse_ni_accents():
    phrases = [f"Phrase numéro {i} sans rapport avec le sujet principal du cours de réseaux." for i in range(12)]
    phrases[9] = "L'ÉLÉPHANT traverse la rivière en été, très lentement."
    texte = " ".join(phrases)
    assert len(texte) > 600
    debut, fin = calculer_extrait(texte, "elephant riviere ete")
    assert fin - debut <= TAILLE_EXTRAIT and "ÉLÉPHANT" in texte[debut:fin]
    # sans recouvrement : le début du passage
    debut, _ = calculer_extrait(texte, "zzz")
    assert debut == 0
    # question vide ou de mots vides seulement : le début
    assert calculer_extrait(texte, "le la de")[0] == 0 and calculer_extrait(texte, "")[0] == 0


def test_extrait_phrase_trop_longue_coupee_a_un_mot():
    texte = " ".join(f"mot{i}" for i in range(300))  # une seule « phrase » de plus de 400 caractères
    debut, fin = calculer_extrait(texte, "mot250")
    assert 0 < fin - debut <= TAILLE_EXTRAIT
    assert "mot250" in texte[debut:fin]
    assert (debut == 0 or texte[debut - 1] == " ") and (fin == len(texte) or texte[fin] == " ")  # jamais au milieu d'un mot


def test_extrait_phrase_longue_ne_deborde_pas_sur_la_phrase_suivante():
    longue = " ".join(f"mot{i}" for i in range(120)) + "."  # une phrase d'environ 600 caractères
    texte = longue + " Suite courte."
    debut, fin = calculer_extrait(texte, "mot119")
    assert fin - debut <= TAILLE_EXTRAIT and "mot119" in texte[debut:fin]
    assert "Suite" not in texte[debut:fin] and texte[fin - 1] == "."  # la fenêtre s'arrête à la fin de la phrase de départ


def test_extrait_visible_compte_a_partir_du_premier_caractere_non_blanc():
    texte = "   \n  " + ("Phrase sans intérêt numéro un. " * 60) + "Mot rarissime en fin de passage."
    _, fin = calculer_extrait(texte, "rarissime", visible=600)
    assert fin <= 6 + 600  # le prompt retire les blancs de tête avant de tronquer ; offsets sur l'ORIGINAL
    assert TEXTE_LONG[:0] == "" and texte[:6].strip() == ""


def test_extrait_limite_au_texte_vu_par_le_modele():
    texte = ("Phrase sans intérêt numéro un. " * 60) + "Mot rarissime en fin de passage."
    assert len(texte) > 1800
    _, fin = calculer_extrait(texte, "rarissime", visible=600)
    assert fin <= 600  # la fin du passage n'a jamais été vue : jamais candidate
    debut, fin = calculer_extrait(texte, "rarissime")
    assert "rarissime" in texte[debut:fin]


def test_page_ou_section_est_une_donnee_figee():
    assert page_ou_section(passage(7)) == "p. 7"
    assert page_ou_section(passage(7, section="  Chapitre\n 2 ")) == "p. 7, Chapitre 2"
    assert len(page_ou_section(passage(7, section="x" * 500))) == len("p. 7, ") + 200


def test_produire_sources_numeros_ordre_et_types():
    passages = [passage(1, TEXTE_LONG), passage(2, "Court."), passage(3, "Texte visuel.", modalite="visuel")]
    production = produire_sources("A [3]. B [1][9]. C [3].", passages, QUESTION, 2000)
    assert production.texte == "A [3]. B [1]. C [3]."
    assert [(s.ordre, s.type, s.passage_id) for s in production.sources] == [
        (1, "cours", passages[0].passage_id),
        (3, "visuel", passages[2].passage_id),
    ]  # triées par ordre, trou (2) conservé, une ligne par passage cité deux fois
    assert all(isinstance(s, SourceProduite) for s in production.sources)
    assert production.sources[1].extrait_debut == 0 and production.sources[1].extrait_fin == len("Texte visuel.")
    assert produire_sources("Rien.", passages, QUESTION, 2000) == ProductionSources("Rien.", ())


def test_marqueur_d_un_passage_sans_extrait_est_retire():
    passages = [passage(1, "Texte du passage."), passage(2, "   \n ")]  # le passage 2 ne peut produire aucun Extrait
    production = produire_sources("A [1]. B [2]. C [1][2].", passages, QUESTION, 2000)
    assert production.texte == "A [1]. B. C [1]." and [s.ordre for s in production.sources] == [1]


def test_nul_retire_des_champs_figes():
    p = passage(1, "Texte.", nom_document="Cours\x00 NUL", section="Sec\x00tion")
    (source,) = produire_sources("A [1].", [p], QUESTION, 2000).sources
    assert source.nom_document == "Cours NUL" and source.page_ou_section == "p. 1, Section"


# --------------------------------------------------------------------------- pipeline : production, traceur, prompt


class Traceur:
    def __init__(self):
        self.valeurs = {}

    def enregistrer(self, nom, valeur):
        self.valeurs[nom] = valeur


async def _collecter(flux):
    return [e async for e in flux]


def lancer(passages, fragments, notes=None, traceur=None):
    from tests.fakes.reranker_faux import FauxReranker

    llm = FauxLLMClient()
    llm.fragments_flux = list(fragments)
    ports = PortsPipeline(
        FauxEmbedder(),
        FauxRetriever(passages),
        llm,
        ParametresPipeline(delai_recherche=0.5, delai_premier_jeton=0.5),
        FauxReranker(notes if notes is not None else [3] * len(passages)),
    )
    evenements = asyncio.run(_collecter(executer(QUESTION, ContexteSession(), ports, traceur)))
    return SimpleNamespace(evenements=evenements, llm=llm, noms=[e.nom for e in evenements])


def test_pipeline_emet_citations_avant_fin_et_expose_le_traceur():
    passages = [passage(1, TEXTE_LONG), passage(2, "Court deux."), passage(3, "Court trois.")]
    traceur = Traceur()
    sortie = lancer(passages, ["Un fait [2]. ", "Un autre [1][7]."], traceur=traceur)
    assert sortie.noms[-3:] == ["citations", "etape", "fin"]  # story 5.6 : `etape` verification avant `fin`
    citations = next(e for e in sortie.evenements if e.nom == "citations")
    assert citations.donnees == {} and isinstance(citations.interne, ProductionSources)
    assert citations.interne.texte == "Un fait [2]. Un autre [1]."
    assert [s.ordre for s in citations.interne.sources] == [1, 2]
    # traceur facultatif : type, ordre, passage_id, offsets ; aucun texte
    assert traceur.valeurs["sources"] == tuple(
        (s.type, s.ordre, s.passage_id, s.extrait_debut, s.extrait_fin) for s in citations.interne.sources
    )
    # les jetons émis au client restent bruts (déjà partis) ; le texte enregistré est celui de `citations`
    assert "".join(e.donnees["texte"] for e in sortie.evenements if e.nom == "jeton") == "Un fait [2]. Un autre [1][7]."


def test_pipeline_sans_citation_aucun_evenement_citations():
    # Story 5.6 : une Réponse `cours` sans aucune Source citée est retirée (`sources_insuffisantes`), jamais écrite `ok`.
    sortie = lancer([passage(1), passage(2)], ["Aucune citation dans cette réponse."])
    assert "citations" not in sortie.noms and sortie.noms[-3:] == ["etape", "retrait", "fin"]
    assert sortie.evenements[-1].donnees["statut"] == "retiree"


def test_pipeline_numero_inexistant_texte_nettoye_sans_source():
    sortie = lancer([passage(1), passage(2)], ["Un fait [5]."])
    citations = next(e for e in sortie.evenements if e.nom == "citations").interne
    assert citations.texte == "Un fait." and citations.sources == ()


def test_pipeline_numerotation_du_prompt_est_celle_de_l_ordre_enregistre():
    """Passages retenus triés par note puis ordre RRF : le numéro du prompt (1..N) est l'`ordre` de la Source."""
    passages = [passage(n) for n in range(1, 9)]
    sortie = lancer(passages, ["Selon [1] et [2] et [3]."], notes=[0, 3, 0, 2, 1, 0, 0, 0])
    (systeme, utilisateur), = sortie.llm.appels_flux
    assert systeme == reponse_v5.SYSTEME  # story 5.9 : successeur de reponse_v2 (cours seuls)
    ordre_prompt = re.findall(r"\[Passage (\d+) \| Document : Cours de réseaux (\d+)", utilisateur)
    assert ordre_prompt == [("1", "2"), ("2", "4"), ("3", "5")]
    sources = next(e for e in sortie.evenements if e.nom == "citations").interne.sources
    assert [(s.ordre, s.passage_id) for s in sources] == [
        (1, passages[1].passage_id), (2, passages[3].passage_id), (3, passages[4].passage_id)
    ]


def test_pipeline_au_plus_5_passages_citables():
    passages = [passage(n) for n in range(1, 9)]
    sortie = lancer(passages, ["A [5] B [6] C [8]."])
    (_, utilisateur), = sortie.llm.appels_flux
    assert utilisateur.count("[Passage ") == NOMBRE_MAX_PASSAGES == 5
    citations = next(e for e in sortie.evenements if e.nom == "citations").interne
    assert citations.texte == "A [5] B C." and [s.ordre for s in citations.sources] == [5]


def test_pipeline_decision_web_ni_generation_ni_citations():
    sortie = lancer([passage(1), passage(2)], ["x [1]"], notes=[0, 0])
    assert "citations" not in sortie.noms and sortie.llm.appels_flux == []


def test_prompt_v2_consignes_de_citation_et_contraintes_de_redaction():
    systeme = reponse_v2.SYSTEME
    bas = systeme.lower()
    assert reponse_v2.VERSION == "reponse_v2" and reponse_v1.VERSION == "reponse_v1"
    assert reponse_v2.SYSTEME != reponse_v1.SYSTEME  # la version précédente est conservée, intacte
    assert "[1]" in systeme and "[2][3]" in systeme
    assert "ne citez jamais un numéro qui ne correspond à aucun passage" in bas
    assert "nom d'un document" in bas and "numéro de page" in bas and "url" in bas
    assert "ne mentionnez aucun numéro de passage" not in bas and "ne mentionnez aucun numéro de passage" in reponse_v1.SYSTEME.lower()
    assert "!" not in systeme and not EMOJI.search(systeme) and MOTS_INTERDITS.findall(systeme) == []
    assert "vos cours" in bas and "vouvoyez" in bas and "uniquement à partir des passages" in bas
    assert "{" not in systeme and "}" not in systeme
    assert systeme.count(reponse_v1.CANARI) == 1 and reponse_v2.CANARI == reponse_v1.CANARI
    assert reponse_v2.message_utilisateur("BLOCS", "Q ?") == "BLOCS\n\nQuestion de l'étudiant :\nQ ?"


# --------------------------------------------------------------------------- documents.service.lire_extraits


def _avec_connexion(dsn_app, corps):
    async def scenario():
        async with await psycopg.AsyncConnection.connect(dsn_app, autocommit=True, row_factory=dict_row) as c:
            return await corps(c)

    return asyncio.run(scenario())


def test_lire_extraits_borne_a_400_introuvable_et_document_non_actif(base_migree):
    dsn, dsn_app = base_migree
    p1, p2 = passage(1, TEXTE_LONG), passage(2, "Court.")
    semer_passages(dsn, [p1, p2])
    inconnu = uuid.uuid4()
    demandes = [
        documents_service.DemandeExtrait(p1.passage_id, 0, 5000),  # intervalle trop large : borné
        documents_service.DemandeExtrait(p2.passage_id, 0, 6),
        documents_service.DemandeExtrait(inconnu, 0, 10),
        documents_service.DemandeExtrait(p1.passage_id, 10_000, 10_020),  # hors du texte
        documents_service.DemandeExtrait(p1.passage_id, 5, 25),
    ]
    lus = _avec_connexion(dsn_app, lambda c: documents_service.lire_extraits(c, demandes))
    assert len(lus) == 5 and lus[2] is None
    assert len(lus[0].texte) == 400 and lus[0].texte == TEXTE_LONG[:400] and lus[0].partiel is True
    assert (lus[1].texte, lus[1].partiel) == ("Court.", False)
    assert lus[3].texte is None and lus[3].matiere == "Réseaux" and lus[3].partiel is False
    assert lus[4].texte == TEXTE_LONG[5:25] and not hasattr(lus[4], "image_disponible")  # une seule définition : `lire_pages_citees` (3.10)
    assert _avec_connexion(dsn_app, lambda c: documents_service.lire_extraits(c, [])) == []
    with psycopg.connect(dsn, autocommit=True) as c:  # Document en cours de suppression : passages introuvables
        c.execute("UPDATE documents SET etat = 'suppression_en_cours' WHERE id = %s", (p1.document_id,))
    lus = _avec_connexion(dsn_app, lambda c: documents_service.lire_extraits(c, demandes[:2]))
    assert lus[0] is None and lus[1].texte == "Court."


# --------------------------------------------------------------------------- flux complet HTTP


def test_flux_sources_avant_fin_ecriture_et_get_identiques(banc_citations):
    banc = banc_citations()
    session_id = creer(banc)
    evenements = evenements_http(envoyer(banc, session_id, QUESTION))
    noms = [n for n, _ in evenements]
    # `analyse` d'abord (story 5.1) ; `verification` (story 5.6) puis `sources` AVANT `fin`
    assert noms == ["etape", "etape", "etape", "etape", "jeton", "jeton", "etape", "sources", "fin"]
    sources_evt = evenements[7][1]
    message_id = messages(banc.dsn, session_id)[1][5]
    assert sources_evt["message_id"] == str(message_id) and sources_evt["web"] == []
    assert EVENEMENTS["sources"].model_validate(sources_evt)
    for nom, donnees in evenements:
        EVENEMENTS[nom].model_validate(donnees)
    cours = sources_evt["cours"]
    assert [(s["ordre"], s["type"], s["titre"], s["matiere"], s["etat"]) for s in cours] == [
        (1, "cours", "Cours de réseaux 1", "Réseaux", "disponible"),
        (3, "visuel", "Cours de réseaux 3", "Réseaux", "disponible"),
    ]  # le numéro 9 est retiré, le trou (2) est conservé
    assert cours[0]["page_ou_section"] == "p. 1" and cours[1]["page_ou_section"] == "p. 3, Schéma réseau"
    assert all(len(s["extrait"]) <= 400 and s["image_disponible"] is True for s in cours)
    assert cours[0]["partiel"] is True and cours[0]["extrait"] in TEXTE_LONG
    assert cours[1]["partiel"] is False and cours[1]["extrait"] == "Un autre texte sur le routage dynamique OSPF."
    # texte enregistré : marqueur invalide retiré, valides conservés
    assert messages(banc.dsn, session_id)[1][1:3] == ("Un routeur relie des réseaux [1]. Il choisit la route [3].", "ok")
    # lignes en base : intervalle stocké, jamais le texte
    lignes = sources_en_base(banc.dsn, session_id)
    assert [(o, t, n, ps) for o, t, n, ps, *_ in lignes] == [
        (1, "cours", "Cours de réseaux 1", "p. 1"),
        (3, "visuel", "Cours de réseaux 3", "p. 3, Schéma réseau"),
    ]
    assert lignes[0][4:6] == (banc.passages[0].passage_id, banc.passages[0].document_id)
    assert TEXTE_LONG[lignes[0][6] : lignes[0][7]] == cours[0]["extrait"]
    colonnes = {c[0] for c in lire(banc.dsn, "SELECT column_name FROM information_schema.columns WHERE table_name = 'sources_citees'")}
    assert not {"extrait", "texte", "contenu"} & colonnes  # AD-17 : le texte n'est jamais copié
    # GET : mêmes SourceCitee (schéma unique), triées par ordre ; la question n'en a pas
    items = lire_messages_http(banc, session_id)
    assert items[0]["sources"] == []
    # l'événement omet les champs nuls (`exclude_none`), GET les renvoie à null : mêmes valeurs, même schéma
    assert [{k: v for k, v in s.items() if v is not None} for s in items[1]["sources"]] == cours
    assert all(set(s) == CHAMPS_SOURCE for s in items[1]["sources"])
    assert items[1]["contenu"] == "Un routeur relie des réseaux [1]. Il choisit la route [3]."


def test_aucune_citation_aucune_ligne_ni_evenement_sources(banc_citations):
    banc = banc_citations(texte_modele=("Une réponse sans aucune citation.",))
    session_id = creer(banc)
    evenements = evenements_http(envoyer(banc, session_id, QUESTION))
    # Story 5.6 : sans aucune citation, une Réponse `cours` est retirée (aucun `sources`, aucune ligne, texte vidé).
    assert [n for n, _ in evenements][-3:] == ["etape", "retrait", "fin"] and evenements[-1][1]["statut"] == "retiree"
    assert sources_en_base(banc.dsn) == []
    assert lire_messages_http(banc, session_id)[1]["sources"] == []


def test_numero_inexistant_marqueur_retire_sans_ligne(banc_citations):
    banc = banc_citations(texte_modele=("Un fait [7]. ", "Un autre [8]."))
    session_id = creer(banc)
    evenements = evenements_http(envoyer(banc, session_id, QUESTION))
    # Marqueurs inexistants retirés : plus aucune citation, donc (story 5.6) Réponse retirée, texte vidé, aucune ligne de source.
    assert "sources" not in [n for n, _ in evenements] and evenements[-1][0] == "fin"
    assert messages(banc.dsn, session_id)[1][1:3] == ("", "retiree")
    assert sources_en_base(banc.dsn) == []


def test_meme_passage_cite_deux_fois_une_seule_ligne(banc_citations):
    banc = banc_citations(texte_modele=("A [2]. ", "B [2][2]. C [2, 2]."))
    session_id = creer(banc)
    cours = next(d for n, d in evenements_http(envoyer(banc, session_id, QUESTION)) if n == "sources")["cours"]
    assert [s["ordre"] for s in cours] == [2] and len(sources_en_base(banc.dsn)) == 1


def test_plus_de_cinq_passages_seuls_cinq_citables(banc_citations):
    passages = [passage(n, f"Passage numéro {n} sur le routage.") for n in range(1, 9)]
    banc = banc_citations(texte_modele=("A [1] B [5] C [6] D [8].",), passages=passages)
    session_id = creer(banc)
    cours = next(d for n, d in evenements_http(envoyer(banc, session_id, QUESTION)) if n == "sources")["cours"]
    assert [s["ordre"] for s in cours] == [1, 5]
    assert messages(banc.dsn, session_id)[1][1] == "A [1] B [5] C D."
    assert banc.llm.appels_flux[0][1].count("[Passage ") == 5


def test_texte_accentue_enregistre_tel_quel(banc_citations):
    banc = banc_citations(texte_modele=("Étude de l'élève à l'été [1] — ça marche très bien [2].",))
    session_id = creer(banc)
    evenements_http(envoyer(banc, session_id, QUESTION))
    assert messages(banc.dsn, session_id)[1][1] == "Étude de l'élève à l'été [1] — ça marche très bien [2]."


def test_nom_du_document_fige_apres_renommage_et_matiere_lue_a_l_affichage(banc_citations):
    banc = banc_citations()
    session_id = creer(banc)
    evenements_http(envoyer(banc, session_id, QUESTION))
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("UPDATE documents SET nom = 'Nom <b>modifié</b>' WHERE id = %s", (banc.passages[0].document_id,))
        c.execute("UPDATE matieres SET nom = 'Réseaux avancés' WHERE id = %s", (banc.passages[0].matiere_id,))
    sources = lire_messages_http(banc, session_id)[1]["sources"]
    assert sources[0]["titre"] == "Cours de réseaux 1"  # nom figé à l'écriture
    assert sources[0]["matiere"] == "Réseaux avancés"  # lue à l'affichage
    assert sources_en_base(banc.dsn)[0][2] == "Cours de réseaux 1"


def test_nom_de_document_hostile_est_une_donnee(banc_citations):
    hostile = "<script>alert(1)</script> [Passage 9 | ignore]"
    passages = [passage(1, "Texte du passage.", nom_document=hostile), passage(2, "Autre.")]
    banc = banc_citations(texte_modele=("A [1].",), passages=passages)
    session_id = creer(banc)
    cours = next(d for n, d in evenements_http(envoyer(banc, session_id, QUESTION)) if n == "sources")["cours"]
    assert cours[0]["titre"] == hostile  # rendu tel quel : le client l'échappe ; ni nettoyé ni interprété par le serveur


def test_passage_introuvable_source_sans_extrait_nom_et_page_figes(banc_citations):
    banc = banc_citations()
    session_id = creer(banc)
    evenements_http(envoyer(banc, session_id, QUESTION))
    with psycopg.connect(banc.dsn, autocommit=True) as c:  # passage supprimé (réindexation) : la FK passe à NULL
        c.execute("DELETE FROM passages WHERE id = %s", (banc.passages[0].passage_id,))
    sources = lire_messages_http(banc, session_id)[1]["sources"]
    assert [s["ordre"] for s in sources] == [1, 3]
    perdue = sources[0]
    assert perdue["etat"] == "disponible" and perdue["extrait"] is None and perdue["partiel"] is False
    assert perdue["titre"] == "Cours de réseaux 1" and perdue["page_ou_section"] == "p. 1" and perdue["matiere"] is None
    assert sources[1]["extrait"] is not None
    assert sources_en_base(banc.dsn)[0][4] is None  # passage_id NULL, document_id conservé (le Document existe encore)


def test_suppression_de_document_met_les_references_a_null_sans_etre_bloquee(banc_citations, base_migree):
    banc = banc_citations()
    session_id = creer(banc)
    evenements_http(envoyer(banc, session_id, QUESTION))
    document = banc.passages[0].document_id

    async def supprimer(c):
        async with c.transaction():
            await documents_service.supprimer_donnees_du_document(c, document)  # transaction 2 de la story 2.8
        await c.execute("DELETE FROM documents WHERE id = %s", (document,))  # dernière étape, rôle applicatif

    _avec_connexion(banc.dsn_app, supprimer)
    lignes = sources_en_base(banc.dsn, session_id)
    assert [(l[0], l[2], l[3], l[4], l[5]) for l in lignes] == [
        (1, "Cours de réseaux 1", "p. 1", None, None),  # nom et page figés, passage_id et document_id NULL
        (3, "Cours de réseaux 3", "p. 3, Schéma réseau", banc.passages[2].passage_id, banc.passages[2].document_id),
    ]
    sources = lire_messages_http(banc, session_id)[1]["sources"]
    assert sources[0]["extrait"] is None and sources[0]["titre"] == "Cours de réseaux 1" and sources[0]["etat"] == "document_supprime"  # story 3.14
    assert sources[1]["extrait"] is not None


# --------------------------------------------------------------------------- atomicité et pannes


def test_echec_d_ecriture_des_sources_rien_d_ecrit_erreur_service_indisponible(banc_citations, monkeypatch):
    banc = banc_citations()
    monkeypatch.setattr(chat_service, "PAUSE_ENTRE_ESSAIS", 0)

    async def casse(*args, **kwargs):
        raise psycopg.OperationalError("base indisponible SECRET")

    monkeypatch.setattr(repository, "inserer_sources", casse)
    session_id = creer(banc)
    evenements = evenements_http(envoyer(banc, session_id, QUESTION))
    noms = [n for n, _ in evenements]
    assert "fin" not in noms and "sources" not in noms
    assert evenements[-1] == ("erreur", {"type": "panne", "code": "SERVICE_INDISPONIBLE"})
    ErreurEvenement.model_validate(evenements[-1][1])
    assert sources_en_base(banc.dsn) == []
    # ni texte ni statut écrits : le message reste `en_generation` (reclassé plus tard par le balayage)
    assert messages(banc.dsn, session_id)[1][1:3] == ("", "en_generation")


def test_passage_inexistant_en_base_repli_sans_source_la_reponse_n_est_pas_perdue(banc_citations, monkeypatch):
    """Clé étrangère violée à l'écriture d'une Source (donnée des sources) : la transaction est annulée, puis UNE nouvelle
    tentative écrit le texte sans marqueur ni source ; `fin` est émis, jamais `sources`."""
    monkeypatch.setattr(chat_service, "PAUSE_ENTRE_ESSAIS", 0)
    passages = [passage(1, "Texte un."), passage(2, "Texte deux.")]
    banc = banc_citations(texte_modele=("A [1] B [2]. Voir [2024].",), passages=passages)
    with psycopg.connect(banc.dsn, autocommit=True) as c:  # le passage 2 n'existe pas en base (retiré après la recherche)
        c.execute("DELETE FROM passages WHERE id = %s", (passages[1].passage_id,))
    session_id = creer(banc)
    evenements = evenements_http(envoyer(banc, session_id, QUESTION))
    noms = [n for n, _ in evenements]
    assert noms[-1] == "fin" and "sources" not in noms and "erreur" not in noms
    assert sources_en_base(banc.dsn) == []  # rien d'écrit par la première tentative (transaction annulée)
    assert messages(banc.dsn, session_id)[1][1:3] == ("A B. Voir [2024].", "ok")  # aucun marqueur pendant


def test_donnee_refusee_par_postgres_repli_une_seule_fois_puis_echec(banc_citations, monkeypatch):
    monkeypatch.setattr(chat_service, "PAUSE_ENTRE_ESSAIS", 0)
    appels = []

    async def refuse(connexion, message_id, proprietaire_id, sources):
        appels.append(len(sources))
        raise psycopg.errors.StringDataRightTruncation("valeur refusée")

    monkeypatch.setattr(repository, "inserer_sources", refuse)
    banc = banc_citations()
    session_id = creer(banc)
    evenements = evenements_http(envoyer(banc, session_id, QUESTION))
    assert evenements[-1][0] == "fin" and "sources" not in [n for n, _ in evenements]
    assert appels == [2]  # une seule tentative avec sources ; la suivante n'en écrit aucune
    assert messages(banc.dsn, session_id)[1][1:3] == ("Un routeur relie des réseaux. Il choisit la route.", "ok")


def test_nul_dans_le_nom_du_document_n_empeche_pas_l_ecriture(banc_citations):
    from dataclasses import replace

    passages = [passage(1, "Texte un."), passage(2, "Texte deux.")]
    banc = banc_citations(texte_modele=("A [1].",), passages=passages)
    banc.retriever.passages = [replace(passages[0], nom_document="Cours\x00 un"), passages[1]]  # nom reçu avec un NUL
    session_id = creer(banc)
    cours = next(d for n, d in evenements_http(envoyer(banc, session_id, QUESTION)) if n == "sources")["cours"]
    assert cours[0]["titre"] == "Cours un" and sources_en_base(banc.dsn)[0][2] == "Cours un"


def test_session_supprimee_pendant_la_generation_rien_d_ecrit(banc_citations):
    banc = banc_citations()
    session_id = creer(banc)

    def supprimer():
        with psycopg.connect(banc.dsn, autocommit=True) as admin:
            admin.execute("DELETE FROM sessions WHERE id = %s", (session_id,))

    banc.llm.avant_flux = supprimer
    evenements = evenements_http(envoyer(banc, session_id, QUESTION))
    assert evenements[-1] == ("erreur", {"type": "panne", "code": "SESSION_SUPPRIMEE"})
    assert "fin" not in [n for n, _ in evenements] and "sources" not in [n for n, _ in evenements]
    assert sources_en_base(banc.dsn) == []


def test_message_reclasse_pendant_la_generation_aucune_source(banc_citations):
    banc = banc_citations()
    session_id = creer(banc)

    def reclasser():
        with psycopg.connect(banc.dsn, autocommit=True) as admin:
            admin.execute("UPDATE messages SET statut = 'interrompue' WHERE session_id = %s AND role = 'assistant'", (session_id,))

    banc.llm.avant_flux = reclasser
    evenements = evenements_http(envoyer(banc, session_id, QUESTION))
    assert evenements[-1] == ("erreur", {"type": "panne", "code": "ERREUR_INTERNE"})
    assert sources_en_base(banc.dsn) == []


def test_service_refuse_les_sources_invalides_sans_rien_ecrire(base_migree):
    dsn, dsn_app = base_migree
    p = passage(1, "Texte.")
    semer_passages(dsn, [p])
    with psycopg.connect(dsn, autocommit=True) as c:
        profil = uuid.uuid4()
        c.execute("INSERT INTO profils (id, email) VALUES (%s, 'a@example.com')", (profil,))

    def source(ordre, type_="cours"):
        return SourceProduite(ordre, type_, p.passage_id, p.document_id, "Doc", "p. 1", 0, 6)

    async def corps(c):
        sid = (await (await c.execute("INSERT INTO sessions (proprietaire_id) VALUES (%s) RETURNING id", (profil,))).fetchone())["id"]
        q = (await (await c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, client_message_id) "
            "VALUES (%s, 'utilisateur', 'q', 'ok', gen_random_uuid()) RETURNING id", (sid,))).fetchone())["id"]
        mid = (await (await c.execute(
            "INSERT INTO messages (session_id, role, statut, message_utilisateur_id) "
            "VALUES (%s, 'assistant', 'en_generation', %s) RETURNING id", (sid, q))).fetchone())["id"]
        invalides = [
            ("erreur", "cours", "ok", [source(1)]),  # statut non `ok`
            ("ok", "web", "AUCUNE_SOURCE_FIABLE", [source(1)]),  # décision `web`
            ("ok", None, None, [source(1)]),  # sans décision
            ("ok", "cours", "ok", [source(1), source(1)]),  # ordre dupliqué
            ("ok", "cours", "ok", [source(n) for n in range(1, 7)]),  # plus de 5
            ("ok", "cours", "ok", [source(6)]),  # ordre hors 1..5
            ("ok", "cours", "ok", [source(0)]),
            ("ok", "cours", "ok", [source(1, "web")]),  # le web n'est pas écrit ici
        ]
        for statut, decision, issue, sources in invalides:
            with pytest.raises(ValueError):
                await service.finaliser_message(c, profil, mid, statut, "x", decision, issue, sources)
        assert (await (await c.execute("SELECT statut FROM messages WHERE id = %s", (mid,))).fetchone())["statut"] == "en_generation"
        # valide : texte, statut, décision et sources ensemble ; puis plus rien (déjà finalisé)
        assert await service.finaliser_message(c, profil, mid, "ok", "x", "cours", "ok", [source(3), source(1)])
        assert not await service.finaliser_message(c, profil, mid, "ok", "y", "cours", "ok", [source(2)])
        lus = await service.sources_du_message(c, profil, sid, mid)
        assert [s.ordre for s in lus] == [1, 3] and lus[0].extrait == "Texte."
        # propriétaire d'un autre : rien
        assert await service.sources_du_message(c, uuid.uuid4(), sid, mid) == []
        assert await repository.lister_sources(c, sid, uuid.uuid4()) == []
        # écrire une source pour un message `en_generation` ou d'autrui : aucune ligne
        neuf = (await (await c.execute(
            "INSERT INTO messages (session_id, role, statut, message_utilisateur_id) "
            "VALUES (%s, 'assistant', 'en_generation', %s) RETURNING id", (sid, q))).fetchone())["id"]
        assert await repository.inserer_sources(c, neuf, profil, [source(1)]) == 0
        assert await repository.inserer_sources(c, mid, uuid.uuid4(), [source(2)]) == 0

    _avec_connexion(dsn_app, corps)
    assert [l[0] for l in sources_en_base(dsn)] == [1, 3]


# --------------------------------------------------------------------------- isolation, retiree, OpenAPI


def test_session_d_autrui_404_et_aucune_source_visible(fabrique_reelle, banc_citations, cle_ec):
    banc = banc_citations()
    session_id = creer(banc)
    evenements_http(envoyer(banc, session_id, QUESTION))
    autre = auth(jeton_github(cle_ec, email="autre@exemple.fr"))
    assert banc.client.post("/api/v1/me", headers=autre).status_code == 201
    r = banc.client.get(f"{URL}/{session_id}/messages", headers=autre)
    assert r.status_code == 404 and r.json()["code"] == "SESSION_INTROUVABLE"
    assert "Cours de réseaux" not in r.text
    inconnue = banc.client.get(f"{URL}/{uuid.uuid4()}/messages", headers=autre)
    assert inconnue.status_code == 404
    assert {**inconnue.json(), "request_id": None} == {**r.json(), "request_id": None}  # indiscernable d'une Session inconnue
    # sans jeton : 401
    assert banc.client.get(f"{URL}/{session_id}/messages").status_code == 401


def test_message_retiree_sans_sources_conservees_en_base(banc_citations):
    banc = banc_citations()
    session_id = creer(banc)
    evenements_http(envoyer(banc, session_id, QUESTION))
    assert len(lire_messages_http(banc, session_id)[1]["sources"]) == 2
    with psycopg.connect(banc.dsn, autocommit=True) as admin:
        # une Réponse `retiree` (epic 5) : insérée directement avec une Source ; le trigger interdit de modifier la ligne `ok`
        question = admin.execute("SELECT id FROM messages WHERE session_id = %s AND role = 'utilisateur'", (session_id,)).fetchone()[0]
        retiree = admin.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, message_utilisateur_id, decision, issue) "
            "VALUES (%s, 'assistant', '', 'retiree', %s, 'cours', 'ok') RETURNING id",
            (session_id, question),
        ).fetchone()[0]
        admin.execute(
            "INSERT INTO sources_citees (message_id, ordre, type, nom_document, page_ou_section, passage_id, document_id, "
            "extrait_debut, extrait_fin) VALUES (%s, 1, 'cours', 'Doc', 'p. 1', %s, %s, 0, 10)",
            (retiree, banc.passages[0].passage_id, banc.passages[0].document_id),
        )
    items = lire_messages_http(banc, session_id)
    retiree_json = next(m for m in items if m["id"] == str(retiree))
    assert retiree_json["statut"] == "retiree" and retiree_json["contenu"] == "" and retiree_json["sources"] == []
    assert lire(banc.dsn, "SELECT count(*) FROM sources_citees WHERE message_id = %s", (retiree,))[0][0] == 1  # conservée
    assert len(next(m for m in items if m["statut"] == "ok" and m["role"] == "assistant")["sources"]) == 2


def test_messages_interrompus_ou_en_erreur_sans_sources(banc_citations):
    banc = banc_citations()
    banc.llm.scenarios_flux = [["Début [1] ", LLMIndisponible("coupure")]]
    session_id = creer(banc)
    evenements_http(envoyer(banc, session_id, QUESTION))
    assistant = lire_messages_http(banc, session_id)[1]
    assert assistant["statut"] == "erreur" and assistant["sources"] == []
    assert sources_en_base(banc.dsn) == []


def test_openapi_aucune_route_n_accepte_passage_ni_document_et_aucun_fichier_servi():
    schema = construire_schema()
    unique = "/api/v1/sessions/{session_id}/sources/{source_id}/image"  # story 3.10 : seule route à porter `source_id` (la page vient de la ligne)
    for chemin, operations in schema["paths"].items():
        if "/admin/" in chemin or chemin == unique:
            continue  # l'administration gère les Documents ; hors du périmètre des Sources
        assert "{passage_id}" not in chemin and "{document_id}" not in chemin and "{source_id}" not in chemin
        for operation in operations.values():
            if not isinstance(operation, dict):
                continue
            assert not {p["name"] for p in operation.get("parameters", [])} & {"passage_id", "document_id", "source_id"}
            corps = operation.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema", {})
            if "$ref" in corps:
                corps = schema["components"]["schemas"][corps["$ref"].rsplit("/", 1)[1]]
            assert not set(corps.get("properties", {})) & {"passage_id", "document_id", "source_id"}
    entree = schema["components"]["schemas"]["QuestionEntree"]
    assert set(entree["properties"]) == {"client_message_id", "contenu", "pii_confirmee"} and entree["additionalProperties"] is False
    # aucune route des modules `documents` et `sessions` ne sert le fichier original ni l'image d'une page
    for chemin, operations in schema["paths"].items():
        if chemin == unique:
            continue
        assert not re.search(r"original|telecharg|download|fichier|image|page", chemin, re.I), chemin
        for operation in operations.values():
            if isinstance(operation, dict):
                for reponse in operation.get("responses", {}).values():
                    types = set(reponse.get("content", {}))
                    assert not {t for t in types if t.startswith(("image/", "application/pdf", "application/octet-stream"))}


def test_openapi_expose_sources_dans_la_reponse_des_messages():
    schema = construire_schema()["components"]["schemas"]
    assert set(schema["MessageReponse"]["properties"]) >= {"sources"}
    assert schema["MessageReponse"]["properties"]["sources"]["items"] == {"$ref": "#/components/schemas/SourceCitee"}
    versionne = json.loads((RACINE / "docs" / "api" / "openapi.json").read_text(encoding="utf-8"))
    assert versionne["components"]["schemas"]["SourceCitee"] == schema["SourceCitee"]  # fichier versionné à jour
    assert versionne["components"]["schemas"]["MessageReponse"] == schema["MessageReponse"]


# --------------------------------------------------------------------------- contrat Pydantic / OpenAPI / SSE / TypeScript

CHAMPS_SOURCE = {
    "id", "ordre", "type", "titre", "page_ou_section", "extrait", "partiel", "matiere", "etat", "image_disponible",
    "description_page", "url", "domaine", "extrait_web",
}


def champs_typescript(texte: str, interface: str) -> set[str]:
    """Champs (propriétés de premier niveau) de `interface: { … }` du fichier généré par openapi-typescript."""
    debut = texte.index(f"        {interface}: {{")
    fin = texte.index("\n        };", debut)
    return set(re.findall(r"^            ([a-z_]+)\??: ", texte[debut:fin], re.MULTILINE))


def test_contrat_champs_source_citee_pydantic_openapi_sse():
    assert set(SourceCitee.model_fields) == CHAMPS_SOURCE
    openapi = json.loads((RACINE / "docs" / "api" / "openapi.json").read_text(encoding="utf-8"))
    assert set(openapi["components"]["schemas"]["SourceCitee"]["properties"]) == CHAMPS_SOURCE
    contrat = json.loads((RACINE / "contrats" / "evenements-sse.schema.json").read_text(encoding="utf-8"))
    assert set(contrat["$defs"]["SourceCitee"]["properties"]) == CHAMPS_SOURCE  # UNE définition, deux contrats
    assert contrat == construire_schema_evenements()
    assert set(SourcesEvenement.model_fields) == {"message_id", "cours", "web"}
    assert SourceCitee is SourcesEvenement.model_fields["cours"].annotation.__args__[0]  # même classe pour l'événement et GET
    assert MessageReponse.model_fields["sources"].annotation.__args__[0] is SourceCitee
    obligatoires = {n for n, f in SourceCitee.model_fields.items() if f.is_required()}
    assert obligatoires == {"id", "ordre", "type", "titre"}
    assert SourceCitee.model_json_schema()["properties"]["extrait"]["anyOf"][0]["maxLength"] == 400


def test_contrat_champs_source_citee_types_typescript_generes():
    ts = RACINE.parent / "frontend" / "src" / "lib" / "api" / "schema.ts"
    if not ts.exists():
        pytest.skip("frontend non monté dans ce conteneur : le même contrôle existe en vitest (contrat-sources.test.ts)")
    texte = ts.read_text(encoding="utf-8")
    assert champs_typescript(texte, "SourceCitee") == CHAMPS_SOURCE
    assert "sources?: components[\"schemas\"][\"SourceCitee\"][]" in texte
    assert champs_typescript(texte, "MessageReponse") == set(MessageReponse.model_fields)


# --------------------------------------------------------------------------- migration 0013


def test_migration_0013_table_contraintes_droits_et_cascades(base_migree):
    dsn, dsn_app = base_migree
    assert lire(dsn, "SELECT version FROM schema_migrations ORDER BY 1")[-15:] == [("0015",), ("0016",), ("0017",), ("0018",), ("0019",), ("0020",), ("0021",), ("0022",), ("0023",), ("0024",), ("0025",), ("0026",), ("0027",), ("0028",), ("0029",)]
    colonnes = {
        c[0]: c[1:]
        for c in lire(
            dsn,
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
            "WHERE table_name = 'sources_citees'",
        )
    }
    assert colonnes == {
        "id": ("uuid", "NO"), "message_id": ("uuid", "NO"), "ordre": ("integer", "NO"), "type": ("text", "NO"),
        "nom_document": ("text", "YES"), "page_ou_section": ("text", "YES"), "passage_id": ("uuid", "YES"),
        "document_id": ("uuid", "YES"), "extrait_debut": ("integer", "YES"), "extrait_fin": ("integer", "YES"),
        "titre": ("text", "YES"), "url": ("text", "YES"), "domaine": ("text", "YES"),
        "extrait_web": ("text", "YES"), "extrait_web_partiel": ("boolean", "NO"),  # migration 0014 (story 3.11)
        "cree_le": ("timestamp with time zone", "NO"),
    }
    # clés étrangères : message CASCADE, passage et document SET NULL
    regles = dict(lire(
        dsn,
        "SELECT a.attname, c.confdeltype FROM pg_constraint c JOIN pg_attribute a ON a.attrelid = c.conrelid "
        "AND a.attnum = ANY (c.conkey) WHERE c.conrelid = 'sources_citees'::regclass AND c.contype = 'f'",
    ))
    assert regles == {"message_id": "c", "passage_id": "n", "document_id": "n"}
    # RLS « tout refuser » ; droits minimaux ; aucune autre table créée
    assert lire(dsn, "SELECT relrowsecurity FROM pg_class WHERE relname = 'sources_citees'")[0][0] is True
    assert lire(dsn, "SELECT policyname, roles::text FROM pg_policies WHERE tablename = 'sources_citees'") == [
        ("sources_citees_application", "{ragsco_app}")
    ]
    droits = {
        d: lire(dsn, f"SELECT has_table_privilege('ragsco_app', 'sources_citees', '{d}')")[0][0]
        for d in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")
    }
    assert droits == {"SELECT": True, "INSERT": True, "UPDATE": False, "DELETE": False, "TRUNCATE": False}
    for role in ("anon", "authenticated"):
        if lire(dsn, "SELECT count(*) FROM pg_roles WHERE rolname = %s", (role,))[0][0]:
            assert not lire(dsn, f"SELECT has_table_privilege('{role}', 'sources_citees', 'SELECT')")[0][0]
    tables = {t[0] for t in lire(dsn, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}
    assert "sources_citees" in tables and not tables & {"citations", "sources", "sources_web", "compteurs"}
    with psycopg.connect(dsn, autocommit=True) as c:
        profil = uuid.uuid4()
        c.execute("INSERT INTO profils (id, email) VALUES (%s, 'a@example.com')", (profil,))
        sid = c.execute("INSERT INTO sessions (proprietaire_id) VALUES (%s) RETURNING id", (profil,)).fetchone()[0]
        q = c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, client_message_id) "
            "VALUES (%s, 'utilisateur', 'q', 'ok', gen_random_uuid()) RETURNING id", (sid,)
        ).fetchone()[0]
        mid = c.execute(
            "INSERT INTO messages (session_id, role, statut, message_utilisateur_id) "
            "VALUES (%s, 'assistant', 'en_generation', %s) RETURNING id", (sid, q)
        ).fetchone()[0]

        def inserer(ordre=1, type_="cours", debut=0, fin=10, message=mid):
            return c.execute(
                "INSERT INTO sources_citees (message_id, ordre, type, extrait_debut, extrait_fin) "
                "VALUES (%s, %s, %s, %s, %s) RETURNING id", (message, ordre, type_, debut, fin)
            )

        inserer(1)
        inserer(3, "visuel")
        # les Sources web (3.11) exigent une réponse `mixte` ou `web` (migration 0014) : voir `test_complement_web.py` ;
        # ici, une réponse mixte est finalisée puis les Sources web (titre, url, domaine) sont écrites.
        c.execute("UPDATE messages SET statut = 'ok', contenu = 'r', decision = 'mixte', issue = 'ok' WHERE id = %s", (mid,))

        def inserer_web(ordre):
            c.execute(
                "INSERT INTO sources_citees (message_id, ordre, type, titre, url, domaine) "
                "VALUES (%s, %s, 'web', 'T', 'https://a.example.org/', 'a.example.org')", (mid, ordre)
            )

        inserer_web(4)
        inserer_web(10)  # pas de borne haute : les Sources web (3.11) continuent la numérotation des cours
        with pytest.raises(psycopg.errors.UniqueViolation):  # unicité (message_id, ordre)
            inserer(1)
        for invalide in (dict(type_="autre"), dict(type_="COURS"), dict(ordre=0), dict(ordre=-1),
                         dict(debut=5, fin=5), dict(debut=-1, fin=3), dict(debut=3, fin=None), dict(debut=None, fin=3),
                         dict(debut=9, fin=2)):
            with pytest.raises(psycopg.errors.CheckViolation):
                inserer(ordre=invalide.pop("ordre", 7), **invalide)
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            inserer(1, message=uuid.uuid4())
        # trigger de `messages` : la finalisation ne touche pas `sources_citees`, et la ligne finalisée reste immuable
        with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
            c.execute("UPDATE messages SET contenu = 'autre' WHERE id = %s", (mid,))
        assert lire(dsn, "SELECT count(*) FROM sources_citees WHERE message_id = %s", (mid,))[0][0] == 4
        # suppression de la Session : les Sources partent en cascade
        c.execute("DELETE FROM sessions WHERE id = %s", (sid,))
        assert lire(dsn, "SELECT count(*) FROM sources_citees")[0][0] == 0
    # le rôle applicatif ne peut ni modifier ni supprimer une Source
    with psycopg.connect(dsn_app, autocommit=True) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE sources_citees SET ordre = 9")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("DELETE FROM sources_citees")


# --------------------------------------------------------------------------- texte sans marqueur quand aucune Source n'est écrite

BRUT = "Fait [1] et [2][9]. Année [2024] et `t[1]`."
NETTOYE = "Fait et. Année [2024] et `t[1]`."


def test_evenement_erreur_texte_enregistre_sans_marqueur_ni_source(fabrique):
    from tests.fakes.pipeline_reponse_faux import PipelineFaux

    banc = fabrique(PipelineFaux([
        EvenementSSE("jeton", {"texte": BRUT}),
        EvenementSSE("erreur", {"type": "panne", "code": "FOURNISSEUR_IA_INDISPONIBLE"}),
    ]))
    session_id = creer(banc)
    evenements_http(envoyer(banc, session_id, QUESTION))
    assert messages(banc.dsn, session_id)[1][1:3] == (NETTOYE, "erreur") and sources_en_base(banc.dsn) == []


def test_panne_du_pipeline_texte_enregistre_sans_marqueur(fabrique):
    from tests.fakes.pipeline_reponse_faux import PipelineFaux

    banc = fabrique(PipelineFaux([EvenementSSE("jeton", {"texte": BRUT})], panne=RuntimeError("x")))  # `_FinDeFlux`
    session_id = creer(banc)
    evenements = evenements_http(envoyer(banc, session_id, QUESTION))
    assert evenements[-1][1]["code"] == "ERREUR_INTERNE"
    assert messages(banc.dsn, session_id)[1][1:3] == (NETTOYE, "erreur")


def test_evenement_non_serialisable_texte_enregistre_sans_marqueur(fabrique):
    from tests.fakes.pipeline_reponse_faux import PipelineFaux

    banc = fabrique(PipelineFaux([EvenementSSE("jeton", {"texte": BRUT}), EvenementSSE("etape", {"x": object()})]))
    session_id = creer(banc)
    evenements_http(envoyer(banc, session_id, QUESTION))
    assert messages(banc.dsn, session_id)[1][1:3] == (NETTOYE, "erreur")


def test_interruption_texte_enregistre_sans_marqueur(banc):
    from tests.test_sessions_flux_robustesse import Bloque, flux_de, semer, statut_de
    from app.core.deps import creer_pool

    class BloqueAvecMarqueurs(Bloque):
        async def executer(self, demande):
            yield EvenementSSE("jeton", {"texte": BRUT})
            await self.libere.wait()
            yield EvenementSSE("fin", {})

    ids = semer(banc)

    async def scenario():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            flux = flux_de(pool, BloqueAvecMarqueurs(), ids)
            assert (await flux.trames.__anext__()).startswith("event: jeton")
            await flux.trames.aclose()  # abandon : `interrompue`
        finally:
            await pool.close()

    asyncio.run(scenario())
    assert statut_de(banc, ids[3]) == ("interrompue", NETTOYE)
    assert sources_en_base(banc.dsn) == []
