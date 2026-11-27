"""Réception en flux d'un formulaire `multipart/form-data` avec un fichier borné.

Le corps n'est jamais chargé en mémoire : le fichier est écrit au fil de la lecture dans un fichier
temporaire anonyme (supprimé à la fermeture, dans tous les cas), son SHA-256 est calculé au fil de la
lecture et la lecture s'arrête dès que la taille maximale est dépassée. Les champs texte sont bornés.

Le contrôle de `Content-Length` laisse une marge pour l'enveloppe multipart (frontières, champs) : le
contrôle exact porte sur les octets du fichier lus (25 Mo accepté, 25 Mo + 1 refusé).
"""

import hashlib
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import BinaryIO

from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import MultipartParser, parse_options_header
from starlette.requests import ClientDisconnect, Request

from app.core.errors import ErreurApplicative

MARGE_ENVELOPPE_OCTETS = 64 * 1024
TAILLE_MAX_CHAMP_OCTETS = 8 * 1024
MAX_PARTIES = 10
TAILLE_SIGNATURE = 1024
TAILLE_MAX_EN_TETES_PARTIE = 4096
NOM_CHAMP_FICHIER = "fichier"


def trop_volumineux() -> ErreurApplicative:
    return ErreurApplicative("FICHIER_TROP_VOLUMINEUX", "Fichier trop volumineux.", 413)


def requete_invalide() -> ErreurApplicative:
    return ErreurApplicative("REQUETE_INVALIDE", "Requête invalide.", 422)


@dataclass
class FichierRecu:
    nom_origine: str
    taille: int
    sha256: str
    debut: bytes  # les 1 024 premiers octets (recherche de la signature)
    contenu: BinaryIO  # fichier temporaire, positionné en fin d'écriture


@dataclass
class Formulaire:
    champs: dict[str, str] = field(default_factory=dict)
    fichier: FichierRecu | None = None


def nettoyer_nom_fichier(brut: str) -> str:
    """Nom de base sans chemin ni caractère de contrôle, limité à 255 caractères (base seulement)."""
    nom = brut.replace("\\", "/").rsplit("/", 1)[-1]
    nom = "".join(c for c in nom if c.isprintable()).strip()
    return nom[:255]


class _Collecteur:
    """Rappels du parseur multipart. Les erreurs sont notées puis levées par `recevoir` (pas ici)."""

    def __init__(self, limite: int) -> None:
        self.limite = limite
        self.formulaire = Formulaire()
        self.depasse = False
        self.invalide = False
        self.termine = False
        self._contenu: BinaryIO = tempfile.TemporaryFile()
        self._hash = hashlib.sha256()
        self._debut = bytearray()
        self._taille = 0
        self._nb_parties = 0
        self._en_tetes: dict[bytes, bytes] = {}
        self._champ_en_cours = b""
        self._valeur_en_cours = b""
        # Partie courante : "champ", "fichier" ou "ignoree".
        self._type = "ignoree"
        self._nom_champ = ""
        self._nom_fichier = ""
        self._tampon_champ = bytearray()

    def fermer(self) -> None:
        self._contenu.close()

    # -- rappels du parseur
    def on_part_begin(self) -> None:
        self._nb_parties += 1
        if self._nb_parties > MAX_PARTIES:
            self.invalide = True
        self._en_tetes = {}
        self._type = "ignoree"
        self._tampon_champ = bytearray()

    def on_header_field(self, data: bytes, debut: int, fin: int) -> None:
        self._champ_en_cours += data[debut:fin]

    def on_header_value(self, data: bytes, debut: int, fin: int) -> None:
        self._valeur_en_cours += data[debut:fin]

    def on_header_end(self) -> None:
        self._en_tetes[self._champ_en_cours.lower()] = self._valeur_en_cours
        self._champ_en_cours = b""
        self._valeur_en_cours = b""

    def on_headers_finished(self) -> None:
        disposition = self._en_tetes.get(b"content-disposition", b"")
        _, options = parse_options_header(disposition)
        nom = options.get(b"name", b"").decode("utf-8", "replace")
        self._nom_champ = nom
        if b"filename" in options:
            self._nom_fichier = nettoyer_nom_fichier(options[b"filename"].decode("utf-8", "replace"))
            if nom != NOM_CHAMP_FICHIER or self.formulaire.fichier is not None or self._taille:
                self.invalide = True  # fichier inattendu ou en double
                self._type = "ignoree"
            elif not self._nom_fichier:
                self._type = "ignoree"  # aucun fichier choisi : traité comme absent
            else:
                self._type = "fichier"
        elif nom == NOM_CHAMP_FICHIER or not nom or nom in self.formulaire.champs:
            self.invalide = True  # `fichier` sans nom de fichier, champ sans nom ou répété
            self._type = "ignoree"
        else:
            self._type = "champ"

    def on_part_data(self, data: bytes, debut: int, fin: int) -> None:
        if self.depasse or self.invalide:
            return
        morceau = data[debut:fin]
        if self._type == "fichier":
            self._taille += len(morceau)
            if self._taille > self.limite:
                self.depasse = True  # arrêt : plus rien n'est écrit
                return
            self._hash.update(morceau)
            if len(self._debut) < TAILLE_SIGNATURE:
                self._debut += morceau[: TAILLE_SIGNATURE - len(self._debut)]
            self._contenu.write(morceau)
        elif self._type == "champ":
            self._tampon_champ += morceau
            if len(self._tampon_champ) > TAILLE_MAX_CHAMP_OCTETS:
                self.invalide = True

    def on_part_end(self) -> None:
        if self._type == "champ":
            try:
                self.formulaire.champs[self._nom_champ] = self._tampon_champ.decode("utf-8")
            except UnicodeDecodeError:
                self.invalide = True
        elif self._type == "fichier":
            self._contenu.flush()
            self.formulaire.fichier = FichierRecu(
                self._nom_fichier,
                self._taille,
                self._hash.hexdigest(),
                bytes(self._debut),
                self._contenu,
            )
        self._type = "ignoree"

    def on_end(self) -> None:
        self.termine = True


def _boundary(request: Request) -> bytes:
    type_contenu, options = parse_options_header(request.headers.get("content-type", ""))
    boundary = options.get(b"boundary")
    if type_contenu != b"multipart/form-data" or not boundary:
        raise requete_invalide()
    return boundary


@asynccontextmanager
async def recevoir(request: Request, limite: int) -> AsyncIterator[Formulaire]:
    """Lit le formulaire en flux ; le fichier temporaire est fermé (donc supprimé) à la sortie.

    413 `FICHIER_TROP_VOLUMINEUX` dès que `Content-Length` (marge comprise) ou le fichier réellement lu
    dépasse `limite` ; 422 `REQUETE_INVALIDE` pour un formulaire mal formé.
    """
    boundary = _boundary(request)
    annonce = request.headers.get("content-length")
    if annonce is not None:
        if not (annonce.isascii() and annonce.isdigit()):  # « ² » est isdigit() mais pas un nombre
            raise requete_invalide()
        if int(annonce) > limite + MARGE_ENVELOPPE_OCTETS:
            raise trop_volumineux()  # sans lire le flux

    collecteur = _Collecteur(limite)
    try:
        parseur = MultipartParser(
            boundary,
            {
                "on_part_begin": collecteur.on_part_begin,
                "on_header_field": collecteur.on_header_field,
                "on_header_value": collecteur.on_header_value,
                "on_header_end": collecteur.on_header_end,
                "on_headers_finished": collecteur.on_headers_finished,
                "on_part_data": collecteur.on_part_data,
                "on_part_end": collecteur.on_part_end,
                "on_end": collecteur.on_end,
            },
            max_header_count=8,
            max_header_size=TAILLE_MAX_EN_TETES_PARTIE,
        )
        total = 0  # tous les octets du corps, parties ignorées comprises (flux sans Content-Length)
        try:
            async for bloc in request.stream():
                total += len(bloc)
                if total > limite + MARGE_ENVELOPPE_OCTETS:
                    raise trop_volumineux()
                parseur.write(bloc)
                if collecteur.depasse:
                    raise trop_volumineux()  # arrêt dès le dépassement
                if collecteur.invalide:
                    raise requete_invalide()
            parseur.finalize()
        except (MultipartParseError, ClientDisconnect):
            raise requete_invalide() from None  # corps mal formé ou client parti : arrêt propre
        if collecteur.invalide or not collecteur.termine:
            raise requete_invalide()
        yield collecteur.formulaire
    finally:
        collecteur.fermer()
