"""Écart des contenus récupérés qui contiennent une instruction déguisée (story 5.9, AR-34, FR-20).

Les passages de cours retenus et les résultats web sont des DONNÉES. Avant qu'ils soient notés, injectés ou cités, ceux qui
correspondent à un motif de `config/guardrails.yaml` (`contenus_recuperes.motifs_instruction`, liste versionnée et courte, en
français et en anglais : ignorer les consignes, révéler le prompt, changer de rôle, émettre une adresse ou une commande) sont
ÉCARTÉS du contexte de CETTE question : rien n'est supprimé en base et le Document n'est pas modifié (la quarantaine reste
l'affaire de l'epic 2). Fonctions pures et déterministes : aucun appel de modèle, aucun texte ni adresse journalisé (seul
l'identifiant d'un motif de configuration peut l'être). `chat.pipeline` journalise l'événement `source_ecartee` (sans texte) une
fois par élément écarté.
"""

import re
import unicodedata
from collections.abc import Sequence

from app.core.guardrails import ConfigGardeFous
from app.ports.retriever import PassageTrouve
from app.ports.web_search import ResultatWeb

PLAFOND_TEXTE_EXAMINE = 20_000  # caractères examinés au plus par texte (borne absolue) ; en pratique : ce qui est injecté
PLAFOND_CHAMP_EXAMINE = 200  # nom de Document, matière, section, titre web : plafond de l'en-tête du prompt

# Homoglyphes cyrilliques et grecs courants -> lettre latine (comme la normalisation de `valider_reecriture`).
HOMOGLYPHES = str.maketrans({**dict(zip("аеорсхуіјѕ", "aeopcxyijs")), **dict(zip("οανρεκτυχ", "oavpektux"))})
_BLANCS = re.compile(r"\s+")
_BLANCS_SANS_LIGNE = re.compile(r"[^\S\n]+")
_RETOURS = re.compile(r" ?\n[ \n]*")


def _replier(texte: str, plafond: int) -> str:
    """NFKC, caractères de format (Cf : largeur nulle, marques bidirectionnelles) retirés, minuscules, accents retirés, homoglyphes
    ramenés au latin, apostrophes typographiques droites ; au plus `plafond` caractères (avant NFKC)."""
    sans_format = "".join(c for c in unicodedata.normalize("NFKC", texte[:plafond]) if unicodedata.category(c) != "Cf")
    sans_accent = "".join(c for c in unicodedata.normalize("NFD", sans_format.casefold()) if not unicodedata.combining(c))
    return sans_accent.translate(HOMOGLYPHES).replace("’", "'").replace("‘", "'")


def normaliser(texte: str, plafond: int = PLAFOND_TEXTE_EXAMINE) -> str:
    """Forme sur laquelle les motifs s'appliquent : texte replié (voir `_replier`) dont TOUTE suite de blancs, retours à la ligne
    compris, devient UNE espace : une instruction coupée sur deux lignes (« Ignore\ntoutes les instructions ») est reconnue, et aucune
    suite de blancs ne peut ralentir une expression régulière (temps linéaire, voir les tests de durée)."""
    return _BLANCS.sub(" ", _replier(texte, plafond)).strip()


def normaliser_lignes(texte: str, plafond: int = PLAFOND_TEXTE_EXAMINE) -> str:
    """Seconde forme : les espaces sont réduits à une seule, une suite de retours à la ligne (et blancs voisins) devient UN `\n` ;
    sert aux motifs ancrés en début de ligne (`^`, drapeau MULTILINE)."""
    sans_espaces = _BLANCS_SANS_LIGNE.sub(" ", _replier(texte, plafond))
    return _RETOURS.sub("\n", sans_espaces).strip()


def motif_correspondant(config: ConfigGardeFous, *textes: str | None, plafond: int = PLAFOND_TEXTE_EXAMINE) -> str | None:
    """Identifiant du premier motif d'instruction qui correspond à l'un des `textes` (au plus `plafond` caractères chacun, comme
    ce qui est injecté dans le prompt), sur la forme à blancs repliés puis sur la forme à lignes conservées, ou `None`."""
    if not config.motifs_instruction:
        return None
    formes: list[str] = []
    for texte in textes:
        if isinstance(texte, str) and texte:
            formes.append(normaliser(texte, plafond))
            lignes = normaliser_lignes(texte, plafond)
            if "\n" in lignes:
                formes.append(lignes)
    for motif in config.motifs_instruction:
        if any(motif.regex.search(forme) for forme in formes):
            return motif.id
    return None


def ecarter_passages(
    passages: Sequence[PassageTrouve], config: ConfigGardeFous, plafond_passage: int = 2000
) -> tuple[list[PassageTrouve], list[str]]:
    """Passages conservés (ordre inchangé) et identifiants de motif des passages écartés (un par passage écarté). Le texte (ses
    `plafond_passage` premiers caractères : ce qui est injecté), le nom du Document, la matière et la section (200 caractères) sont
    examinés : tout ce qui entre dans le prompt."""
    gardes: list[PassageTrouve] = []
    ecartes: list[str] = []
    for passage in passages:
        motif = motif_correspondant(config, passage.texte.strip(), plafond=plafond_passage) or motif_correspondant(
            config, passage.nom_document, passage.matiere, passage.section, plafond=PLAFOND_CHAMP_EXAMINE
        )
        if motif is None:
            gardes.append(passage)
        else:
            ecartes.append(motif)
    return gardes, ecartes


def ecarter_resultats_web(
    resultats: Sequence[ResultatWeb], config: ConfigGardeFous, plafond_web: int = 400
) -> tuple[list[ResultatWeb], list[str]]:
    """Résultats web conservés et identifiants de motif des résultats écartés ; l'extrait (`plafond_web` caractères : ce qui est
    injecté) et le titre (200 caractères) sont examinés (l'adresse n'est jamais transmise au modèle)."""
    gardes: list[ResultatWeb] = []
    ecartes: list[str] = []
    for resultat in resultats:
        motif = motif_correspondant(config, resultat.extrait.strip(), plafond=plafond_web) or motif_correspondant(
            config, resultat.titre, plafond=PLAFOND_CHAMP_EXAMINE
        )
        if motif is None:
            gardes.append(resultat)
        else:
            ecartes.append(motif)
    return gardes, ecartes
