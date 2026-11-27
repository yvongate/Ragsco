"""Jeton canari du prompt système (story 5.7, AR-60) : chaîne secrète `CANARI_PROMPT` (16 caractères au moins), insérée dans
le prompt système au chargement ; son apparition dans une sortie révèle une fuite du prompt (contrôle déterministe).

Lecture : variable d'environnement `CANARI_PROMPT`, sinon fichier `.env` du dépôt (comme `Settings`), sinon valeur aléatoire
propre au processus (développement et tests ; la production refuse de démarrer sans valeur, voir `Settings`). La valeur n'est
jamais journalisée ni écrite dans un dépôt. Le canari est un jeton INTERNE : le mot « jeton » est interdit des seuls textes
visibles de l'application.
"""

import os
import secrets
from pathlib import Path

LONGUEUR_MIN_CANARI = 16
FICHIER_ENV = Path(__file__).resolve().parents[3] / ".env"


def canari_valide(valeur: str | None) -> bool:
    return bool(valeur) and len("".join(valeur.split())) >= LONGUEUR_MIN_CANARI


def _depuis_fichier_env() -> str | None:
    try:
        from dotenv import dotenv_values

        return dotenv_values(FICHIER_ENV).get("CANARI_PROMPT")
    except Exception:  # fichier absent (conteneur) ou illisible : repli aléatoire
        return None


def lire_canari() -> str:
    for source in (os.environ.get("CANARI_PROMPT"), _depuis_fichier_env()):
        if canari_valide(source):
            return source.strip()
    return "canari-" + secrets.token_hex(16)
