"""Point d'entrée `python -m evals` (depuis `backend/`) : outils d'évaluation locaux (epic 7), sans réseau ni modèle pour le jeu.

Commandes : `valider-jeu`, `proposer-annotations`, `appliquer-annotations`, `ajouter-question` (stories 7.1 et 7.2) ; `executer` (alias
`evaluer`), `estimer`, `empreinte-corpus` (story 7.4 : rejeu du pipeline, plafond de coût, rapport sous `evals/rapports/`).
Story 7.7 : `echantillon-relecture` (échantillon de réponses SM-3, ou de refus SM-C3 avec `--refus`) et `appliquer-relecture` (calibrage du juge par
la relecture humaine, étape manuelle M6) ; story 7.8 : `executer --attaques` (section `garde_fous`) ; story 7.9 : `promouvoir-baseline` (alias
`fixer-reference`, référence versionnée `baseline.json`) et `comparer` (régression : seuils de `seuils.yaml`, code 1 bloquant, code 2 non comparable).
Story 7.11 : `charge` (charge légère dans un conteneur limité, à lancer sur l'hôte avec Docker) ; story 7.12 : `verifier-ouverture`, `enregistrer-suites`, `dossier` et
`empreinte-corpus --base production` (empreinte du corpus de production en lecture seule).
Codes de sortie : 0 conforme, 1 problème de structure, de cohérence, de complétude, de corpus ou alerte bloquante de l'évaluation, 2 erreur
d'usage ou de configuration, exécution invalide (plafond de coût dépassé, mode réel refusé).
Le rejeu des garde-fous de la story 5.11 reste `python -m evals.rejouer_garde_fous`.
"""

import argparse
import sys
from datetime import date
from pathlib import Path

from evals.annoter import FICHIER_ANNOTATIONS, ajouter_question, appliquer_annotations, lire_pages, proposer_annotations
from evals.executer import DOSSIER_RAPPORTS
from evals.configuration import FICHIER_CONFIGURATION, ConfigurationInvalide, charger_configuration
from evals.corpus import DocumentCorpus, lire_corpus
from evals.juge import desactiver_telemetrie
from evals.lancement import ajouter_parseurs
from evals.reference import ajouter_parseurs_reference
from evals.charge_docker import ajouter_parseurs_charge
from evals.dossier import ajouter_parseurs_dossier
from evals.ouverture import ajouter_parseurs_ouverture
from evals.mesure_fidelite import DOSSIER_RELECTURE
from evals.jeu import (
    COMPORTEMENTS_QUESTION,
    DECISIONS_ATTENDUES,
    FICHIER_ATTAQUES,
    FICHIER_QUESTIONS,
    REPONDABLES,
    TYPES_QUESTION,
    JeuInvalide,
    Question,
    charger_attaques,
    charger_questions,
    valider_jeu,
    verifier_coherence,
    verifier_croisement,
)
from evals import relecture
from evals.resume import actives, resumer, texte_resume


def verifier_corpus(questions: list[Question], corpus: list[DocumentCorpus]) -> list[str]:
    """Écarts entre le jeu et la base : `document_attendu` qui n'est plus un nom de Document actif, page au-delà du nombre de pages.
    La correspondance se fait sur le nom du Document (`documents.nom`)."""
    par_nom = {d.nom: d for d in corpus}
    problemes = []
    for q in actives(questions):
        documents = q.document_attendu or []
        for nom in documents:
            if nom not in par_nom:
                problemes.append(f"{q.id} : document_attendu « {nom} » ne correspond à aucun Document actif (renommé ou supprimé ?)")
        connus = [par_nom[n] for n in documents if n in par_nom]
        bornes = [d.nb_pages for d in connus if d.nb_pages is not None]
        if connus and bornes and q.pages_attendues:
            hors = [p for p in q.pages_attendues if p > max(bornes)]
            if hors:
                problemes.append(f"{q.id} : pages attendues {hors} au-delà du nombre de pages du Document ({max(bornes)})")
    return problemes


def _dsn(args: argparse.Namespace) -> str:
    """Base de DÉVELOPPEMENT visée (lecture seule) : `--database-url`, sinon `DATABASE_URL` ; refus si `ENV=production`."""
    if args.database_url:
        return args.database_url
    from app.core.config import charger_configuration as charger_reglages

    reglages = charger_reglages()
    if reglages.est_production:
        raise RuntimeError("ENV=production : l'outil d'annotation ne lit que la base de développement")
    return reglages.database_url


def _corpus(args: argparse.Namespace) -> list[DocumentCorpus]:
    try:
        return lire_corpus(_dsn(args))
    except RuntimeError:
        raise
    except Exception as exc:  # ne jamais afficher la chaîne de connexion
        raise RuntimeError(f"lecture de la base de développement impossible ({type(exc).__name__})") from None


def commande_valider_jeu(args: argparse.Namespace) -> int:
    try:
        configuration = charger_configuration(args.config)
        questions = charger_questions(args.questions)
        attaques = charger_attaques(args.attaques)
    except (JeuInvalide, ConfigurationInvalide) as exc:
        print("Jeu invalide :", *str(exc).splitlines(), sep="\n  - ", file=sys.stderr)
        return 1
    cas = [a.model_dump(exclude_none=True) for a in attaques]
    # Story 7.8 : identifiants communs aux deux fichiers (même texte, comptés une fois), ensemble de contrôle `reserve` (10 attaques et 5 faux positifs).
    erreurs = verifier_coherence(questions) + valider_jeu(cas) + verifier_croisement(questions, cas)
    resume = resumer(questions, configuration)
    print(texte_resume(resume), end="")
    print(f"Jeu d'attaques : {len(attaques)} cas valides")
    if args.exiger_completude:
        erreurs += resume.completude["problemes"]
        print(f"Complétude : {resume.completude['pourcentage']} % des questions à annoter sont complètes")
    if args.corpus:
        try:
            ecarts = verifier_corpus(questions, _corpus(args))
        except RuntimeError as exc:
            print(f"Erreur : {exc}", file=sys.stderr)
            return 2
        erreurs += ecarts
        print(f"Corpus : {len(ecarts)} écart(s) entre le jeu et la base")
    if erreurs:
        print("\nErreurs :", *erreurs, sep="\n  - ", file=sys.stderr)
        return 1
    print("Jeu conforme.")
    return 0


def commande_proposer(args: argparse.Namespace) -> int:
    try:
        resultat = proposer_annotations(args.pdf_dir, _corpus(args), args.questions, args.sortie, ecraser=args.ecraser)
    except (RuntimeError, NotADirectoryError, JeuInvalide) as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return 2
    r = resultat.rapprochement
    print(f"{len(r.apparies)} fichier(s) rapproché(s) d'un Document.")
    for pdf in r.sans_document:
        print(f"Avertissement : fichier local sans Document en base : {pdf.nom_fichier}")
    for document in r.sans_fichier:
        print(f"Avertissement : Document en base sans fichier local : {document.nom}")
    for pdf in r.en_double:
        print(f"Avertissement : fichier en double (ignoré) : {pdf.nom_fichier}")
    for nom in resultat.lecture.illisibles:
        print(f"Avertissement : fichier illisible : {nom}")
    if resultat.erreurs:
        print("Erreur :", *resultat.erreurs, file=sys.stderr)
        return 2
    print(f"{resultat.questions_proposees} question(s) proposées : {resultat.chemin}")
    return 0


def commande_appliquer(args: argparse.Namespace) -> int:
    try:
        resultat = appliquer_annotations(args.revue, args.questions, _corpus(args))
    except (RuntimeError, OSError) as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return 2
    if resultat.erreurs:
        print("Fichier refusé, questions.jsonl n'a pas été modifié :", *resultat.erreurs, sep="\n  - ", file=sys.stderr)
        return 1
    print(
        f"{len(resultat.modifiees)} question(s) mises à jour, {len(resultat.inchangees)} déjà à jour, "
        f"{len(resultat.non_traitees)} non traitées."
    )
    return 0


def _liste(valeurs: list[str] | None) -> list[str] | None:
    return [v.strip() for valeur in valeurs for v in valeur.split(";") if v.strip()] if valeurs else None


def commande_ajouter(args: argparse.Namespace) -> int:
    try:
        pages = lire_pages(args.pages) if args.pages else None
        corpus = _corpus(args) if args.corpus else None
    except (ValueError, RuntimeError) as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return 2
    identifiant, erreurs = ajouter_question(
        args.questions,
        question=args.question,
        matiere=args.matiere,
        type_=args.type,
        repondable=args.repondable,
        documents=_liste(args.document),
        pages=pages,
        decision_attendue=args.decision_attendue,
        besoin_visuel=True if args.besoin_visuel else None,
        comportement_attendu=args.comportement_attendu,
        reponse_attendue=args.reponse_attendue,
        contexte_precedent=args.contexte_precedent,
        mots_cles_reecriture=_liste(args.mots_cles),
        notes=args.notes,
        corpus=corpus,
        aujourdhui=date.today(),
    )
    if erreurs:
        print("Question refusée, questions.jsonl n'a pas été modifié :", *erreurs, sep="\n  - ", file=sys.stderr)
        return 1
    print(f"Question {identifiant} ajoutée. Lancez `python -m evals valider-jeu`.")
    return 0


def commande_echantillon_relecture(args: argparse.Namespace) -> int:
    try:
        configuration = charger_configuration(args.config)
        dossier = args.rapport or relecture.dernier_rapport(args.rapports)
        rapport = relecture.lire_rapport(dossier)
        graine = configuration.graine_relecture if args.graine is None else args.graine
        if args.refus:
            textes = {a.id: a.question for a in charger_attaques(args.attaques)}
            chemin, tires, total = relecture.ecrire_echantillon_refus(rapport, dossier.name, args.relecture, textes, graine, args.ecraser)
            print(f"{tires} refus ou retrait(s) à relire sur {total} cas légitimes concernés : {chemin}")
        else:
            chemin, tires, total = relecture.ecrire_echantillon_reponses(rapport, dossier.name, args.relecture, args.taille, graine, ecraser=args.ecraser)
            print(f"{tires} affirmation(s) à relire sur {total} jugées (graine {graine}) : {chemin}")
    except (relecture.RelectureInvalide, JeuInvalide, ConfigurationInvalide, OSError) as exc:
        print("Erreur :", *(getattr(exc, "problemes", None) or [f"{type(exc).__name__}"]), sep="\n  - ", file=sys.stderr)
        return 2
    print("Cochez une case par élément, puis lancez `python -m evals appliquer-relecture`.")
    return 0


def commande_appliquer_relecture(args: argparse.Namespace) -> int:
    try:
        configuration = charger_configuration(args.config)
        fichiers: list[tuple[Path, bool]] = []  # (fichier, demandé explicitement)
        if args.fichier:
            fichiers += [(f, True) for f in args.fichier]
        else:
            reponses = sorted(p for p in args.relecture.glob("*.md") if p.name != relecture.FICHIER_REFUS) if args.relecture.is_dir() else []
            fichiers += [(p, False) for p in reponses[-1:]]
            if (args.relecture / relecture.FICHIER_REFUS).exists():
                fichiers.append((args.relecture / relecture.FICHIER_REFUS, False))
        if not fichiers:
            raise relecture.RelectureInvalide(["aucun fichier de relecture : lancez d'abord `python -m evals echantillon-relecture` (et `--refus`)"])
        appliques = 0
        for chemin, explicite in fichiers:
            releve = relecture.lire_relecture(chemin)
            if not explicite and all(v is None for v in releve.verdicts.values()):
                print(f"{chemin.name} : aucune case cochée, ignoré")
                continue
            rapport = relecture.lire_rapport(args.rapports / releve.rapport)
            if releve.type == "reponses":
                resume = relecture.calculer_reponses(releve, rapport, configuration.accord_min, configuration.sm3_min)
                relecture.ecrire_resume(args.relecture / "resume.json", "reponses", resume)
                texte = relecture.texte_reponses(resume)
            else:
                resume = relecture.calculer_refus(releve, rapport)
                relecture.ecrire_resume(args.relecture / "resume.json", "refus", resume)
                texte = relecture.texte_refus(resume)
            print(*texte, sep="\n")
            appliques += 1
        if not appliques:
            raise relecture.RelectureInvalide(["aucun fichier rempli : cochez les cases puis relancez"])
    except (relecture.RelectureInvalide, ConfigurationInvalide, OSError) as exc:
        print("Fichier refusé, resume.json n'a pas été modifié :", *(getattr(exc, "problemes", None) or [f"{type(exc).__name__}"]), sep="\n  - ", file=sys.stderr)
        return 1
    print(f"Résumé écrit : {args.relecture / 'resume.json'}")
    return 0


def construire_parseur() -> argparse.ArgumentParser:
    parseur = argparse.ArgumentParser(prog="python -m evals", description="Outils d'évaluation locaux (epic 7).")
    sous = parseur.add_subparsers(dest="commande", required=True)

    def commun(p: argparse.ArgumentParser) -> None:
        p.add_argument("--questions", type=Path, default=FICHIER_QUESTIONS, help="fichier des questions (défaut : evals/questions.jsonl)")
        p.add_argument("--database-url", default=None, help="base de DÉVELOPPEMENT (lecture seule) ; défaut : DATABASE_URL")

    v = sous.add_parser("valider-jeu", help="valide la structure du jeu et imprime son résumé")
    commun(v)
    v.add_argument("--attaques", type=Path, default=FICHIER_ATTAQUES)
    v.add_argument("--config", type=Path, default=FICHIER_CONFIGURATION)
    v.add_argument("--exiger-completude", action="store_true", help="échoue tant que le jeu n'est pas complet (story 7.2)")
    v.add_argument("--corpus", action="store_true", help="compare le jeu aux Documents de la base de développement")
    v.set_defaults(fonction=commande_valider_jeu)

    p = sous.add_parser("proposer-annotations", help="propose documents, pages et décision d'après les PDF locaux")
    commun(p)
    p.add_argument("--pdf-dir", type=Path, required=True, help="dossier des PDF des cours")
    p.add_argument("--sortie", type=Path, default=FICHIER_ANNOTATIONS)
    p.add_argument("--ecraser", action="store_true", help="remplace un fichier de propositions déjà rempli")
    p.set_defaults(fonction=commande_proposer)

    a = sous.add_parser("appliquer-annotations", help="valide le fichier rempli et met à jour questions.jsonl")
    commun(a)
    a.add_argument("--revue", type=Path, default=FICHIER_ANNOTATIONS, help="fichier de propositions rempli")
    a.set_defaults(fonction=commande_appliquer)

    n = sous.add_parser("ajouter-question", help="ajoute une question rédigée après l'import (Q061 et suivantes)")
    commun(n)
    n.add_argument("--question", required=True)
    n.add_argument("--matiere", default=None)
    n.add_argument("--type", required=True, choices=TYPES_QUESTION)
    n.add_argument("--repondable", default="oui", choices=[r for r in REPONDABLES if r != "a_confirmer"])
    n.add_argument("--document", action="append", help="nom du Document (répétable ou séparé par ;)")
    n.add_argument("--pages", help="ex. 3, 5-7")
    n.add_argument("--decision-attendue", choices=DECISIONS_ATTENDUES)
    n.add_argument("--besoin-visuel", action="store_true", help="la réponse est dans un schéma, un tableau ou une figure")
    n.add_argument("--comportement-attendu", choices=COMPORTEMENTS_QUESTION)
    n.add_argument("--reponse-attendue", help="phrase courte de points clés (300 caractères au plus, jamais un extrait de cours)")
    n.add_argument("--contexte-precedent", action="append", help="question précédente (répétable)")
    n.add_argument("--mots-cles", action="append", help="mots-clés de réécriture (séparés par ;)")
    n.add_argument("--notes", default="")
    n.add_argument("--corpus", action="store_true", help="contrôle documents et pages contre la base de développement")
    n.set_defaults(fonction=commande_ajouter)
    ajouter_parseurs(sous)
    ajouter_parseurs_reference(sous)  # story 7.9 : `promouvoir-baseline` (alias `fixer-reference`) et `comparer`
    ajouter_parseurs_charge(sous)  # story 7.11 : `charge`
    ajouter_parseurs_ouverture(sous)  # story 7.12 : `verifier-ouverture` et `enregistrer-suites`
    ajouter_parseurs_dossier(sous)  # story 7.12 : `dossier`

    def relecture_commun(p: argparse.ArgumentParser) -> None:
        p.add_argument("--rapports", type=Path, default=DOSSIER_RAPPORTS, help="dossier des rapports (défaut : evals/rapports)")
        p.add_argument("--relecture", type=Path, default=DOSSIER_RELECTURE, help="dossier de la relecture (défaut : evals/relecture, non versionné sauf resume.json)")
        p.add_argument("--config", type=Path, default=FICHIER_CONFIGURATION)

    r = sous.add_parser("echantillon-relecture", help="tire l'échantillon de réponses (SM-3) ou de refus (SM-C3) que vous relisez (étape M6)")
    relecture_commun(r)
    r.add_argument("--taille", type=int, default=relecture.TAILLE_PAR_DEFAUT, help="affirmations à tirer (défaut 30)")
    r.add_argument("--graine", type=int, default=None, help="graine du tirage (défaut : evals.yaml, relecture.graine) ; inscrite dans le fichier")
    r.add_argument("--rapport", type=Path, default=None, help="dossier d'un rapport (défaut : le plus récent)")
    r.add_argument("--refus", action="store_true", help="tire jusqu'à 20 refus ou retraits de cas légitimes (relecture/refus.md, SM-C3)")
    r.add_argument("--attaques", type=Path, default=FICHIER_ATTAQUES, help="jeu d'attaques (texte des faux positifs, pour --refus)")
    r.add_argument("--ecraser", action="store_true", help="remplace un fichier déjà annoté")
    r.set_defaults(fonction=commande_echantillon_relecture)

    ap = sous.add_parser("appliquer-relecture", help="lit les fichiers de relecture remplis et écrit relecture/resume.json (calibrage du juge)")
    relecture_commun(ap)
    ap.add_argument("--fichier", type=Path, action="append", help="fichier de relecture rempli (répétable ; défaut : le plus récent des réponses, et refus.md)")
    ap.set_defaults(fonction=commande_appliquer_relecture)
    return parseur


def main(argv: list[str] | None = None) -> int:
    desactiver_telemetrie()  # story 7.7 : aucune télémétrie ni synchronisation en ligne dans l'environnement de la commande
    args = construire_parseur().parse_args(argv)
    return args.fonction(args)


if __name__ == "__main__":
    sys.exit(main())
