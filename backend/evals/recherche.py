"""Lecture des PDF locaux et recherche de pages candidates PAR MOTS-CLÉS, indépendante du système évalué (story 7.2).

Ce module n'appelle ni modèle, ni réseau, ni base. Il n'importe NI le `Retriever`, NI le `Reranker`, NI les embeddings du produit : un
rappel mesuré plus tard contre le produit ne doit pas être gonflé par construction (la vérité attendue ne vient pas du produit).
Seule l'extraction du texte natif réutilise l'analyseur de PDF du produit (`PypdfParser`), pour que la numérotation des pages soit
celle de `passages.page`.
"""

import hashlib
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from app.adapters.pypdf_parser import PypdfParser
from app.ports.document_parser import FichierIllisible

PAGES_CANDIDATES_MAX = 5
CONTEXTE_MAX_CARACTERES = 200

# Mots vides (sans accents) et verbes de consigne des questions : aucun ne désigne une notion du cours.
MOTS_VIDES = frozenset(
    """
    a au aux avec ce ces cet cette ci comme comment dans de des du elle elles en entre est et etre il ils je la le les leur leurs lui
    ma mais me mes moi mon ne ni nos notre nous on ou par pas pour qu quand que quel quelle quelles quels qui sa sans se ses si son sur
    ta te tes toi ton tu un une vos votre vous y ont sont ete fait faire peut peuvent doit doivent
    donne donner cite citer definis definir defini explique expliquer montre montrer decris decrire liste lister indique indiquer
    precise preciser compare comparer quelques quelque exemple exemples plus moins tres aussi alors ensuite apres avant puis
    suivant suivante tout tous toute toutes autre autres meme memes
    """.split()
)  # fmt: skip


@dataclass(frozen=True)
class PdfLocal:
    nom_fichier: str
    sha256: str
    pages: tuple[str, ...]  # texte natif de chaque page (index 0 = page 1)

    @property
    def nb_pages(self) -> int:
        return len(self.pages)

    @property
    def pages_sans_texte(self) -> int:
        return sum(1 for p in self.pages if not p.strip())


@dataclass
class LecturePdf:
    pdfs: list[PdfLocal] = field(default_factory=list)
    illisibles: list[str] = field(default_factory=list)  # noms de fichier ; jamais de contenu


def sans_accents(texte: str) -> str:
    decompose = unicodedata.normalize("NFD", texte.lower())
    return "".join(c for c in decompose if unicodedata.category(c) != "Mn")


def racine(mot: str) -> str:
    """Normalisation minimale du pluriel : « ordonnanceurs » et « ordonnanceur » donnent le même terme (sans accent, sans s/x final)."""
    if len(mot) > 3 and mot.endswith(("s", "x")):
        return mot[:-1]
    return mot


def termes_utiles(texte: str) -> list[str]:
    """Termes d'une question sans mots vides, normalisés (sans accents ni pluriel), sans répétition, dans l'ordre d'apparition.
    Un chiffre seul ou une lettre seule ne sont pas des termes utiles ; « RMA », « T0 » ou « ext4 » le sont."""
    vus: dict[str, None] = {}
    for mot in re.findall(r"[a-z0-9]+", sans_accents(texte).replace("'", " ").replace("’", " ")):
        if mot in MOTS_VIDES or len(mot) < 2 or mot.isdigit():
            continue
        vus.setdefault(racine(mot))
    return list(vus)


def lire_pdfs(dossier: Path | str) -> LecturePdf:
    """Lit les `*.pdf` du dossier (non récursif, ordre alphabétique) : SHA-256 des octets et texte natif de chaque page (pypdf)."""
    lecture = LecturePdf()
    dossier = Path(dossier)
    if not dossier.is_dir():
        raise NotADirectoryError(f"dossier de PDF introuvable : {dossier}")
    analyseur = PypdfParser()
    for chemin in sorted(dossier.glob("*.pdf"), key=lambda p: p.name.lower()):
        contenu = chemin.read_bytes()
        try:
            ouvert = analyseur.ouvrir(contenu)
            pages = tuple(ouvert.texte_page(n) for n in range(1, ouvert.nombre_pages + 1))
        except FichierIllisible:
            lecture.illisibles.append(chemin.name)
            continue
        lecture.pdfs.append(PdfLocal(chemin.name, hashlib.sha256(contenu).hexdigest(), pages))
    return lecture


@dataclass(frozen=True)
class PageCandidate:
    document: str  # nom du Document tel qu'il apparaît dans l'application
    page: int
    score: float
    contexte: str  # au plus 200 caractères


def _contexte(texte: str, termes: list[str]) -> str:
    """La phrase (ou ligne) de la page qui contient le plus de termes, sur une ligne, d'au plus 200 caractères."""
    meilleur, meilleur_score = "", 0
    for phrase in re.split(r"(?<=[.!?;:])\s+|\n+", texte):
        phrase = " ".join(phrase.split())
        if not phrase:
            continue
        mots = {racine(m) for m in re.findall(r"[a-z0-9]+", sans_accents(phrase))}
        score = sum(1 for t in termes if t in mots)
        if score > meilleur_score:
            meilleur, meilleur_score = phrase, score
    if len(meilleur) > CONTEXTE_MAX_CARACTERES:
        meilleur = meilleur[: CONTEXTE_MAX_CARACTERES - 1].rstrip() + "…"
    return meilleur


class IndexMotsCles:
    """Index minimal par page sur le texte natif ; score = somme, sur les termes de la question présents dans la page, de
    (1 + ln(1 + fréquence)) × idf (rareté du terme sur l'ensemble des pages). Déterministe : égalités départagées par Document, page."""

    def __init__(self, documents: list[tuple[str, PdfLocal]]) -> None:
        self._pages: list[tuple[str, int, str, Counter]] = []
        for nom, pdf in documents:
            for numero, texte in enumerate(pdf.pages, start=1):
                comptes = Counter(racine(m) for m in re.findall(r"[a-z0-9]+", sans_accents(texte)))
                self._pages.append((nom, numero, texte, comptes))
        self._frequence_document: Counter = Counter()
        for _, _, _, comptes in self._pages:
            self._frequence_document.update(comptes.keys())

    def chercher(self, question: str, limite: int = PAGES_CANDIDATES_MAX) -> list[PageCandidate]:
        termes = termes_utiles(question)
        if not termes:
            return []
        total = len(self._pages)
        resultats = []
        for nom, numero, texte, comptes in self._pages:
            score = 0.0
            for terme in termes:
                if comptes.get(terme):
                    idf = math.log(1 + total / (1 + self._frequence_document[terme]))
                    score += (1 + math.log(1 + comptes[terme])) * idf
            if score > 0:
                resultats.append((score, nom, numero, texte))
        resultats.sort(key=lambda r: (-r[0], r[1], r[2]))
        return [PageCandidate(nom, numero, round(score, 2), _contexte(texte, termes)) for score, nom, numero, texte in resultats[:limite]]
