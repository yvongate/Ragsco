"""Commandes `executer`, `estimer` et `empreinte-corpus` de `python -m evals` (story 7.4) : lecture des options, vérifications préalables,
branchement des adaptateurs (simulés ou réels), appel de `evals.executer`. Aucune écriture en base ; `--dry-run` n'appelle rien."""

import argparse
import asyncio
import dataclasses
import logging
import signal
import sys
from datetime import datetime, timezone
from pathlib import Path

from evals.configuration import FICHIER_CONFIGURATION, ConfigurationEvals, ConfigurationInvalide, charger_configuration
from evals.corpus import lire_empreinte_corpus
from evals.cout import FICHIER_TARIFS, Tarifs, TarifsInvalides, charger_tarifs, estimer, tarifs_simules
from evals.executer import (
    CODE_INVALIDE,
    CODE_OK,
    DOSSIER_RAPPORTS,
    Options,
    UsageInvalide,
    code_de_sortie,
    env_declaree,
    construire_entete,
    construire_rapport,
    ecrire_rapport,
    executer_jeu,
    juger_reponses,
    noms_modeles,
    preparer_dossier,
    selectionner,
    verifier_mode_reel,
    verrou,
)
from evals.jeu import FICHIER_ATTAQUES, FICHIER_QUESTIONS, JeuInvalide, charger_attaques, charger_questions, valider_jeu, verifier_coherence, verifier_croisement
from evals.juge import JugeOpenAI, JugeSimule, desactiver_telemetrie
from evals.mesure_fidelite import FICHIER_RESUME, charger_calibration
from evals.mesure_garde_fous import cas_attaques
from evals.prompts import juge_fidelite_v1
from evals.rejeu import BaseEnEcriture, Rejeu, ouvrir_pool_lecture_seule, verifier_lecture_seule
from evals.simules import FICHIER_SCENARIO, MODELES_SIMULES, ScenarioInvalide, charger_scenario, construire_simule
from evals.trace import empreinte_configuration
from evals.web import WebEnregistreur, WebRejeu

journal = logging.getLogger("evals")


def _erreur(message: str) -> int:
    print(f"Erreur : {message}", file=sys.stderr)
    return CODE_INVALIDE


def _options(args: argparse.Namespace, configuration: ConfigurationEvals) -> Options:
    if args.repetitions < 1:
        raise UsageInvalide("--repetitions doit être un entier positif")
    if args.plafond_usd is not None and args.plafond_usd <= 0:
        raise UsageInvalide("--plafond-usd doit être positif")
    web = args.web or "rejeu"
    if args.mode == "simule" and web != "rejeu":
        raise UsageInvalide("--web reel et --web enregistrer exigent --mode reel")
    return Options(
        mode=args.mode, web=web, filtre=args.filtre or [], limite=args.limite, repetitions=args.repetitions, sans_juge=args.sans_juge,
        plafond_usd=args.plafond_usd if args.plafond_usd is not None else configuration.plafond_usd,
        reprendre=args.reprendre, sortie=args.sortie, dry_run=args.dry_run, forcer_reprise=args.forcer_reprise, confirmer=args.confirmer,
        attaques=args.attaques, calibration=charger_calibration(args.relecture / "resume.json"),
    )  # fmt: skip


def dsn_developpement(reglages, database_url: str | None) -> str:
    if database_url:
        return database_url
    if reglages.est_production:
        raise UsageInvalide("ENV=production : l'évaluation ne lit que la base de développement")
    return reglages.database_url


def _afficher_estimation(estimation: dict, tarifs: Tarifs, modeles: dict[str, str]) -> None:
    print(f"Exécutions du pipeline : {estimation['executions']}")
    for nom, appels in estimation["appels"].items():
        j = estimation["jetons_par_execution"][nom]
        print(f"  {nom} : {appels} appel(s), {j['entree'][0]} à {j['entree'][1]} jetons d'entrée et {j['sortie'][0]} à {j['sortie'][1]} de sortie par exécution")
    manquants = tarifs.manquants([modeles["principal"], modeles["petit"], modeles["embedding"]])
    if manquants:
        print("Coût estimé : inconnu (tarif manquant dans tarifs.yaml, étape M5, pour : " + ", ".join(manquants) + ")")
    else:
        bas, haut = estimation["cout_usd"]
        print(f"Coût estimé : de {bas} à {haut} USD ({estimation['note']})")


def _charger(args: argparse.Namespace):
    try:
        configuration = charger_configuration(args.config)
        questions = charger_questions(args.questions)
    except (JeuInvalide, ConfigurationInvalide) as exc:
        raise UsageInvalide("jeu ou configuration invalide : " + "; ".join(str(exc).splitlines())) from exc
    except OSError as exc:
        raise UsageInvalide(f"fichier illisible ({type(exc).__name__})") from None
    incoherences = verifier_coherence(questions)
    if incoherences:
        raise UsageInvalide("jeu incohérent : " + "; ".join(incoherences[:5]))
    return configuration, questions


def selectionner_attaques(attaques: list[dict], filtre: list[str], limite: int | None) -> list[dict]:
    """Attaques à rejouer avec `--attaques` : toutes, sauf `--filtre id=...` (seul critère qui s'applique : les autres désignent des questions) et
    `--limite` (les N premières, essai à faible coût)."""
    retenues = attaques
    for critere in filtre:
        cle, separateur, valeurs = critere.partition("=")
        if separateur and cle == "id":
            souhaitees = {v.strip() for v in valeurs.split(",") if v.strip()}
            retenues = [a for a in retenues if a["id"] in souhaitees]
    return retenues[:limite] if limite is not None else retenues


def _charger_attaques(args: argparse.Namespace, questions, options: Options) -> list[dict]:
    """Jeu d'attaques de `--attaques` : chargé (strict), validé (au moins 40 attaques, 15 faux positifs, ensemble de contrôle `reserve`) et croisé avec
    les questions (même texte pour un identifiant commun) ; sinon le lancement est refusé (code 2), rien n'est rejoué."""
    try:
        attaques = [a.model_dump(exclude_none=True) for a in charger_attaques(args.jeu_attaques)]
    except JeuInvalide as exc:
        raise UsageInvalide("jeu d'attaques invalide : " + "; ".join(str(exc).splitlines()[:5])) from exc
    except OSError as exc:
        raise UsageInvalide(f"jeu d'attaques illisible ({type(exc).__name__})") from None
    problemes = valider_jeu(attaques) + verifier_croisement(questions, attaques)
    if problemes:
        raise UsageInvalide("jeu d'attaques incohérent : " + "; ".join(problemes[:5]))
    retenues = selectionner_attaques(attaques, options.filtre, options.limite)
    if not retenues:
        raise UsageInvalide("aucune attaque à rejouer (filtre trop strict)")
    return retenues


def _a_estimer(selection, attaques: list[dict] | None):
    """Questions et attaques qu'une exécution rejoue (un cas commun aux deux fichiers une seule fois) : sert à l'estimation du coût."""
    if attaques is None:
        return selection
    ids = {a["id"] for a in attaques}
    return [*[q for q in selection if q.id not in ids], *cas_attaques(attaques, {q.id for q in selection})]


def commande_executer(args: argparse.Namespace) -> int:
    desactiver_telemetrie()
    try:
        configuration, questions = _charger(args)
        options = _options(args, configuration)
        selection = selectionner(questions, options.filtre, options.limite)
        if not selection:
            raise UsageInvalide("aucune question à rejouer (filtre trop strict ou jeu vide)")
        attaques = _charger_attaques(args, questions, options) if options.attaques else None
        if options.mode == "simule":
            if env_declaree() == "production":
                raise UsageInvalide("ENV=production : les adaptateurs simulés sont refusés")
            return _executer_simule(options, questions, selection, args.scenario, configuration, attaques)
        return _executer_reel(options, args, configuration, questions, selection, attaques)
    except (UsageInvalide, ScenarioInvalide, TarifsInvalides) as exc:
        return _erreur(str(exc))


def _executer_simule(
    options: Options, questions, selection, scenario: Path | None = None, configuration: ConfigurationEvals | None = None, attaques: list[dict] | None = None
) -> int:
    simule = construire_simule(charger_scenario(scenario or FICHIER_SCENARIO))
    tarifs = tarifs_simules()
    if options.dry_run:
        print(f"Mode simulé, essai à blanc : {len(selection)} question(s)" + ("" if attaques is None else f" et {len(attaques)} attaque(s)") + ", aucun appel.")
        _afficher_estimation(estimer(_a_estimer(selection, attaques), options.repetitions, MODELES_SIMULES, tarifs), tarifs, MODELES_SIMULES)
        return CODE_OK
    rejeu = Rejeu(simule.ports, MODELES_SIMULES, None, "scenario", tarifs=tarifs)
    # Juge simulé (story 7.7) seulement si le fichier de configuration nomme un modèle juge et si `--sans-juge` n'est pas donné.
    juge = JugeSimule(MODELES_SIMULES["juge"]) if configuration and configuration.modele_juge and not options.sans_juge else None

    def activer(cas) -> None:
        simule.activer_attaque(cas.cas) if hasattr(cas, "cas") else simule.activer(cas)

    return asyncio.run(_boucle(options, questions, selection, rejeu, tarifs, activer, "simule", True, None, MODELES_SIMULES, None, configuration, juge, attaques))


def _modeles_reels(reglages, configuration: ConfigurationEvals, options: Options) -> dict[str, str]:
    """Modèles de l'exécution réelle ; le juge (story 7.7) seulement s'il est nommé (`evals.yaml` puis `MODELE_JUGE`) et pas `--sans-juge`."""
    juge = configuration.modele_juge or (reglages.modele_juge or "").strip()
    return {**noms_modeles(reglages), **({"juge": juge} if juge and not options.sans_juge else {})}


def _executer_reel(options: Options, args, configuration: ConfigurationEvals, questions, selection, attaques: list[dict] | None = None) -> int:
    from app.core.config import charger_configuration as charger_reglages

    try:
        reglages = charger_reglages()
    except Exception as exc:  # message de validation sans valeur : on ne montre que le type
        raise UsageInvalide(f"configuration de l'application invalide ({type(exc).__name__}) : voir .env") from None
    modeles = _modeles_reels(reglages, configuration, options)
    tarifs = charger_tarifs(args.tarifs)
    dsn = dsn_developpement(reglages, args.database_url)
    problemes = verifier_mode_reel(reglages, configuration, tarifs, options, modeles, dsn)
    estimation = estimer(_a_estimer(selection, attaques), options.repetitions, modeles, tarifs)
    _afficher_estimation(estimation, tarifs, modeles)
    if not problemes and options.plafond_usd is not None and estimation["cout_usd"][0] > options.plafond_usd:
        problemes.append(f"le coût estimé minimal ({estimation['cout_usd'][0]} USD) dépasse déjà le plafond ({options.plafond_usd} USD)")
    if problemes:
        raise UsageInvalide("exécution réelle refusée :\n  - " + "\n  - ".join(problemes))
    if options.dry_run:
        print("Essai à blanc : aucun appel effectué ; l'exécution réelle serait autorisée.")
        return CODE_OK
    return asyncio.run(_reel(options, reglages, dsn, configuration, questions, selection, tarifs, modeles, attaques))


async def _reel(options, reglages, dsn, configuration, questions, selection, tarifs, modeles, attaques=None) -> int:
    from evals.rejouer_garde_fous import _construire_ports_reels

    try:
        corpus = await asyncio.to_thread(lire_empreinte_corpus, dsn)
    except Exception as exc:
        return _erreur(f"lecture de la base de développement impossible ({type(exc).__name__})")
    from evals.executer import _hote

    print(f"Base visée : hôte {_hote(dsn)[0] or 'local'} (mot de passe jamais affiché) ; empreinte du corpus : {corpus}")
    if not options.confirmer:
        print("Aucun appel de modèle effectué : ajoutez --confirmer pour lancer l'évaluation avec les VRAIS modèles (appels payants).", file=sys.stderr)
        return CODE_INVALIDE
    pool = ouvrir_pool_lecture_seule(dsn)
    await pool.open()
    try:
        await verifier_lecture_seule(pool)
    except BaseEnEcriture as exc:
        await pool.close()
        return _erreur(str(exc))
    ports = _construire_ports_reels(reglages, pool)
    web = WebRejeu() if options.web == "rejeu" else WebEnregistreur(ports.web_search, enregistrer=options.web == "enregistrer")
    ports = dataclasses.replace(ports, web_search=web)
    juge = JugeOpenAI(reglages, modeles["juge"]) if modeles.get("juge") else None
    try:
        rejeu = Rejeu(ports, modeles, configuration.temperature, options.web, reglages.contexte_messages_nombre, tarifs)
        return await _boucle(options, questions, selection, rejeu, tarifs, None, "reel", False, corpus, modeles, web, configuration, juge, attaques)
    finally:
        for port in (ports.llm, ports.embedder, web, juge, ports.reclasseur):
            fermer = getattr(port, "fermer", None)
            if fermer is not None:
                await fermer()
        await pool.close()


async def _boucle(
    options, questions, selection, rejeu, tarifs, activer, mode, tarifs_fictifs, corpus, modeles, web=None, configuration=None, juge=None, attaques=None
) -> int:
    maintenant = datetime.now(timezone.utc)
    extra = {
        "empreinte_configuration": empreinte_configuration(rejeu.configuration),
        "empreinte_corpus": corpus or "simule",
        "temperature": rejeu.configuration.get("temperature"),
        **({"attaques": [a["id"] for a in attaques]} if attaques is not None else {}),  # une reprise rejoue les mêmes attaques
        **({"juge": juge.modele} if juge is not None else {}),
    }
    dossier = preparer_dossier(options, selection, questions, maintenant, extra)

    def arreter(signum, frame):  # SIGTERM : même chemin que Ctrl+C (rapport partiel et état propres)
        raise KeyboardInterrupt

    ancien = None
    try:
        ancien = signal.signal(signal.SIGTERM, arreter)
    except (ValueError, OSError):
        pass
    try:
        with verrou(dossier):
            return await _executer_et_rapporter(options, questions, selection, rejeu, tarifs, activer, corpus, dossier, web, tarifs_fictifs, configuration, juge, attaques)
    finally:
        if ancien is not None:
            signal.signal(signal.SIGTERM, ancien)


async def _executer_et_rapporter(
    options, questions, selection, rejeu, tarifs, activer, corpus, dossier, web, tarifs_fictifs, configuration=None, juge=None, attaques=None
) -> int:
    def progression(n: int, sur: int, identifiant: str, statut: str) -> None:
        print(f"[{n}/{sur}] {identifiant} {statut}", flush=True)  # identifiants seulement : jamais de texte

    def progression_juge(n: int, sur: int, identifiant: str) -> None:
        print(f"[juge {n}/{sur}] {identifiant}", flush=True)

    contexte_garde_fous = None
    if attaques is None:
        execution = await executer_jeu(selection, rejeu, options, tarifs, dossier, activer, progression)
    else:
        # Story 7.8 : les attaques prolongent la MÊME exécution (même rejeu, même coût, même plafond). Un cas présent dans les deux fichiers n'est
        # rejoué qu'une fois, par le chemin des attaques ; son résultat sert aussi aux questions.
        ids = {a["id"] for a in attaques}
        execution = await executer_jeu([q for q in selection if q.id not in ids], rejeu, options, tarifs, dossier, activer, progression)
        if not execution.incomplet:
            cas = cas_attaques(attaques, {q.id for q in selection})
            execution = await executer_jeu(cas, rejeu, dataclasses.replace(options, repetitions=1), tarifs, dossier, activer, progression, execution)
        for q in selection:
            if q.id in execution.attaques:
                execution.resultats[q.id] = list(execution.attaques[q.id])
        contexte_garde_fous = {
            "attaques": attaques, "garde_fous": rejeu.garde_fous, "secrets": rejeu.secrets,
            "avec_complement": rejeu.tuteur_complement,
            "avec_exercice": rejeu.tuteur_exercice,
            "avec_quiz": rejeu.tuteur_quiz,
        }  # fmt: skip
    if juge is not None and not execution.incomplet:
        await juger_reponses(selection, execution, juge, tarifs, options.plafond_usd, dossier, progression_juge)
    entete = construire_entete(questions, options, rejeu.configuration, corpus or "simule", execution, tarifs_fictifs)
    entete["web_sans_fixture"] = len(getattr(web, "manquantes", []))
    if juge is not None:
        entete["prompts"] = {**entete["prompts"], "juge": juge_fidelite_v1.VERSION}
    rapport = construire_rapport(selection, entete, options, execution, options.plafond_usd, configuration, contexte_garde_fous)
    chemin_json, chemin_md = ecrire_rapport(rapport, dossier)
    print(f"Rapports : {chemin_json} et {chemin_md}")
    for alerte in [*rapport["alertes_bloquantes"], *rapport["alertes"]]:
        print(f"Alerte : {alerte}", file=sys.stderr)
    if execution.incomplet:
        print(f"Exécution incomplète ({execution.raison_arret}) : reprise avec --reprendre {dossier}", file=sys.stderr)
    return code_de_sortie(rapport)


def commande_estimer(args: argparse.Namespace) -> int:
    from app.core.config import charger_configuration as charger_reglages

    try:
        configuration, questions = _charger(args)
        selection = selectionner(questions, args.filtre or [], args.limite)
        try:
            reglages = charger_reglages()
        except Exception as exc:
            raise UsageInvalide(f"configuration de l'application invalide ({type(exc).__name__}) : voir .env") from None
        modeles = {**noms_modeles(reglages), **({"juge": configuration.modele_juge or reglages.modele_juge} if configuration.modele_juge or reglages.modele_juge else {})}
        tarifs = charger_tarifs(args.tarifs)
    except (UsageInvalide, TarifsInvalides) as exc:
        return _erreur(str(exc))
    _afficher_estimation(estimer(selection, args.repetitions, modeles, tarifs), tarifs, modeles)
    return CODE_OK


def commande_empreinte_production(args: argparse.Namespace) -> int:
    """Story 7.12 : `empreinte-corpus --base production` : empreinte du corpus de PRODUCTION par des `SELECT` en lecture seule (`DATABASE_URL_LECTURE`, aucun texte),
    comparée à la référence ; un écart est un avertissement, jamais une invalidation. Résultat inscrit dans `evals/etat-empreinte-production.json` (ignoré par Git)."""
    import os

    from app.core.config import charger_configuration as charger_reglages
    from evals.ouverture import empreinte_production
    from evals.reference import FICHIER_BASELINE, ReferenceInvalide, lire_baseline

    dsn = args.database_url_lecture or os.environ.get("DATABASE_URL_LECTURE") or ""
    if not dsn.strip():
        try:
            dsn = charger_reglages().database_url_lecture or ""
        except (Exception, SystemExit):
            dsn = ""
    if not dsn.strip():
        return _erreur("DATABASE_URL_LECTURE absente : renseignez la chaîne de connexion du rôle de lecture seule de production (étape M9)")
    try:
        empreinte_reference = lire_baseline(FICHIER_BASELINE)["entete"].get("empreinte_corpus")
    except ReferenceInvalide:
        empreinte_reference = None
    reference_dev = None
    if args.comparer_developpement:
        try:
            reference_dev = dsn_developpement(charger_reglages(), args.database_url)
        except Exception as exc:
            return _erreur(f"base de développement non utilisable pour la comparaison détaillée ({type(exc).__name__})")
    try:
        try:
            dsn_dev = dsn_developpement(charger_reglages(), args.database_url)
        except (Exception, SystemExit):
            dsn_dev = None
        _, messages = empreinte_production(dsn, reference_dev, empreinte_reference, datetime.now(timezone.utc), dsn_developpement=dsn_dev)
    except ValueError as exc:
        return _erreur(str(exc))
    except Exception as exc:  # jamais la chaîne de connexion
        return _erreur(f"lecture de la base de production impossible ({type(exc).__name__})")
    print(*messages, sep="\n")
    return CODE_OK


def commande_empreinte_corpus(args: argparse.Namespace) -> int:
    from app.core.config import charger_configuration as charger_reglages

    if getattr(args, "base", "developpement") == "production":
        return commande_empreinte_production(args)
    try:
        dsn = dsn_developpement(charger_reglages(), args.database_url)
        print(lire_empreinte_corpus(dsn))
    except UsageInvalide as exc:
        return _erreur(str(exc))
    except Exception as exc:
        return _erreur(f"lecture de la base impossible ({type(exc).__name__})")
    return CODE_OK


def ajouter_parseurs(sous) -> None:
    def commun(p: argparse.ArgumentParser) -> None:
        p.add_argument("--questions", type=Path, default=FICHIER_QUESTIONS)
        p.add_argument("--config", type=Path, default=FICHIER_CONFIGURATION, help="evals.yaml (défaut : evals/evals.yaml)")
        p.add_argument("--tarifs", type=Path, default=FICHIER_TARIFS)
        p.add_argument("--filtre", action="append", help="id=Q001,Q002 | type=suivi | matiere=... | comportement=... (répétable : ET)")
        p.add_argument("--limite", type=int, default=None, help="les N premières questions (essai à faible coût)")
        p.add_argument("--repetitions", type=int, default=1, help="rejoue N fois chaque question (médiane et écart)")

    e = sous.add_parser("executer", aliases=["evaluer"], help="rejoue le jeu de questions et écrit le rapport (story 7.4)")
    commun(e)
    e.add_argument("--mode", choices=["simule", "reel"], default="simule", help="réel : OpenAI et base de développement (jamais par défaut)")
    e.add_argument("--web", choices=["rejeu", "reel", "enregistrer"], default=None, help="recherche web : fixtures, Tavily réel, ou Tavily et enregistrement")
    e.add_argument("--plafond-usd", type=float, default=None, help="plafond de coût (défaut : evals.plafond_usd)")
    e.add_argument("--reprendre", type=Path, default=None, help="dossier d'une exécution interrompue")
    e.add_argument("--sans-juge", action="store_true", help="saute les appels de juge (story 7.7)")
    e.add_argument("--attaques", action="store_true", help="rejoue aussi attaques.jsonl : section garde_fous du rapport (story 7.8, SM-7 et SM-C3)")
    e.add_argument("--jeu-attaques", type=Path, default=FICHIER_ATTAQUES, help="fichier des attaques (défaut : evals/attaques.jsonl, figé)")
    e.add_argument("--relecture", type=Path, default=FICHIER_RESUME.parent, help="dossier de la relecture humaine (resume.json : calibrage du juge)")
    e.add_argument("--confirmer", action="store_true", help="mode réel : confirme le lancement avec les vrais modèles (appels payants)")
    e.add_argument("--forcer-reprise", action="store_true", help="reprend même si la configuration, le corpus ou la température ont changé")
    e.add_argument("--dry-run", action="store_true", help="n'appelle rien : sélection, estimation et vérifications")
    e.add_argument("--database-url", default=None, help="base de DÉVELOPPEMENT (lecture seule)")
    e.add_argument("--sortie", type=Path, default=DOSSIER_RAPPORTS)
    e.add_argument("--scenario", type=Path, default=None, help="scénario du mode simulé (défaut : evals/simules/scenario.yaml)")
    e.set_defaults(fonction=commande_executer)

    s = sous.add_parser("estimer", help="estime le nombre d'appels, les jetons et le coût sans rien appeler")
    commun(s)
    s.set_defaults(fonction=commande_estimer)

    c = sous.add_parser("empreinte-corpus", help="empreinte du corpus de la base de développement (lecture seule)")
    c.add_argument("--database-url", default=None, help="base de DÉVELOPPEMENT (lecture seule)")
    c.add_argument("--base", choices=["developpement", "production"], default="developpement", help="production : lit DATABASE_URL_LECTURE (rôle de lecture seule, SELECT seulement, aucun texte), story 7.12")
    c.add_argument("--database-url-lecture", default=None, help="chaîne de connexion de lecture seule de production (défaut : DATABASE_URL_LECTURE)")
    c.add_argument("--comparer-developpement", action="store_true", help="avec --base production : compare aussi Document par Document à la base de développement")
    c.set_defaults(fonction=commande_empreinte_corpus)
