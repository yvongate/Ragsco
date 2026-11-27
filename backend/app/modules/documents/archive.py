"""Reconnaissance bornée des archives ZIP déposées à la place d'un PDF (story 2.6).

Seul le répertoire central de l'archive est lu (noms et tailles annoncées) : aucune entrée n'est jamais
extraite, décompressée ni exécutée (pas de macro lue). Les bornes sont appliquées AVANT toute construction
de `zipfile.ZipFile` :

1. fin de répertoire (EOCD) ; si elle annonce du ZIP64 (valeurs saturées), le localisateur `PK\\x06\\x07` et
   l'EOCD64 `PK\\x06\\x06` donnent le vrai nombre d'entrées et la vraie taille du répertoire (ZIP64 annoncé
   mais illisible : refus) ;
2. taille du répertoire bornée (par le fichier et par `entrees_max` x 1 024 octets) et nombre annoncé borné ;
3. garde indépendante des compteurs annoncés : les en-têtes du répertoire sont parcourus (46 octets fixes
   plus les longueurs variables, sans construire d'objet) et comptés ; un compteur falsifié ne protège pas.

Seulement ensuite `zipfile` lit le répertoire (noms, tailles compressée et décompressée annoncées).

Résultat de `inspecter_archive` : `"docx"`, `"pptx"` ou `None` (autre archive, archive macro ou archive
illisible : refus sans `format_detecte`). Dépassement d'une borne : `ErreurApplicative` 422 `FICHIER_REFUSE`.
"""

import struct
import zipfile
from dataclasses import dataclass
from typing import BinaryIO

from app.core.errors import ErreurApplicative

SIGNATURE_ZIP = b"PK\x03\x04"
_SIGNATURE_EOCD = b"PK\x05\x06"
_SIGNATURE_LOCALISATEUR64 = b"PK\x06\x07"
_SIGNATURE_EOCD64 = b"PK\x06\x06"
_SIGNATURE_ENTREE = b"PK\x01\x02"
_TAILLE_EOCD = 22
_TAILLE_LOCALISATEUR64 = 20
_TAILLE_EOCD64 = 56
_COMMENTAIRE_MAX = 65535
_TAILLE_ENTREE_MIN = 46  # en-tête fixe d'une entrée du répertoire
_OCTETS_PAR_ENTREE_MAX = 1024  # nom, champ extra et commentaire d'une entrée légitime : très en dessous

NOM_DOCX = "word/document.xml"
NOM_PPTX = "ppt/presentation.xml"
EXTENSIONS_MACRO = frozenset({"docm", "dotm", "pptm", "potm", "ppsm", "xlsm", "xltm"})


@dataclass(frozen=True)
class BornesArchive:
    entrees_max: int = 5000
    ratio_max: int = 100
    taille_decompressee_max: int = 200 * 1024 * 1024


def _refus() -> ErreurApplicative:
    return ErreurApplicative("FICHIER_REFUSE", "Fichier refusé.", 422)


def _lire_repertoire_annonce(contenu: BinaryIO, taille: int) -> tuple[int, int, int] | None:
    """(entrées annoncées, taille du répertoire, début du répertoire) ; None sans fin de répertoire.

    Le début est calculé comme `zipfile` : position de l'EOCD (ou de l'EOCD64) moins la taille du répertoire.
    """
    fenetre = min(taille, _TAILLE_EOCD + _COMMENTAIRE_MAX + _TAILLE_LOCALISATEUR64 + _TAILLE_EOCD64)
    contenu.seek(taille - fenetre)
    fin = contenu.read(fenetre)
    base = taille - fenetre
    position = fin.rfind(_SIGNATURE_EOCD)
    if position < 0 or position + _TAILLE_EOCD > len(fin):
        return None
    _, _, _, _, entrees, taille_repertoire, decalage, _ = struct.unpack(
        "<4sHHHHLLH", fin[position : position + _TAILLE_EOCD]
    )
    fin_repertoire = base + position
    if entrees == 0xFFFF or 0xFFFFFFFF in (taille_repertoire, decalage):
        # ZIP64 annoncé : les vraies valeurs sont dans l'EOCD64, juste avant le localisateur.
        debut_localisateur = position - _TAILLE_LOCALISATEUR64
        debut_eocd64 = debut_localisateur - _TAILLE_EOCD64
        if debut_eocd64 < 0 or fin[debut_localisateur : debut_localisateur + 4] != _SIGNATURE_LOCALISATEUR64:
            raise _refus()  # ZIP64 annoncé mais bornes invérifiables
        if fin[debut_eocd64 : debut_eocd64 + 4] != _SIGNATURE_EOCD64:
            raise _refus()
        _, _, _, _, _, _, _, entrees, taille_repertoire, _ = struct.unpack(
            "<4sQHHLLQQQQ", fin[debut_eocd64 : debut_eocd64 + _TAILLE_EOCD64]
        )
        fin_repertoire = base + debut_eocd64
    return entrees, taille_repertoire, fin_repertoire - taille_repertoire


def _compter_entrees(repertoire: bytes, entrees_max: int) -> None:
    """Parcourt les en-têtes sans rien construire ; refus dès que le nombre réel dépasse la borne."""
    position, compte, fin = 0, 0, len(repertoire)
    while position + _TAILLE_ENTREE_MIN <= fin:
        if repertoire[position : position + 4] != _SIGNATURE_ENTREE:
            return  # répertoire corrompu : `zipfile` le refusera à son tour
        compte += 1
        if compte > entrees_max:
            raise _refus()
        nom, extra, commentaire = struct.unpack_from("<HHH", repertoire, position + 28)
        position += _TAILLE_ENTREE_MIN + nom + extra + commentaire


def _normaliser_nom(nom: str) -> str:
    """Nom de partie insensible à la casse, au séparateur `\\` et aux préfixes `./` et `/`."""
    nom = nom.replace("\\", "/").lower()
    while nom.startswith("./") or nom.startswith("/"):
        nom = nom[2:] if nom.startswith("./") else nom[1:]
    return nom


def inspecter_archive(
    contenu: BinaryIO, taille: int, extension: str, bornes: BornesArchive
) -> str | None:
    """Reconnaît un fichier Word ou PowerPoint par son répertoire d'archive, sans rien décompresser."""
    annonce = _lire_repertoire_annonce(contenu, taille)
    if annonce is None:
        return None  # signature ZIP mais pas d'archive lisible : autre format
    entrees, taille_repertoire, debut = annonce
    if (
        entrees > bornes.entrees_max
        or taille_repertoire > taille
        or debut < 0
        or taille_repertoire > bornes.entrees_max * _OCTETS_PAR_ENTREE_MAX
    ):
        raise _refus()
    contenu.seek(debut)
    _compter_entrees(contenu.read(taille_repertoire), bornes.entrees_max)

    contenu.seek(0)
    try:
        with zipfile.ZipFile(contenu) as archive:
            infos = archive.infolist()  # répertoire déjà lu : aucune entrée ouverte
    except (zipfile.BadZipFile, ValueError, OverflowError, NotImplementedError):
        return None
    if len(infos) > bornes.entrees_max:
        raise _refus()
    decompresse = sum(i.file_size for i in infos)
    compresse = sum(i.compress_size for i in infos)
    if decompresse > bornes.taille_decompressee_max or decompresse > bornes.ratio_max * max(
        compresse, 1
    ):
        raise _refus()

    noms = {_normaliser_nom(i.filename) for i in infos}
    if extension in EXTENSIONS_MACRO or any(n.rsplit("/", 1)[-1] == "vbaproject.bin" for n in noms):
        return None  # macros : refusé comme n'importe quelle autre archive, rien n'est lu
    if NOM_DOCX in noms and NOM_PPTX not in noms:
        return "docx"
    if NOM_PPTX in noms and NOM_DOCX not in noms:
        return "pptx"
    return None
