"""Génération de la documentation de l'API qui doit rester exacte (story 8.2) : `docs/api/erreurs.md` (entièrement) et les tableaux de champs
de `docs/api/sse.md` (blocs balisés ; le texte explicatif autour est écrit à la main).

Usage (depuis `backend/`) :
    python -m app.documentation_api --ecrire      réécrit `docs/api/erreurs.md` et les tableaux de `docs/api/sse.md`
    python -m app.documentation_api --verifier    échoue (code 1) si un de ces fichiers diffère de ce que produit le code

Sources de vérité : `core/errors.py` (`CODES_ERREUR`), `modules/chat/schemas.py` (modèles Pydantic des six événements) et les textes français
de `frontend/src/lib/messages/` (lus, jamais copiés à la main). `tests/test_documentation_api.py` exécute la vérification. Aucune dépendance
de production n'est ajoutée ; aucun secret ni adresse de production n'est lu.
"""

import json
import os
import re
import sys
from pathlib import Path

from pydantic import BaseModel

from app.core.errors import CODES_ERREUR
from app.modules.chat.schemas import EVENEMENTS

RACINE = Path(__file__).resolve().parents[1]
DOSSIER_DOCS = RACINE / "docs" / "api"
FICHIER_ERREURS = DOSSIER_DOCS / "erreurs.md"
FICHIER_SSE = DOSSIER_DOCS / "sse.md"
# Dossier des textes du frontend : variable d'environnement, point de montage Docker (docker-compose.yml) ou dépôt voisin.
POINT_DE_MONTAGE_MESSAGES = Path("/frontend-messages")
DEPOT_MESSAGES = RACINE.parent / "frontend" / "src" / "lib" / "messages"

DEBUT_TABLEAU = "<!-- DEBUT tableau-champs:{nom} (généré par `python -m app.documentation_api --ecrire`, ne pas modifier) -->"
FIN_TABLEAU = "<!-- FIN tableau-champs:{nom} -->"


# --------------------------------------------------------------------------- textes de lib/messages


def dossier_messages() -> Path:
    for candidat in (os.environ.get("RAGSCO_MESSAGES_DIR"), POINT_DE_MONTAGE_MESSAGES, DEPOT_MESSAGES):
        if candidat and Path(candidat).is_dir():
            return Path(candidat)
    raise FileNotFoundError("dossier frontend/src/lib/messages introuvable (montage Docker ou variable RAGSCO_MESSAGES_DIR)")


_ENTREE = re.compile(r'(?m)^[ \t]*"?([A-Z][A-Z0-9_]+)"?:\s*("(?:[^"\\\n]|\\.)*"|[A-Za-z_][\w.]*)')
_CONSTANTE = re.compile(r'(?m)^(?:export )?const ([A-Za-z_]\w*)\s*=\s*("(?:[^"\\\n]|\\.)*")')


def _litteral(brut: str) -> str:
    return json.loads(brut)


def _resoudre(valeur: str, fichier_texte: str, tous: dict[str, str]) -> str | None:
    if valeur.startswith('"'):
        return _litteral(valeur)
    constante = {m.group(1): m.group(2) for m in _CONSTANTE.finditer(fichier_texte)}.get(valeur)
    if constante is not None:
        return _litteral(constante)
    if "." in valeur:  # OBJET.propriete : `propriete: "..."` définie dans l'un des fichiers
        propriete = valeur.rsplit(".", 1)[1]
        for texte in tous.values():
            m = re.search(rf'(?m)^[ \t]*{re.escape(propriete)}:\s*("(?:[^"\\\n]|\\.)*")', texte)
            if m:
                return _litteral(m.group(1))
    return None


def textes_messages(dossier: Path | None = None) -> dict[str, tuple[str, str]]:
    """`{code: (fichier, texte)}` pour chaque code ayant un texte français dans `lib/messages/*.ts` (hors tests). Le premier fichier qui
    définit le code l'emporte (`erreurs.ts` d'abord, puis l'ordre alphabétique)."""
    dossier = dossier or dossier_messages()
    fichiers = sorted((f for f in dossier.glob("*.ts") if ".test." not in f.name), key=lambda f: (f.name != "erreurs.ts", f.name))
    tous = {f.name: f.read_text(encoding="utf-8") for f in fichiers}
    resultat: dict[str, tuple[str, str]] = {}
    for nom, texte in tous.items():
        for m in _ENTREE.finditer(texte):
            code = m.group(1)
            if code in resultat or code not in CODES_ERREUR:
                continue
            valeur = _resoudre(m.group(2), texte, tous)
            if valeur is not None:
                resultat[code] = (nom, valeur)
    return resultat


# --------------------------------------------------------------------------- erreurs.md


def _cellule(texte: str) -> str:
    return texte.replace("|", "\\|").replace("\n", " ")


def generer_erreurs(textes: dict[str, tuple[str, str]] | None = None) -> str:
    textes = textes if textes is not None else textes_messages()
    lignes = [
        "# Codes d'erreur de l'API",
        "",
        "<!-- Fichier GÉNÉRÉ par `python -m app.documentation_api --ecrire` depuis `app/core/errors.py` (`CODES_ERREUR`) et `frontend/src/lib/messages/`.",
        "     Ne pas le modifier à la main : `tests/test_documentation_api.py` échoue s'il diverge du code. -->",
        "",
        "Toute erreur HTTP de l'API est un objet JSON `{code, message, retry_after?, details?, request_id}` ; en cours de flux SSE, l'événement",
        "`erreur` porte `{type, code, retry_after?}` (voir [sse.md](sse.md)). Le champ `message` est une description technique courte : le client",
        "affiche toujours le texte français de `frontend/src/lib/messages/` indexé par `code` (colonne « Texte affiché »), jamais le `message` du serveur.",
        "Un code inconnu du client reçoit le texte de repli générique.",
        "",
        f"{len(CODES_ERREUR)} codes. Origines : `route` (réponse HTTP JSON), `événement erreur` (flux SSE), `champ code_erreur d'un Document`",
        "(échec d'indexation lu dans le détail d'un Document), `champ issue de l'événement fin` (aveu, pas une erreur), `interface` (code propre au client).",
        "",
        "| Code | Statut HTTP | Origine | Comportement attendu du client | Texte affiché (fichier de `lib/messages/`) |",
        "|------|-------------|---------|--------------------------------|--------------------------------------------|",
    ]
    for code in sorted(CODES_ERREUR):
        entree = CODES_ERREUR[code]
        statuts = ", ".join(str(s) for s in entree.statuts) if entree.statuts else "-"
        fichier, texte = textes.get(code, ("", ""))
        affiche = f"« {_cellule(texte)} » (`{fichier}`)" if fichier else "**aucun**"
        lignes.append(f"| `{code}` | {statuts} | {_cellule(entree.origine)} | {_cellule(entree.client)} | {affiche} |")
    lignes += [
        "",
        "## Lecture de la table",
        "",
        "- `REQUETE_INVALIDE` couvre aussi `409` (envoi dont le `client_message_id` est déjà pris en charge) et `400` (en production, requête sans adresse du proxy de confiance) ;",
        "  le corps d'erreur ne renvoie jamais les valeurs reçues.",
        "- `ERREUR_HTTP` est le code de repli du cadre applicatif pour un statut HTTP non listé ici.",
        "- `RATE_LIMITED` et `SERVICE_INDISPONIBLE` portent `retry_after` (secondes) et l'en-tête `Retry-After`.",
        "- Un compte supprimé n'a plus de code propre : son jeton donne `CONNEXION_EXPIREE`, et un flux en cours se termine par `SESSION_SUPPRIMEE`.",
        "",
    ]
    return "\n".join(lignes)


# --------------------------------------------------------------------------- sse.md : tableaux de champs


def _type_json(propriete: dict, schema: dict) -> str:
    if "$ref" in propriete:
        return f"`{propriete['$ref'].rsplit('/', 1)[1]}`"
    if "enum" in propriete:
        return " ou ".join(f"`{v}`" for v in propriete["enum"])
    if "anyOf" in propriete:
        parts = [_type_json(p, schema) for p in propriete["anyOf"] if p.get("type") != "null"]
        nullable = any(p.get("type") == "null" for p in propriete["anyOf"])
        return " ou ".join(parts) + (" ou `null`" if nullable else "")
    type_ = propriete.get("type")
    if type_ == "array":
        return f"liste de {_type_json(propriete['items'], schema)}"
    if propriete.get("format") == "uuid":
        return "UUID"
    return {"string": "texte", "integer": "entier", "boolean": "booléen"}.get(type_, str(type_))


def tableau_champs(modele: type[BaseModel]) -> str:
    schema = modele.model_json_schema(ref_template="#/$defs/{model}")
    obligatoires = set(schema.get("required", []))
    lignes = ["| Champ | Type | Obligatoire |", "|-------|------|-------------|"]
    for nom, propriete in schema["properties"].items():
        lignes.append(f"| `{nom}` | {_type_json(propriete, schema)} | {'oui' if nom in obligatoires else 'non (omis si absent)'} |")
    return "\n".join(lignes)


def bloc(nom: str, modele: type[BaseModel]) -> str:
    return f"{DEBUT_TABLEAU.format(nom=nom)}\n{tableau_champs(modele)}\n{FIN_TABLEAU.format(nom=nom)}"


def regenerer_sse(texte: str) -> str:
    """Remplace le contenu de chaque bloc balisé par le tableau produit depuis le modèle Pydantic (le reste du document est inchangé)."""
    for nom, modele in EVENEMENTS.items():
        motif = re.compile(re.escape(DEBUT_TABLEAU.format(nom=nom)) + r".*?" + re.escape(FIN_TABLEAU.format(nom=nom)), re.S)
        if not motif.search(texte):
            raise ValueError(f"bloc tableau-champs:{nom} absent de sse.md")
        texte = motif.sub(lambda _m, n=nom, m=modele: bloc(n, m), texte, count=1)
    return texte


def champs_documentes(texte: str) -> dict[str, list[str]]:
    """`{evenement: [champs]}` lus dans les tableaux balisés de `sse.md` (test de conformité aux modèles)."""
    resultat: dict[str, list[str]] = {}
    for nom in EVENEMENTS:
        m = re.search(re.escape(DEBUT_TABLEAU.format(nom=nom)) + r"\n(.*?)\n" + re.escape(FIN_TABLEAU.format(nom=nom)), texte, re.S)
        resultat[nom] = re.findall(r"(?m)^\| `([a-z_]+)` \|", m.group(1)) if m else []
    return resultat


# --------------------------------------------------------------------------- commande


def contenus_attendus() -> dict[Path, str]:
    return {FICHIER_ERREURS: generer_erreurs(), FICHIER_SSE: regenerer_sse(FICHIER_SSE.read_text(encoding="utf-8"))}


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    attendus = contenus_attendus()
    if "--verifier" in args:
        perimes = [f.name for f, texte in attendus.items() if not f.exists() or f.read_bytes() != texte.encode("utf-8")]
        if perimes:
            print(f"{', '.join(perimes)} : documentation périmée, relancez `python -m app.documentation_api --ecrire`.", file=sys.stderr)
            return 1
        print("docs/api/erreurs.md et docs/api/sse.md sont à jour.")
        return 0
    if "--ecrire" not in args:
        print("Usage : python -m app.documentation_api --ecrire | --verifier", file=sys.stderr)
        return 2
    for fichier, texte in attendus.items():
        fichier.parent.mkdir(parents=True, exist_ok=True)
        fichier.write_bytes(texte.encode("utf-8"))  # octets : fin de ligne `\n`, jamais convertie
        print(f"{fichier.relative_to(RACINE)} écrit")
    return 0


if __name__ == "__main__":
    sys.exit(main())
