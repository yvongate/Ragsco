"""Application de charge (story 7.11) : `uvicorn app.charge:create_app --factory`, utilisée UNIQUEMENT par `python -m evals charge` dans le conteneur limité.

Authentification et ports sont simulés (`app.adapters.simules.charge`, latence en configuration : `CHARGE_LATENCE_MS`, 1000 par défaut), aucun appel payant.
Le démarrage est refusé sauf `ENV=test_charge` : `ENV=production` (et tout autre environnement) échoue avant la moindre construction, et `creer_application`
refuse de toute façon un adaptateur simulé en production (AR-60).
"""

import os
import re
from collections.abc import Mapping
from pathlib import Path

from app.adapters.simules.charge import (
    LATENCE_PAR_DEFAUT_S,
    EmbedderCharge,
    LLMCharge,
    RetrieverCharge,
    SessionAuthCharge,
    VerificateurJetonCharge,
    WebSearchCharge,
)
from app.core.config import FICHIER_ENV, Settings, charger_configuration
from app.core.journalisation import configurer_journaux
from app.main import creer_application

ENV_CHARGE = "test_charge"
VARIABLE_JETABLE = "CHARGE_JETABLE"  # posée à 1 par le SEUL lanceur de charge (`python -m evals charge`) ; jamais dans un .env
HOTES_LOCAUX = ("127.0.0.1", "localhost", "::1")
_RE_HOTE_JETABLE = re.compile(r"ragsco-charge-pg-[0-9a-f]{8}")  # base jetable du réseau Docker interne du lanceur de charge
VARIABLES_BASE = ("DATABASE_URL", "DATABASE_URL_MIGRATIONS", "DATABASE_URL_LECTURE")


def _hote(dsn: str | None) -> str | None:
    from psycopg.conninfo import conninfo_to_dict

    try:
        return str(conninfo_to_dict(dsn).get("host") or "").strip().lower() or None
    except Exception:
        return None


def hote_jetable(dsn: str | None, supplementaires: tuple[str, ...] = ()) -> bool:
    hote = _hote(dsn)
    return hote is not None and (hote in HOTES_LOCAUX or hote in supplementaires or _RE_HOTE_JETABLE.fullmatch(hote) is not None)


def _bases_du_fichier_env(fichier: Path) -> dict[str, str]:
    try:
        lignes = fichier.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    valeurs = {}
    for ligne in lignes:
        cle, _, valeur = ligne.partition("=")
        if cle.strip() in VARIABLES_BASE and valeur.split("#")[0].strip().strip("\"'"):
            valeurs[cle.strip()] = valeur.split("#")[0].strip().strip("\"'")
    return valeurs


def conditions_de_charge_manquantes(settings: Settings, environ: Mapping[str, str] | None = None, fichier_env: Path = FICHIER_ENV, hotes_supplementaires: tuple[str, ...] = ()) -> list[str]:
    """Raisons de refuser l'application de charge (liste vide : toutes les conditions sont remplies). `ENV=test_charge` ne suffit JAMAIS : il faut en plus
    `CHARGE_JETABLE=1`, une base locale ou jetable (y compris celles du `.env` racine) et un `SUPABASE_URL` en `.invalid`. Les messages ne montrent aucune valeur."""
    environ = os.environ if environ is None else environ
    problemes = []
    if settings.env != ENV_CHARGE or (environ.get("ENV") or "").strip().strip("\"'").strip().lower() not in ("", ENV_CHARGE):
        problemes.append("ENV=test_charge est exigé (et l'environnement ne doit pas dire autre chose)")
    if environ.get(VARIABLE_JETABLE, "").strip() != "1":
        problemes.append(f"{VARIABLE_JETABLE}=1 est exigé : variable posée par le seul lanceur de charge")
    for nom, dsn in (("DATABASE_URL", settings.database_url), ("DATABASE_URL_MIGRATIONS", settings.database_url_migrations), ("DATABASE_URL_LECTURE", settings.database_url_lecture)):
        if dsn and not hote_jetable(dsn, hotes_supplementaires):
            problemes.append(f"{nom} doit viser une base locale ou jetable (127.0.0.1, localhost, réseau Docker de la charge)")
    for nom, dsn in _bases_du_fichier_env(fichier_env).items():
        if not hote_jetable(dsn, hotes_supplementaires):
            problemes.append(f"le fichier .env racine contient {nom} vers un hôte non local : refusé")
    hote_supabase = (_hote_url(settings.supabase_url) or "")
    if not hote_supabase.endswith(".invalid"):
        problemes.append("SUPABASE_URL doit se terminer par .invalid (aucun vrai projet Supabase)")
    return problemes


def _hote_url(url: str) -> str | None:
    from urllib.parse import urlsplit

    try:
        return (urlsplit(url).hostname or "").lower() or None
    except ValueError:
        return None


def latence_configuree(valeur: str | None) -> float:
    """`CHARGE_LATENCE_MS` en secondes ; absente : 1 s ; invalide ou négative : `ValueError` (jamais de repli silencieux)."""
    if valeur is None or not valeur.strip():
        return LATENCE_PAR_DEFAUT_S
    try:
        ms = float(valeur)
    except ValueError:
        raise ValueError("CHARGE_LATENCE_MS doit être un nombre de millisecondes") from None
    if ms < 0:
        raise ValueError("CHARGE_LATENCE_MS doit être positive ou nulle")
    return ms / 1000


def creer_application_charge(settings: Settings, latence_s: float = LATENCE_PAR_DEFAUT_S, environ: Mapping[str, str] | None = None, fichier_env: Path = FICHIER_ENV, hotes_supplementaires: tuple[str, ...] = ()):
    """Application branchée sur les simulateurs ; refusée (avant toute construction) si l'une des conditions de `conditions_de_charge_manquantes` manque."""
    problemes = conditions_de_charge_manquantes(settings, environ, fichier_env, hotes_supplementaires)  # `hotes_supplementaires` : tests seulement, jamais lu depuis l'environnement
    if problemes:
        raise RuntimeError("l'application de charge est refusée (adaptateurs simulés) : " + " ; ".join(problemes))
    return creer_application(
        settings,
        verificateur=VerificateurJetonCharge(),
        session_auth=SessionAuthCharge(),
        embedder=EmbedderCharge(latence_s),
        llm_client=LLMCharge(latence_s),
        retriever=RetrieverCharge(latence_s),
        web_search=WebSearchCharge(latence_s),
    )


def create_app():
    """Point d'entrée uvicorn (`--factory`) du conteneur de charge."""
    settings = charger_configuration()
    configurer_journaux(settings.debug)
    return creer_application_charge(settings, latence_configuree(os.environ.get("CHARGE_LATENCE_MS")))
