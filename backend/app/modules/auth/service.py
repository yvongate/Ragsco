"""Logique du module auth : création idempotente du profil et limite de création par IP."""

import hashlib
import logging
import uuid
from dataclasses import dataclass

from psycopg import AsyncConnection

from app.core.errors import ErreurApplicative, compte_desactive
from app.core.guardrails import LimiteDebit
from app.core.jeton import IdentiteJeton, auth_indisponible, connexion_expiree
from app.modules.auth import repository
from app.modules.auth.schemas import ModeAffichage
from app.modules.guardrails import service as guardrails_service
from app.modules.guardrails.service import extraire_ip  # noqa: F401  (réexporté : l'IP du proxy de confiance relève de guardrails)

journal = logging.getLogger("app.auth")

PORTEE_CREATION_PROFIL = "ip_profil"
FOURNISSEUR_ADMINISTRATEUR = "github"


def est_candidat_administrateur(identite: IdentiteJeton, admin_email: str) -> bool:
    """E-mail vérifié, fournisseur GitHub et e-mail égal à `ADMIN_EMAIL` (casse ignorée).

    Comparaison exacte : aucune normalisation des alias `+x` ni des points.
    """
    cible = admin_email.strip().casefold()
    return (
        identite.email_verifie
        and identite.fournisseur == FOURNISSEUR_ADMINISTRATEUR
        and bool(cible)
        and identite.email.casefold() == cible
    )


def cle_limite(ip: str | None, sel: str) -> str:
    """Clé du compteur de création de profil : portée `ip_profil` de `guardrails` (HMAC salé de l'IP ; sans IP exploitable
    toutes les créations partagent une même clé plutôt que de passer sans contrôle)."""
    return guardrails_service.cle_compteur(PORTEE_CREATION_PROFIL, ip, sel)


@dataclass(frozen=True)
class ResultatProfil:
    profil: dict
    cree: bool


async def _inserer_profil(
    connexion: AsyncConnection, identite: IdentiteJeton, admin_email: str
) -> dict | None:
    """Crée le profil ; administrateur seulement si éligible et s'il n'y en a pas déjà un."""
    if est_candidat_administrateur(identite, admin_email):
        try:
            return await repository.creer_profil(
                connexion, identite.id, identite.email, identite.nom, "administrateur"
            )
        except repository.AdministrateurExistant:
            journal.warning("Administrateur déjà désigné : le nouveau profil reçoit le rôle étudiant")
    return await repository.creer_profil(connexion, identite.id, identite.email, identite.nom)


async def profil_existant(connexion: AsyncConnection, id_profil: uuid.UUID) -> dict | None:
    """Profil lu en base (rôle compris), sans écriture ; None s'il n'existe pas."""
    return await repository.lire_profil(connexion, id_profil)


async def profil_actif(connexion: AsyncConnection, identite: IdentiteJeton) -> dict:
    """Profil lu sans écriture ; 401 s'il n'existe pas, 403 COMPTE_DESACTIVE s'il est désactivé."""
    profil = await profil_existant(connexion, identite.id)
    if profil is None:
        raise connexion_expiree()
    if not profil["actif"]:
        raise compte_desactive()
    return profil


async def modifier_mode_affichage(
    connexion: AsyncConnection, identite: IdentiteJeton, mode: ModeAffichage
) -> dict:
    """Change le mode d'affichage de la personne authentifiée (identifiant tiré du jeton).

    N'écrit jamais `role`, `actif` ni `email`. 403 COMPTE_DESACTIVE ou 401 si le profil
    n'est plus modifiable, sans écriture.
    """
    profil = await repository.modifier_mode_affichage(connexion, identite.id, mode)
    if profil is None:
        await _refuser_si_desactive(connexion, identite)
        raise connexion_expiree()
    return profil


async def marquer_information_vue(connexion: AsyncConnection, identite: IdentiteJeton) -> None:
    """Note que la personne authentifiée a vu l'information (identifiant tiré du jeton).

    Idempotent : la date n'est écrite qu'une fois. 403 COMPTE_DESACTIVE ou 401 sans écriture.
    """
    if not await repository.marquer_information_vue(connexion, identite.id):
        await _refuser_si_desactive(connexion, identite)
        raise connexion_expiree()


async def _refuser_si_desactive(connexion: AsyncConnection, identite: IdentiteJeton) -> None:
    """Appelé quand la mise à jour atomique n'a touché aucune ligne : profil existant = désactivé."""
    if await profil_existant(connexion, identite.id) is not None:
        raise compte_desactive()


async def connecter(
    connexion: AsyncConnection,
    identite: IdentiteJeton,
    ip: str | None,
    sel: str,
    limite: LimiteDebit,
    admin_email: str = "",
    pool=None,
) -> ResultatProfil:
    """Crée le profil au besoin et met à jour `derniere_connexion`. À exécuter dans une transaction. Le compteur est celui de
    `guardrails.service.compter` (portée `ip_profil`) ; `pool` (facultatif) sert au journal `limite_ip` du premier refus de la
    fenêtre, écrit hors de la transaction (que le refus annule)."""
    deja = await profil_existant(connexion, identite.id)
    if deja is not None and not deja["actif"]:
        raise compte_desactive()  # ni mise à jour de derniere_connexion, ni compteur
    existant = await repository.toucher_connexion(connexion, identite.id)
    if existant is not None:
        return ResultatProfil(existant, False)  # reconnexion : ni comptée ni refusée
    await _refuser_si_desactive(connexion, identite)  # désactivé entre la lecture et la mise à jour

    compteur = await guardrails_service.compter(
        connexion, PORTEE_CREATION_PROFIL, ip, limite.max, limite.fenetre_secondes, sel
    )
    profil = await _inserer_profil(connexion, identite, admin_email)
    if profil is None:
        # Un appel simultané a créé le profil : celui-ci n'est donc pas une création.
        await guardrails_service.annuler_comptage(connexion, PORTEE_CREATION_PROFIL, ip, sel)
        profil = await repository.toucher_connexion(connexion, identite.id)
        if profil is None:
            await _refuser_si_desactive(connexion, identite)
            raise auth_indisponible()  # état incohérent : jamais de 500 ni d'accès sans profil
        return ResultatProfil(profil, False)
    if not compteur.autorise:
        if pool is not None:
            await guardrails_service.journaliser_une_fois_par_fenetre(
                pool, "limite_ip", PORTEE_CREATION_PROFIL, ip, limite.fenetre_secondes, sel
            )
        # L'exception annule la transaction : ni profil, ni incrément.
        raise ErreurApplicative(
            "RATE_LIMITED",
            "Trop de créations de profil. Réessayez plus tard.",
            429,
            compteur.retry_after,
        )
    return ResultatProfil(profil, True)


# --------------------------------------------------------------------------- liste et statut des comptes (stories 6.2 et 6.3)


async def lister_profils(
    connexion: AsyncConnection,
    *,
    tri: str,
    sens: str,
    q: str,
    apres: tuple | None,
    limite: int,
) -> list[dict]:
    """Page de comptes `{id, email, nom, actif, derniere_connexion, est_administrateur, cle}` (SEUL lecteur de la liste des
    profils pour `admin`, AR-3). Lecture seule ; `q` est déjà normalisé par l'appelant ; `apres` = (valeur de tri, id)."""
    return await repository.lister_comptes(connexion, tri=tri, sens=sens, q=q, apres=apres, limite=limite)


@dataclass(frozen=True)
class ResultatStatut:
    compte: dict
    modifie: bool


def compte_introuvable() -> ErreurApplicative:
    return ErreurApplicative("COMPTE_INTROUVABLE", "Compte introuvable.", 404)


def admin_non_desactivable() -> ErreurApplicative:
    return ErreurApplicative("ADMIN_NON_DESACTIVABLE", "Le compte administrateur ne peut pas être désactivé.", 409)


async def changer_statut(connexion: AsyncConnection, id_profil: uuid.UUID, actif: bool) -> ResultatStatut:
    """SEUL écrivain de `profils.actif` (story 6.3). À exécuter dans une transaction (le compte est verrouillé).

    `COMPTE_INTROUVABLE` (404) si le compte n'existe pas ; `ADMIN_NON_DESACTIVABLE` (409, rien d'écrit) pour la désactivation du
    compte de l'Administrateur (la règle est ici, pas seulement dans l'interface) ; idempotent : un compte déjà dans l'état
    demandé est renvoyé tel quel (`modifie` faux), sans écriture. Aucune autre donnée n'est touchée."""
    compte = await repository.lire_compte_pour_maj(connexion, id_profil)
    if compte is None:
        raise compte_introuvable()
    if not actif and compte["est_administrateur"]:
        raise admin_non_desactivable()
    if compte["actif"] == actif:
        return ResultatStatut(compte, False)
    mis_a_jour = await repository.ecrire_actif(connexion, id_profil, actif)
    return ResultatStatut(mis_a_jour, True)


async def compter_comptes(connexion: AsyncConnection) -> dict:
    """`{inscrits, desactives}` des comptes Étudiants (l'Administrateur n'est pas compté). Lecture seule (story 6.4)."""
    ligne = await repository.compter_etudiants(connexion)
    return {"inscrits": int(ligne["inscrits"]), "desactives": int(ligne["desactives"])}


# --------------------------------------------------------------------------- suppression de compte (story 8.1)


def admin_non_supprimable() -> ErreurApplicative:
    return ErreurApplicative("ADMIN_NON_SUPPRIMABLE", "Le compte administrateur ne peut pas être supprimé.", 409)


def pseudonyme_compte(profil_id: uuid.UUID, sel: str) -> str:
    """Identifiant de compte pseudonymisé des journaux et de la commande d'exploitation (même calcul que l'événement
    `historique_supprime` des Sessions) : ni e-mail ni identifiant en clair."""
    return hashlib.sha256(f"{sel}:{profil_id}".encode()).hexdigest()[:12]


@dataclass(frozen=True)
class ResultatSuppression:
    sessions_supprimees: int
    donnees_effacees: bool  # faux : le profil était déjà absent (reprise après un échec de l'étape d'authentification)


async def supprimer_compte(
    pool, auth_admin, profil_id: uuid.UUID, *, sel: str = "", exiger_actif: bool = True
) -> ResultatSuppression:
    """Supprime le compte et toutes ses données (story 8.1, AR-70) ; SEULE implémentation, appelée par `DELETE /api/v1/me` et par
    la commande d'exploitation `supprimer-compte`.

    1. UNE unité de travail (tout ou rien) : profil verrouillé ; l'Administrateur est refusé (`409 ADMIN_NON_SUPPRIMABLE`, rien
       supprimé : la règle est ici, pas seulement dans l'interface) ; un compte désactivé est refusé (`403 COMPTE_DESACTIVE`) sauf
       `exiger_actif=False` (commande du porteur) ; `sessions.service.supprimer_toutes_les_sessions` (transaction externe) puis
       suppression de la ligne `profils`, dont `compteurs_profil` part en cascade. `compteurs_agreges`, `evenements_garde_fous` et
       `limites_debit` ne sont ni lus ni modifiés.
    2. APRÈS validation, `AuthAdmin.supprimer_utilisateur` (ses jetons cessent d'être valides) ; son échec ou son dépassement du
       délai donne `503 AUTH_INDISPONIBLE` alors que les données sont déjà effacées : un nouvel appel (profil absent) ne fait que
       cette étape, idempotente, et ne recrée rien (seul `POST /api/v1/me` crée un profil).
    Journal technique sans e-mail ni identifiant en clair."""
    from app.modules.sessions import service as sessions_service  # import local : `sessions` dépend de `admin`, qui dépend de ce module

    supprimees = 0
    effacees = False
    async with pool.connection() as connexion:
        async with connexion.transaction():
            profil = await repository.lire_profil_pour_suppression(connexion, profil_id)
            if profil is not None:
                if profil["role"] == "administrateur":
                    raise admin_non_supprimable()
                if exiger_actif and not profil["actif"]:
                    raise compte_desactive()
                supprimees = await sessions_service.supprimer_toutes_les_sessions(profil_id, connexion, sel=sel)
                if not await repository.supprimer_profil(connexion, profil_id):
                    raise auth_indisponible()  # profil verrouillé puis disparu : état incohérent, la transaction est annulée
                effacees = True
    try:
        await auth_admin.supprimer_utilisateur(profil_id)
    except Exception as exc:  # CancelledError n'est pas interceptée ; ni jeton, ni clé, ni identifiant dans le journal
        journal.error("Suppression de l'utilisateur d'authentification en échec : %s", type(exc).__name__)
        raise auth_indisponible() from None
    journal.info(
        "compte_supprime compte=%s sessions=%d donnees_effacees=%s", pseudonyme_compte(profil_id, sel), supprimees, effacees
    )
    return ResultatSuppression(supprimees, effacees)
