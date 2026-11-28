"""Voie de l'agent dans le pipeline (story 9.6) : créer un quiz, corriger les réponses à ce quiz. Appelée par
`chat.pipeline.executer` seulement quand les trois interrupteurs sont allumés ; comme lui, elle ne lit ni n'écrit sessions,
messages, compteurs ni événements de garde-fous.

La boucle (`chat.agent`, seul outil `chercher_cours`, 5 passages au plus numérotés de 1 à 5) tourne dans une tâche à part pour
que ses étapes partent en direct ; fermer ou annuler le générateur (bouton « Arrêter », client coupé, délai de la génération)
annule cette tâche et attend sa fin. Aucun appel au web, aucune image jointe (les pages des passages écartés n'ont donc rien à
exclure).

Événements, tous du contrat existant : `etape` recherche à chaque exécution de l'outil (l'`etape` analyse est émise par
l'appelant), puis `etape` generation et `etape` verification, les contrôles de sortie sur le texte ENTIER, et seulement ensuite
un `jeton` unique, la production `citations` et `fin`. Les contrôles sont ceux d'une Réponse du pipeline sans complément
(décision `cours` : fuite, adresses, recopie, Sources, plafond de longueur, fondement avec second avis), SANS reprise : un refus
donne le retrait habituel sans qu'aucun texte n'ait été diffusé. Aucun passage servi : l'aveu `AUCUNE_SOURCE_FIABLE`, la phrase du
modèle n'est pas montrée. Plafond d'appels ou délai de la boucle : la phrase fixe est la Réponse (`ok`, sans décision ni Source).
Panne ou sortie non conforme : événement `erreur` habituel.

Traceur facultatif : `voie` (`agent`), `agent_etapes`, `sources`, les traces des contrôles et `motif_retrait`. Aucun texte n'est
journalisé.
"""

import asyncio
from collections.abc import AsyncIterator

from app.modules.chat.agent import (
    CHERCHER_COURS,
    ContexteDemande,
    EtapeAgent,
    RegistreOutils,
    ReglagesAgent,
    ResultatAgent,
    executer_agent,
)
from app.modules.chat.blocs import bloc_quiz_en_cours
from app.modules.chat.citations import NOMBRE_MAX_PASSAGES
from app.modules.chat.exercice import RECHERCHE_MAX
from app.modules.chat.pipeline import (
    ESSAIS_RETRIEVER,
    IA_CREDIT_EPUISE,
    PortsPipeline,
    _avec_reprise,
    _controler,
    _evenement,
    _fin,
    _panne,
    _produire_reponse,
    _retrait,
    _tracer,
)
from app.modules.chat.schemas import EtapeEvenement, JetonEvenement, charge
from app.ports.pipeline_reponse import ContexteSession, EvenementSSE, ModeComplement
from app.ports.retriever import RechercheIndisponible
from app.prompts import agent_correction_v1, agent_quiz_v1

DECISION = "cours"  # une Réponse de la voie ne s'appuie que sur des passages de cours


async def _derouler(
    question: str, contexte: ContexteSession, ports: PortsPipeline, traceur: object | None, quiz: str | None
) -> AsyncIterator[EtapeAgent | ResultatAgent]:
    """Étapes de la boucle au fil de l'eau puis, en dernier élément, son résultat. La boucle est annulée et attendue dès que ce
    générateur est fermé ou annulé."""
    file: asyncio.Queue = asyncio.Queue()
    reglages = ReglagesAgent(
        actif=True,
        appels_max=ports.agent_appels_max,
        delai_max=ports.agent_delai_max,
        max_tokens=ports.parametres.max_tokens_generation,
        passages_max=NOMBRE_MAX_PASSAGES,  # limite des Sources enregistrées
    )
    tache = asyncio.create_task(
        executer_agent(
            question[:RECHERCHE_MAX],
            contexte,
            ContexteDemande(ports),
            RegistreOutils([CHERCHER_COURS]),
            reglages,
            etape=file.put_nowait,
            traceur=traceur,
            systeme=agent_quiz_v1.SYSTEME if quiz is None else agent_correction_v1.SYSTEME,
            donnees="" if quiz is None else bloc_quiz_en_cours(quiz),
            maths=True,
        )
    )
    tache.add_done_callback(lambda _: file.put_nowait(None))
    try:
        while (etape := await file.get()) is not None:
            yield etape
        yield tache.result()
    finally:
        if not tache.done():
            tache.cancel()
            await asyncio.gather(tache, return_exceptions=True)


async def repondre(
    question: str,
    contexte: ContexteSession,
    ports: PortsPipeline,
    traceur: object | None,
    *,
    question_de_recherche: str,
    quiz: str | None = None,
    sujet_sensible: bool = False,
) -> AsyncIterator[EvenementSSE]:
    """Réponse à une demande de quiz (`quiz` `None`) ou aux réponses données au quiz en cours `quiz`. Ne lève rien d'attendu :
    les pannes sont des événements `erreur`. `question_de_recherche` : celle du pipeline (Extraits et contrôle du fondement)."""
    reglages = ports.parametres
    _tracer(traceur, "voie", "agent")
    try:
        nb_documents = await _avec_reprise(ports.retriever.compter_documents, reglages.delai_recherche, ESSAIS_RETRIEVER)
    except (TimeoutError, RechercheIndisponible):
        yield _panne("RECHERCHE_INDISPONIBLE")
        return
    recherche = _evenement("etape", charge(EtapeEvenement(etape="recherche", nb_documents=nb_documents)))
    if nb_documents == 0:  # aucun Document interrogeable : aveu sans aucun appel de modèle
        yield recherche
        _tracer(traceur, "decision", "web")
        yield _fin("web", "AUCUNE_SOURCE_FIABLE", sujet_sensible=sujet_sensible)
        return
    resultat: ResultatAgent | None = None
    deroulement = _derouler(question, contexte, ports, traceur, quiz)
    try:
        async for element in deroulement:
            if isinstance(element, ResultatAgent):
                resultat = element
            elif element.type == "outil":
                yield recherche
    finally:
        await deroulement.aclose()
    assert resultat is not None
    if resultat.issue in ("panne", "non_conforme"):
        if resultat.credit_epuise:
            yield _panne(IA_CREDIT_EPUISE)
        else:
            yield _panne("RECHERCHE_INDISPONIBLE" if resultat.recherche_indisponible else "FOURNISSEUR_IA_INDISPONIBLE")
        return
    if resultat.issue in ("plafond", "delai"):  # phrase fixe du serveur : aucun texte du modèle, donc aucun contrôle
        yield _evenement("jeton", charge(JetonEvenement(texte=resultat.texte)))
        yield _fin(None, "ok", sujet_sensible=sujet_sensible)
        return
    if not resultat.passages:  # aveu existant : jamais de web, et la phrase du modèle n'est pas montrée
        _tracer(traceur, "decision", "web")
        yield _fin("web", "AUCUNE_SOURCE_FIABLE", sujet_sensible=sujet_sensible)
        return
    passages = list(resultat.passages)
    _tracer(traceur, "passages_retenus", tuple(passages))
    _tracer(traceur, "decision", DECISION)
    yield EvenementSSE(
        "etape", charge(EtapeEvenement(etape="generation", decision=DECISION)), ModeComplement(False)
    )
    # `sans_complement` : le marqueur du complément n'est jamais admis, et les contrôles portent aussi sur le texte à écrire.
    production, _parties = _produire_reponse(
        traceur, "sans_complement", resultat.texte, passages, question_de_recherche, reglages.plafond_passage, ()
    )
    yield _evenement("etape", charge(EtapeEvenement(etape="verification")))
    motif = await _controler(
        ports,
        traceur,
        DECISION,
        resultat.texte,
        production,
        passages,
        (),
        question=question_de_recherche,
        texte_normalise=True,
    )
    if motif is not None:
        for evenement in _retrait(motif, DECISION, False, sujet_sensible):
            yield evenement
        return
    yield _evenement("jeton", charge(JetonEvenement(texte=production.texte)))
    yield EvenementSSE("citations", {}, production)  # événement INTERNE : jamais émis dans le flux
    yield _fin(DECISION, "ok", sujet_sensible=sujet_sensible)
