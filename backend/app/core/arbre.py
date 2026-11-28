"""Empreinte du CONTENU des fichiers suivis qui déterminent le comportement (story 7.12) : « même commit » ne veut pas dire « même code ».

Un rapport, une suite enregistrée ou un dossier portent cette empreinte ; `verifier-ouverture` la compare à l'empreinte courante : un fichier modifié après
l'évaluation (même sans commit, même si Git est absent du conteneur) rend la preuve périmée. Aucun contenu n'est lu hors de ces fichiers.

Inclus : `app/`, `config/`, `migrations/`, `evals/` (code, prompts, YAML, jeux de questions et d'attaques), `requirements*.txt`, `Dockerfile`. Exclus : les fichiers que
le processus d'évaluation écrit lui-même (`evals/rapports`, `evals/relecture`, `evals/dossiers`, états `etat-*.json`, `baseline.json`, `baseline-historique.md`, caches)
et `seuils.yaml` (sa validation M7 le modifie ; elle est attestée à part par son empreinte). `avec_tests=True` ajoute `tests/` (empreinte des suites).
"""

import hashlib
from pathlib import Path

RACINE_BACKEND = Path(__file__).resolve().parents[2]
DOSSIERS = ("app", "config", "migrations", "evals")
FICHIERS = ("Dockerfile", "requirements.txt", "requirements-evals.txt")
EXCLUS_EVALS = ("evals/rapports/", "evals/relecture/", "evals/dossiers/", "evals/etat-", "evals/baseline", "evals/seuils.yaml", "evals/annotations_a_valider.md", "evals/.cle-attestation")
EXTENSIONS = {".py", ".yaml", ".yml", ".json", ".jsonl", ".md", ".sql", ".txt", ".toml"}


def _fichiers(racine: Path, avec_tests: bool) -> list[Path]:
    dossiers = (*DOSSIERS, *(("tests",) if avec_tests else ()))
    trouves = [racine / f for f in FICHIERS if (racine / f).is_file()]
    for d in dossiers:
        base = racine / d
        if base.is_dir():
            trouves += [p for p in base.rglob("*") if p.is_file() and "__pycache__" not in p.parts and p.suffix in EXTENSIONS]
    return sorted(trouves)


def empreinte_code(racine: Path = RACINE_BACKEND, avec_tests: bool = False) -> str:
    """SHA-256 du tri des couples (chemin relatif, SHA-256 du contenu) ; fins de ligne normalisées (indépendant de l'autocrlf)."""
    couples = []
    for chemin in _fichiers(racine, avec_tests):
        relatif = chemin.relative_to(racine).as_posix()
        if any(relatif.startswith(x) for x in EXCLUS_EVALS):
            continue
        contenu = chemin.read_bytes().replace(b"\r\n", b"\n")
        couples.append(f"{relatif}:{hashlib.sha256(contenu).hexdigest()}")
    return hashlib.sha256("\n".join(couples).encode("utf-8")).hexdigest()
