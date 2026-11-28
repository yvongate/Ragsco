from fastapi import APIRouter, Depends, Request

from app.core.deps import exiger_etudiant_court, expiration_du_jeton, jeton_de_requete
from app.modules.chat import service, sse
from app.modules.sessions import service as sessions_service
from app.modules.sessions.schemas import QuestionEntree
from app.ports.pipeline_reponse import DemandeReponse

router = APIRouter(tags=["chat"])

REPONSES_MESSAGES = {
    200: {
        "description": "Flux `text/event-stream` : événements `etape`, `jeton`, `sources`, `retrait`, `fin`, `erreur`",
        "content": {"text/event-stream": {"schema": {"type": "string"}}},
    },
    401: {"description": "CONNEXION_EXPIREE : jeton absent ou invalide, session révoquée, profil absent"},
    403: {"description": "ACCES_REFUSE (Administrateur), EMAIL_ABSENT ou COMPTE_DESACTIVE"},
    404: {"description": "SESSION_INTROUVABLE : Session d'autrui, inconnue ou mal formée (jamais 403)"},
    409: {
        "description": "REQUETE_INVALIDE : une génération de ce `client_message_id` est déjà en cours (moins de 5 minutes), "
        "aucune seconde génération n'est créée"
    },
    422: {
        "description": "REQUETE_INVALIDE (vide, corps invalide, ou `client_message_id` déjà utilisé dans cette Session avec un "
        "autre contenu), QUESTION_TROP_LONGUE (plus de 2 000 caractères), REFUS_GARDE_FOU (injection ou contenu inacceptable : "
        "JSON avant le flux, corps identique pour toute catégorie, rien n'est enregistré), HORS_CADRE (question sans rapport avec les matières enseignées : JSON avant le flux, "
        "rien n'est enregistré) ou PII_CONFIRMATION_REQUISE (données "
        "personnelles détectées sans `pii_confirmee` : JSON avant le flux, rien n'est enregistré ; le client renvoie la même question "
        "avec `pii_confirmee` à vrai)"
    },
    429: {
        "description": "RATE_LIMITED : limite par IP (300 par minute), par compte (10 questions par minute, envois et "
        "régénérations confondus) ou 2 flux simultanés par compte ; `retry_after` et en-tête `Retry-After`, JSON avant le flux, "
        "rien n'est enregistré ; jamais rejoué automatiquement par le client"
    },
    503: {
        "description": "AUTH_INDISPONIBLE (Supabase Auth), SERVICE_INDISPONIBLE (base de données ou base des limites), "
        "FOURNISSEUR_IA_INDISPONIBLE (classification et réécriture de la question impossibles : JSON avant le flux, rien n'est "
        "enregistré) ou IA_CREDIT_EPUISE (crédit du fournisseur d'IA épuisé : JSON avant le flux, rien n'est enregistré, "
        "panne durable jusqu'à la recharge)"
    },
}


@router.post("/sessions/{session_id}/messages", responses=REPONSES_MESSAGES)
async def envoyer_question(
    session_id: str,
    corps: QuestionEntree,
    request: Request,
    # Aucune connexion gardée pendant la requête : lectures et écritures ouvrent chacune leur propre connexion courte.
    profil: dict = Depends(exiger_etudiant_court),
):
    """Enregistre la question (et la réponse `en_generation`) en une transaction, puis ouvre le flux SSE ; renvoi (story 3.13).

    Ordre : validation d'entrée -> reclassement `erreur` des réponses de la Session `en_generation` depuis plus de 5 minutes
    (transaction propre, validée : il précède toute règle de `409`) -> examen de l'envoi par `client_message_id` et contexte de
    Session (404 si la Session n'est pas à l'appelant), en une connexion courte RELÂCHÉE avant la suite -> trois issues :
    `rejeu` d'une Réponse `ok` stockée (AUCUNE limite, classification ni appel au modèle : flux `jeton` complet, `sources`,
    `fin`) ; `409` (génération déjà en cours) ou `422` (autre contenu) sans effet ; sinon limites de débit par compte et par
    flux (story 5.2 : `429`, JSON, rien d'écrit) puis classification ET réécriture de la question par UN appel du petit modèle,
    pour toute question (story 5.1 ; aucune connexion du pool tenue pendant l'appel ; échec : 503 JSON, refus d'injection ou de
    contenu inacceptable : 422 `REFUS_GARDE_FOU`, un événement journalisé, rien d'autre d'écrit) -> création en une transaction validée AVANT l'ouverture du flux (`nouveau` : question et réponse ; `relance` :
    nouvelle réponse liée à la question EXISTANTE, ni nouvelle question ni nouveau titre) -> recherche -> génération. Le
    contexte d'une relance s'arrête avant la question.
    """
    # Story 9.4, exercice actif : la limite de validation passe à 12 000 caractères (`GET /me`), l'énoncé en cours est lu avec le
    # contexte, et un long message que le classement ne tient pas pour un exercice est refusé comme avant, rien d'écrit.
    identifiant = sessions_service.lire_identifiant_session(session_id)
    reglages = request.app.state.settings
    pool = request.app.state.pool
    texte = sessions_service.valider_question(corps.contenu, reglages.longueur_max_question)
    delai = reglages.generation_orpheline_secondes
    async with pool.connection() as connexion:
        async with connexion.transaction():
            await sessions_service.reclasser_generations_expirees(connexion, profil["id"], identifiant, delai)
    rejeu = None
    etat_enonce = etat_quiz = None
    async with pool.connection() as connexion:
        async with connexion.transaction():
            examen = await sessions_service.examiner_envoi(
                connexion, profil["id"], identifiant, corps.client_message_id, texte
            )
            if examen.genre == "rejeu":
                rejeu = await sessions_service.lire_reponse_rejouee(connexion, profil["id"], identifiant, examen.ligne)
            else:
                contexte = await sessions_service.construire_contexte(
                    connexion, profil["id"], identifiant, reglages.contexte_messages_nombre, examen.question_id
                )
                if reglages.exercice_actif:  # story 9.4 : jamais lu sinon (colonne de la migration 0028)
                    etat_enonce = await sessions_service.etat_enonce(
                        connexion, profil["id"], identifiant, examen.question_id
                    )
                if reglages.quiz_actif:  # story 9.6 : jamais lu sinon (colonne de la migration 0029)
                    etat_quiz = await sessions_service.etat_quiz(
                        connexion, profil["id"], identifiant, examen.question_id
                    )
    if rejeu is not None:
        return service.flux_de_rejeu(rejeu)
    await service.controler_debit(pool, reglages, profil["id"])  # story 5.2 : AVANT la classification et tout appel de modèle
    analyse = await service.analyser_question(
        request.app.state.pipeline,
        pool,
        request.app.state.garde_fous,
        texte,
        contexte,
        appliquer_refus=examen.genre == "nouveau",  # une relance reprend une question déjà acceptée
        pii_confirmee=corps.pii_confirmee,  # story 5.4 : avertissement vu, jamais conservé
        etat_enonce=etat_enonce,
        etat_quiz=etat_quiz,
    )
    try:
        async with pool.connection() as connexion:
            async with connexion.transaction():
                envoi = await sessions_service.enregistrer_envoi(
                    connexion, profil["id"], identifiant, corps.client_message_id, corps.contenu, delai,
                    reglages.flux_simultanes_max,
                    reglages.longueur_max_question,
                    est_enonce=analyse.intention == "exercice",
                    est_quiz=analyse.intention == "quiz",
                )
                rejeu = envoi.rejeu  # un envoi identique simultané a abouti entre-temps : même rejeu
    except sessions_service.FluxSimultanesAtteints:  # contrôle atomique (verrou du compte) : rien n'a été écrit
        await service.refuser_flux(pool, reglages, profil["id"])
    if rejeu is not None:
        return service.flux_de_rejeu(rejeu)
    demande = DemandeReponse(
        proprietaire_id=profil["id"],
        session_id=identifiant,
        message_utilisateur_id=envoi.message_utilisateur_id,
        message_assistant_id=envoi.message_assistant_id,
        question=envoi.contenu,
        contexte=contexte,
        question_autonome=analyse.question_autonome,
        sujet_sensible=analyse.sujet_sensible,
        intention=analyse.intention,
        propre_a_la_classe=analyse.propre_a_la_classe,
        besoin_web=analyse.besoin_web,
        enonce=analyse.enonce,
        quiz=analyse.quiz,
    )
    return _ouvrir_flux(request, demande)


def _ouvrir_flux(request: Request, demande: DemandeReponse) -> sse.ReponseFlux:
    """Flux SSE d'une réponse déjà créée `en_generation` (envoi, renvoi ou régénération : un seul chemin de génération).
    Le flux vérifie compte, Session et session d'authentification toutes les 10 s et avant l'écriture finale (AR-31)."""
    reglages = request.app.state.settings
    jeton = jeton_de_requete(request)
    verificateur = service.VerificationFlux(
        request.app.state.pool,
        request.app.state.session_auth,
        jeton,
        demande.proprietaire_id,
        demande.session_id,
        expiration_du_jeton(jeton),
    )
    flux = service.FluxReponse(
        request.app.state.pool,
        request.app.state.pipeline,
        demande,
        reglages.sse_maintien_secondes,
        reglages.generation_delai_max_secondes,
        verificateur,
        reglages.flux_verification_secondes,
        llm_resume=getattr(request.app.state, "llm_client", None),
        parametres_resume=sessions_service.ParametresResume.depuis(reglages),
        detecteur_fuite=getattr(request.app.state, "detecteur_fuite", None),
        journaliser_retrait=getattr(request.app.state, "journaliser_retrait", None),
    )
    return sse.ReponseFlux(
        flux.trames, flux.garantir, media_type="text/event-stream", headers=sse.EN_TETES_SSE
    )


REPONSES_REGENERATION = {
    **REPONSES_MESSAGES,
    404: {
        "description": "SESSION_INTROUVABLE (Session d'autrui, inconnue ou mal formée) ou MESSAGE_INTROUVABLE "
        "(message inconnu ou d'une autre Session)"
    },
    409: {
        "description": "REGENERATION_IMPOSSIBLE : le message n'est pas une réponse, n'est pas le dernier de la Session, "
        "est en génération ou est déjà remplacé par une réponse en génération"
    },
}
REPONSES_REGENERATION.pop(422)  # aucun corps : seuls les identifiants du chemin


@router.post("/sessions/{session_id}/messages/{message_id}/regenerate", responses=REPONSES_REGENERATION)
async def regenerer_reponse(
    session_id: str,
    message_id: str,
    request: Request,
    # Aucune connexion gardée pendant la requête : chaque étape ouvre sa propre connexion courte.
    profil: dict = Depends(exiger_etudiant_court),
):
    """Régénère la DERNIÈRE réponse de la Session (story 3.12) : même flux SSE que l'envoi d'une question.

    Ordre (comme l'envoi, story 3.6) : contrôles (404 / 409) et contexte arrêté à la question régénérée, sans la réponse
    remplacée, en une connexion courte RELÂCHÉE -> limites de débit (même compteur que l'envoi, story 5.2) -> classification et
    réécriture REFAITES (aucun refus de catégorie ; échec : 503 JSON, rien d'écrit) -> en UNE transaction (Session verrouillée, contrôles refaits) création de la NOUVELLE réponse
    `en_generation` liée à l'ancienne par `remplace_message_id` et à la même question, sans nouvelle ligne de question ->
    pipeline complet rejoué. La finalisation de la nouvelle réponse (`ok`, `retiree`, `interrompue`) masque l'ancienne dans
    sa propre transaction ; en `erreur`, l'ancienne reste visible. Une régénération n'est pas une nouvelle question.
    """
    identifiant = sessions_service.lire_identifiant_session(session_id)
    message = sessions_service.lire_identifiant_message(message_id)
    reglages = request.app.state.settings
    pool = request.app.state.pool
    async with pool.connection() as connexion:
        async with connexion.transaction():
            preparation = await sessions_service.preparer_regeneration(
                connexion, profil["id"], identifiant, message, reglages.contexte_messages_nombre
            )
            etat_enonce = etat_quiz = None
            if reglages.exercice_actif:  # story 9.4 : énoncé en cours jusqu'à la question régénérée
                etat_enonce = await sessions_service.etat_enonce(
                    connexion, profil["id"], identifiant, preparation.question_id
                )
            if reglages.quiz_actif:  # story 9.6 : quiz en cours jusqu'à la question régénérée
                etat_quiz = await sessions_service.etat_quiz(
                    connexion, profil["id"], identifiant, preparation.question_id
                )
    # Story 9.4, exercice éteint après coup : une longue question serait tronquée et pourrait remplacer une bonne réponse.
    if not reglages.exercice_actif and len(preparation.question) > sessions_service.LONGUEUR_MAX_QUESTION:
        raise sessions_service.question_trop_longue()
    await service.controler_debit(pool, reglages, profil["id"])  # story 5.2 : MÊME compteur que l'envoi d'une question
    # Story 5.1 : la réécriture et `sujet_sensible` sont recalculés par le même appel ; aucun refus de catégorie n'est appliqué
    # (le texte de la question n'a pas changé et a déjà été accepté) : point d'accrochage unique dans `chat.service`.
    analyse = await service.analyser_question(
        request.app.state.pipeline,
        pool,
        request.app.state.garde_fous,
        preparation.question,
        preparation.contexte,
        appliquer_refus=False,
        etat_enonce=etat_enonce,
        etat_quiz=etat_quiz,
    )
    delai = reglages.generation_orpheline_secondes
    try:
        async with pool.connection() as connexion:
            async with connexion.transaction():
                nouvelle = await sessions_service.enregistrer_regeneration(
                    connexion, profil["id"], identifiant, message, reglages.flux_simultanes_max, delai
                )
    except sessions_service.FluxSimultanesAtteints:
        await service.refuser_flux(pool, reglages, profil["id"])
    demande = DemandeReponse(
        proprietaire_id=profil["id"],
        session_id=identifiant,
        message_utilisateur_id=nouvelle.message_utilisateur_id,
        message_assistant_id=nouvelle.message_assistant_id,
        question=nouvelle.contenu,
        contexte=preparation.contexte,
        question_autonome=analyse.question_autonome,
        sujet_sensible=analyse.sujet_sensible,
        intention=analyse.intention,
        propre_a_la_classe=analyse.propre_a_la_classe,
        besoin_web=analyse.besoin_web,
        enonce=analyse.enonce,
        quiz=analyse.quiz,
    )
    return _ouvrir_flux(request, demande)
