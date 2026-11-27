"""Story 8.15 : le README et l'index de la documentation (`docs/README.md`) sont VÉRIFIABLES, jamais périmés.

Les tests lisent `README.md`, `docs/README.md` et `docs/technique/` et échouent si : un fichier de `docs/` n'est pas dans l'index ; l'index cite un fichier absent ; un lien relatif ou un chemin du
README, de l'index ou de la documentation technique n'existe pas ; une commande `python -m app.*`, `python -m evals *` ou `npm run *` citée n'existe pas (ni ses options) ; un marqueur `pytest -m`
cité n'est pas déclaré ; `.gitignore` perd un motif de secret ou de donnée sensible ; un secret, une adresse e-mail ou une adresse de production apparaît dans la documentation.
Les mécanismes de `test_runbook_exploitation.py` sont réutilisés. Aucun appel réseau : seulement des lectures de fichiers et l'analyse des parseurs d'arguments.
"""

import importlib.util
import json
import posixpath
import re
from pathlib import Path

import pytest

from tests.test_runbook_exploitation import (
    BACKEND,
    DOCS,
    MESSAGES_FRONTEND,
    RACINE,
    commandes_citees,
    options_de,
    parseur_evals,
    parseur_exploitation,
    problemes_de_texte,
)

README = RACINE / "README.md"
INDEX = DOCS / "README.md"
TECHNIQUE = DOCS / "technique"
IMPORT_PRODUCTION = DOCS / "lancement" / "import-production.md"
GITIGNORE = RACINE / ".gitignore"
PYTEST_INI = BACKEND / "pytest.ini"
PACKAGE_JSON = RACINE / "frontend" / "package.json"

pytestmark = pytest.mark.skipif(
    not (README.exists() and INDEX.exists() and TECHNIQUE.exists()), reason="README, index et docs/technique non montés dans ce conteneur"
)

STATUTS = {"versionné", "ignoré par Git", "à venir"}
# Fichiers locaux ou ignorés par Git, cités mais absents d'un clone neuf : leur existence n'est pas exigée.
LOCAUX = re.compile(
    r"\.local$|journal-sauvegardes\.md$|journal-\*|/pieces/?$|^backend/evals/(rapports|dossiers|relecture|etat-|\.cle|annotations_a_valider)|^backend/rapports/|/travail|^frontend/\.env\.local$|^backend/\.env\*?$|baseline|reference_garde_fous"
)
CHEMIN_CITE = re.compile(
    r"(?:backend|docs|scripts|frontend|_bmad-output)/[\w./*-]+|README\.md|\.env\.example|A-FAIRE-PAR-YVON\.md"
)
LIEN = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")


def lire(chemin: Path) -> str:
    return chemin.read_text(encoding="utf-8").replace("\r\n", "\n")


def chemin_du_depot(chemin: str) -> Path | None:
    """Chemin réel dans le conteneur (montages de `docker-compose.yml`) d'un chemin relatif à la racine du dépôt ; `None` si non monté."""
    chemin = chemin.rstrip("/")
    if chemin.startswith("frontend/src/lib/messages"):
        return MESSAGES_FRONTEND / chemin.removeprefix("frontend/src/lib/messages").lstrip("/")
    if chemin.startswith("backend/"):
        return BACKEND / chemin.removeprefix("backend/")
    if chemin.startswith(("docs/", "scripts/", "_bmad-output/")):
        return RACINE / chemin
    if chemin in ("README.md", ".env.example", "A-FAIRE-PAR-YVON.md", ".gitignore", "frontend/package.json", "frontend/.env.local.example"):
        return RACINE / chemin
    return None  # `frontend/` hors fichiers montés : non vérifiable dans le conteneur


def cibles_des_liens(texte: str, dossier_depot: str) -> list[str]:
    """Chemins (relatifs à la racine du dépôt) des liens relatifs d'un texte Markdown situé dans `dossier_depot`."""
    cibles = []
    for cible in LIEN.findall(texte):
        if re.match(r"[a-z]+:", cible) or cible.startswith("#") or not re.search(r"[./]", cible):
            continue  # adresse, ancre ou exemple de texte (`[9](url)`) : pas un chemin
        cibles.append(posixpath.normpath(posixpath.join(dossier_depot, cible.split("#")[0])))
    return cibles


def chemins_cites(texte: str) -> list[str]:
    trouves = []
    for jeton in re.findall(r"`([^`\n]+)`", texte):
        if CHEMIN_CITE.fullmatch(jeton) and "<" not in jeton and "NNNN" not in jeton:
            trouves.append(jeton)
    return trouves


def verifier_existence(nom: str, chemins: list[str]) -> int:
    verifies = 0
    for chemin in chemins:
        if LOCAUX.search(chemin) or "*" in chemin:
            continue
        reel = chemin_du_depot(chemin)
        if reel is None:
            continue
        verifies += 1
        assert reel.exists(), f"{nom} : `{chemin}` n'existe pas"
    return verifies


def textes_documentation() -> dict[str, str]:
    textes = {"README.md": lire(README), "docs/README.md": lire(INDEX), "docs/lancement/import-production.md": lire(IMPORT_PRODUCTION)}
    for fichier in sorted(TECHNIQUE.glob("*.md")):
        textes[f"docs/technique/{fichier.name}"] = lire(fichier)
    return textes


# --------------------------------------------------------------------------- l'index


def lignes_de_l_index() -> list[tuple[str, str, str]]:
    """(cellule du document, statut, contenu) de chaque ligne de tableau de l'index."""
    lignes = []
    for ligne in lire(INDEX).splitlines():
        if not ligne.startswith("|"):
            continue
        cellules = [c.strip() for c in ligne.strip().strip("|").split("|")]
        if len(cellules) != 3 or cellules[0] in ("Document",) or set(cellules[0]) <= {"-"}:
            continue
        lignes.append((cellules[0], cellules[1], cellules[2]))
    return lignes


def chemin_de_la_cellule(cellule: str) -> str:
    lien = LIEN.search(cellule)
    if lien:
        return posixpath.normpath(posixpath.join("docs", lien.group(1).split("#")[0]))
    jeton = re.search(r"`([^`]+)`", cellule)
    return jeton.group(1) if jeton else ""


def test_chaque_ligne_de_l_index_a_un_statut_et_une_phrase():
    lignes = lignes_de_l_index()
    assert len(lignes) >= 40
    for cellule, statut, contenu in lignes:
        assert statut in STATUTS, f"{cellule} : statut « {statut} » inconnu"
        assert len(contenu) >= 20 and contenu.endswith("."), f"{cellule} : phrase manquante"


def test_chaque_fichier_de_docs_est_dans_l_index():
    indexes = {chemin_de_la_cellule(c).rstrip("/") for c, _, _ in lignes_de_l_index()}
    manquants = []
    for fichier in sorted(DOCS.rglob("*")):
        if not fichier.is_file() or fichier.name.startswith(".") or fichier == INDEX:
            continue
        relatif = "docs/" + fichier.relative_to(DOCS).as_posix()
        if relatif.startswith("docs/lancement/preuves/"):
            continue  # résumés datés écrits par les commandes : le dossier est indexé
        if relatif not in indexes:
            manquants.append(relatif)
    assert not manquants, f"documents de docs/ absents de l'index : {manquants}"
    assert "docs/lancement/preuves" in indexes and (DOCS / "lancement" / "preuves").is_dir()


def test_l_index_ne_cite_aucun_fichier_absent():
    verifies = 0
    for cellule, statut, _ in lignes_de_l_index():
        if statut != "versionné":
            continue  # ignoré par Git ou à venir : absent d'un clone neuf
        chemin = chemin_de_la_cellule(cellule)
        assert chemin, f"{cellule} : aucun chemin"
        reel = chemin_du_depot(chemin)
        assert reel is not None, f"{chemin} : non vérifiable dans le conteneur, ajouter un montage à docker-compose.yml"
        assert reel.exists(), f"l'index cite `{chemin}` qui n'existe pas"
        verifies += 1
    assert verifies >= 40
    texte = lire(INDEX)
    verifier_existence("docs/README.md", [c for c in chemins_cites(texte)])
    for cible in cibles_des_liens(texte, "docs"):
        assert chemin_du_depot(cible) is not None and chemin_du_depot(cible).exists(), f"docs/README.md : lien vers {cible} cassé"


def test_l_index_cite_les_documents_demandes():
    texte = lire(INDEX)
    for nom in (
        "supabase-production", "variables", "frontend-vercel", "ping", "sauvegarde", "restauration", "rotation-des-cles", "couts", "incidents", "premiere-semaine",
        "import-production", "api/sse.md", "api/erreurs.md", "api/openapi.json", "tests/README.md",
        "A-FAIRE-PAR-YVON.md", "evals/",
    ):
        assert nom.lower() in texte.lower(), nom
    assert "ignoré par Git" in texte and "versionné" in texte


# --------------------------------------------------------------------------- le README


def test_le_readme_a_toutes_les_sections_attendues():
    titres = re.findall(r"^#{2,3} (.+)$", lire(README), flags=re.M)
    joint = "\n".join(titres)
    for attendu in (
        "Principe", "Architecture", "Ce que le projet n'a pas", "Prérequis", "Démarrage local pas à pas", "Migrations", "Tests", "Suites obligatoires avant chaque déploiement",
        "Commandes de test", "Documentation de l'API", "Évaluation", "Pannes des fournisseurs", "Exploitation", "Lancement", "Sécurité et confidentialité", "Ordre de déploiement",
        "Rétention et purge", "Critères de production",
    ):
        assert attendu in joint, f"section « {attendu} » absente du README"


def test_le_readme_dit_ce_que_le_projet_n_a_pas_et_ou_c_est_tranche():
    texte = lire(README)
    section = texte[texte.index("Ce que le projet n'a pas") : texte.index("## Prérequis")]
    for mot in ("CI/CD", "préproduction", "Playwright", "politique de confidentialité", "architecture"):
        assert mot in section, mot


def test_le_readme_donne_prerequis_et_demarrage_pas_a_pas():
    texte = lire(README)
    prerequis = texte[texte.index("## Prérequis") : texte.index("## Démarrage local pas à pas")]
    for mot in ("Python", "3.14", "Node", "22", "Docker"):
        assert mot in prerequis, mot
    demarrage = texte[texte.index("## Démarrage local pas à pas") : texte.index("## Mise à jour d'un")]
    for extrait in (
        "Cloner", ".env.example", "frontend/.env.local.example", "Supabase", "docker compose up", "python -m app.migrate", "npm install", "npm run dev", "npm run gen:api", "/health",
    ):
        assert extrait in demarrage, extrait


def test_le_readme_renvoie_vers_chaque_document_technique_et_vers_l_index():
    texte = lire(README)
    assert "docs/README.md" in texte
    for fichier in TECHNIQUE.glob("*.md"):
        assert f"docs/technique/{fichier.name}" in texte, f"le README ne renvoie pas vers docs/technique/{fichier.name}"
    for nom in ("runbook", "supabase-production", "render-backend", "frontend-vercel", "ping", "sauvegarde", "restauration", "import-production"):
        assert nom in texte, nom
    assert "gitleaks" in texte and "backend/tests/README.md" in texte


def test_les_liens_et_chemins_du_readme_et_de_la_documentation_technique_existent():
    verifies = 0
    for nom, texte in textes_documentation().items():
        dossier = posixpath.dirname(nom)
        for cible in cibles_des_liens(texte, dossier):
            reel = chemin_du_depot(cible)
            if reel is not None:
                verifies += 1
                assert reel.exists(), f"{nom} : lien vers {cible} cassé"
        verifies += verifier_existence(nom, chemins_cites(texte))
        for fichier in re.findall(r"pytest -q (tests/[\w./]+\.py)", texte):
            assert (BACKEND / fichier).is_file(), f"{nom} : {fichier} n'existe pas"
    assert verifies >= 60


def test_un_chemin_inexistant_serait_detecte():
    invente = "docs/exploitation/" + "document-invente.md"
    assert chemins_cites(f"voir `{invente}`") == [invente]
    with pytest.raises(AssertionError):
        verifier_existence("exemple", [invente])


# --------------------------------------------------------------------------- les commandes citées


def test_chaque_commande_python_citee_existe_avec_ses_options():
    exploitation = parseur_exploitation()
    evals = parseur_evals()
    total = 0
    for nom, texte in textes_documentation().items():
        for module, sous, options in commandes_citees(texte):
            if sous is None and module in ("app.exploitation", "evals"):
                continue
            total += 1
            if module == "app.exploitation":
                assert sous in exploitation, f"{nom} : `python -m app.exploitation {sous}` n'existe pas"
                inconnues = set(options) - options_de(exploitation[sous]) - {"--help"}
                assert not inconnues, f"{nom} : options inconnues de `{sous}` : {sorted(inconnues)}"
            elif module == "evals":
                assert sous in evals, f"{nom} : `python -m evals {sous}` n'existe pas"
                inconnues = set(options) - options_de(evals[sous]) - {"--help"}
                assert not inconnues, f"{nom} : options inconnues de `evals {sous}` : {sorted(inconnues)}"
            else:
                assert importlib.util.find_spec(module) is not None, f"{nom} : le module `{module}` n'existe pas"
    assert total >= 40


def test_une_commande_python_inventee_serait_detectee():
    assert "commande-inventee" not in parseur_exploitation() and "commande-inventee" not in parseur_evals()
    assert importlib.util.find_spec("app.module_invente") is None


def test_chaque_script_npm_cite_existe_et_chaque_marqueur_pytest_cite_est_declare():
    if not PACKAGE_JSON.exists():
        pytest.skip("frontend/package.json non monté dans ce conteneur")
    scripts = set(json.loads(PACKAGE_JSON.read_text(encoding="utf-8"))["scripts"])
    marqueurs = set(re.findall(r"^    (\w+):", lire(PYTEST_INI), flags=re.M))
    total_npm = total_marqueurs = 0
    for nom, texte in textes_documentation().items():
        for script in re.findall(r"npm run ([a-z][\w:-]*)", texte):
            total_npm += 1
            assert script in scripts, f"{nom} : `npm run {script}` n'existe pas dans frontend/package.json"
        for marqueur in re.findall(r"pytest [^`\n]*?-m (\w+)", texte):
            total_marqueurs += 1
            assert marqueur in marqueurs, f"{nom} : le marqueur `{marqueur}` n'est pas déclaré dans pytest.ini"
    assert total_npm >= 8 and total_marqueurs >= 4


# --------------------------------------------------------------------------- .gitignore, secrets et adresses


def test_gitignore_couvre_les_secrets_et_les_donnees_sensibles():
    if not GITIGNORE.exists():
        pytest.skip(".gitignore non monté dans ce conteneur")
    lignes = {ligne.strip() for ligne in lire(GITIGNORE).splitlines() if ligne.strip() and not ligne.startswith("#")}
    for motif in (
        ".env", "backend/.env*", "!backend/.env.example", "backend/.env.production.local", "backend/.env.sauvegarde.local", "frontend/.env*.local", "backend/evals/rapports/",
        "docs/exploitation/journal-sauvegardes.md", "docs/exploitation/journal-*.prive.md", "docs/lancement/pieces/", "*.dump", "*.sql.gz", "*.tar.gz", "*.zip", "backups/", "sauvegardes/",
    ):
        assert motif in lignes, f"motif `{motif}` absent de .gitignore"
    # l'exception du modèle vient APRÈS le motif large, sinon elle ne servirait à rien
    ordre = [ligne.strip() for ligne in lire(GITIGNORE).splitlines()]
    assert ordre.index("backend/.env*") < ordre.index("!backend/.env.example")


ADRESSE_DE_PRODUCTION = re.compile(r"(?<![\w<-])[a-z0-9][a-z0-9-]{3,}\.(?:supabase\.co|onrender\.com|vercel\.app)\b", re.IGNORECASE)


def test_aucun_secret_ni_adresse_ni_adresse_de_production_dans_le_readme_et_la_documentation():
    for nom, texte in textes_documentation().items():
        assert problemes_de_texte(texte) == [], nom
        assert not ADRESSE_DE_PRODUCTION.search(texte), f"{nom} : adresse de production"
    for fichier in DOCS.rglob("*.md"):
        assert not ADRESSE_DE_PRODUCTION.search(lire(fichier)), f"{fichier.relative_to(DOCS)} : adresse de production"


def test_le_detecteur_d_adresse_de_production_detecte_et_ne_crie_pas_au_loup():
    assert ADRESSE_DE_PRODUCTION.search("https://" + "abcdefghij" + ".supabase.co/auth")
    assert ADRESSE_DE_PRODUCTION.search("https://mon-service" + ".onrender.com/health")
    assert not ADRESSE_DE_PRODUCTION.search("https://<ref>.supabase.co/auth/v1/callback et <service>.onrender.com et https://<projet>.vercel.app")


def test_le_bloc_sql_de_planification_est_toujours_dans_le_readme():
    """Le bloc que `test_retention_purge.py` et `test_supabase_production.py` comparent à la migration `0024` n'a pas bougé de place."""
    texte = lire(README)
    assert "-- DEBUT planification pg_cron" in texte and "-- FIN planification pg_cron" in texte
    assert texte.count("## Rétention et purge") == 1
