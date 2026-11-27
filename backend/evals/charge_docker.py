"""Commande `python -m evals charge` (story 7.11) : conteneur Docker limité, base jetable, scénario de `evals/charge.py`, rapport.

À lancer depuis `backend/` sur la machine HÔTE (le conteneur du backend n'a pas la commande `docker`) : `python -m evals charge --comptes 30 --simultanes 10`.
Le conteneur applicatif est construit avec le MÊME `Dockerfile` que le backend (même image) puis lancé avec `--cpus 0.1 --memory 512m`, `ENV=test_charge`,
l'authentification et les ports simulés de `app.charge` (aucune clé réelle, aucun appel payant) et une base Postgres jetable (pgvector, en mémoire).
Aucun secret n'est passé : les variables du conteneur sont des valeurs fictives écrites ici. Tout est supprimé à la fin, même en cas d'erreur.
"""

import argparse
import asyncio
import json
import re
import shutil
import socket
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import httpx

from evals.charge import ATTENTE_ORPHELINS_S, Parametres, construire_rapport_charge, jouer_scenario, rapport_charge_markdown
from evals.executer import CODE_INVALIDE, CODE_OK, CODE_REGRESSION, DOSSIER_RAPPORTS, garder_hors_git

DOSSIER_BACKEND = Path(__file__).resolve().parents[1]
IMAGE = "ragsco-backend-charge:local"
IMAGE_POSTGRES = "pgvector/pgvector:pg17"  # étiquette, PAS un digest : épingler `@sha256:...` après un premier lancement réussi (README) pour un résultat reproductible
ETIQUETTE = "ragsco-charge"  # label de tous les conteneurs et réseaux créés (`docker ps --filter label=ragsco-charge`)
HOTES_LOCAUX = ("127.0.0.1", "localhost", "::1")
MOT_DE_PASSE_PG = "postgres"  # base jetable en mémoire, jamais exposée hors de 127.0.0.1
MOT_DE_PASSE_ROLE = "charge-fictif"
CPUS = "0.1"
MEMOIRE = "512m"
COMMANDE_SERVEUR = ["uvicorn", "app.charge:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]  # comme le Dockerfile, sans --reload
Executeur = Callable[..., subprocess.CompletedProcess]


def executer_commande(commande: list[str], *, verifier: bool = True, delai_s: float = 600.0) -> subprocess.CompletedProcess:
    return subprocess.run(commande, capture_output=True, text=True, timeout=delai_s, check=verifier)


def port_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


_UNITES = {"b": 1 / (1024 * 1024), "kib": 1 / 1024, "kb": 1 / 1000 * 0.9537, "mib": 1.0, "mb": 0.9537, "gib": 1024.0, "gb": 953.7}


def analyser_memoire(sortie: str) -> float | None:
    """`123.4MiB / 512MiB` (sortie de `docker stats --format {{.MemUsage}}`) : mémoire utilisée en Mio ; illisible : `None` (jamais zéro)."""
    m = re.match(r"\s*([\d.,]+)\s*([A-Za-z]+)", sortie or "")
    if m is None or m.group(2).lower() not in _UNITES:
        return None
    try:
        return round(float(m.group(1).replace(",", ".")) * _UNITES[m.group(2).lower()], 2)
    except ValueError:
        return None


def commandes_de_lancement(suffixe: str, port_app: int, port_pg: int, latence_ms: int) -> dict[str, list[str]]:
    """Commandes Docker exactes (testées sans Docker) : réseau, base, migrations, conteneur limité. Aucune clé réelle : valeurs fictives seulement."""
    reseau, pg, app = f"ragsco-charge-{suffixe}", f"ragsco-charge-pg-{suffixe}", f"ragsco-charge-app-{suffixe}"
    dsn_proprietaire = f"postgresql://postgres:{MOT_DE_PASSE_PG}@{pg}:5432/postgres"
    dsn_app = f"postgresql://ragsco_app:{MOT_DE_PASSE_ROLE}@{pg}:5432/postgres"
    return {
        "construire": ["docker", "build", "-t", IMAGE, str(DOSSIER_BACKEND)],
        "reseau": ["docker", "network", "create", "--label", ETIQUETTE, reseau],
        "base": ["docker", "run", "-d", "--rm", "--label", ETIQUETTE, "--memory", "1g", "--name", pg, "--network", reseau, "--tmpfs", "/var/lib/postgresql/data:rw,size=512m", "-e", f"POSTGRES_PASSWORD={MOT_DE_PASSE_PG}", "-p", f"127.0.0.1:{port_pg}:5432", IMAGE_POSTGRES],
        "pret_base": ["docker", "exec", pg, "pg_isready", "-U", "postgres"],
        "migrations": ["docker", "run", "--rm", "--network", reseau, "-e", f"DATABASE_URL_MIGRATIONS={dsn_proprietaire}", IMAGE, "python", "-m", "app.migrate"],
        "role": ["docker", "exec", pg, "psql", "-U", "postgres", "-c", f"ALTER ROLE ragsco_app PASSWORD '{MOT_DE_PASSE_ROLE}'"],
        "application": [
            "docker", "run", "-d", "--label", ETIQUETTE, "--name", app, "--network", reseau, "--cpus", CPUS, "--memory", MEMOIRE, "--memory-swap", MEMOIRE, "-p", f"127.0.0.1:{port_app}:8000",
            "-e", "ENV=test_charge", "-e", "CHARGE_JETABLE=1", "-e", f"DATABASE_URL={dsn_app}", "-e", "SUPABASE_URL=http://supabase.invalid", "-e", "SUPABASE_SERVICE_KEY=cle-fictive-de-charge",
            "-e", "CORS_ORIGINS=http://localhost:3000", "-e", "ADMIN_EMAIL=admin@exemple.test", "-e", "IP_SEL=sel-fictif-de-charge-0123456789", "-e", "CANARI_PROMPT=canari-fictif-de-charge-0123456789", "-e", f"CHARGE_LATENCE_MS={latence_ms}",
            IMAGE, *COMMANDE_SERVEUR,
        ],
        "nettoyer": ["docker", "rm", "-f", app, pg],
        "nettoyer_reseau": ["docker", "network", "rm", reseau],
    }


class ConteneurLimite:
    """`Environnement` de `evals.charge` : l'application dans le conteneur limité et la base jetable."""

    def __init__(self, commandes: dict[str, list[str]], port_app: int, port_pg: int, executeur: Executeur = executer_commande) -> None:
        self._c, self._exec = commandes, executeur
        self.nom_app = commandes["application"][commandes["application"].index("--name") + 1]
        self.url = f"http://127.0.0.1:{port_app}"
        self.dsn_hote = f"postgresql://postgres:{MOT_DE_PASSE_PG}@127.0.0.1:{port_pg}/postgres"

    def arreter(self) -> None:
        self._exec(["docker", "kill", self.nom_app])  # arrêt brutal : les messages `en_generation` sont orphelins, comme un redémarrage de Render

    def demarrer(self) -> None:
        self._exec(["docker", "start", self.nom_app])

    async def attendre_pret(self, delai_s: float) -> bool:
        fin = time.monotonic() + delai_s
        async with httpx.AsyncClient(timeout=3.0) as client:
            while time.monotonic() < fin:
                try:
                    if (await client.get(f"{self.url}/health")).status_code == 200:
                        return True
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.5)
        return False

    def memoire_mib(self) -> float | None:
        try:
            return analyser_memoire(self._exec(["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", self.nom_app], verifier=False, delai_s=30).stdout)
        except (subprocess.SubprocessError, OSError):
            return None

    def _compter(self, requete: str, parametres: tuple = ()) -> int | None:
        import psycopg

        try:
            with psycopg.connect(self.dsn_hote, connect_timeout=5, options="-c default_transaction_read_only=on") as connexion:
                return int(connexion.execute(requete, parametres).fetchone()[0])
        except Exception:
            return None

    def connexions_pool(self) -> int | None:
        return self._compter("SELECT count(*) FROM pg_stat_activity WHERE usename = 'ragsco_app' AND datname = current_database()")

    def orphelins(self, age_s: int) -> int | None:
        return self._compter("SELECT count(*) FROM messages WHERE statut = 'en_generation' AND cree_le < now() - make_interval(secs => %s)", (age_s,))

    def indexations_en_cours(self) -> int | None:
        return self._compter("SELECT count(*) FROM indexation WHERE statut = 'en_cours'")

    def oom_tue(self) -> bool:
        try:
            return self._exec(["docker", "inspect", "-f", "{{.State.OOMKilled}}", self.nom_app], verifier=False, delai_s=30).stdout.strip().lower() == "true"
        except (subprocess.SubprocessError, OSError):
            return False


def _attendre_base(commandes: dict[str, list[str]], executeur: Executeur, delai_s: float = 60.0) -> None:
    fin = time.monotonic() + delai_s
    while time.monotonic() < fin:
        if executeur(commandes["pret_base"], verifier=False, delai_s=15).returncode == 0:
            return
        time.sleep(1.0)
    raise RuntimeError("la base jetable n'a pas démarré à temps")


def preparer_environnement(commandes: dict[str, list[str]], port_app: int, port_pg: int, executeur: Executeur = executer_commande) -> ConteneurLimite:
    """Construit l'image, démarre la base jetable, applique les migrations et démarre le conteneur limité (sans attendre `/health`)."""
    for etape in ("construire", "reseau", "base"):
        executeur(commandes[etape])
    _attendre_base(commandes, executeur)
    executeur(commandes["migrations"])
    executeur(commandes["role"])
    executeur(commandes["application"])
    return ConteneurLimite(commandes, port_app, port_pg, executeur)


def nettoyer(commandes: dict[str, list[str]], executeur: Executeur = executer_commande) -> None:
    for etape in ("nettoyer", "nettoyer_reseau"):
        try:
            executeur(commandes[etape], verifier=False, delai_s=60)
        except (subprocess.SubprocessError, OSError):
            pass


def _url_locale(url: str) -> bool:
    from urllib.parse import urlsplit

    try:
        return (urlsplit(url).hostname or "").lower() in HOTES_LOCAUX
    except ValueError:
        return False


def _parametres(args: argparse.Namespace) -> Parametres:
    if args.comptes < 1 or args.simultanes < 1:
        raise ValueError("--comptes et --simultanes doivent être des entiers positifs")
    if args.simultanes > args.comptes:
        raise ValueError("--simultanes ne peut pas dépasser --comptes")
    if args.latence_ms < 0:
        raise ValueError("--latence-ms doit être positive ou nulle")
    return Parametres(comptes=args.comptes, simultanes=args.simultanes, arret_au_milieu=not args.sans_arret, attente_orphelins_s=args.attente_orphelins_s)


def ecrire_rapport_charge(rapport: dict, dossier: Path) -> tuple[Path, Path]:
    garder_hors_git(dossier)
    chemin_json, chemin_md = dossier / "rapport-charge.json", dossier / "rapport-charge.md"
    chemin_json.write_text(json.dumps(rapport, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    chemin_md.write_text(rapport_charge_markdown(rapport), encoding="utf-8")
    return chemin_json, chemin_md


def commande_charge(args: argparse.Namespace) -> int:
    try:
        parametres = _parametres(args)
    except ValueError as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return CODE_INVALIDE
    maintenant = datetime.now(timezone.utc)
    dossier = args.sortie / ("charge-" + maintenant.strftime("%Y%m%d-%H%M%S"))
    if args.url and not _url_locale(args.url) and not args.confirmer_base_jetable:
        print("Erreur : --url vise un hôte non local ; la charge écrit des profils, sessions et messages : ajoutez --confirmer-base-jetable si la base de cette application est jetable.", file=sys.stderr)
        return CODE_INVALIDE
    if args.url:  # application déjà lancée : ni arrêt, ni mesure de mémoire (non mesurées : le critère n'est alors pas « réussi »)
        resultats = asyncio.run(jouer_scenario(args.url, Parametres(**{**parametres.__dict__, "arret_au_milieu": False})))
    else:
        if shutil.which("docker") is None:
            print("Erreur : la commande `docker` est introuvable. `charge` se lance depuis backend/ sur la machine hôte, avec Docker (voir le README, section Évaluation).", file=sys.stderr)
            return CODE_INVALIDE
        suffixe = uuid.uuid4().hex[:8]
        port_app, port_pg = port_libre(), port_libre()
        commandes = commandes_de_lancement(suffixe, port_app, port_pg, args.latence_ms)
        try:
            environnement = preparer_environnement(commandes, port_app, port_pg)
            if not asyncio.run(environnement.attendre_pret(parametres.delai_pret_s)):
                print("Erreur : l'application n'est pas prête dans le conteneur limité.", file=sys.stderr)
                return CODE_INVALIDE
            resultats = asyncio.run(jouer_scenario(environnement.url, parametres, environnement))
        except (subprocess.SubprocessError, RuntimeError, OSError) as exc:
            print(f"Erreur : le conteneur de charge n'a pas pu être préparé ({type(exc).__name__}).", file=sys.stderr)
            return CODE_INVALIDE
        finally:
            nettoyer(commandes)
    from evals.arbre import empreinte_code

    rapport = construire_rapport_charge(parametres, resultats, maintenant.strftime("%Y-%m-%dT%H:%M:%SZ"), empreinte_code=empreinte_code())
    chemin_json, chemin_md = ecrire_rapport_charge(rapport, dossier)
    print(rapport_charge_markdown(rapport))
    print(f"Rapports : {chemin_json} et {chemin_md}")
    if not rapport["critere"]["reussi"]:
        print("Critère de réussite non atteint : " + ", ".join(rapport["critere"]["echoues"] + rapport["critere"]["non_mesures"]), file=sys.stderr)
        if args.strict:
            return CODE_REGRESSION
        print("Non bloquant (seuil non fixé : étape manuelle M7) : code de sortie 0 ; ajoutez --strict pour obtenir le code 1.", file=sys.stderr)
    return CODE_OK


def ajouter_parseurs_charge(sous) -> None:
    c = sous.add_parser("charge", help="mesure la charge légère dans un conteneur limité à 0,1 CPU et 512 Mo (story 7.11 ; à lancer sur l'hôte, avec Docker)")
    c.add_argument("--comptes", type=int, default=30, help="comptes distincts (défaut 30)")
    c.add_argument("--simultanes", type=int, default=10, help="comptes en même temps (défaut 10)")
    c.add_argument("--latence-ms", type=int, default=1000, help="latence simulée par appel de modèle ou de recherche (défaut 1000)")
    c.add_argument("--sans-arret", action="store_true", help="n'arrête pas le conteneur au milieu de la rafale")
    c.add_argument("--attente-orphelins-s", type=float, default=ATTENTE_ORPHELINS_S, help="attente maximale du reclassement des messages en_generation (défaut 420)")
    c.add_argument("--url", default=None, help="application déjà lancée avec ENV=test_charge (aucun conteneur : mémoire et base non mesurées)")
    c.add_argument("--confirmer-base-jetable", action="store_true", help="avec --url vers un hôte non local : confirme que la base de l'application est jetable")
    c.add_argument("--strict", action="store_true", help="code 1 si le critère n'est pas atteint (sinon non bloquant : seuil non fixé, étape M7)")
    c.add_argument("--sortie", type=Path, default=DOSSIER_RAPPORTS)
    c.set_defaults(fonction=commande_charge)
