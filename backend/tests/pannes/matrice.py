"""Matrice des pannes de fournisseurs (story 7.10) : chargement de `matrice.yaml`, lecture de la table AD-39 du document d'architecture et tableau Markdown de `backend/tests/README.md`.

`python -m tests.pannes.matrice` affiche le tableau ; `python -m tests.pannes.matrice --ecrire` le réécrit dans `tests/README.md` entre les repères
`<!-- matrice-pannes:debut -->` et `<!-- matrice-pannes:fin -->` (le test de couverture échoue si le README diverge de `matrice.yaml`).
"""

import re
import sys
from pathlib import Path

import yaml

DOSSIER = Path(__file__).resolve().parent
FICHIER_MATRICE = DOSSIER / "matrice.yaml"
FICHIER_README = DOSSIER.parent / "README.md"
DEBUT, FIN = "<!-- matrice-pannes:debut -->", "<!-- matrice-pannes:fin -->"
ARCHITECTURE = Path("_bmad-output/planning-artifacts/architecture/architecture-ragsco-2026-11-11/ARCHITECTURE-SPINE.md")
MESSAGES = ("aucun", "erreur", "interrompue", "retiree", "ok", "en_generation")
ACTIONS = ("renvoyer", "aucune")
CONSERVE = ("compositeur", "session", "texte_recu", "fichier")
CHAMPS = ("id", "ad39", "mode", "delai_s", "code", "message", "conserve", "action", "tests")


def charger_matrice(chemin: Path = FICHIER_MATRICE) -> dict:
    return yaml.safe_load(chemin.read_text(encoding="utf-8"))


def normaliser(cellule: str) -> str:
    """Compare deux cellules sans tenir compte des accents graves de code et des blancs."""
    return " ".join(str(cellule).replace("`", "").split())


def chemin_architecture() -> Path | None:
    """Document d'architecture : à la racine du dépôt, ou monté sur `/ARCHITECTURE-SPINE.md` dans le conteneur de test (docker-compose.yml)."""
    for candidat in (DOSSIER.parents[2] / ARCHITECTURE, Path("/ARCHITECTURE-SPINE.md")):
        if candidat.is_file():
            return candidat
    return None


def lire_table_ad39(texte: str) -> list[dict]:
    """Lignes de la table de la décision AD-39 : dépendance, délai, comportement dégradé, code."""
    debut = texte.index("### AD-39")
    fin = texte.index("### AD-40")
    lignes = []
    for ligne in texte[debut:fin].splitlines():
        if ligne.startswith("|") and not ligne.startswith("| ---") and not ligne.startswith("| Dépendance"):
            cellules = [c.strip() for c in ligne.strip().strip("|").split(" | ")]
            lignes.append(dict(zip(("dependance", "delai", "comportement", "code"), cellules, strict=True)))
    return lignes


def ecarts_ad39(matrice: dict, architecture: list[dict]) -> list[str]:
    """Écarts entre la table du document d'architecture et la section `ad39` de la matrice (liste vide : identiques)."""
    ecarts = []
    transcrites = {normaliser(m["dependance"]): m for m in matrice["ad39"]}
    for ligne in architecture:
        m = transcrites.pop(normaliser(ligne["dependance"]), None)
        if m is None:
            ecarts.append(f"ligne AD-39 absente de la matrice : {ligne['dependance']}")
            continue
        for champ in ("delai", "comportement", "code"):
            if normaliser(m[champ]) != normaliser(ligne[champ]):
                ecarts.append(f"{ligne['dependance']} : `{champ}` diffère entre le document et la matrice")
    ecarts += [f"ligne de la matrice absente du document AD-39 : {m['dependance']}" for m in transcrites.values()]
    return ecarts


def tableau_markdown(matrice: dict) -> str:
    dependances = {m["cle"]: m["dependance"] for m in matrice["ad39"]}
    lignes = [
        "| Identifiant | Dépendance (AD-39) | Mode de panne | Délai | Code | Message | Conservé | Action | Test |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for ligne in matrice["lignes"]:
        tests = "`tests/pannes/`" if ligne["tests"] == "nouveau" else ", ".join(f"`{t.split('/')[-1]}`" for t in ligne["tests"])
        lignes.append(
            f"| `{ligne['id']}` | {normaliser(dependances[ligne['ad39']])} | {ligne['mode']} | {ligne['delai_s']} s | {ligne['code']} | {ligne['message']} | {ligne['conserve']} | {ligne['action']} | {tests} |"
        )
    return "\n".join(lignes)


def bloc_readme(texte: str) -> str | None:
    """Texte entre les repères du README (sans eux), ou `None` si les repères manquent."""
    m = re.search(re.escape(DEBUT) + r"\n(.*?)\n?" + re.escape(FIN), texte, re.S)
    return None if m is None else m.group(1)


def main(arguments: list[str]) -> int:
    tableau = tableau_markdown(charger_matrice())
    if "--ecrire" not in arguments:
        print(tableau)
        return 0
    contenu = FICHIER_README.read_text(encoding="utf-8")
    if bloc_readme(contenu) is None:
        print(f"Repères {DEBUT} ... {FIN} absents de {FICHIER_README.name}", file=sys.stderr)
        return 2
    nouveau = re.sub(re.escape(DEBUT) + r"\n.*?\n?" + re.escape(FIN), lambda _: f"{DEBUT}\n{tableau}\n{FIN}", contenu, flags=re.S)
    FICHIER_README.write_bytes(nouveau.encode("utf-8"))
    print(f"Tableau de la matrice écrit dans {FICHIER_README.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
