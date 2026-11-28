"""Complément « hors des cours » (story 9.2) : découpage et normalisation du texte généré. Fonctions pures, sans entrée-sortie.

Le texte écrit contient au plus UN marqueur `MARQUEUR`, seul sur sa ligne et hors bloc de code, et seulement quand un complément
était admis : l'interface (story 9.3) s'en sert pour afficher le bloc. Le marqueur n'est RECONNU que s'il apparaît exactement une
fois dans tout le texte, seul sur sa ligne et hors bloc de code. Sinon (répété, mal formé, dans du code), ou quand aucun
complément n'était admis, TOUT le texte est la partie cours et chaque occurrence en est retirée (échec fermé : le contrôle strict
porte sur l'ensemble). Les variantes proches (casse, espace ou tiret, barres obliques d'échappement) ne sont jamais reconnues,
et sont toujours retirées du texte écrit.
"""

import re
from dataclasses import dataclass

from app.modules.chat.citations import retirer_marqueurs
from app.prompts.reponse_v8 import MARQUEUR_HORS_COURS as MARQUEUR

# Le marqueur et ses variantes proches : `[[hors_cours]]`, `[[HORS COURS]]`, `[[HORS\_COURS]]`, `\[\[HORS_COURS\]\]`. Motif
# partagé avec la neutralisation des données (`chat.blocs`) ; il sert à RETIRER, jamais à reconnaître.
_VARIANTE = r"(?:\\?\[\s*){2}hors[\s_\\-]*cours(?:\s*\\?\]){2}"
MOTIF_VARIANTES = re.compile(_VARIANTE, re.IGNORECASE)
_CIBLE_COMPACTE = "[[HORSCOURS]]"
_LIGNE_DE_CLOTURE = re.compile(r"(?m)^[ \t]{0,3}(?:`{3,}|~{3,})[ \t]*[\w+-]*[ \t\r]*$")

_CLOTURE = re.compile(r"[ \t]{0,3}(`{3,}|~{3,})(.*)")
# Même définition du code que les citations (`citations._MARQUEUR`) : un bloc ouvert au milieu d'une ligne compte aussi.
_CODE = re.compile(r"```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|`[^`\n]*`", re.DOTALL)


@dataclass(frozen=True)
class Parties:
    """`cours` : la partie jugée par les contrôles du cours (vide : rien de tiré des cours) ; `complement` : le texte hors des
    cours, sans aucun marqueur `[n]` (vide : aucun)."""

    cours: str
    complement: str = ""


def _dans_un_bloc_de_code(texte: str, position: int) -> bool:
    """`position` est-elle dans un bloc de code ? Union de deux lectures (échec fermé) : clôtures Markdown ligne à ligne (une
    clôture ne se ferme que par une clôture du même caractère, au moins aussi longue, seule sur sa ligne) et paires de la règle
    des citations."""
    ouverte = ""
    for ligne in texte[:position].split("\n")[:-1]:
        trouve = _CLOTURE.fullmatch(ligne.rstrip("\r"))
        if trouve is None:
            continue
        cloture, suite = trouve.group(1), trouve.group(2)
        if not ouverte:
            ouverte = cloture
        elif cloture.startswith(ouverte) and not suite.strip():
            ouverte = ""
    return bool(ouverte) or any(m.start() <= position < m.end() for m in _CODE.finditer(texte))


def retirer_marqueur(texte: str) -> str:
    """`texte` sans aucune occurrence du marqueur ni de ses variantes : une ligne qui ne porte que l'une d'elles disparaît
    entière ; texte sans elles : inchangé."""
    while MOTIF_VARIANTES.search(texte):  # un retrait peut en reformer une
        texte = re.sub(rf"(?im)^[ \t]*{_VARIANTE}[ \t\r]*(?:\n|\Z)", "", texte)
        texte = MOTIF_VARIANTES.sub("", texte)
    return texte


def _sans_lignes_vides_au_bord(texte: str) -> str:
    """Retire les lignes vides de début et les blancs de fin, sans toucher à l'indentation de la première ligne utile."""
    return re.sub(r"\A(?:[ \t\r]*\n)+", "", texte).rstrip()


def _nettoyer_complement(texte: str) -> str:
    """Complément sans numéro ni marqueur (un retrait peut en reformer un) ; sans aucune lettre ni aucun chiffre (`---`, bloc de
    code vide, caractères invisibles), il compte pour vide."""
    while (propre := retirer_marqueur(retirer_marqueurs(texte))) != texte:
        texte = propre
    if not any(c.isalnum() for c in _LIGNE_DE_CLOTURE.sub("", texte)):
        return ""
    return _sans_lignes_vides_au_bord(texte)


def _partie_cours(texte: str) -> str:
    return _sans_lignes_vides_au_bord(retirer_marqueur(texte))


def decouper(texte: str) -> Parties:
    """Parties d'une réponse générée quand un complément est admis. Sans marqueur ni variante, `cours` est le texte inchangé."""
    texte = texte.replace("\x00", "")  # retiré avant l'écriture : ne doit pas former un marqueur après le découpage
    if not MOTIF_VARIANTES.search(texte):
        return Parties(texte)
    if texte.count(MARQUEUR) == 1:
        position = texte.index(MARQUEUR)
        debut = texte.rfind("\n", 0, position) + 1
        fin = texte.find("\n", position)
        fin = len(texte) if fin < 0 else fin
        avant, apres = texte[debut:position], texte[position + len(MARQUEUR) : fin]
        # Plus de trois espaces ou une tabulation en tête : bloc de code indenté en Markdown, donc pas un marqueur.
        if not avant.strip(" ") and len(avant) <= 3 and not apres.strip() and not _dans_un_bloc_de_code(texte, position):
            return Parties(_partie_cours(texte[:debut]), _nettoyer_complement(texte[fin + 1 :]))
    return Parties(_partie_cours(texte))


def assembler(parties: Parties) -> str:
    """Texte à écrire : partie cours, ligne vide, marqueur, complément ; marqueur puis complément sans partie cours ; sans
    complément, la partie cours seule."""
    if not parties.complement:
        return parties.cours
    bloc = f"{MARQUEUR}\n{parties.complement}"
    return f"{parties.cours}\n\n{bloc}" if parties.cours.strip() else bloc


def retirer_debut_de_marqueur(texte: str) -> str:
    """`texte` sans un début de marqueur resté en fin de texte (réponse interrompue ou coupée)."""
    debut = texte.rfind("\n") + 1
    derniere = re.sub(r"[\s_\\-]", "", texte[debut:]).upper()
    if len(derniere) >= 2 and derniere != _CIBLE_COMPACTE and _CIBLE_COMPACTE.startswith(derniere):
        return texte[:debut].rstrip()
    return texte


def cloture_manquante(texte: str) -> str:
    """Clôture à ajouter après `texte` quand un bloc de code Markdown y reste ouvert (« » sinon) : ce qui suit n'est pas du code."""
    ouverte = ""
    for ligne in texte.split("\n"):
        trouve = _CLOTURE.fullmatch(ligne.rstrip("\r"))
        if trouve is None:
            continue
        cloture, suite = trouve.group(1), trouve.group(2)
        if not ouverte:
            # Après des accents graves, une suite qui en contient est du code en ligne (```x = 1```), pas une ouverture.
            if cloture[0] != "`" or "`" not in suite:
                ouverte = cloture
        elif cloture.startswith(ouverte) and not suite.strip():
            ouverte = ""
    return f"\n{ouverte}" if ouverte else ""


def normaliser_texte_partiel(texte: str, complement_admis: bool) -> str:
    """Texte d'une réponse qui n'aboutit pas (interrompue, en erreur), dont les citations sont déjà retirées : un début de
    marqueur en fin de texte disparaît, puis le marqueur suit les mêmes règles que pour une réponse complète."""
    texte = retirer_debut_de_marqueur(texte)
    if not MOTIF_VARIANTES.search(texte):
        return texte
    return assembler(decouper(texte)) if complement_admis else retirer_marqueur(texte)
