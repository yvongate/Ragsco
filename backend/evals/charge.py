"""Mesure de la charge légère (story 7.11) : logique du scénario `python -m evals charge --comptes 30 --simultanes 10`, SANS Docker.

Ce module contient le scénario `httpx` asynchrone (comptes, vagues, plafond de flux simultanés, arrêt et redémarrage au milieu de la rafale), le comptage des
réponses (`200`, `429` avec `retry_after`, `503`, autres `5xx`), le calcul des centiles, le critère de réussite documenté, la proposition de valeurs à relever
(jamais appliquée) et le rapport. L'orchestration du conteneur limité (0,1 CPU, 512 Mo) est dans `evals/charge_docker.py` ; le scénario ne connaît
qu'un `Environnement` (mémoire, base, arrêt/redémarrage) injectable, ce qui permet de le tester avec un scénario réduit et des mesures fabriquées.

Aucun appel payant : l'application de charge n'utilise que des adaptateurs simulés (`app.charge`, `ENV=test_charge`). Aucun texte de question ni de réponse
n'est conservé : le rapport ne contient que des nombres, des codes et des durées.

Critère de réussite (documenté dans le rapport) : aucun `5xx` autre que `503 SERVICE_INDISPONIBLE` ; aucune coupure de connexion hors de la fenêtre d'arrêt ;
aucun flux bloqué indéfiniment ; aucun message `en_generation` orphelin après 5 minutes ; mémoire du conteneur sous 512 Mo ; retour à la normale (une nouvelle
question réussit) après la rafale. Non bloquant tant que le seuil n'est pas fixé par vous (étape manuelle M7).
"""

import asyncio
import math
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from evals.mesure_latence import resumer_durees

MARGE_BALAYAGE_S = 90.0  # marge ajoutée aux 5 minutes : le balayage des générations orphelines passe toutes les 60 s
SEUIL_COMPTES_SANS_SUCCES = 0.10  # au plus 10 % des comptes (hors arrêt et hors refus) sans aucune réponse terminée

ADRESSE_IP_SCENARIO = "203.0.113.7"  # adresse de documentation (RFC 5737) : les 30 comptes viennent de la même adresse, comme une salle de classe
LIMITE_MEMOIRE_MIB = 512.0
ATTENTE_ORPHELINS_S = 420.0  # un peu plus que le délai de reclassement d'une génération orpheline (`GENERATION_ORPHELINE_SECONDES`)
AGE_ORPHELIN_S = 300  # AC : « aucun message `en_generation` orphelin après 5 minutes »
CRITERE_REUSSITE = (
    "aucun 5xx autre que 503 SERVICE_INDISPONIBLE ; aucun 4xx autre que 429 ; aucun refus 429 hors plafond de flux ; au plus 10 % de comptes sans flux terminé ; aucune coupure de connexion hors de la fenêtre d'arrêt ; aucun flux bloqué indéfiniment ; "
    "aucun message en_generation orphelin après 5 minutes ; mémoire du conteneur sous 512 Mo ; retour à la normale (nouvelle question réussie) après la rafale"
)
LIMITES_DE_L_OUTIL = (
    "Le conteneur local ne reproduit ni la latence réseau, ni la veille de Render (le démarrage à froid mesuré ici est celui du conteneur limité, pas celui de Render), "
    "ni les quotas et la latence de Supabase.",
    "Authentification, modèles et recherche web sont simulés avec une latence fixe : la durée des réponses mesure le serveur, pas OpenAI ni Tavily.",
    "Les 30 comptes viennent d'une seule adresse simulée (en-tête X-Forwarded-For) : l'attribution d'un `429` à la limite par IP, au plafond de création de profil, "
    "au quota par minute ou au plafond de flux est déduite de l'étape et de la vague (le corps de la réponse porte toujours `RATE_LIMITED`).",
    "L'occupation du pool de connexions est observée de l'extérieur (connexions de l'application dans `pg_stat_activity`) ; le nombre de requêtes en attente "
    "d'une connexion du pool n'est pas lisible sans route ni compteur ajoutés : il est signalé indirectement par les `503 SERVICE_INDISPONIBLE`.",
    "Le scénario ne contient aucun document en cours d'indexation : la reprise d'une indexation `en_cours` n'est vérifiée que si la base de test en contient.",
)


class Environnement(Protocol):
    """Ce que le scénario demande à son environnement (conteneur Docker en réel, objet fabriqué en test)."""

    def arreter(self) -> None: ...
    def demarrer(self) -> None: ...
    async def attendre_pret(self, delai_s: float) -> bool: ...
    def memoire_mib(self) -> float | None: ...
    def connexions_pool(self) -> int | None: ...
    def orphelins(self, age_s: int) -> int | None: ...
    def indexations_en_cours(self) -> int | None: ...
    def oom_tue(self) -> bool: ...


def configuration_courante() -> dict[str, int]:
    """Valeurs courantes lues dans `Settings` (valeurs par défaut) et `guardrails.yaml` : aucune valeur codée en dur ici."""
    from app.core.config import Settings
    from app.core.guardrails import charger_limite

    champs = Settings.model_fields
    profil = charger_limite("creation_profil_par_ip")
    return {
        "limite_ip_par_minute": int(champs["limite_ip_par_minute"].default), "creation_profil_par_heure": profil.max, "creation_profil_fenetre_s": profil.fenetre_secondes,
        "flux_simultanes_max": int(champs["flux_simultanes_max"].default), "questions_par_minute": int(champs["limite_questions_par_minute"].default),
        "flux_retry_after_s": int(champs["flux_simultanes_retry_after_secondes"].default),
    }  # fmt: skip


@dataclass
class Parametres:
    comptes: int = 30
    simultanes: int = 10
    demandes_vague2: int = 3  # questions simultanées par compte en seconde vague (plafond de 2 flux simultanés : au moins une est refusée)
    comptes_vague2: int | None = None  # défaut : `simultanes` comptes
    delai_flux_s: float = 60.0  # silence maximal toléré dans un flux
    plafond_flux_s: float = 300.0  # durée maximale d'un flux
    delai_requete_s: float = 30.0
    arret_au_milieu: bool = True
    pause_retour_s: float = 2.0
    delai_pret_s: float = 120.0
    attente_orphelins_s: float = ATTENTE_ORPHELINS_S
    configuration: dict[str, int] = field(default_factory=configuration_courante)
    delai_total_s: float = 1800.0  # plafond du scénario : au-delà, il est interrompu et le critère échoue


@dataclass
class Mesure:
    etape: str  # profil, session, question
    vague: int  # 1, 2, 3 (retour à la normale)
    compte: int
    statut: int | None  # None : pas de réponse (connexion refusée, coupée, délai)
    debut: float
    fin: float
    code: str | None = None  # code d'erreur JSON (`RATE_LIMITED`, `SERVICE_INDISPONIBLE`...) ou nom de l'exception de connexion
    retry_after: float | None = None
    premier_evenement_s: float | None = None
    flux: str | None = None  # termine, erreur, coupe, bloque (questions seulement)
    pendant_arret: bool = False

    @property
    def duree_s(self) -> float:
        return round(self.fin - self.debut, 4)


@dataclass
class ResultatsScenario:
    mesures: list[Mesure]
    duree_s: float
    demarrage_froid_s: float | None = None
    fenetre_arret: tuple[float, float] | None = None
    retour_normal: bool | None = None
    memoire_pic_mib: float | None = None
    pool_pic: int | None = None
    orphelins: int | None = None
    orphelins_apres_attente: bool | None = None
    indexations_avant: int | None = None
    indexations_apres: int | None = None
    oom: bool = False
    interrompu: bool = False


# --------------------------------------------------------------------------- comptage et critère (fonctions pures)


def est_5xx_inattendu(m: Mesure) -> bool:
    """`5xx` autre que `503 SERVICE_INDISPONIBLE` (un `503` d'un autre code, comme `AUTH_INDISPONIBLE`, est inattendu dans ce scénario)."""
    return m.statut is not None and m.statut >= 500 and not (m.statut == 503 and m.code == "SERVICE_INDISPONIBLE")


def marquer_fenetre(mesures: list[Mesure], fenetre: tuple[float, float] | None) -> None:
    """Une mesure est « pendant l'arrêt » si elle chevauche la fenêtre d'arrêt (de l'ordre d'arrêt à la reprise de `/health`)."""
    if fenetre is None:
        return
    debut, fin = fenetre
    for m in mesures:
        m.pendant_arret = m.debut <= fin and m.fin >= debut


def compter(mesures: list[Mesure]) -> dict[str, Any]:
    """Comptages demandés par l'AC : `200`, flux terminés, `429` (avec `retry_after`), `503`, `5xx` inattendus, coupures, flux bloqués."""
    questions = [m for m in mesures if m.etape == "question"]
    reponses = [m for m in mesures if m.statut is not None]
    r429 = [m for m in reponses if m.statut == 429]
    coupures = [m for m in mesures if m.statut is None]
    return {
        "requetes": len(mesures),
        "reponses_200": sum(1 for m in reponses if m.statut == 200),
        "reponses_201": sum(1 for m in reponses if m.statut == 201),
        "flux_termines": sum(1 for m in questions if m.flux == "termine"),
        "flux_en_erreur": sum(1 for m in questions if m.flux == "erreur"),
        "flux_coupes": sum(1 for m in questions if m.flux == "coupe"),
        "flux_bloques": sum(1 for m in questions if m.flux == "bloque"),
        "reponses_429": len(r429),
        "reponses_429_avec_retry_after": sum(1 for m in r429 if m.retry_after is not None),
        "reponses_503": sum(1 for m in reponses if m.statut == 503),
        "reponses_503_service_indisponible": sum(1 for m in reponses if m.statut == 503 and m.code == "SERVICE_INDISPONIBLE"),
        "reponses_5xx_inattendues": sum(1 for m in reponses if est_5xx_inattendu(m)),
        "reponses_4xx_inattendues": sum(1 for m in reponses if m.statut is not None and 400 <= m.statut < 500 and m.statut != 429),
        "reponses_invalides": sum(1 for m in reponses if m.code == "REPONSE_INVALIDE"),
        "coupures": len(coupures),
        "coupures_pendant_arret": sum(1 for m in coupures if m.pendant_arret),
        "coupures_hors_arret": sum(1 for m in coupures if not m.pendant_arret),
        "codes": dict(sorted(Counter(f"{m.statut}:{m.code}" for m in reponses if m.statut is not None and m.statut >= 400).items())),
    }


def origine_429(m: Mesure, configuration: dict | None = None) -> str:
    """Attribution d'un `429` (heuristique, voir `LIMITES_DE_L_OUTIL`) : le `retry_after` du plafond de flux (`flux_retry_after_s`) la tranche quand il est
    connu, sinon l'étape et la vague."""
    if m.etape == "profil":
        return "creation_profil_ou_ip"
    if m.etape == "session":
        return "ip"
    flux = (configuration or {}).get("flux_retry_after_s")
    if m.retry_after is not None and flux is not None:
        return "flux_simultanes" if m.retry_after == flux else "questions_par_minute_ou_ip"
    return "flux_simultanes" if m.vague == 2 else "questions_par_minute_ou_ip"


def comptes_sans_succes(mesures: list[Mesure]) -> tuple[int, int]:
    """(comptes de la vague 1 sans aucun flux terminé, comptes de la vague 1) hors comptes touchés par l'arrêt ou par un refus `429`."""
    comptes = {m.compte for m in mesures if m.vague == 1}
    touches = {m.compte for m in mesures if m.vague == 1 and (m.pendant_arret or m.statut == 429)}
    reussis = {m.compte for m in mesures if m.etape == "question" and m.flux == "termine"}
    return len(comptes - touches - reussis), len(comptes)


def resumer_mesures(mesures: list[Mesure], configuration: dict | None = None) -> dict[str, Any]:
    """Comptages, durées de réponse (médiane, 95e centile, maximum) et délai avant le premier événement du flux (secondes). Le 95e centile ne porte que sur les
    flux TERMINÉS : les flux bloqués, en erreur ou coupés sont comptés et leurs durées résumées à part (jamais cachés dans le centile)."""
    sans_arret = [m for m in mesures if m.statut is not None and not m.pendant_arret]
    durees = [m.duree_s * 1000 for m in sans_arret if m.etape == "question" and m.statut == 200 and m.flux == "termine"]
    non_termines = [m.duree_s * 1000 for m in sans_arret if m.etape == "question" and m.statut == 200 and m.flux != "termine"]
    premiers = [m.premier_evenement_s * 1000 for m in sans_arret if m.premier_evenement_s is not None]
    par_origine = Counter(origine_429(m, configuration) for m in mesures if m.statut == 429)
    sans_succes, total = comptes_sans_succes(mesures)
    return {
        **compter(mesures),
        "duree_reponse_ms": resumer_durees(durees),
        "duree_flux_non_termines_ms": resumer_durees(non_termines),
        "premier_evenement_ms": resumer_durees(premiers),
        "429_par_origine": dict(sorted(par_origine.items())),
        "pic_requetes_par_minute": pic_requetes_par_minute([m.debut for m in mesures]),
        "comptes_sans_succes": sans_succes,
        "comptes_vague1": total,
    }


def pic_requetes_par_minute(debuts: list[float]) -> int:
    """Plus grand nombre de requêtes commencées dans une fenêtre glissante de 60 s (ce que verrait le compteur par IP, en pire cas)."""
    triees = sorted(debuts)
    pic, gauche = 0, 0
    for droite, t in enumerate(triees):
        while t - triees[gauche] >= 60:
            gauche += 1
        pic = max(pic, droite - gauche + 1)
    return pic


def evaluer_critere(resume: dict, resultats: ResultatsScenario, limite_mib: float = LIMITE_MEMOIRE_MIB) -> dict:
    """Critère de réussite documenté. Une valeur absente (mémoire, orphelins non mesurés) n'est JAMAIS comptée réussie."""
    points = []

    def point(nom: str, ok: bool | None, detail: str) -> None:
        points.append({"critere": nom, "statut": "non_mesure" if ok is None else ("reussi" if ok else "echoue"), "detail": detail})

    point("aucun_5xx_inattendu", resume["reponses_5xx_inattendues"] == 0, f"{resume['reponses_5xx_inattendues']} réponse(s) 5xx autre(s) que 503 SERVICE_INDISPONIBLE")
    point("aucune_coupure_hors_arret", resume["coupures_hors_arret"] == 0, f"{resume['coupures_hors_arret']} coupure(s) de connexion hors de la fenêtre d'arrêt")
    point("aucun_flux_bloque", resume["flux_bloques"] == 0, f"{resume['flux_bloques']} flux bloqué(s)")
    point("aucune_reponse_invalide", resume.get("reponses_invalides", 0) == 0, f"{resume.get('reponses_invalides', 0)} réponse(s) de session illisible(s)")
    point("aucun_4xx_inattendu", resume["reponses_4xx_inattendues"] == 0, f"{resume['reponses_4xx_inattendues']} réponse(s) 4xx autre(s) que 429 (401, 403, 422...)")
    bloques = sum(n for o, n in resume["429_par_origine"].items() if o != "flux_simultanes")
    point("aucun_compte_legitime_bloque", bloques == 0, f"{bloques} refus 429 hors plafond de flux (limite par IP, création de profil ou quota par minute)")
    total_comptes = resume.get("comptes_vague1", 0)
    taux = resume.get("comptes_sans_succes", 0) / total_comptes if total_comptes else 1.0
    point("comptes_sans_reponse", taux <= SEUIL_COMPTES_SANS_SUCCES, f"{resume.get('comptes_sans_succes', 0)} compte(s) sur {total_comptes} sans flux terminé (seuil {SEUIL_COMPTES_SANS_SUCCES:.0%}, hors arrêt)")
    point("scenario_termine", not resultats.interrompu, "scénario interrompu : délai total dépassé" if resultats.interrompu else "scénario terminé dans le délai")
    orph = resultats.orphelins
    point("aucun_orphelin_apres_5_minutes", None if orph is None else orph == 0, "non évalué (attente de 5 minutes après l'arrêt absente ou impossible)" if orph is None else f"{orph} message(s) en_generation de plus de 5 minutes")
    pic = resultats.memoire_pic_mib
    point("memoire_sous_512_mo", None if pic is None else (pic < limite_mib and not resultats.oom), "non mesurée" if pic is None else f"pic {pic} Mio pour {limite_mib:g} Mio" + (", processus tué (OOM)" if resultats.oom else ""))
    retour = resultats.retour_normal
    point("retour_a_la_normale", retour, "non joué" if retour is None else ("nouvelle question réussie" if retour else "la nouvelle question a échoué"))
    echoues = [p["critere"] for p in points if p["statut"] == "echoue"]
    non_mesures = [p["critere"] for p in points if p["statut"] == "non_mesure"]
    return {"reussi": not echoues and not non_mesures, "echoues": echoues, "non_mesures": non_mesures, "points": points, "texte": CRITERE_REUSSITE, "bloquant": False}


def proposer_valeurs(resume: dict, parametres: Parametres) -> dict:
    """Valeurs à relever PROPOSÉES (jamais appliquées) et blocage éventuel de comptes légitimes par la limite par IP ou le plafond de création de profil."""
    cfg = parametres.configuration
    origines = resume["429_par_origine"]
    profil_bloque = origines.get("creation_profil_ou_ip", 0)
    ip_bloque = origines.get("ip", 0)
    propositions = []
    if profil_bloque or parametres.comptes > cfg["creation_profil_par_heure"]:
        valeur = max(parametres.comptes + 10, cfg["creation_profil_par_heure"])
        propositions.append({"parametre": "creation_profil_par_ip.max (guardrails.yaml)", "courante": cfg["creation_profil_par_heure"], "proposee": int(math.ceil(valeur / 10) * 10),
                             "raison": f"{parametres.comptes} comptes d'une même adresse ; {profil_bloque} refus de création de profil"})
    pic = resume["pic_requetes_par_minute"]
    if ip_bloque or pic > 0.7 * cfg["limite_ip_par_minute"]:
        propositions.append({"parametre": "LIMITE_IP_PAR_MINUTE", "courante": cfg["limite_ip_par_minute"], "proposee": int(math.ceil(max(pic * 2, cfg["limite_ip_par_minute"]) / 100) * 100),
                             "raison": f"pic de {pic} requêtes par minute depuis une même adresse ; {ip_bloque} refus attribué(s) à la limite par IP"})
    return {
        "comptes_bloques_creation_profil": profil_bloque,
        "comptes_bloques_limite_ip": ip_bloque,
        "bloque_des_comptes_legitimes": bool(profil_bloque or ip_bloque),
        "propositions": propositions,
        "application": "jamais automatique : relever la valeur vous-même si vous la jugez nécessaire (README, section Évaluation)",
    }


# --------------------------------------------------------------------------- scénario httpx asynchrone


def _entetes(compte: int) -> dict[str, str]:
    return {"Authorization": f"Bearer charge-{compte}", "X-Forwarded-For": ADRESSE_IP_SCENARIO}


def _lire_erreur(reponse: httpx.Response) -> tuple[str | None, float | None]:
    code, retry = None, None
    try:
        corps = reponse.json()
        code = corps.get("code") if isinstance(corps, dict) else None
        retry = corps.get("retry_after") if isinstance(corps, dict) else None
    except ValueError:
        pass
    if retry is None and "retry-after" in reponse.headers:
        try:
            retry = float(reponse.headers["retry-after"])
        except ValueError:
            pass
    return code, retry


async def _appel(client: httpx.AsyncClient, etape: str, vague: int, compte: int, methode: str, url: str, json: dict | None = None) -> tuple[Mesure, httpx.Response | None]:
    debut = time.monotonic()
    try:
        reponse = await client.request(methode, url, headers=_entetes(compte), json=json)
    except httpx.HTTPError as exc:
        return Mesure(etape, vague, compte, None, debut, time.monotonic(), type(exc).__name__), None
    code, retry = _lire_erreur(reponse) if reponse.status_code >= 400 else (None, None)
    return Mesure(etape, vague, compte, reponse.status_code, debut, time.monotonic(), code, retry), reponse


async def _question(client: httpx.AsyncClient, vague: int, compte: int, session_id: str, parametres: Parametres) -> Mesure:
    """Pose une question et lit le flux SSE jusqu'à `fin` ou `erreur` ; un silence de `delai_flux_s` ou une durée de `plafond_flux_s` = flux bloqué."""
    debut = time.monotonic()
    corps = {"client_message_id": str(uuid.uuid4()), "contenu": "Qu'est-ce qu'un routeur ?"}
    premier: float | None = None
    flux, statut, code, retry = None, None, None, None
    try:
        async with client.stream("POST", f"/api/v1/sessions/{session_id}/messages", headers=_entetes(compte), json=corps, timeout=httpx.Timeout(parametres.delai_requete_s, read=parametres.delai_flux_s)) as reponse:
            statut = reponse.status_code
            if statut >= 400:
                await reponse.aread()
                code, retry = _lire_erreur(reponse)
            else:
                flux = "coupe"
                async with asyncio.timeout(parametres.plafond_flux_s):
                    async for ligne in reponse.aiter_lines():
                        if ligne.startswith("event: "):
                            if premier is None:
                                premier = time.monotonic() - debut
                            nom = ligne[7:].strip()
                            if nom == "fin":
                                flux = "termine"
                                break
                            if nom == "erreur":
                                flux = "erreur"
                                break
    except (httpx.ReadTimeout, TimeoutError):
        flux = "bloque"
    except httpx.HTTPError as exc:
        return Mesure("question", vague, compte, statut, debut, time.monotonic(), type(exc).__name__, None, premier, "coupe" if statut is not None else None)
    return Mesure("question", vague, compte, statut, debut, time.monotonic(), code, retry, premier, flux)


def _id_session(m: Mesure, reponse: httpx.Response | None) -> str | None:
    """Identifiant de la session créée ; une réponse illisible est comptabilisée (`REPONSE_INVALIDE`), jamais un traceback."""
    try:
        valeur = reponse.json()["id"] if reponse is not None else None
        if isinstance(valeur, str) and valeur:
            return valeur
    except (ValueError, KeyError, TypeError):
        pass
    m.code = "REPONSE_INVALIDE"
    return None


async def _parcours_compte(client: httpx.AsyncClient, compte: int, parametres: Parametres, mesures: list[Mesure]) -> str | None:
    """Vague 1 : le compte ouvre son profil, une session et pose une question. Retourne l'identifiant de session (ou `None`)."""
    m, _ = await _appel(client, "profil", 1, compte, "POST", "/api/v1/me")
    mesures.append(m)
    if m.statut not in (200, 201):
        return None
    m, reponse = await _appel(client, "session", 1, compte, "POST", "/api/v1/sessions")
    mesures.append(m)
    if reponse is None or m.statut != 201:
        return None
    session_id = _id_session(m, reponse)
    if session_id is None:
        return None
    mesures.append(await _question(client, 1, compte, session_id, parametres))
    return session_id


async def _vague2(client: httpx.AsyncClient, compte: int, parametres: Parametres, mesures: list[Mesure]) -> None:
    """Vague 2 : le compte lance `demandes_vague2` questions en même temps (sessions distinctes) : au-delà de 2 flux simultanés, `429` avec `retry_after`."""
    sessions = []
    for _ in range(parametres.demandes_vague2):
        m, reponse = await _appel(client, "session", 2, compte, "POST", "/api/v1/sessions")
        mesures.append(m)
        if reponse is not None and m.statut == 201 and (identifiant := _id_session(m, reponse)) is not None:
            sessions.append(identifiant)
    mesures += await asyncio.gather(*[_question(client, 2, compte, s, parametres) for s in sessions])


async def jouer_scenario(base_url: str, parametres: Parametres, environnement: Environnement | None = None, transport: httpx.AsyncBaseTransport | None = None) -> ResultatsScenario:
    """Scénario complet : vague 1 (tous les comptes, `simultanes` à la fois), arrêt puis redémarrage au milieu de la rafale, vague 2 (plafond de flux),
    attente des messages orphelins, retour à la normale. `environnement` absent : ni arrêt, ni mesure de mémoire ni de base (scénario réduit des tests)."""
    debut_total = time.monotonic()
    mesures: list[Mesure] = []
    resultats = ResultatsScenario(mesures, 0.0)
    if environnement is not None:
        resultats.indexations_avant = await asyncio.to_thread(environnement.indexations_en_cours)
    limites = httpx.Limits(max_connections=max(parametres.comptes * parametres.demandes_vague2, 20))
    async with httpx.AsyncClient(base_url=base_url, timeout=parametres.delai_requete_s, limits=limites, transport=transport) as client:
        echantillonneur = asyncio.create_task(_echantillonner(environnement, resultats)) if environnement is not None else None
        porte = asyncio.Semaphore(parametres.simultanes)
        commences = 0
        seuil_arret = max(parametres.simultanes, parametres.comptes // 2)
        arret_demande = asyncio.Event()

        async def compte_vague1(numero: int) -> None:
            nonlocal commences
            async with porte:
                commences += 1
                if commences >= seuil_arret:
                    arret_demande.set()
                await _parcours_compte(client, numero, parametres, mesures)

        async def arret_milieu() -> None:
            await arret_demande.wait()
            debut = time.monotonic()
            await asyncio.to_thread(environnement.arreter)
            resultats.oom = resultats.oom or await asyncio.to_thread(environnement.oom_tue)  # `OOMKilled` est lu AVANT que `docker start` ne le remette à zéro
            await asyncio.sleep(1.0)
            demarre = time.monotonic()
            await asyncio.to_thread(environnement.demarrer)
            pret = await environnement.attendre_pret(parametres.delai_pret_s)
            fin = time.monotonic()
            resultats.fenetre_arret = (debut, fin)
            resultats.demarrage_froid_s = round(fin - demarre, 2) if pret else None

        async def deroule() -> None:
            taches = [asyncio.create_task(arret_milieu())] if environnement is not None and parametres.arret_au_milieu else []
            await asyncio.gather(*[compte_vague1(i) for i in range(1, parametres.comptes + 1)])
            if taches:
                await asyncio.gather(*taches)
            comptes2 = min(parametres.comptes_vague2 or parametres.simultanes, parametres.comptes)
            await asyncio.gather(*[_vague2(client, i, parametres, mesures) for i in range(1, comptes2 + 1)])
            if environnement is not None:
                await _attendre_orphelins(environnement, parametres, resultats)
            await asyncio.sleep(parametres.pause_retour_s)
            resultats.retour_normal = await _question_de_retour(client, parametres, mesures)

        try:
            await asyncio.wait_for(deroule(), parametres.delai_total_s)
        except TimeoutError:
            resultats.interrompu = True  # le scénario ne doit jamais tourner sans fin : le critère échoue
        if echantillonneur is not None:
            echantillonneur.cancel()
            await asyncio.gather(echantillonneur, return_exceptions=True)
    if environnement is not None:
        resultats.oom = resultats.oom or await asyncio.to_thread(environnement.oom_tue)
        resultats.indexations_apres = await asyncio.to_thread(environnement.indexations_en_cours)
    marquer_fenetre(mesures, resultats.fenetre_arret)
    resultats.duree_s = round(time.monotonic() - debut_total, 2)
    return resultats


async def _question_de_retour(client: httpx.AsyncClient, parametres: Parametres, mesures: list[Mesure]) -> bool:
    m, reponse = await _appel(client, "session", 3, 1, "POST", "/api/v1/sessions")
    mesures.append(m)
    if reponse is None or m.statut != 201:
        return False
    identifiant = _id_session(m, reponse)
    if identifiant is None:
        return False
    q = await _question(client, 3, 1, identifiant, parametres)
    mesures.append(q)
    return q.statut == 200 and q.flux == "termine"


async def _echantillonner(environnement: Environnement, resultats: ResultatsScenario) -> None:
    """Relève toutes les secondes la mémoire du conteneur et l'occupation du pool (pics)."""
    while True:
        memoire = await asyncio.to_thread(environnement.memoire_mib)
        if memoire is not None:
            resultats.memoire_pic_mib = max(resultats.memoire_pic_mib or 0.0, memoire)
        pool = await asyncio.to_thread(environnement.connexions_pool)
        if pool is not None:
            resultats.pool_pic = max(resultats.pool_pic or 0, pool)
        await asyncio.sleep(1.0)


async def _attendre_orphelins(
    environnement: Environnement, parametres: Parametres, resultats: ResultatsScenario, horloge=time.monotonic, dormir=asyncio.sleep
) -> None:
    """Compte les messages `en_generation` orphelins SEULEMENT après `AGE_ORPHELIN_S` + `MARGE_BALAYAGE_S` secondes depuis l'arrêt brutal (le balayage les reclasse
    alors). Sans arrêt dans le scénario, ou si l'attente nécessaire dépasse `attente_orphelins_s`, le critère est « non évalué » (`orphelins = None`) :
    un comptage trop précoce donnerait 0 sans rien prouver."""
    resultats.orphelins = None
    resultats.orphelins_apres_attente = None
    if resultats.fenetre_arret is None:
        return
    reste = resultats.fenetre_arret[0] + AGE_ORPHELIN_S + MARGE_BALAYAGE_S - horloge()
    if reste > parametres.attente_orphelins_s:
        return
    if reste > 0:
        await dormir(reste)
    resultats.orphelins = await asyncio.to_thread(environnement.orphelins, AGE_ORPHELIN_S)
    resultats.orphelins_apres_attente = None if resultats.orphelins is None else resultats.orphelins == 0


# --------------------------------------------------------------------------- rapport


def construire_rapport_charge(parametres: Parametres, resultats: ResultatsScenario, date: str, limite_mib: float = LIMITE_MEMOIRE_MIB, empreinte_code: str | None = None) -> dict:
    """Rapport JSON : nombres, codes et durées seulement."""
    resume = resumer_mesures(resultats.mesures, parametres.configuration)
    criteres = evaluer_critere(resume, resultats, limite_mib)
    rapport = {
        "version": 1,
        "date": date,
        "empreinte_code": empreinte_code,
        "scenario": {"comptes": parametres.comptes, "simultanes": parametres.simultanes, "demandes_vague2": parametres.demandes_vague2, "arret_au_milieu": parametres.arret_au_milieu,
                     "conteneur": {"cpus": 0.1, "memoire": "512m"}, "configuration": parametres.configuration},
        "duree_s": resultats.duree_s,
        "mesures": resume,
        "demarrage_a_froid_s": resultats.demarrage_froid_s,
        "memoire_pic_mib": resultats.memoire_pic_mib,
        "pool_connexions": {"pic": resultats.pool_pic, "limite": 5, "requetes_en_attente": "non mesurable de l'extérieur"},
        "orphelins": {"apres_5_minutes": resultats.orphelins, "attente_complete": resultats.orphelins_apres_attente},
        "indexations_en_cours": {"avant": resultats.indexations_avant, "apres": resultats.indexations_apres, "verification": _verifier_reprise(resultats)},
        "retour_normal": resultats.retour_normal,
        "critere": criteres,
        "limites_configuration": proposer_valeurs(resume, parametres),
        "limites_de_l_outil": list(LIMITES_DE_L_OUTIL),
        "note": "Non bloquant tant que le seuil n'est pas fixé par vous (étape manuelle M7).",
    }
    return rapport


def _verifier_reprise(r: ResultatsScenario) -> str:
    if r.indexations_avant is None:
        return "non mesuré"
    if r.indexations_avant == 0:
        return "non applicable (aucune indexation en_cours dans la base de test)"
    return "reprise constatée" if (r.indexations_apres or 0) < r.indexations_avant else "indexation toujours en_cours après le redémarrage"


def rapport_charge_markdown(rapport: dict) -> str:
    m, c, s = rapport["mesures"], rapport["critere"], rapport["scenario"]
    d, p = m["duree_reponse_ms"], m["premier_evenement_ms"]

    def v(x) -> str:
        return "n/d" if x is None else f"{x:g}"

    lignes = [
        "# Rapport de charge légère",
        "",
        f"Date : {rapport['date']}. Scénario : {s['comptes']} comptes, {s['simultanes']} en même temps, conteneur limité à {s['conteneur']['cpus']} CPU et {s['conteneur']['memoire']}, "
        f"arrêt puis redémarrage au milieu de la rafale : {'oui' if s['arret_au_milieu'] else 'non'}. Durée : {rapport['duree_s']} s.",
        "",
        f"## Critère de réussite : {'RÉUSSI' if c['reussi'] else 'NON RÉUSSI'} (non bloquant)",
        "",
        c["texte"] + ".",
        "",
        "| Point | État | Détail |",
        "| --- | --- | --- |",
        *[f"| {x['critere']} | {x['statut']} | {x['detail']} |" for x in c["points"]],
        "",
        "## Mesures",
        "",
        f"- Requêtes : {m['requetes']} ; réponses 200 : {m['reponses_200']} ; flux terminés : {m['flux_termines']} ; flux en erreur : {m['flux_en_erreur']} ; flux coupés : {m['flux_coupes']} ; flux bloqués : {m['flux_bloques']}",
        f"- 429 : {m['reponses_429']} dont {m['reponses_429_avec_retry_after']} avec retry_after ; par origine : {m['429_par_origine'] or 'aucun'}",
        f"- 503 : {m['reponses_503']} (SERVICE_INDISPONIBLE : {m['reponses_503_service_indisponible']}) ; 5xx inattendus : {m['reponses_5xx_inattendues']} ; coupures : {m['coupures']} (pendant l'arrêt : {m['coupures_pendant_arret']}, hors arrêt : {m['coupures_hors_arret']})",
        f"- Durée de réponse d'un flux terminé (ms) : médiane {v(d['mediane_ms'])}, 95e centile {v(d['p95_ms'])}, maximum {v(d['max_ms'])} (n = {d['n']})",
        f"- Flux non terminés (bloqués, en erreur ou coupés), hors du centile ci-dessus : {m['flux_bloques'] + m['flux_en_erreur'] + m['flux_coupes']} ; durée médiane {v(m['duree_flux_non_termines_ms']['mediane_ms'])} ms, maximum {v(m['duree_flux_non_termines_ms']['max_ms'])} ms",
        f"- Comptes sans flux terminé (hors arrêt et refus) : {m['comptes_sans_succes']} sur {m['comptes_vague1']}",
        f"- Délai avant le premier événement du flux (ms) : médiane {v(p['mediane_ms'])}, 95e centile {v(p['p95_ms'])}, maximum {v(p['max_ms'])} (n = {p['n']})",
        f"- Pic de mémoire du conteneur : {v(rapport['memoire_pic_mib'])} Mio ; pic de connexions du pool : {v(rapport['pool_connexions']['pic'])} pour {rapport['pool_connexions']['limite']} ; requêtes en attente de connexion : {rapport['pool_connexions']['requetes_en_attente']}",
        f"- Démarrage à froid du conteneur limité : {v(rapport['demarrage_a_froid_s'])} s (information pour NFR-2, ne mesure pas Render)",
        f"- Messages en_generation orphelins après 5 minutes : {v(rapport['orphelins']['apres_5_minutes'])} ; indexation en_cours : {rapport['indexations_en_cours']['verification']}",
        f"- Retour à la normale : {rapport['retour_normal']}",
        f"- Pic de requêtes par minute depuis la même adresse : {m['pic_requetes_par_minute']}",
        "",
        "## Limites de configuration (même adresse pour tous les comptes)",
        "",
        f"- Comptes légitimes bloqués par le plafond de création de profil : {rapport['limites_configuration']['comptes_bloques_creation_profil']} ; par la limite par IP : {rapport['limites_configuration']['comptes_bloques_limite_ip']}",
    ]
    propositions = rapport["limites_configuration"]["propositions"]
    lignes += [f"- Valeur à relever proposée : {x['parametre']} de {x['courante']} à {x['proposee']} ({x['raison']})" for x in propositions] or ["- Aucune valeur à relever proposée avec les valeurs courantes."]
    lignes += ["- " + rapport["limites_configuration"]["application"], "", "## Limites de l'outil", "", *[f"- {x}" for x in rapport["limites_de_l_outil"]], "", rapport["note"], ""]
    return "\n".join(lignes)
