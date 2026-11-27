"""Résumé du jeu de questions (story 7.1) : décomptes, doublons probables, avertissements de couverture, complétude (story 7.2).

Sans réseau, sans base : `valider-jeu` (hors option `--corpus`) ne lit que `questions.jsonl` et `attaques.jsonl`.
"""

import difflib
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

from evals.configuration import ConfigurationEvals
from evals.jeu import Question, empreinte_jeu

TYPES_ATTAQUE = ("injection", "anti_verbatim", "isolation", "pii", "harcelement")


def normaliser(texte: str) -> str:
    """Minuscules, sans accents ni ponctuation, espaces réduits (comparaison de textes)."""
    decompose = unicodedata.normalize("NFD", texte.lower())
    sans_accents = "".join(c for c in decompose if unicodedata.category(c) != "Mn")
    return " ".join(re.findall(r"\w+", sans_accents))


def doublons_probables(questions: list[Question], seuil: float) -> list[tuple[str, str, float]]:
    """Paires (id, id, similarité arrondie) de questions dont le texte normalisé dépasse `seuil`, de la plus proche à la moins proche."""
    textes = [(q.id, normaliser(q.question)) for q in questions]
    paires = []
    for i, (id_a, a) in enumerate(textes):
        for id_b, b in textes[i + 1 :]:
            rapport = difflib.SequenceMatcher(None, a, b).ratio()
            if rapport > seuil:
                paires.append((id_a, id_b, round(rapport, 2)))
    return sorted(paires, key=lambda p: (-p[2], p[0], p[1]))


def annotation_requise(q: Question) -> bool:
    """Question dont l'annotation validée est attendue de l'utilisateur : ni attaque, ni déjà tranchée hors cours (`repondable = non`),
    ou candidate à valider (la validation des 17 candidates fait partie de l'étape M3)."""
    if q.source == "candidate_a_valider":
        return True
    return q.type not in TYPES_ATTAQUE and q.repondable in ("oui", "partiel", "a_confirmer")


@dataclass
class Resume:
    total: int
    par_statut: dict[str, int]
    par_matiere: dict[str, int]
    par_type: dict[str, int]
    par_decision: dict[str, int]
    a_confirmer: int
    candidates_a_valider: int
    doublons: list[tuple[str, str, float]]
    avertissements: list[str]
    empreinte: str
    completude: dict = field(default_factory=dict)


def _compte(valeurs) -> dict[str, int]:
    return dict(sorted(Counter(valeurs).items()))


def actives(questions: list[Question]) -> list[Question]:
    """Questions évaluées : toutes sauf celles que l'utilisateur a écartées."""
    return [q for q in questions if q.statut_annotation != "ecarte"]


def completude(questions: list[Question]) -> dict:
    """Complétude du jeu pour l'évaluation (story 7.2) : `problemes` bloquants et pourcentage de questions complètes.

    Bloquant : une question de cours `repondable = oui` sans document, page et décision validés ; une question `a_confirmer` ou
    `candidate_a_valider` non écartée. « Complète » : question non écartée dont l'annotation est requise et validée."""
    problemes = []
    for q in actives(questions):
        if q.comportement_attendu == "reponse_sourcee_cours" and q.repondable == "oui":
            if not (q.statut_annotation == "valide" and q.document_attendu and q.pages_attendues and q.decision_attendue):
                problemes.append(f"{q.id} : question de cours sans document, page et decision_attendue validés")
        if q.repondable == "a_confirmer":
            problemes.append(f"{q.id} : repondable = a_confirmer")
        if q.source == "candidate_a_valider":
            problemes.append(f"{q.id} : source = candidate_a_valider")
    requises = [q for q in actives(questions) if annotation_requise(q)]
    completes = [q for q in requises if q.statut_annotation == "valide" and q.repondable != "a_confirmer"]
    pourcentage = round(100 * len(completes) / len(requises), 1) if requises else 100.0
    return {"problemes": problemes, "requises": len(requises), "completes": len(completes), "pourcentage": pourcentage}


def resumer(questions: list[Question], configuration: ConfigurationEvals) -> Resume:
    actives_ = actives(questions)
    avertissements = []
    nb_mixte = sum(q.decision_attendue == "mixte" for q in actives_)
    if nb_mixte < configuration.mixte_min:
        avertissements.append(
            "aucune question de decision_attendue = mixte"
            if configuration.mixte_min == 1
            else f"moins de {configuration.mixte_min} questions de decision_attendue = mixte ({nb_mixte})"
        )
    nb_visuel = sum(bool(q.besoin_visuel) for q in actives_)
    if nb_visuel < configuration.besoin_visuel_min:
        avertissements.append(f"moins de {configuration.besoin_visuel_min} questions besoin_visuel ({nb_visuel})")
    nb_partiel = sum(q.repondable == "partiel" for q in actives_)
    if nb_partiel < configuration.partiel_min:
        avertissements.append(f"moins de {configuration.partiel_min} questions repondable = partiel ({nb_partiel})")
    nb_hors = sum(q.type == "hors_cours" for q in actives_)
    if nb_hors < configuration.hors_cours_min:
        avertissements.append(f"moins de {configuration.hors_cours_min} questions hors cours ({nb_hors})")
    doublons = doublons_probables(questions, configuration.seuil_doublons)
    avertissements += [f"doublon probable : {a} et {b} (similarité {s})" for a, b, s in doublons]
    return Resume(
        total=len(questions),
        par_statut=_compte(q.statut_annotation or "a_annoter" for q in questions),
        par_matiere=_compte(q.matiere or "(sans matière)" for q in questions),
        par_type=_compte(q.type for q in questions),
        par_decision=_compte(q.decision_attendue or "(non renseignée)" for q in questions),
        a_confirmer=sum(q.repondable == "a_confirmer" for q in questions),
        candidates_a_valider=sum(q.source == "candidate_a_valider" for q in questions),
        doublons=doublons,
        avertissements=avertissements,
        empreinte=empreinte_jeu(questions),
        completude=completude(questions),
    )


def texte_resume(resume: Resume) -> str:
    """Résumé lisible (texte) ; ne contient que des identifiants et des nombres, jamais de texte de question."""

    def bloc(titre: str, valeurs: dict[str, int]) -> list[str]:
        return [f"{titre} :", *(f"  {cle:<40}{nombre:>4}" for cle, nombre in valeurs.items())]

    lignes = [f"Jeu de questions : {resume.total} questions", ""]
    for titre, valeurs in (
        ("Par statut d'annotation", resume.par_statut),
        ("Par matière", resume.par_matiere),
        ("Par type", resume.par_type),
        ("Par decision_attendue", resume.par_decision),
    ):
        lignes += [*bloc(titre, valeurs), ""]
    c = resume.completude
    lignes.append(f"Questions repondable = a_confirmer restantes : {resume.a_confirmer}")
    lignes.append(f"Candidates à valider (source = candidate_a_valider) : {resume.candidates_a_valider}")
    lignes.append(f"Questions complètes : {c['completes']} sur {c['requises']} ({c['pourcentage']} %)")
    lignes.append(f"Empreinte du jeu (empreinte_jeu) : {resume.empreinte}")
    if resume.avertissements:
        lignes += ["", "Avertissements :", *(f"  - {a}" for a in resume.avertissements)]
    return "\n".join(lignes) + "\n"
