"""Logique du module documents : import sûr d'un PDF (story 2.1).

Seul ce service appelle le repository et le port `FileStorage`. Ordre des contrôles, du moins coûteux
au plus coûteux, documenté et testé pour chaque cas ambigu :

1. Taille (`413 FICHIER_TROP_VOLUMINEUX`) : faite à la réception du flux (`televersement`).
2. Champs du formulaire (`422 REQUETE_INVALIDE`).
3. Signature (`415 FORMAT_NON_PRIS_EN_CHARGE`) : `%PDF-` dans les 1 024 premiers octets ; un fichier
   vide n'a pas de signature. L'extension n'est jamais utilisée pour reconnaître le format.
4. Cohérence extension/signature (`422 FICHIER_REFUSE`) : signature PDF avec une extension d'un autre
   format, ou extension `.pdf` sans signature PDF (contenu inconnu ou tronqué avant l'en-tête).
   Un nom sans extension n'annonce aucun autre format : il est accepté avec une signature PDF.
   Archive ZIP (`PK`, story 2.6) : répertoire lu sans rien décompresser (`archive`) ; `.docx` ou
   `.pptx` valide = 415 avec `details.format_detecte`, tout autre ZIP (macros comprises) = 415 sans
   détail, borne dépassée = 422 `FICHIER_REFUSE` ; une archive nommée `.pdf` = 422 (règle de l'extension).

Résumé : `.exe` sans signature = 415 ; `.pdf` sans signature = 422 ; signature PDF + `.png` = 422 ;
vide = 415 (même nommé `.pdf`).

Puis : doublon rapide (SHA-256), dépôt Storage sous `documents/<id>/1`, et en UNE transaction la Matière,
le Document et l'indexation `en_attente`. L'indexation est lancée par la route après le `201` ; ses
écritures sont les fonctions de la fin de ce fichier.
"""

import asyncio
import base64
import functools
import hashlib
import json
import logging
import time
import types
import unicodedata
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool
from pydantic import ValidationError

from app.core.errors import ErreurApplicative
from app.modules.documents import decoupage, repository
from app.modules.documents.archive import SIGNATURE_ZIP, BornesArchive, inspecter_archive
from app.modules.documents.schemas import ChampsImport, ModificationDocument, normaliser_texte
from app.modules.documents.televersement import FichierRecu, requete_invalide
from app.ports.file_storage import ErreurStockage, FileStorage, ObjetIntrouvable

journal = logging.getLogger("app.documents")

SIGNATURE_PDF = b"%PDF-"
TYPE_MIME_PDF = "application/pdf"
VERSION_INITIALE = 1


def chemin_original(document_id: uuid.UUID) -> str:
    return f"documents/{document_id}/{VERSION_INITIALE}"


def _extension(nom_fichier: str) -> str:
    _, point, extension = nom_fichier.rpartition(".")
    return extension.strip().lower() if point else ""


def controler_format(fichier: FichierRecu, bornes: BornesArchive | None = None) -> None:
    """415 si la signature n'est pas celle du PDF, 422 si l'extension la contredit (voir l'ordre ci-dessus)."""
    extension = _extension(fichier.nom_origine)
    if fichier.taille == 0:
        raise ErreurApplicative(
            "FORMAT_NON_PRIS_EN_CHARGE", "Format non pris en charge.", 415
        )
    if fichier.debut.startswith(SIGNATURE_ZIP):
        if extension == "pdf":
            raise ErreurApplicative("FICHIER_REFUSE", "Fichier refusé.", 422)
        fichier.contenu.flush()
        detecte = inspecter_archive(
            fichier.contenu, fichier.taille, extension, bornes or BornesArchive()
        )
        raise ErreurApplicative(
            "FORMAT_NON_PRIS_EN_CHARGE",
            "Format non pris en charge.",
            415,
            details={"format_detecte": detecte} if detecte else None,
        )
    if SIGNATURE_PDF not in fichier.debut:
        if extension == "pdf":
            raise ErreurApplicative("FICHIER_REFUSE", "Fichier refusé.", 422)
        raise ErreurApplicative("FORMAT_NON_PRIS_EN_CHARGE", "Format non pris en charge.", 415)
    if extension not in ("", "pdf"):
        raise ErreurApplicative("FICHIER_REFUSE", "Fichier refusé.", 422)


def valider_champs(champs: dict[str, str]) -> ChampsImport:
    try:
        return ChampsImport.model_validate(champs)
    except ValidationError:
        # Le détail de Pydantic reproduit les valeurs reçues : on ne le renvoie ni ne le journalise.
        raise requete_invalide() from None


def _doublon(document_id: uuid.UUID, etat: str = "actif") -> ErreurApplicative:
    if etat == "suppression_en_cours":
        # Le Document est invisible : aucun identifiant n'est renvoyé (le lien mènerait à un `404`).
        return ErreurApplicative("DOCUMENT_EN_SUPPRESSION", "Document en cours de suppression.", 409)
    return ErreurApplicative(
        "DOUBLON", "Document déjà importé.", 409, details={"document_id": str(document_id)}
    )


def _stockage_indisponible() -> ErreurApplicative:
    return ErreurApplicative("SERVICE_INDISPONIBLE", "Service indisponible.", 503, 5)


async def _supprimer_depot(stockage: FileStorage, document_id: uuid.UUID) -> None:
    """Compensation : supprime le fichier déposé. Un échec est journalisé avec l'identifiant seulement."""
    try:
        await stockage.supprimer(chemin_original(document_id))
    except Exception as exc:
        journal.warning(
            "Compensation Storage en échec, nettoyage manuel requis pour le document %s (%s)",
            document_id,
            type(exc).__name__,
            extra={"document_id": str(document_id)},
        )


async def _compenser(
    pool: AsyncConnectionPool, stockage: FileStorage, document_id: uuid.UUID
) -> None:
    """Supprime le fichier seulement si l'absence du Document est confirmée.

    Un COMMIT peut avoir abouti malgré l'erreur vue (réponse perdue) : supprimer à l'aveugle laisserait
    un Document sans fichier. Ligne présente : on garde le fichier. État inconnu (base muette) : on le
    garde aussi et on journalise l'identifiant pour vérification manuelle.
    """
    try:
        async with pool.connection() as connexion:
            present = await repository.document_existe(connexion, document_id)
    except Exception as exc:
        journal.warning(
            "État du document %s inconnu après erreur (%s) : fichier conservé, vérification manuelle",
            document_id,
            type(exc).__name__,
            extra={"document_id": str(document_id)},
        )
        return
    if present:
        journal.warning(
            "Document %s présent malgré l'erreur : fichier conservé",
            document_id,
            extra={"document_id": str(document_id)},
        )
        return
    await _supprimer_depot(stockage, document_id)


async def _creer(
    connexion: AsyncConnection,
    document_id: uuid.UUID,
    fichier: FichierRecu,
    champs: ChampsImport,
) -> dict:
    matiere = await repository.obtenir_ou_creer_matiere(connexion, champs.matiere)
    ligne = await repository.inserer_document(
        connexion,
        document_id=document_id,
        nom=champs.nom,
        nom_fichier_origine=fichier.nom_origine,
        taille_octets=fichier.taille,
        hash_sha256=fichier.sha256,
        matiere_id=matiere["id"],
        categorie=champs.categorie,
        description=champs.description,
    )
    statut = await repository.creer_indexation(connexion, document_id)
    return {
        "id": document_id,
        "nom": champs.nom,
        "format": "pdf",
        "taille_octets": fichier.taille,
        "matiere": matiere["nom"],
        "categorie": champs.categorie,
        "description": champs.description,
        "importe_le": ligne["importe_le"],
        "contenu_suspect": False,
        "statut": statut,
        "progression": None,
        "code_erreur": None,
    }


async def importer(
    pool: AsyncConnectionPool,
    stockage: FileStorage,
    fichier: FichierRecu | None,
    champs_bruts: dict[str, str],
    bornes: BornesArchive | None = None,
) -> dict:
    """Importe un PDF reçu ; renvoie le Document créé. Ne garde aucune connexion pendant le dépôt."""
    debut = time.perf_counter()
    if fichier is None:
        raise requete_invalide()
    champs = valider_champs(champs_bruts)
    # L'inspection d'archive lit le fichier temporaire : hors de la boucle d'événements.
    await asyncio.to_thread(controler_format, fichier, bornes)

    # Doublon séquentiel : refusé avant tout dépôt (la contrainte d'unicité reste l'arbitre final).
    async with pool.connection() as connexion:
        existant = await repository.id_et_etat_par_hash(connexion, fichier.sha256)
    if existant is not None:
        raise _doublon(*existant)

    document_id = uuid.uuid4()
    fichier.contenu.seek(0)
    try:
        await stockage.deposer(
            chemin_original(document_id), fichier.contenu, fichier.taille, TYPE_MIME_PDF
        )
    except ErreurStockage as exc:
        journal.error("Dépôt Storage en échec : %s", type(exc).__name__)
        # Le dépôt a pu aboutir en partie (délai) : nettoyage au mieux, rien n'est en base.
        await asyncio.shield(_supprimer_depot(stockage, document_id))
        raise _stockage_indisponible() from None
    except BaseException:
        # Annulation (client parti) ou erreur imprévue pendant le dépôt : nettoyage puis on relance.
        await asyncio.shield(_supprimer_depot(stockage, document_id))
        raise

    try:
        async with pool.connection() as connexion:
            async with connexion.transaction():
                document = await _creer(connexion, document_id, fichier, champs)
    except repository.DoublonHash:
        # Envoi simultané perdant : la transaction est annulée (ni Matière ni Document), le fichier supprimé.
        await asyncio.shield(_supprimer_depot(stockage, document_id))
        async with pool.connection() as connexion:
            gagnant = await repository.id_et_etat_par_hash(connexion, fichier.sha256)
        if gagnant is None:  # le gagnant a disparu entre-temps : l'appelant peut réessayer
            raise _stockage_indisponible() from None
        raise _doublon(*gagnant) from None
    except BaseException as exc:
        # Aucune donnée sensible : ni nom de fichier, ni valeurs SQL, seulement le type d'erreur.
        journal.error(
            "Insertion du document en échec après dépôt (%s) : compensation Storage",
            type(exc).__name__,
            extra={"document_id": str(document_id)},
        )
        await asyncio.shield(_compenser(pool, stockage, document_id))
        raise

    journal.info(
        "import_document",
        extra={
            "document_id": str(document_id),
            "taille_octets": fichier.taille,
            "duree_ms": round((time.perf_counter() - debut) * 1000, 1),
        },
    )
    return document


# --------------------------------------------------------------------------- listes (story 2.2a)

TAILLE_PAGE = 20
TRIS = ("nom", "matiere", "importe_le", "statut")
TRI_PAR_DEFAUT = "importe_le"
SENS_PAR_DEFAUT = {"nom": "asc", "matiere": "asc", "statut": "asc", "importe_le": "desc"}
# Borne réelle du curseur : clé de nom au plus 200 caractères de 4 octets (800 octets), que
# `matiere_cle()` peut allonger (unaccent : jusqu'à 3 caractères par caractère, soit 2 400 octets),
# plus ~150 octets de JSON (tri, sens, identifiant, empreinte) ; base64 ×4/3 : environ 3 400 caractères.
LONGUEUR_MAX_CURSEUR = 4096
STATUTS_RANGS = 4
ANNEE_MIN, ANNEE_MAX = 2000, 2200


def _empreinte(q: str) -> str:
    """Empreinte courte du `q` normalisé : un curseur n'est valable que pour la recherche qui l'a émis."""
    return hashlib.sha256(q.encode()).hexdigest()[:8]


def _encoder_curseur(
    tri: str, sens: str, q: str, cle: str | int | datetime, identifiant: uuid.UUID
) -> str:
    valeur = cle.isoformat() if isinstance(cle, datetime) else cle
    brut = json.dumps(
        {"t": tri, "s": sens, "q": _empreinte(q), "k": valeur, "i": str(identifiant)},
        ensure_ascii=False,
    )
    return base64.urlsafe_b64encode(brut.encode()).decode().rstrip("=")


def _decoder_curseur(
    curseur: str, tri: str, sens: str, q: str
) -> tuple[str | int | datetime, uuid.UUID]:
    """Valide strictement le curseur : toute anomalie donne `422 REQUETE_INVALIDE`, jamais une 500."""
    try:
        if len(curseur) > LONGUEUR_MAX_CURSEUR or not curseur.isascii():
            raise ValueError
        brut = base64.b64decode(
            curseur + "=" * (-len(curseur) % 4), altchars=b"-_", validate=True
        )
        contenu = json.loads(brut.decode())
        if not isinstance(contenu, dict) or set(contenu) != {"t", "s", "q", "k", "i"}:
            raise ValueError
        # Curseur d'un autre tri, d'un autre sens ou d'une autre recherche.
        if contenu["t"] != tri or contenu["s"] != sens or contenu["q"] != _empreinte(q):
            raise ValueError
        cle, identifiant = contenu["k"], contenu["i"]
        if not isinstance(identifiant, str):
            raise ValueError
        if tri == "statut":
            if type(cle) is not int or not 0 <= cle < STATUTS_RANGS:
                raise ValueError
        else:
            if not isinstance(cle, str) or "\x00" in cle:
                raise ValueError
            cle.encode("utf-8")  # substitut isolé : UnicodeEncodeError (ValueError)
            if tri == "importe_le":
                cle = datetime.fromisoformat(cle)
                if cle.tzinfo is None or not ANNEE_MIN <= cle.year <= ANNEE_MAX:
                    raise ValueError
        return cle, uuid.UUID(identifiant)
    except Exception:  # y compris RecursionError et OverflowError : jamais de 500
        raise requete_invalide() from None


async def lister_documents(
    connexion: AsyncConnection,
    *,
    tri: str | None,
    sens: str | None,
    q: str | None,
    curseur: str | None,
) -> dict:
    """Page de 20 Documents ; `next_cursor` si une page suivante existe. Lecture seule."""
    debut = time.perf_counter()
    tri = tri or TRI_PAR_DEFAUT
    sens = sens or SENS_PAR_DEFAUT[tri]
    texte = normaliser_texte(q or "")
    if "\x00" in texte:
        raise requete_invalide()
    apres = _decoder_curseur(curseur, tri, sens, texte) if curseur else None
    lignes = await repository.lister_documents(
        connexion, tri=tri, sens=sens, q=texte, apres=apres, limite=TAILLE_PAGE + 1
    )
    suivante = lignes[TAILLE_PAGE:]
    page = lignes[:TAILLE_PAGE]
    next_cursor = None
    if suivante:
        dernier = page[-1]
        next_cursor = _encoder_curseur(tri, sens, texte, dernier["cle"], dernier["id"])
    items = [{k: v for k, v in ligne.items() if k != "cle"} for ligne in page]
    # Ni `q` ni noms dans le journal : volumétrie et durée seulement.
    journal.info(
        "liste_documents",
        extra={
            "nb_items": len(items),
            "duree_ms": round((time.perf_counter() - debut) * 1000, 1),
        },
    )
    return {"items": items, "next_cursor": next_cursor}


async def lister_matieres(connexion: AsyncConnection) -> list[dict]:
    return await repository.lister_matieres(connexion)


class _NomsEnCache:
    """Noms relus au plus toutes les `duree` secondes (300 par défaut). Une lecture en échec sert la dernière valeur connue (et
    retente au plus tôt après `duree_echec` secondes) ; sans valeur connue, elle lève. Un verrou évite les relectures simultanées
    à l'expiration. Les sous-classes donnent `_lire(connexion)` (noms bruts) et, au besoin, `_normaliser` et `_vide`."""

    _vide: object = ()

    def __init__(self, pool, duree: float = 300.0, horloge=time.monotonic, duree_echec: float = 30.0) -> None:
        self._pool, self._duree, self._horloge, self._duree_echec = pool, duree, horloge, duree_echec
        self._valeur = self._vide
        self._expire = float("-inf")
        self._verrou = asyncio.Lock()

    async def _lire(self, connexion) -> list[str]:  # pragma: no cover - abstraite
        raise NotImplementedError

    def _normaliser(self, noms):
        return tuple(n.strip() for n in noms if isinstance(n, str) and n.strip())

    async def __call__(self):
        if self._horloge() < self._expire:
            return self._valeur
        async with self._verrou:
            if self._horloge() < self._expire:  # relue par une autre requête pendant l'attente du verrou
                return self._valeur
            try:
                async with self._pool.connection() as connexion:
                    noms = await self._lire(connexion)
            except Exception:
                if not self._valeur:
                    raise
                self._expire = self._horloge() + self._duree_echec
                return self._valeur
            self._valeur = self._normaliser(noms)
            self._expire = self._horloge() + self._duree
            return self._valeur


class NomsMatieresEnCache(_NomsEnCache):
    """Noms des matières de la classe pour la classification des questions (refus hors cadre), relus au plus toutes les
    `duree` secondes (300 par défaut) : une matière créée par l'administrateur est couverte dans les 5 minutes. Une lecture
    en échec sert la dernière valeur connue (et retente au plus tôt après `duree_echec` secondes) ; sans valeur connue, elle
    lève (l'appelant n'applique alors aucun refus hors cadre). Un verrou évite les relectures simultanées à l'expiration."""

    async def _lire(self, connexion) -> list[str]:
        return [ligne["nom"] for ligne in await repository.lister_matieres(connexion)]


class TitresDocumentsEnCache(_NomsEnCache):
    """Titres des Documents actifs (titre généré à l'indexation, sinon nom du fichier ; 60 au plus) pour la classification des
    questions, même cache que `NomsMatieresEnCache` (300 s, dernière valeur connue sur erreur, verrou). Sans valeur connue, une
    lecture en échec lève : l'appelant classe alors sans titres."""

    async def _lire(self, connexion) -> list[str]:
        titres = []
        for ligne in await repository.lister_titres_documents(connexion):
            genere = ligne["titre_genere"]
            # Le titre généré vient du CONTENU du Document : écarté (nom du fichier à la place) s'il porte une instruction déguisée,
            # un marqueur confidentiel ou un fragment de prompt système.
            titres.append(ligne["nom"] if genere is None or metadonnee_suspecte(genere) else genere)
        return titres


class MotsClesDocumentsEnCache(_NomsEnCache):
    """Mots-clés générés à l'indexation des Documents actifs (`document_id -> tuple de mots-clés`, ordre stocké, vides écartés)
    pour contextualiser la requête web (décision `mixte`), même cache que `NomsMatieresEnCache` (300 s, dernière valeur connue sur
    erreur). Sans valeur connue, une lecture en échec lève : l'appelant se replie alors sur la matière. Les mots-clés
    suspects (`metadonnee_suspecte`) sont écartés par le pipeline, au moment de les utiliser.

    Le rafraîchissement tourne dans UNE tâche de fond partagée (une seule lecture à la fois) que le délai de l'appelant
    n'annule pas (`asyncio.shield`) : une lecture lente finit et remplit le cache pour les requêtes suivantes. Valeur connue mais
    expirée : servie aussitôt pendant le rafraîchissement ; échec du rafraîchissement : nouvel essai au plus tôt après
    `duree_echec` secondes. Sans valeur connue, l'appelant attend la tâche (dans la limite de son propre délai)."""

    _vide: object = types.MappingProxyType({})

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._connue = False
        self._erreur: BaseException | None = None
        self._tache: asyncio.Task | None = None

    async def _lire(self, connexion) -> list[dict]:
        return await repository.lister_mots_cles_documents(connexion)

    def _normaliser(self, lignes) -> types.MappingProxyType:
        valeur: dict[uuid.UUID, tuple[str, ...]] = {}
        for ligne in lignes:
            mots = tuple(m.strip() for m in (ligne["mots_cles"] or ()) if isinstance(m, str) and m.strip())
            if mots:
                valeur[ligne["id"]] = mots
        return types.MappingProxyType(valeur)

    async def _rafraichir(self) -> None:
        """Ne lève jamais (aucune exception orpheline si plus personne n'attend) : l'erreur est gardée pour les appelants."""
        self._erreur = None
        try:
            async with self._pool.connection() as connexion:
                lignes = await self._lire(connexion)
            self._valeur, self._connue = self._normaliser(lignes), True
            self._expire = self._horloge() + self._duree
        except Exception as exc:
            self._erreur = exc
            if self._connue:
                self._expire = self._horloge() + self._duree_echec
        finally:
            self._tache = None

    async def __call__(self):
        if self._horloge() < self._expire:
            return self._valeur
        tache = self._tache
        if tache is None:
            tache = self._tache = asyncio.ensure_future(self._rafraichir())
        if self._connue:  # valeur expirée servie aussitôt, rafraîchie en tâche de fond
            return self._valeur
        await asyncio.shield(tache)  # le délai de l'appelant n'annule que cette attente, jamais la lecture
        if not self._connue:
            raise self._erreur or RuntimeError("mots-clés indisponibles")
        return self._valeur


def metadonnee_suspecte(texte: str) -> bool:
    """Vrai si un texte généré depuis le contenu d'un Document porte un motif d'instruction déguisée (`guardrails.yaml`), un
    délimiteur de bloc ou le canari, ou un fragment d'un prompt système : il n'est alors ni stocké ni injecté dans un prompt."""
    from app.modules.chat.blocs import contient_marqueur_confidentiel  # imports tardifs : `chat` charge les prompts de génération
    from app.modules.chat.ecarts import motif_correspondant
    from app.modules.chat.pipeline import contient_fragment_de_prompt

    return bool(motif_correspondant(_config_garde_fous(), texte) or contient_marqueur_confidentiel(texte) or contient_fragment_de_prompt(texte))


@functools.lru_cache(maxsize=1)
def _config_garde_fous():
    from app.core.guardrails import charger_garde_fous

    return charger_garde_fous()


# --------------------------------------------------------------------------- métadonnées générées (couverture par le cours)


GENEREES, NULLES, IGNOREES, ERREUR = "generes", "nuls", "ignores", "erreurs"  # issues de `generer_metadonnees`


async def generer_metadonnees(pool: AsyncConnectionPool, llm, document_id: uuid.UUID, delai: float) -> str:
    """UN appel du petit modèle (port `LLMClient.generer_metadonnees_document`, prompt `metadonnees_document_v1`) sur le début du
    Document (texte natif et descriptions de la vision des premières pages, hors quarantaine, plafonné), sous le plafond `delai`,
    puis écriture par le repository (seul écrivain de `documents`), gardée par la tentative d'indexation lue avec l'extrait.
    Échec, délai, sortie non conforme ou métadonnée suspecte (`metadonnee_suspecte`) : métadonnées remises à nul, avertissement
    sans texte, jamais d'exception (l'indexation reste réussie). Aucun passage utilisable : remise à nul sans appel du modèle.
    Renvoie `generes`, `nuls`, `ignores` (Document non actif, non indexé ou indexation dépassée : rien d'écrit) ou `erreurs`
    (base indisponible). Ni le contenu ni les métadonnées ne sont journalisés."""
    from app.prompts import metadonnees_document_v1 as prompt

    contexte = {"document_id": str(document_id)}
    try:
        async with pool.connection() as connexion:
            lu = await repository.lire_extrait_document(connexion, document_id, prompt.PAGES_MAX, prompt.EXTRAIT_MAX)
    except Exception as exc:
        journal.warning("Métadonnées du document : lecture impossible (%s)", type(exc).__name__, extra=contexte)
        return ERREUR
    if lu is None:
        return IGNOREES
    extrait, tentative = lu
    metadonnees = None
    if extrait.strip():
        try:
            async with asyncio.timeout(delai):
                metadonnees = await llm.generer_metadonnees_document(prompt.SYSTEME, prompt.message_utilisateur(extrait))
            titre, resume, mots = metadonnees.titre, metadonnees.resume, list(metadonnees.mots_cles)
            if not (
                isinstance(titre, str) and 0 < len(titre) <= prompt.TITRE_MAX
                and isinstance(resume, str) and 0 < len(resume) <= prompt.RESUME_MAX
                and 1 <= len(mots) <= prompt.MOTS_CLES_MAX
                and all(isinstance(m, str) and 0 < len(m) <= prompt.MOT_CLE_MAX for m in mots)
            ):  # fmt: skip
                raise ValueError("métadonnées hors bornes")  # adaptateur défaillant : jamais d'écriture hors contrat
            if any(metadonnee_suspecte(t) for t in (titre, resume, *mots)):
                raise ValueError("métadonnées suspectes")  # le contenu du Document a dicté une instruction : jamais stockée
        except Exception as exc:  # LLMIndisponible, SortieNonConforme, délai, adaptateur défaillant (CancelledError propagée)
            journal.warning("Métadonnées du document non générées (%s)", type(exc).__name__, extra=contexte)
            metadonnees = None
    try:
        async with pool.connection() as connexion:
            if metadonnees is None:
                ecrit = await repository.ecrire_metadonnees(connexion, document_id, tentative, None, None, None)
            else:
                ecrit = await repository.ecrire_metadonnees(
                    connexion, document_id, tentative, metadonnees.titre, metadonnees.resume, list(metadonnees.mots_cles)
                )
    except Exception as exc:
        journal.warning("Métadonnées du document : écriture impossible (%s)", type(exc).__name__, extra=contexte)
        return ERREUR
    if not ecrit:
        return IGNOREES
    return NULLES if metadonnees is None else GENEREES


# --------------------------------------------------------------------------- écritures d'indexation (story 2.3)
#
# Seules fonctions qui écrivent `indexation` (après l'import) et `passages`. Chaque écriture après la prise
# est conditionnée par la tentative courante et par `documents.etat = 'actif'` ; une transaction par appel.


async def prendre_indexation(pool: AsyncConnectionPool, document_id: uuid.UUID) -> int | None:
    """Prise conditionnelle `en_attente` -> `en_cours` ; renvoie la tentative, `None` si rien à faire.

    Lève `repository.PriseConcurrente` si une autre indexation est en cours (le Document reste `en_attente`).
    """
    async with pool.connection() as connexion:
        async with connexion.transaction():
            return await repository.prendre_indexation(connexion, document_id)


async def prochain_document_en_attente(pool: AsyncConnectionPool) -> uuid.UUID | None:
    async with pool.connection() as connexion:
        return await repository.plus_ancien_en_attente(connexion)


async def battre(pool: AsyncConnectionPool, document_id: uuid.UUID, tentative: int) -> bool:
    """Écrit `dernier_battement` ; faux si la tentative n'est plus la courante (ou Document non actif)."""
    async with pool.connection() as connexion:
        async with connexion.transaction():
            return await repository.battement(connexion, document_id, tentative)


async def enregistrer_nb_pages(
    pool: AsyncConnectionPool, document_id: uuid.UUID, tentative: int, nb_pages: int
) -> bool:
    async with pool.connection() as connexion:
        async with connexion.transaction():
            if not await repository.verrouiller(connexion, document_id, tentative):
                return False
            # Zéro ligne (tentative dépassée, autre statut, non `actif`) : l'appelant arrête la tâche.
            return await repository.enregistrer_nb_pages(connexion, document_id, tentative, nb_pages)


class _EcritureRefusee(Exception):
    """Une écriture conditionnelle a touché zéro ligne : la transaction doit être annulée."""


def _format_vecteur(vecteur: list[float]) -> str:
    return "[" + ",".join(repr(float(x)) for x in vecteur) + "]"


async def ecrire_passages(
    pool: AsyncConnectionPool,
    document_id: uuid.UUID,
    tentative: int,
    modele: str,
    dimension: int,
    passages: list[tuple],
    compter_page: bool = False,
    taille_image: int = 0,
) -> bool:
    """Les passages d'une page : tuples (page, texte, vecteur[, modalité `texte` | `visuel`, quarantaine]) ;
    verrou `FOR SHARE`, insertion puis, si `compter_page`, incrément de la progression, cumul de `taille_image`
    et, si un passage est en quarantaine, `contenu_suspect`, le tout dans UNE transaction (une page sans
    passage passe une liste vide).

    Faux, sans rien écrire, si le Document n'est plus `actif` ou si la tentative n'est plus la courante.
    """
    # NUL et substituts Unicode isolés sont refusés par Postgres : retirés aussi ici, par prudence.
    lot = [
        (
            p[0],
            decoupage.assainir(p[1]),
            _format_vecteur(p[2]),
            p[3] if len(p) > 3 else "texte",
            bool(p[4]) if len(p) > 4 else False,
        )
        for p in passages
    ]
    try:
        async with pool.connection() as connexion:
            async with connexion.transaction():
                if not await repository.verrouiller(connexion, document_id, tentative):
                    return False
                if lot:
                    await repository.inserer_passages(
                        connexion, document_id, tentative, modele, dimension, lot
                    )
                    if any(passage[4] for passage in lot):
                        await repository.marquer_contenu_suspect(connexion, document_id)
                if taille_image:
                    await repository.ajouter_taille_images(connexion, document_id, taille_image)
                if compter_page and not await repository.incrementer_pages_traitees(
                    connexion, document_id, tentative
                ):
                    raise _EcritureRefusee  # annule la transaction : ni passages ni progression
                return True
    except _EcritureRefusee:
        return False


async def terminer_indexation(
    pool: AsyncConnectionPool, document_id: uuid.UUID, tentative: int
) -> bool:
    """UNE transaction : `termine` + `fin_le`, puis suppression des passages des autres tentatives.

    Zéro ligne mise à jour (relance concurrente, suppression) : rien d'autre n'est écrit, renvoie faux.
    """
    async with pool.connection() as connexion:
        async with connexion.transaction():
            if not await repository.verrouiller(connexion, document_id, tentative):
                return False
            if not await repository.terminer_indexation(connexion, document_id, tentative):
                return False
            await repository.supprimer_passages_autres_tentatives(connexion, document_id, tentative)
            # Signalement recalculé d'après les passages de la tentative terminée (et d'elle seule).
            await repository.recalculer_contenu_suspect(connexion, document_id)
            return True


async def echouer_indexation(
    pool: AsyncConnectionPool, document_id: uuid.UUID, tentative: int, code: str
) -> bool:
    """UNE transaction : `echec` + code, puis suppression de TOUS les passages du Document."""
    async with pool.connection() as connexion:
        async with connexion.transaction():
            if not await repository.verrouiller(connexion, document_id, tentative):
                return False
            if not await repository.echouer_indexation(connexion, document_id, tentative, code):
                return False
            await repository.supprimer_tous_les_passages(connexion, document_id)
            await repository.recalculer_contenu_suspect(connexion, document_id)  # plus aucun passage : `false`
            return True


async def reprendre_indexations_perimees(
    pool: AsyncConnectionPool, secondes: float, tentatives_max: int
) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """`en_cours` au battement périmé -> `en_attente` (la tentative suivante repart de zéro), ou `echec`
    + `ERREUR_INTERNE` quand cette reprise serait la `tentatives_max`-ième consécutive (compteur
    `reprises`). Renvoie (reprises, abandonnées)."""
    async with pool.connection() as connexion:
        async with connexion.transaction():
            return await repository.reprendre_battements_perimes(connexion, secondes, tentatives_max)


async def relancer_indexation(pool: AsyncConnectionPool, document_id: uuid.UUID) -> dict:
    """Relance manuelle : transition conditionnelle unique `echec` ou `termine` -> `en_attente` (réindexation,
    story 2.7a), renvoie le Document. Depuis `termine`, les passages (et leurs décisions) restent en base
    jusqu'au `termine` de la nouvelle tentative.

    `404 DOCUMENT_INTROUVABLE` si le Document n'existe pas ou n'est pas `actif` ; `409
    INDEXATION_NON_RELANCABLE` s'il n'est ni en `echec` ni en `termine` (relance déjà prise, double clic,
    `en_attente`, `en_cours`), sans aucun effet. Deux relances simultanées : la seconde attend le verrou de ligne, relit le statut et obtient 409.
    """
    async with pool.connection() as connexion:
        async with connexion.transaction():
            relance = await repository.relancer_indexation(connexion, document_id)
            document = await repository.document_actif_par_id(connexion, document_id)
    if document is None:
        raise ErreurApplicative("DOCUMENT_INTROUVABLE", "Document introuvable.", 404)
    if not relance:
        raise ErreurApplicative(
            "INDEXATION_NON_RELANCABLE", "Cette indexation n'est pas relançable dans son état actuel.", 409
        )
    journal.info("indexation_relancee", extra={"document_id": str(document_id)})
    return document


# --------------------------------------------------------------------------- détail, modification, quarantaine (story 2.7a)
#
# Seules fonctions qui modifient les métadonnées d'un Document, renomment une Matière ou décident du sort d'un
# passage en quarantaine. Une transaction par appel ; aucune ne touche Storage, `indexation` ni les embeddings.


def _document_introuvable() -> ErreurApplicative:
    return ErreurApplicative("DOCUMENT_INTROUVABLE", "Document introuvable.", 404)


async def detail_document(connexion: AsyncConnection, document_id: uuid.UUID) -> dict:
    """Fiche complète ; `404 DOCUMENT_INTROUVABLE` si inconnu ou `suppression_en_cours`. Lecture seule."""
    document = await repository.document_detail(connexion, document_id)
    if document is None:
        raise _document_introuvable()
    return document


async def modifier_document(
    pool: AsyncConnectionPool, document_id: uuid.UUID, champs: ModificationDocument
) -> dict:
    """Met à jour nom, Matière (existante ou créée, idempotent), Catégorie, description d'un Document `actif`.

    Une transaction : verrou du Document (qui attend au plus la fin du lot d'indexation en cours : les
    métadonnées ne dépendent pas de la tentative), Matière, mise à jour, relecture de la fiche. Ne touche à
    aucun fichier, passage, embedding ni à l'indexation. `404` si inconnu ou non `actif` (rien d'écrit,
    pas même la Matière).
    """
    donnees = champs.model_dump(exclude_unset=True)
    async with pool.connection() as connexion:
        async with connexion.transaction():
            if not await repository.verrouiller_document_actif(connexion, document_id):
                raise _document_introuvable()
            valeurs = {c: donnees[c] for c in ("nom", "categorie", "description") if c in donnees}
            if "matiere" in donnees:
                matiere = await repository.obtenir_ou_creer_matiere(connexion, donnees["matiere"])
                valeurs["matiere_id"] = matiere["id"]
            await repository.modifier_document(connexion, document_id, valeurs)
            document = await repository.document_detail(connexion, document_id)
    journal.info("document_modifie", extra={"document_id": str(document_id), "champs": sorted(donnees)})
    return document


async def renommer_matiere(pool: AsyncConnectionPool, matiere_id: uuid.UUID, nom: str) -> dict:
    """Renomme la Matière (une seule ligne : tous ses Documents suivent). `404 MATIERE_INTROUVABLE`,
    `409 MATIERE_EXISTANTE` (autre Matière de même nom, casse et accents ignorés), sans écriture."""
    try:
        async with pool.connection() as connexion:
            async with connexion.transaction():
                matiere = await repository.renommer_matiere(connexion, matiere_id, nom)
    except repository.MatiereExistante:
        raise ErreurApplicative("MATIERE_EXISTANTE", "Matière existante.", 409) from None
    if matiere is None:
        raise ErreurApplicative("MATIERE_INTROUVABLE", "Matière introuvable.", 404)
    journal.info("matiere_renommee", extra={"matiere_id": str(matiere_id)})
    return matiere


async def passages_en_quarantaine(connexion: AsyncConnection, document_id: uuid.UUID) -> dict:
    """Passages en quarantaine de la tentative courante ; `404 DOCUMENT_INTROUVABLE` si inconnu ou non `actif`."""
    if await repository.document_detail(connexion, document_id) is None:
        raise _document_introuvable()
    return {"items": await repository.passages_en_quarantaine(connexion, document_id)}


def _passage_obsolete() -> ErreurApplicative:
    return ErreurApplicative("PASSAGE_OBSOLETE", "Ce passage n'est plus à traiter.", 409)


async def _decider_passage(
    pool: AsyncConnectionPool, document_id: uuid.UUID, passage_id: uuid.UUID, ecriture
) -> dict:
    """Décision sur un passage, UNE transaction : verrou du Document (sérialise avec l'indexation et une
    suppression), contrôles, écriture conditionnelle, recalcul de `contenu_suspect`, relecture de la fiche.

    `404 DOCUMENT_INTROUVABLE` (Document inconnu), `404 PASSAGE_INTROUVABLE` (passage inconnu ou d'un autre
    Document), `409 PASSAGE_OBSOLETE` (Document `suppression_en_cours`, tentative dépassée, passage déjà traité).
    """
    async with pool.connection() as connexion:
        async with connexion.transaction():
            situation = await repository.etat_document_et_tentative(connexion, document_id)
            if situation is None:
                raise _document_introuvable()
            etat_document, tentative = situation
            if etat_document != "actif":
                raise _passage_obsolete()
            if await repository.document_du_passage(connexion, passage_id) != document_id:
                raise ErreurApplicative("PASSAGE_INTROUVABLE", "Passage introuvable.", 404)
            # Zéro ligne : tentative obsolète (réindexation terminée entre-temps) ou déjà traité.
            if not await ecriture(connexion, document_id, passage_id, tentative):
                raise _passage_obsolete()
            await repository.recalculer_contenu_suspect(connexion, document_id)
            document = await repository.document_detail(connexion, document_id)
    return document


async def autoriser_passage(pool: AsyncConnectionPool, document_id: uuid.UUID, passage_id: uuid.UUID) -> dict:
    document = await _decider_passage(pool, document_id, passage_id, repository.autoriser_passage)
    journal.info("passage_autorise", extra={"document_id": str(document_id), "passage_id": str(passage_id)})
    return document


async def retirer_passage(pool: AsyncConnectionPool, document_id: uuid.UUID, passage_id: uuid.UUID) -> dict:
    document = await _decider_passage(pool, document_id, passage_id, repository.retirer_passage)
    journal.info("passage_retire", extra={"document_id": str(document_id), "passage_id": str(passage_id)})
    return document


async def existe_en_attente(pool: AsyncConnectionPool) -> bool:
    async with pool.connection() as connexion:
        return await repository.existe_en_attente(connexion)


async def version_vector(pool: AsyncConnectionPool) -> str | None:
    """Version installée de l'extension `vector` (journalisée au démarrage)."""
    async with pool.connection() as connexion:
        return await repository.version_vector(connexion)


# --------------------------------------------------------------------------- suppression (story 2.8)
#
# Séquence : transaction 1 (`suppression_en_cours`, verrou `FOR UPDATE`), transaction 2 (passages et
# `indexation`), puis, hors transaction et réessayable, arrêt de la tâche d'indexation du Document, purge du
# préfixe `documents/<id>/` de Storage et suppression de la ligne `documents`.

PASSES_PURGE_MAX = 5

AttendreArret = Callable[[uuid.UUID], Awaitable[bool]]


async def supprimer_donnees_du_document(connexion: AsyncConnection, document_id: uuid.UUID) -> None:
    """Transaction 2 : tout ce que la base garde du Document en dehors de sa ligne `documents`.

    UNE fonction qui partage l'unité de travail de l'appelant. Idempotente (rejouée par le balayage et par un
    nouveau `DELETE`). Citations (story 3.14) : `sessions.service.purger_citations_document` met `passage_id` et
    `document_id` des Sources du Document à NULL (nom et page figés conservés) DANS CETTE transaction, avec la même
    connexion : elles sont « document supprimé » dès sa validation, avant la purge Storage et la suppression de la ligne
    `documents` (l'`ON DELETE SET NULL` de 0013 seul arriverait trop tard). Une erreur annule toute la transaction.
    """
    # Import LOCAL : `sessions.service` importe `documents.service` ; aucun cycle d'imports à l'import des modules.
    from app.modules.sessions import service as sessions_service

    await sessions_service.purger_citations_document(document_id, connexion)
    await repository.supprimer_tous_les_passages(connexion, document_id)
    await repository.supprimer_indexation(connexion, document_id)  # libère aussi le créneau `en_cours`


async def _purger_donnees(pool: AsyncConnectionPool, document_id: uuid.UUID) -> None:
    async with pool.connection() as connexion:
        async with connexion.transaction():
            await supprimer_donnees_du_document(connexion, document_id)


async def poser_suppression(pool: AsyncConnectionPool, document_id: uuid.UUID) -> None:
    """Transactions 1 et 2 (`DELETE /api/v1/admin/documents/{id}`) ; idempotent.

    `404 DOCUMENT_INTROUVABLE` si le Document n'existe pas. Un Document déjà `suppression_en_cours` repasse
    simplement par la transaction 2 (rejouable) : le `DELETE` reprend là où la suppression s'était arrêtée.
    """
    async with pool.connection() as connexion:
        async with connexion.transaction():
            etat = await repository.verrouiller_pour_suppression(connexion, document_id)
            if etat is None:
                raise _document_introuvable()
            if etat == "actif":
                await repository.marquer_suppression_en_cours(connexion, document_id)
    await _purger_donnees(pool, document_id)
    journal.info("suppression_demandee", extra={"document_id": str(document_id)})


async def purger_prefixe(stockage: FileStorage, document_id: uuid.UUID) -> int:
    """Supprime l'original et toutes les images de pages (préfixe `documents/<id>/`) ; tolérant à l'absence.

    Les images orphelines d'une indexation échouée ou abandonnée sont emportées aussi. `lister` renvoie les
    objets directement sous un préfixe (pagination gérée par l'adaptateur) : on liste la racine du Document
    puis `pages/`, et on repasse tant qu'il reste des objets (passes bornées). Renvoie le nombre de
    suppressions demandées. Lève `ErreurStockage` au premier échec, ou si le préfixe n'est pas vide après la
    dernière passe (la ligne `documents` n'est alors pas supprimée : le balayage réessaie).
    """
    racine = f"documents/{document_id}"
    total = 0
    for _ in range(PASSES_PURGE_MAX):
        chemins = {chemin_original(document_id)}
        chemins.update(await stockage.lister(racine))
        chemins.update(await stockage.lister(f"{racine}/pages"))
        for chemin in sorted(chemins):
            await stockage.supprimer(chemin)
        total += len(chemins)
        if not (await stockage.lister(racine) or await stockage.lister(f"{racine}/pages")):
            return total
    raise ErreurStockage(f"Préfixe non vide après {PASSES_PURGE_MAX} passes")


async def achever_suppression(
    pool: AsyncConnectionPool,
    stockage: FileStorage,
    document_id: uuid.UUID,
    attendre_arret: AttendreArret | None = None,
) -> bool:
    """Après les transactions 1 et 2 : arrêt de la tâche d'indexation, purge Storage, suppression de la ligne.

    Ne lève jamais (hors annulation) : en cas d'échec le Document reste `suppression_en_cours`, l'erreur est
    journalisée sans donnée sensible et le balayage réessaie. Renvoie vrai si la ligne `documents` a disparu (ou n'existe plus), faux si elle existe encore.
    """
    contexte = {"document_id": str(document_id)}
    try:
        if attendre_arret is not None and not await attendre_arret(document_id):
            journal.warning("Tâche d'indexation non arrêtée à temps : purge reportée", extra=contexte)
            return False
        await purger_prefixe(stockage, document_id)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        journal.warning(
            "Purge Storage en échec, suppression reportée (%s)", type(exc).__name__, extra=contexte
        )
        return False
    try:
        async with pool.connection() as connexion:
            async with connexion.transaction():
                supprimee = await repository.supprimer_ligne_document(connexion, document_id)
                if not supprimee and await repository.document_existe(connexion, document_id):
                    supprimee = None  # la ligne existe encore, mais n'est plus `suppression_en_cours`
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        journal.warning(
            "Suppression de la ligne du document en échec (%s)", type(exc).__name__, extra=contexte
        )
        return False
    if supprimee is None:
        journal.warning("Ligne du document non supprimée (état inattendu)", extra=contexte)
        return False
    journal.info("document_supprime", extra=contexte)  # ligne supprimée, ou déjà absente
    return True


async def documents_en_suppression(pool: AsyncConnectionPool) -> list[uuid.UUID]:
    async with pool.connection() as connexion:
        return await repository.ids_en_suppression(connexion)


async def reprendre_suppression(
    pool: AsyncConnectionPool,
    stockage: FileStorage,
    document_id: uuid.UUID,
    attendre_arret: AttendreArret | None = None,
) -> bool:
    """Reprise (balayage, démarrage) : transaction 2 rejouée puis fin de la suppression."""
    await _purger_donnees(pool, document_id)
    return await achever_suppression(pool, stockage, document_id, attendre_arret)


# --------------------------------------------------------------------------- lecture d'Extraits (story 3.8)

TAILLE_EXTRAIT_MAX = 400


@dataclass(frozen=True)
class DemandeExtrait:
    """Intervalle `[debut, fin)` du texte d'un passage, tel que stocké dans `sources_citees`."""

    passage_id: uuid.UUID
    debut: int
    fin: int


@dataclass(frozen=True)
class ExtraitLu:
    """Résultat de `lire_extraits` pour un passage retrouvé : `texte` est `None` si l'intervalle ne désigne plus de
    texte ; `partiel` est vrai si l'Extrait est plus court que le passage ; `matiere` est le nom actuel de la Matière."""

    texte: str | None
    partiel: bool
    matiere: str


async def lire_extraits(connexion: AsyncConnection, demandes: Sequence[DemandeExtrait]) -> list[ExtraitLu | None]:
    """Extraits demandés, dans l'ordre des demandes ; `None` pour un passage introuvable (supprimé, Document non actif).

    Point d'entrée UNIQUE des autres modules pour lire le texte d'un passage (AR-3 : jamais le repository). Chaque
    Extrait est borné à 400 caractères quel que soit l'intervalle demandé. Aucun texte n'est journalisé."""
    trouves = await repository.lire_passages_pour_extrait(connexion, list({d.passage_id for d in demandes}))
    resultat: list[ExtraitLu | None] = []
    for demande in demandes:
        passage = trouves.get(demande.passage_id)
        if passage is None:
            resultat.append(None)
            continue
        texte = passage["texte"]
        debut = max(0, demande.debut)
        fin = min(demande.fin, len(texte), debut + TAILLE_EXTRAIT_MAX)
        extrait = texte[debut:fin] if fin > debut else None
        resultat.append(
            ExtraitLu(
                texte=extrait,
                partiel=extrait is not None and len(extrait) < len(texte),
                matiere=passage["matiere"],
            )
        )
    return resultat


# --------------------------------------------------------------------------- image de page et description (story 3.10)

TAILLE_DESCRIPTION_MAX = 400
TAILLE_IMAGE_MAX = 8 * 1024 * 1024  # octets : une page WebP (1 400 px) pèse quelques centaines de ko
TAILLE_IMAGE_REPONSE_MAX = 2 * 1024 * 1024  # octets : image jointe à une réponse (base64 : corps de requête borné)
SIGNATURE_WEBP = (b"RIFF", b"WEBP")  # octets 0-3 et 8-11


class PageNonJoignable(Exception):
    """Page refusée pour une réponse : passage en quarantaine sur la page, ou Document non actif."""


async def lire_image_pour_reponse(pool, stockage: FileStorage, document_id: uuid.UUID, page: int) -> bytes:
    """Octets de l'image d'une page à joindre à une réponse (vision au moment de la réponse). Refuse (`PageNonJoignable`) une
    page dont UN passage est en quarantaine (l'image montrerait ce contenu suspect, même si le passage `visuel` est sain) ou
    d'un Document non actif. Taille bornée à `TAILLE_IMAGE_REPONSE_MAX`. L'appelant ignore toute erreur (meilleur effort)."""
    async with pool.connection() as connexion:
        joignable = await repository.page_joignable(connexion, document_id, page)
    if not joignable:
        raise PageNonJoignable("Page non joignable")
    return await stockage.telecharger(f"documents/{document_id}/pages/{page}", TAILLE_IMAGE_REPONSE_MAX)


def image_introuvable() -> ErreurApplicative:
    """Corps unique pour toute image non servable : la cause n'est jamais révélée (AD-41, AR-19)."""
    return ErreurApplicative("IMAGE_INTROUVABLE", "Image introuvable.", 404)


@dataclass(frozen=True)
class PageCitee:
    """Rendu de page et description d'une page citée ; `description` est bornée à 400 caractères."""

    image_disponible: bool
    description: str | None


def _couper_description(texte: str) -> str | None:
    """`strip()` AVANT la coupe à 400 points de code, sans laisser une séquence ZWJ ou combinante coupée en deux (la
    coupe recule jusqu'à une frontière ; un graphème plus long que 400 points de code est coupé franchement)."""
    texte = texte.strip()
    coupe = min(len(texte), TAILLE_DESCRIPTION_MAX)
    if len(texte) > coupe:
        while coupe > 0 and (
            unicodedata.category(texte[coupe]).startswith("M")
            or texte[coupe] == "\u200d"
            or texte[coupe - 1] == "\u200d"
        ):
            coupe -= 1
        if coupe == 0:
            coupe = TAILLE_DESCRIPTION_MAX
    return texte[:coupe].rstrip() or None


async def documents_non_actifs(connexion: AsyncConnection, document_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
    """Parmi les Documents donnés, ceux qui sont absents ou en `suppression_en_cours` (story 3.14) : une Source qui les
    cite est lue « document supprimé » même si son `document_id` n'a pas encore été remis à NULL. Point d'entrée UNIQUE
    des autres modules (AR-3) ; une seule requête."""
    return await repository.documents_non_actifs(connexion, list(document_ids))


async def lire_pages_citees(
    connexion: AsyncConnection, pages: Sequence[tuple[uuid.UUID, int, uuid.UUID | None]]
) -> dict[tuple[uuid.UUID, int, uuid.UUID | None], PageCitee]:
    """Informations des triplets (document_id, page, passage_id cité ou None) demandés, UNE requête pour toutes les
    sources d'un message ou d'une Session (pas de N+1) ; un triplet absent du résultat (Document non actif, supprimé ou
    non indexé) n'a ni image ni description. `passage_id` n'est renseigné que pour une Source `visuel` : son passage est
    préféré pour la description. Point d'entrée UNIQUE des autres modules (AR-3). Le Storage n'est jamais lu ici."""
    triplets = sorted(set(pages), key=lambda c: (str(c[0]), c[1], str(c[2])))
    if not triplets:
        return {}
    lignes = await repository.lire_pages_citees(
        connexion, [c[0] for c in triplets], [c[1] for c in triplets], [c[2] for c in triplets]
    )
    return {
        (ligne["document_id"], ligne["page"], ligne["passage_id"]): PageCitee(
            bool(ligne["image_disponible"]), _couper_description(ligne["description"] or "")
        )
        for ligne in lignes
    }


async def lire_image_page(stockage: FileStorage, document_id: uuid.UUID, page: int) -> bytes:
    """Octets WebP de la page `page` du Document, lus par le port `FileStorage` sous `documents/<id>/pages/<n>`.

    L'appelant a DÉJÀ vérifié (une requête filtrée par propriétaire) que la page est une Source d'une réponse `ok` de la
    Session de l'appelant et que le Document est `actif` et indexé ; `page` vient de la ligne `sources_citees`, jamais de
    la requête. SEUL « objet absent » (ou contenu qui n'est pas un WebP) donne `404 IMAGE_INTROUVABLE` ; tout autre échec
    du Storage (refus 401/403, 5xx, réseau, délai, objet trop gros) donne `503 SERVICE_INDISPONIBLE`, journalisé sans
    donnée sensible. Aucune URL signée n'est jamais demandée."""
    try:
        contenu = await stockage.telecharger(f"documents/{document_id}/pages/{page}", TAILLE_IMAGE_MAX)
    except ObjetIntrouvable:
        raise image_introuvable() from None
    except ErreurStockage as exc:
        journal.warning("Lecture d'image de page impossible (%s)", type(exc).__name__)
        raise _stockage_indisponible() from None
    if contenu[:4] != SIGNATURE_WEBP[0] or contenu[8:12] != SIGNATURE_WEBP[1]:
        raise image_introuvable()
    return contenu


# --------------------------------------------------------------------------- lectures pour le pilotage (stories 6.4 et 6.5)
#
# Lecture seule, consommées par `admin.service` (qui n'importe jamais le repository). Aucune ne renvoie de contenu de cours.


async def compter_par_statut(connexion: AsyncConnection) -> dict[str, int]:
    """Documents `actif` (hors `suppression_en_cours`) par statut : `termine`, `en_cours`, `en_attente`, `echec` (0 si aucun).
    Chaque nombre égale celui de la liste `GET /admin/documents` filtrée par le même statut."""
    brut = await repository.compter_par_statut(connexion)
    return {statut: int(brut.get(statut, 0)) for statut in ("termine", "en_cours", "en_attente", "echec")}


async def lister_activite_recente(connexion: AsyncConnection, limite: int = 5) -> list[dict]:
    """Les `limite` derniers Documents (`{id, nom, statut, date}`) par date de dernière activité, hors suppression en cours."""
    return await repository.lister_activite_recente(connexion, limite)


async def lister_termines_avant(connexion: AsyncConnection, instant: datetime) -> list[dict]:
    """Documents `termine` et `actif` dont l'indexation s'est terminée avant `instant` : `{id, nom, matiere}`."""
    return await repository.lister_termines_avant(connexion, instant)


async def lire_noms_documents(connexion: AsyncConnection, document_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, dict]:
    """`{id: {nom, matiere}}` lus à l'affichage ; un Document supprimé ou en suppression est absent du résultat."""
    lignes = await repository.lire_noms_documents(connexion, list(set(document_ids)))
    return {ligne["id"]: {"nom": ligne["nom"], "matiere": ligne["matiere"]} for ligne in lignes}


async def lire_noms_matieres(connexion: AsyncConnection, matiere_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
    """`{id: nom courant}` des Matières (une Matière renommée apparaît sous son nom courant) ; une Matière inconnue est absente."""
    lignes = await repository.lire_noms_matieres(connexion, list(set(matiere_ids)))
    return {ligne["id"]: ligne["nom"] for ligne in lignes}
