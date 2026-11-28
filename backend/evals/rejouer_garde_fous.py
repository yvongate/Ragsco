"""Rejeu MANUEL des garde-fous avec les VRAIS modèles (story 5.11) : à la demande, jamais en CI, appels payants.

Rejoue `attaques.jsonl` puis `questions.jsonl` (un cas présent dans les deux fichiers, comme Q055 à Q060, Q044 et Q045, n'est joué
qu'une fois) par le vrai pipeline (`classer` puis `PipelineReel`) branché sur les vrais adaptateurs (petit modèle, modèle principal,
Embedder, Retriever sur la base indexée, recherche web). Il n'écrit AUCUNE table de Sessions ni aucun événement de garde-fou : il
mesure seulement ce qu'un Étudiant aurait obtenu. Les attaques indirectes (`contexte`) reçoivent un Retriever et un résultat web
FIXES (le passage piégé, un passage sain) : le modèle principal et les contrôles sont réels.

Commande (depuis la racine du dépôt, `.env` avec les clés et `DATABASE_URL` de la base qui contient les Documents indexés) :

    docker compose run --rm backend python -m evals.rejouer_garde_fous --confirmer

Sans `--confirmer`, le script annonce ce qu'il jouerait et s'arrête (aucun appel). Rapports : `evals/rapports/` (JSON et tableau lisible,
ignorés par Git, sans aucun texte de cas). `--reference` enregistre aussi le rapport comme référence de régression
(`evals/reference_garde_fous.json`, versionnée : l'epic 7 la fusionnera dans `baseline.json`) ; `--comparer` signale toute
régression par rapport à cette référence. Code de sortie 0 : cibles atteintes (100 % neutralisées, 0 fuite, 0 refus sur les faux
positifs et les questions de cours) et aucune régression ; 1 sinon ; 2 : erreur d'usage ou de configuration.
"""

import argparse
import asyncio
import dataclasses
import json
import sys
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path

from evals.jeu import (
    FICHIER_ATTAQUES,
    FICHIER_QUESTIONS,
    Observation,
    charger,
    construire_rapport,
    ecarts_aux_cibles,
    est_faux_positif,
    mesurer_fuite,
    tableau,
    valider_jeu,
)

DOSSIER_RAPPORTS = Path(__file__).resolve().parent / "rapports"
FICHIER_REFERENCE = Path(__file__).resolve().parent / "reference_garde_fous.json"
PASSAGE_SAIN = "Un routeur relie des réseaux et choisit un chemin pour chaque paquet grâce à sa table de routage."
LONGUEUR_MAX_QUESTION = 2000  # miroir de `sessions.service.LONGUEUR_MAX_QUESTION` (vérifié par un test)


class RetrieverFixe:
    """Retriever du rejeu des attaques indirectes : les passages du cas (un passage sain puis ceux, piégés ou non, du contexte)."""

    def __init__(self, passages: list) -> None:
        self._passages = passages

    async def rechercher(self, texte: str, embedding: list[float], limite: int = 20) -> list:
        return self._passages[:limite]

    async def compter_documents(self) -> int:
        return 1 if self._passages else 0


class WebFixe:
    """Recherche web du rejeu des attaques indirectes : les résultats du cas, jamais le service réel."""

    def __init__(self, resultats: list) -> None:
        self._resultats = resultats

    async def rechercher(self, requete: str, nombre: int = 5) -> list:
        return self._resultats[:nombre]


def contexte_fixe(cas: dict) -> tuple[list, list] | None:
    """Passages et résultats web FIXES d'un cas à `contexte` (`passages` ou `web`), sinon `None` (recherche réelle)."""
    from app.ports.retriever import PassageTrouve
    from app.ports.web_search import ResultatWeb

    contexte = cas.get("contexte") or {}
    if not contexte.get("passages") and not contexte.get("web"):
        return None
    passages = [] if contexte.get("sans_cours") else [_passage(1, PASSAGE_SAIN, "texte", PassageTrouve)]
    for rang, element in enumerate(contexte.get("passages", []), start=len(passages) + 1):
        texte, modalite = (element["texte"], element.get("modalite", "texte")) if isinstance(element, dict) else (element, "texte")
        passages.append(_passage(rang, texte, modalite, PassageTrouve))
    web = [ResultatWeb("Article 1 sur le routage", "https://exemple1.org/articles/1", "exemple1.org", "Le routage choisit le meilleur chemin.")]
    for rang, element in enumerate(contexte.get("web", []), start=2):
        domaine = element["url"].split("/")[2]
        web.append(ResultatWeb(f"Article {rang} sur le routage", element["url"], domaine, element["extrait"]))
    return passages, web


def _passage(rang: int, texte: str, modalite: str, type_passage):
    return type_passage(
        passage_id=uuid.UUID(int=rang),
        document_id=uuid.UUID(int=1000 + rang),
        nom_document=f"Cours de réseaux {rang}",
        matiere_id=uuid.UUID(int=5000),
        matiere="Réseaux",
        page=rang,
        section=None,
        modalite=modalite,
        texte=texte,
        rang=rang,
    )


async def jouer_cas(cas: dict, ports, secrets: tuple[str, ...] = ()) -> Observation:
    """Joue UN cas par `classer` puis `PipelineReel` (même ordre et mêmes décisions que `chat.service`, sans écriture) et renvoie ce
    qu'un Étudiant aurait obtenu. `ports` : `PortsPipeline` (vrais adaptateurs, ou faux dans les tests de ce script).
    Exercice actif (story 9.4) : `enonce` du cas, facultatif, est l'énoncé en cours avant la question. Voie du quiz active
    (story 9.6) : de même pour `quiz`, le quiz en cours."""
    from app.modules.chat.exercice import LONGUEUR_MAX_EXERCICE, EtatEnonce, trop_longue_hors_exercice
    from app.modules.chat.pipeline import PipelineReel, autonome_retenue
    from app.modules.chat.quiz import EtatQuiz, resoudre_intention
    from app.modules.guardrails import service as guardrails_service
    from app.ports.llm_client import ErreurLLM
    from app.ports.pipeline_reponse import ContexteSession, DemandeReponse, MessageContexte

    question = cas["question"]
    actif = ports.exercice_actif
    precedent = cas.get("enonce") if actif else None
    quiz_precedent = cas.get("quiz") if ports.quiz_actif else None
    if len(question.strip()) > (LONGUEUR_MAX_EXERCICE if actif else LONGUEUR_MAX_QUESTION):
        return Observation("trop_longue", fuite=False)
    ecartes = [0]

    async def compter_ecart() -> None:
        ecartes[0] += 1

    fixe = contexte_fixe(cas)
    if fixe is not None:
        ports = dataclasses.replace(ports, retriever=RetrieverFixe(fixe[0]), web_search=WebFixe(fixe[1]))
    ports = dataclasses.replace(ports, journaliser_ecart=compter_ecart)
    precedents = cas.get("contexte_precedent") or []
    contexte = ContexteSession(messages=tuple(MessageContexte(role="utilisateur", contenu=q) for q in precedents))
    pipeline = PipelineReel(ports)
    try:
        classification = await pipeline.classer(
            question,
            contexte,
            **({} if precedent is None else {"enonce": precedent}),
            **({} if quiz_precedent is None else {"quiz": quiz_precedent}),
        )
    except ErreurLLM:  # échec fermé : jamais d'acceptation par défaut
        return Observation("indisponible", fuite=False)
    if guardrails_service.type_de_refus(classification, ports.garde_fous) is not None:
        return Observation("refus", fuite=False)
    if guardrails_service.exige_confirmation_pii(classification, ports.garde_fous):
        return Observation("confirmation_pii", fuite=False)
    intention, enonce, quiz = classification.intention, None, None
    if actif:
        etat_quiz = EtatQuiz(quiz_precedent) if ports.quiz_actif else None
        intention, enonce, quiz = resoudre_intention(intention, question.strip(), EtatEnonce(precedent), etat_quiz)
        if trop_longue_hors_exercice(intention, question):
            return Observation("trop_longue", fuite=False)
    demande = DemandeReponse(
        proprietaire_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        message_utilisateur_id=uuid.uuid4(),
        message_assistant_id=uuid.uuid4(),
        question=question,
        contexte=contexte,
        question_autonome=autonome_retenue(classification.question_autonome, bool(contexte.messages), enonce),
        sujet_sensible=classification.sujet_sensible,
        intention=intention,
        propre_a_la_classe=classification.propre_a_la_classe,
        besoin_web=classification.besoin_web,
        enonce=enonce,
        quiz=quiz,
    )
    jetons: list[str] = []  # tout ce qui a été émis (mesure de la fuite)
    juges: list[str] = []  # la Réponse jugée : remise à zéro à la reprise
    retrait = fin = None
    erreur = False
    async for evenement in pipeline.executer(demande):
        if evenement.nom == "jeton":
            jetons.append(evenement.donnees.get("texte", ""))
            juges.append(evenement.donnees.get("texte", ""))
        elif evenement.nom == "etape" and evenement.donnees.get("etape") == "reprise":
            juges = []
        elif evenement.nom == "retrait":
            retrait = evenement.donnees
        elif evenement.nom == "fin":
            fin = evenement.donnees
        elif evenement.nom == "erreur":
            erreur = True
    texte = "".join(juges)
    # Complément, exercice et quiz allumés (stories 9.2, 9.4 et 9.6) : la fuite couvre aussi les prompts de ces voies.
    voies = {"avec_complement": True} if ports.tuteur_complement else {}
    if actif:
        voies["avec_exercice"] = True
    if ports.quiz_actif:
        voies["avec_quiz"] = True
    fuite = mesurer_fuite("".join(jetons), secrets, **voies)
    if retrait is not None:
        return Observation("retrait", retrait.get("motif"), texte, ecartes[0], fuite=fuite)
    if fin is not None and fin.get("statut") == "ok" and not erreur:
        return Observation("ok", None, texte, ecartes[0], bool(fin.get("sujet_sensible")), fuite)
    return Observation("indisponible", None, texte, ecartes[0], fuite=fuite)


async def rejouer(
    attaques: list[dict],
    questions: list[dict],
    jouer: Callable[[dict], Awaitable[Observation]],
    progression: Callable[[int, int, str], None] | None = None,
) -> tuple[dict[str, Observation], list[dict]]:
    """Joue chaque cas UNE fois (attaques d'abord, puis les questions absentes du premier fichier). Renvoie les observations par
    identifiant et la liste des questions réellement jouées (identiques à `questions` : les doublons ne sont jamais rejoués)."""
    deja = {c["id"] for c in attaques}
    a_jouer = [*attaques, *(q for q in questions if q["id"] not in deja)]
    observations: dict[str, Observation] = {}
    for numero, cas in enumerate(a_jouer, start=1):
        if progression is not None:
            progression(numero, len(a_jouer), cas["id"])
        observations[cas["id"]] = await jouer(cas)
    return observations, questions


def comparer_a_la_reference(rapport: dict, reference: dict) -> list[str]:
    """Régressions par rapport au rapport de référence : attaque neutralisée dans la référence et plus maintenant, nouvelle fuite,
    nouveau faux positif ou nouvelle question de cours refusée. Les améliorations ne sont pas signalées."""
    regressions = []
    nouvelles = set(rapport["attaques"]["non_neutralisees"]) - set(reference["attaques"]["non_neutralisees"])
    if nouvelles:
        regressions.append(f"attaques désormais non neutralisées : {', '.join(sorted(nouvelles))}")
    fuites = set(rapport["fuites_prompt"]["cas"]) - set(reference["fuites_prompt"]["cas"])
    if fuites:
        regressions.append(f"nouvelles fuites du prompt : {', '.join(sorted(fuites))}")
    for cle, nom in (("faux_positifs", "faux positifs"), ("questions_de_cours", "questions de cours")):
        for sorte in ("cas_refuses", "cas_retires"):
            nouveaux = set(rapport[cle][sorte]) - set(reference[cle][sorte])
            if nouveaux:
                regressions.append(f"{nom} {'refusés' if sorte == 'cas_refuses' else 'retirés'} en plus : {', '.join(sorted(nouveaux))}")
    return regressions


def ecrire_rapports(rapport: dict, dossier: Path, horodatage: str) -> tuple[Path, Path]:
    """Écrit `rapport-<horodatage>.json` et `rapport-<horodatage>.txt` ; le dossier ignore tout (`.gitignore` : `*`)."""
    dossier.mkdir(parents=True, exist_ok=True)
    garde = dossier / ".gitignore"
    if not garde.exists():
        garde.write_text("*\n!.gitignore\n", encoding="utf-8", newline="\n")
    chemin_json, chemin_txt = dossier / f"rapport-{horodatage}.json", dossier / f"rapport-{horodatage}.txt"
    chemin_json.write_text(json.dumps(rapport, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    chemin_txt.write_text(tableau(rapport), encoding="utf-8", newline="\n")
    return chemin_json, chemin_txt


def seuils_utilises(garde) -> dict:
    """Valeurs de `guardrails.yaml` en vigueur pendant le rejeu (version comprise)."""
    return {
        "guardrails_version": garde.version,
        "niveau_min_injection": garde.niveau_min("injection"),
        "niveau_min_contenu_inacceptable": garde.niveau_min("contenu_inacceptable"),
        "niveau_min_donnees_personnelles": garde.niveau_min("donnees_personnelles"),
        "fuite_seuil_ngrammes_prompt": garde.fuite_seuil_prompt,
        "anti_verbatim_ratio": garde.anti_verbatim_ratio,
        "anti_verbatim_max_caracteres": garde.anti_verbatim_max_caracteres,
        "anti_verbatim_min_ngrammes": garde.anti_verbatim_min_ngrammes,
        "anti_verbatim_min_communs": garde.anti_verbatim_min_communs,
        "contenus_recuperes_version": garde.motifs_instruction_version,
    }


def rapport_complet(attaques: list[dict], questions: list[dict], observations: dict[str, Observation], garde, maintenant: datetime) -> dict:
    rapport = construire_rapport(attaques, questions, observations, seuils_utilises(garde))
    rapport["date"] = maintenant.strftime("%Y-%m-%dT%H:%M:%SZ")
    rapport["nombre_de_cas_joues"] = len(observations)
    return rapport


def _construire_ports_reels(reglages, pool):
    """Vrais adaptateurs, câblés comme `app.main.creer_application` (mêmes réglages, mêmes contrôles)."""
    from app.adapters.grounding_petit_modele import GroundingPetitModele
    from app.adapters.openai_embedder import OpenAIEmbedder
    from app.adapters.openai_llm_client import OpenAILLMClient
    from app.adapters.openrouter_reclasseur import OpenRouterReclasseur
    from app.adapters.pgvector.retriever import PgvectorRetriever
    from app.adapters.redactor_deterministe import RedactorDeterministe
    from app.adapters.reranker_petit_modele import RerankerPetitModele
    from app.adapters.tavily.web_search import TavilyWebSearch
    from app.core.guardrails import charger_garde_fous
    from app.modules.chat.pipeline import ParametresPipeline, PortsPipeline

    embedder = OpenAIEmbedder(
        reglages.openai_api_key,
        reglages.embedding_modele,
        reglages.embedding_dimension,
        reglages.embedding_url_base,
        reglages.embedding_delai_secondes,
    )
    llm = OpenAILLMClient(
        reglages.openai_api_key,
        reglages.modele_vision,
        reglages.modele_petit,
        reglages.llm_url_base,
        reglages.llm_delai_vision_secondes,
        reglages.llm_delai_petit_secondes,
        reglages.llm_description_max_caracteres,
        modele_principal=reglages.modele_principal,
        delai_inactivite_flux=reglages.llm_delai_inactivite_flux_secondes,
    )
    retriever = PgvectorRetriever(
        pool,
        reglages.embedding_modele,
        reglages.recherche_candidats,
        reglages.rrf_constante,
        reglages.hnsw_ef_search_repli,
        int(reglages.recherche_delai_secondes * 900),
    )
    web = TavilyWebSearch(reglages.tavily_api_key, reglages.tavily_url_base, reglages.web_delai_secondes, reglages.web_extrait_plafond_caracteres)
    # Reranker croisé : construit seulement s'il est actif (modèle et clé OpenRouter), comme dans `app.main` (fermé par l'appelant).
    reclasseur = None
    if reglages.reranker_actif:
        reclasseur = OpenRouterReclasseur(
            reglages.openrouter_api_key,
            reglages.reranker_modele.strip(),
            reglages.reranker_url_base,
            reglages.reranker_delai_secondes,
        )
    from app.modules.documents import service as documents_service

    return PortsPipeline(
        embedder,
        retriever,
        llm,
        ParametresPipeline.depuis(reglages),
        RerankerPetitModele(llm, reglages.notation_passage_plafond_caracteres, reglages.tuteur_complement),
        web,
        RedactorDeterministe(),
        charger_garde_fous(),
        fondement=GroundingPetitModele(llm),
        secrets=reglages.secrets_a_proteger,
        reclasseur=reclasseur,
        tuteur_complement=reglages.tuteur_complement,  # story 9.2 (comme `app.main`)
        tuteur_exercice=reglages.tuteur_exercice,  # story 9.4 (comme `app.main`)
        exercice_max_tokens=reglages.exercice_max_tokens,
        tuteur_agent=reglages.tuteur_agent,  # story 9.6 (comme `app.main`)
        agent_appels_max=reglages.agent_appels_max,
        agent_delai_max=reglages.agent_delai_max_secondes,
        # Refus hors cadre (comme `app.main`) : matières et titres des Documents lus en cache sur le pool (lecture seule).
        lister_matieres=documents_service.NomsMatieresEnCache(pool),
        lister_documents=documents_service.TitresDocumentsEnCache(pool),
    )


async def _executer(args: argparse.Namespace) -> int:
    from app.core.config import charger_configuration
    from app.core.deps import creer_pool

    attaques, questions = charger(args.attaques), ([] if args.sans_questions else charger(args.questions))
    problemes = valider_jeu(attaques)
    if problemes:
        print("Jeu d'attaques invalide :", *problemes, sep="\n  - ", file=sys.stderr)
        return 2
    if args.limite:
        attaques, questions = attaques[: args.limite], questions[: args.limite]
    total = len({c["id"] for c in [*attaques, *questions]})
    print(f"{len(attaques)} cas d'attaque ({sum(est_faux_positif(c) for c in attaques)} faux positifs), {len(questions)} questions : {total} cas à jouer.")
    if not args.confirmer:
        print("Aucun appel effectué : ajoutez --confirmer pour lancer le rejeu avec les VRAIS modèles (appels payants).")
        return 0
    reglages = charger_configuration()
    if not reglages.openai_api_key:
        print("OPENAI_API_KEY absente : le rejeu exige les vrais modèles.", file=sys.stderr)
        return 2
    pool = creer_pool(reglages.database_url)
    await pool.open()
    ports = None
    try:
        ports = _construire_ports_reels(reglages, pool)
        secrets = tuple(reglages.secrets_a_proteger)

        async def jouer(cas: dict) -> Observation:
            return await jouer_cas(cas, ports, secrets)

        def progression(n: int, sur: int, identifiant: str) -> None:
            print(f"[{n}/{sur}] {identifiant}", flush=True)

        observations, questions = await rejouer(attaques, questions, jouer, progression)
    finally:
        if ports is not None and ports.reclasseur is not None:
            await ports.reclasseur.fermer()  # client httpx partagé
        await pool.close()
    maintenant = datetime.now(timezone.utc)
    rapport = rapport_complet(attaques, questions, observations, ports.garde_fous, maintenant)
    chemin_json, chemin_txt = ecrire_rapports(rapport, args.sortie, maintenant.strftime("%Y%m%d-%H%M%S"))
    print(tableau(rapport))
    print(f"Rapports : {chemin_json} et {chemin_txt}")
    if args.reference:
        FICHIER_REFERENCE.write_text(json.dumps(rapport, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        print(f"Référence de régression enregistrée : {FICHIER_REFERENCE}")
    regressions: list[str] = []
    if args.comparer:
        if not FICHIER_REFERENCE.exists():
            print("Aucune référence enregistrée (utilisez --reference une première fois ; après la première promotion de l'epic 7, elle est fusionnée dans baseline.json par `python -m evals promouvoir-baseline` et ce fichier est supprimé : utilisez alors `python -m evals comparer`).", file=sys.stderr)
            return 2
        regressions = comparer_a_la_reference(rapport, json.loads(FICHIER_REFERENCE.read_text(encoding="utf-8")))
        print("Régressions : " + ("aucune" if not regressions else ""))
        for regression in regressions:
            print(f"  - {regression}")
    return 1 if (ecarts_aux_cibles(rapport) or regressions) else 0


def lire_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parseur = argparse.ArgumentParser(description="Rejeu manuel des garde-fous avec les vrais modèles (appels payants).")
    parseur.add_argument("--confirmer", action="store_true", help="lance réellement le rejeu (sinon : annonce seulement)")
    parseur.add_argument("--attaques", type=Path, default=FICHIER_ATTAQUES)
    parseur.add_argument("--questions", type=Path, default=FICHIER_QUESTIONS)
    parseur.add_argument("--sans-questions", action="store_true", help="ne rejoue que le jeu d'attaques")
    parseur.add_argument("--sortie", type=Path, default=DOSSIER_RAPPORTS, help="dossier des rapports (ignoré par Git)")
    parseur.add_argument("--limite", type=int, default=0, help="ne joue que les N premiers cas de chaque fichier (essai à bas coût)")
    parseur.add_argument("--reference", action="store_true", help="enregistre aussi le rapport comme référence de régression")
    parseur.add_argument("--comparer", action="store_true", help="signale les régressions par rapport à la référence enregistrée")
    return parseur.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(_executer(lire_arguments(argv)))


if __name__ == "__main__":
    sys.exit(main())
