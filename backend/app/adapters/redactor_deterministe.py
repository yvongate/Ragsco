"""Adaptateur déterministe du port `Redactor` (story 3.11 ; la story 5.4 en étend la détection).

Avant toute détection le texte est normalisé : NFKC (arobase et chiffres pleine chasse, ligatures), espaces insécables et
autres espaces Unicode ramenés à l'espace, caractères de format (largeur nulle, marques bidirectionnelles) retirés.

Supprimés (chaque élément est remplacé par une espace, puis les blancs sont normalisés) :
- adresses e-mail, y compris obfusquées : `[at]`, `(at)`, `{at}`, `[dot]`, `(point)`, `jean at ecole point fr`, espaces autour de
  `@` et des points (`jean @ ecole . fr`) ; toute la partie locale est retirée (`a%b@x.fr`) ;
- IBAN (pays, clé, blocs, avec ou sans espaces), `BIC` / `SWIFT` suivis de leur code ;
- numéros : toute suite de chiffres séparés par au plus trois séparateurs parmi espace, point, tiret, barre oblique et
  parenthèses (téléphones français `06 12 34 56 78`, `06.12.34.56.78`, `06/12/34/56/78`, `+33 (0)6 …`, `0033 6 …`,
  internationaux `+44 20 7946 0958`, numéros de carte) dès 9 chiffres, 8 chiffres pour une suite d'un seul tenant ou
  précédée de `+` ou `00` ; une lettre collée (`tel0612345678`) n'empêche pas la détection.

Conservés (faux positifs évidents) : une suite de groupes de quatre chiffres tous compris entre 1000 et 2999 (années :
`2019 2020 2021`) ; une suite arithmétique d'au moins quatre termes de raison 10 au plus, sans zéro initial, séparés par de
simples espaces (`2 4 6 8 10 12 14`, `1 2 3 4 5 6 7 8 9`). Limite assumée : un numéro écrit comme une telle suite (`10 11 12 13
14`) n'est pas supprimé. Noms, prénoms et adresses postales ne sont pas rédigés (story 5.4).

Pure, sans entrée-sortie ; ne journalise rien.
"""

import re
import unicodedata

_FORMAT = re.compile("[​-‏‪-‮⁠-⁤﻿­]")
_ESPACES_UNICODE = re.compile(r"[^\S\n]+")  # tout blanc (insécable, fine, etc.) sauf le saut de ligne : ramené à l'espace
_BLANCS = re.compile(r"\s+")

# --- e-mail
_ARROBASE = re.compile(r"\s*[\[({]\s*(?:at|arobase)\s*[\])}]\s*", re.IGNORECASE)
_POINT = re.compile(r"\s*[\[({]\s*(?:dot|point)\s*[\])}]\s*", re.IGNORECASE)
_AUTOUR_ARROBASE = re.compile(r"\s*@\s*")
_EMAIL = re.compile(r"[^\s@<>()\[\]{}\",;:]+@[\w-]+(?:\s*\.\s*[\w-]+)+")
_EMAIL_EN_MOTS = re.compile(
    r"(?<![\w.])[\w.+\-]+\s+(?:at|arobase)\s+(?:[\w-]+(?:\s*\.\s*|\s+(?:point|dot)\s+))+[\w-]+", re.IGNORECASE
)

# --- IBAN, BIC
_IBAN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{2}\d{2}(?: ?[A-Za-z0-9]{4}){2,7}(?: ?[A-Za-z0-9]{1,3})?(?![A-Za-z0-9])")
_BIC = re.compile(r"\b(?:BIC|SWIFT)\b\s*[:=]?\s*[A-Za-z]{6}[A-Za-z0-9]{2}(?:[A-Za-z0-9]{3})?\b", re.IGNORECASE)

# --- numéros : chiffres séparés par au plus trois séparateurs (espace . - / parenthèses), `+` ou `(` initial facultatif
_NUMERO = re.compile(r"[+(]{0,2}\d(?:[ .\-/()]{0,3}\d)*\)?")
_SEPARATEURS = re.compile(r"[ .\-/()+]+")


def _arithmetique(jetons: list[str]) -> bool:
    valeurs = [int(j) for j in jetons]
    pas = valeurs[1] - valeurs[0]
    return 0 < abs(pas) <= 10 and all(b - a == pas for a, b in zip(valeurs, valeurs[1:], strict=False))


def _numero_a_supprimer(m: re.Match[str]) -> str:
    brut = m.group(0)
    jetons = [j for j in _SEPARATEURS.split(brut) if j]
    chiffres = sum(len(j) for j in jetons)
    avec_prefixe = brut.lstrip("(").startswith(("+", "00")) or brut.startswith("+")
    separe = len(jetons) > 1
    minimum = 8 if (not separe or avec_prefixe) else 9
    if chiffres < minimum:
        return brut
    if separe and all(len(j) == 4 and 1000 <= int(j) <= 2999 for j in jetons):
        return brut  # années
    if (
        separe
        and len(jetons) >= 4
        and all(len(j) <= 4 and not j.startswith("0") for j in jetons)
        and re.fullmatch(r"\d+(?: \d+)+", brut)  # simples espaces uniquement
        and _arithmetique(jetons)
    ):
        return brut  # suite arithmétique : de la mathématique, pas un numéro
    return " "


class RedactorDeterministe:
    def rediger(self, texte: str) -> str:
        propre = unicodedata.normalize("NFKC", texte)
        propre = _FORMAT.sub("", propre)
        propre = _ESPACES_UNICODE.sub(" ", propre)
        # e-mails (formes obfusquées ramenées à la forme usuelle, puis supprimées)
        propre = _ARROBASE.sub("@", propre)
        propre = _POINT.sub(".", propre)
        propre = _EMAIL_EN_MOTS.sub(" ", propre)
        propre = _AUTOUR_ARROBASE.sub("@", propre)
        propre = _EMAIL.sub(" ", propre)
        # IBAN, BIC puis numéros
        propre = _IBAN.sub(" ", propre)
        propre = _BIC.sub(" ", propre)
        propre = _NUMERO.sub(_numero_a_supprimer, propre)
        propre = propre.replace("@", " ")  # aucun arobase ne subsiste (pseudonyme, reste d'adresse)
        return _BLANCS.sub(" ", propre).strip()
