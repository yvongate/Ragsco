"""Schémas du module documents : champs du formulaire d'import et réponse."""

import re
import unicodedata
import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator, model_validator

Categorie = Literal["cours", "td", "tp", "examen", "ancien_sujet", "support_complementaire"]
StatutIndexation = Literal["en_attente", "en_cours", "termine", "echec"]

LONGUEUR_MAX_NOM = 200
LONGUEUR_MAX_MATIERE = 100
LONGUEUR_MAX_DESCRIPTION = 500


def _sans_caractere_de_controle(valeur: str, tolerer_sauts_de_ligne: bool = False) -> str:
    """Refuse NUL et les autres caractères de contrôle (Postgres refuse NUL ; journaux et affichage)."""
    for caractere in valeur:
        if tolerer_sauts_de_ligne and caractere in "\n\r\t":
            continue
        if unicodedata.category(caractere) == "Cc":
            raise ValueError("caractère de contrôle")
    return valeur


def normaliser_texte(valeur: str) -> str:
    """NFC, espaces de bord retirés, espaces internes compactés (import et recherche)."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", valeur)).strip()


class ChampsImport(BaseModel):
    """Champs texte du formulaire `multipart/form-data` (le fichier est traité à part)."""

    model_config = ConfigDict(extra="ignore")

    nom: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=LONGUEUR_MAX_NOM)]
    matiere: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=LONGUEUR_MAX_MATIERE)
    ]
    categorie: Categorie
    description: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=LONGUEUR_MAX_DESCRIPTION)]
        | None
    ) = None

    @field_validator("nom", "matiere", mode="before")
    @classmethod
    def _normaliser(cls, valeur):
        """NFC, espaces de bord retirés, espaces internes compactés (une seule Matière par libellé)."""
        if isinstance(valeur, str):
            return normaliser_texte(valeur)
        return valeur

    @field_validator("nom", "matiere")
    @classmethod
    def _texte_simple(cls, valeur: str) -> str:
        return _sans_caractere_de_controle(valeur)

    @field_validator("description")
    @classmethod
    def _description(cls, valeur: str | None) -> str | None:
        if not valeur:
            return None  # description facultative : vide = absente
        return _sans_caractere_de_controle(valeur, tolerer_sauts_de_ligne=True)


class Progression(BaseModel):
    """Avancement d'une indexation `en_cours` ; `pages_total` est nul tant que le PDF n'est pas lu."""

    pages_total: int | None
    pages_traitees: int


class DocumentReponse(BaseModel):
    id: uuid.UUID
    nom: str
    format: Literal["pdf"]
    taille_octets: int
    matiere: str
    categorie: Categorie
    description: str | None
    importe_le: datetime
    contenu_suspect: bool  # au moins un passage en quarantaine (story 2.5) ; la pastille est côté interface
    statut: StatutIndexation
    progression: Progression | None
    code_erreur: str | None


class DocumentListe(BaseModel):
    """Page de la liste des Documents ; `next_cursor` est nul à la dernière page."""

    items: list[DocumentReponse]
    next_cursor: str | None


class MatiereReponse(BaseModel):
    id: uuid.UUID
    nom: str
    nb_documents: int  # Documents actifs de la Matière (story 2.7a)


NomMatiere = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=LONGUEUR_MAX_MATIERE)
]


class RenommageMatiere(BaseModel):
    """Corps de `PATCH /admin/matieres/{id}` : le nouveau nom, rien d'autre."""

    model_config = ConfigDict(extra="forbid")

    nom: NomMatiere

    @field_validator("nom", mode="before")
    @classmethod
    def _normaliser(cls, valeur):
        return normaliser_texte(valeur) if isinstance(valeur, str) else valeur

    @field_validator("nom")
    @classmethod
    def _texte_simple(cls, valeur: str) -> str:
        return _sans_caractere_de_controle(valeur)


class ModificationDocument(BaseModel):
    """Corps de `PATCH /admin/documents/{id}` : un ou plusieurs champs modifiables parmi quatre.

    Tout autre champ (`hash_sha256`, `format`, `etat`, …) est refusé (`extra="forbid"`) ; `nom`, `matiere` et
    `categorie` n'acceptent pas `null` ; `description` nulle ou vide efface la description. `matiere` est un
    NOM : la Matière existante (casse et accents ignorés) ou créée, comme à l'import.
    """

    model_config = ConfigDict(extra="forbid")

    nom: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=LONGUEUR_MAX_NOM)] = (
        None  # type: ignore[assignment]  # absent = inchangé ; `null` explicite refusé
    )
    matiere: NomMatiere = None  # type: ignore[assignment]
    categorie: Categorie = None  # type: ignore[assignment]
    description: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=LONGUEUR_MAX_DESCRIPTION)] | None
    ) = None

    @field_validator("nom", "matiere", mode="before")
    @classmethod
    def _normaliser(cls, valeur):
        return normaliser_texte(valeur) if isinstance(valeur, str) else valeur

    @field_validator("nom", "matiere")
    @classmethod
    def _texte_simple(cls, valeur: str) -> str:
        return _sans_caractere_de_controle(valeur)

    @field_validator("description")
    @classmethod
    def _description(cls, valeur: str | None) -> str | None:
        if not valeur:
            return None
        return _sans_caractere_de_controle(valeur, tolerer_sauts_de_ligne=True)

    @model_validator(mode="after")
    def _au_moins_un_champ(self):
        if not self.model_fields_set:
            raise ValueError("aucun champ")
        return self


class DocumentDetail(DocumentReponse):
    """Fiche complète d'un Document (story 2.7a)."""

    nb_pages: int | None  # nul tant que le PDF n'a pas été lu
    matiere_id: uuid.UUID
    fin_le: datetime | None  # fin de la dernière indexation (réussie ou en échec)
    nb_passages_en_quarantaine: int  # passages de la tentative courante, en quarantaine


class PassageEnQuarantaine(BaseModel):
    id: uuid.UUID
    page: int
    section: str | None
    nature: Literal["texte", "visuel"]
    texte: str  # tronqué à 1 000 caractères
    tronque: bool


class PassagesEnQuarantaine(BaseModel):
    items: list[PassageEnQuarantaine]
