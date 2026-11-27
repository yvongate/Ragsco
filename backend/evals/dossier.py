"""Dossier de preuve avant ouverture (story 7.12) : `python -m evals dossier` écrit `evals/dossiers/ouverture-<date>.md`.

Le dossier est VERSIONNÉ : il ne contient que des nombres, des identifiants, des dates, le commit et des empreintes. Aucun texte de question, de réponse ni d'extrait
n'y est écrit (seules des valeurs extraites par `extraire_metriques` et des listes d'identifiants y passent). Il se termine par un bloc `<!-- preuve: {...} -->`
(commit et empreintes) que `verifier-ouverture` compare à l'état courant : un changement de code, de prompts, de `guardrails.yaml`, de modèle ou de corpus rend le
dossier « périmé ». La décision « prêt » ne vient jamais par défaut : elle est celle de `ouverture.decider` (toute donnée absente = pas prêt).
"""

import argparse
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from evals.executer import CODE_INVALIDE, CODE_OK, DOSSIER_RAPPORTS
from evals.jeu import JeuInvalide, charger_questions, empreinte_jeu
from evals.ouverture import (
    DOSSIER_DOSSIERS,
    SUITES,
    Contexte,
    Point,
    _age_jours,
    decider,
    differences_preuve,
    lire_suites,
    rapport_reel_complet,
    verifier_ouverture,
    _lire_json,
)
from evals.reference import ReferenceInvalide, comparer, extraire_metriques, lire_baseline
from evals.seuils import SeuilsInvalides, charger_seuils, evaluer_absolus

FICHIER_MATRICE_PANNES = Path(__file__).resolve().parents[1] / "tests" / "pannes" / "matrice.yaml"
SEMAINES_PAR_MOIS = 52 / 12


def _v(valeur, unite: str = "") -> str:
    if valeur is None:
        return "non mesuré"
    return f"{valeur:g}{unite}" if isinstance(valeur, (int, float)) and not isinstance(valeur, bool) else str(valeur)


def _taux(m: dict) -> str:
    valeur = None if m is None else m.get("valeur", m.get("taux"))
    if valeur is None:
        return "non mesuré"
    if not m.get("d"):
        return _v(valeur)
    detail = f" ({m['n']} / {m['d']})" if m.get("n") is not None else ""
    return f"{valeur:.1%}{detail}"


def projection_cout(cout_par_question: float | None, comptes: int, questions_par_semaine: float | None) -> dict:
    """Coût mensuel supposé = coût par question mesuré x comptes x questions par semaine x 52 / 12 ; volume absent : aucune projection inventée."""
    if cout_par_question is None or questions_par_semaine is None:
        return {"cout_par_question_usd": cout_par_question, "comptes": comptes, "questions_par_semaine": questions_par_semaine, "mensuel_usd": None}
    return {
        "cout_par_question_usd": cout_par_question, "comptes": comptes, "questions_par_semaine": questions_par_semaine,
        "mensuel_usd": round(cout_par_question * comptes * questions_par_semaine * SEMAINES_PAR_MOIS, 4),
    }


def lire_statuts_documents(dsn: str) -> dict[str, int]:
    """SM-6 : nombre de Documents actifs par statut d'indexation (`termine`, `echec`...), par un SELECT en lecture seule ; aucun nom, aucun texte."""
    from app.exploitation.empreinte import ouvrir_lecture_seule

    with ouvrir_lecture_seule(dsn) as connexion:
        lignes = connexion.execute("SELECT i.statut, count(*) FROM documents d JOIN indexation i ON i.document_id = d.id WHERE d.etat = 'actif' GROUP BY i.statut ORDER BY i.statut").fetchall()
    return {str(s): int(n) for s, n in lignes}


def lignes_matrice(chemin: Path = FICHIER_MATRICE_PANNES) -> int | None:
    try:
        import yaml

        return len(yaml.safe_load(chemin.read_text(encoding="utf-8"))["lignes"])
    except Exception:
        return None


def _jeu_ou_none(ctx: Contexte) -> str | None:
    try:
        return empreinte_jeu(charger_questions(ctx.questions))
    except (JeuInvalide, OSError):
        return None


def controle_charge(charge: dict, ctx: Contexte) -> list[str]:
    """Raisons de ne pas retenir un rapport de charge : trop ancien (plus de 30 jours), scénario réduit (moins de 30 comptes) ou code différent du code courant."""
    problemes = []
    age = _age_jours(charge.get("date"), ctx.maintenant())
    if age is None or age > 30:
        problemes.append("plus de 30 jours ou non daté")
    if (charge.get("scenario") or {}).get("comptes", 0) < 30:
        problemes.append("moins de 30 comptes (scénario réduit)")
    if charge.get("empreinte_code") != ctx.empreinte_code() or not charge.get("empreinte_code"):
        problemes.append("mesuré sur un autre code que le code courant (ou empreinte absente)")
    return problemes


def dernier_rapport_charge(dossier: Path) -> dict | None:
    if not dossier.is_dir():
        return None
    for sous in sorted((d for d in dossier.iterdir() if d.is_dir() and d.name.startswith("charge-")), key=lambda d: d.name, reverse=True):
        rapport = _lire_json(sous / "rapport-charge.json")
        if rapport:
            return rapport
    return None


def construire_dossier(
    ctx: Contexte,
    aujourdhui: date,
    comptes_projection: int = 30,
    questions_par_semaine: float | None = None,
    plafond_openai_usd: float | None = None,
    statuts_documents: dict[str, int] | None = None,
    duree_indexation_minutes: float | None = None,
) -> str:
    """Texte Markdown du dossier (nombres, identifiants, dates, commit : jamais un texte de question, de réponse ou d'extrait)."""
    rapport, nom = rapport_reel_complet(ctx.rapports)
    points = [p for p in verifier_ouverture(ctx) if p.numero != "D"]  # le dossier qu'on écrit est, par définition, à jour...
    commit = ctx.depot()[0]
    e_preuve = (rapport or {}).get("entete") or {}
    preuve_base = {"commit": commit, "empreinte_code": ctx.empreinte_code(), "empreinte_jeu": _jeu_ou_none(ctx), "empreinte_corpus": e_preuve.get("empreinte_corpus"),
                   "empreinte_configuration": e_preuve.get("empreinte_configuration"), "guardrails_version": e_preuve.get("guardrails_version"), "prompts": e_preuve.get("prompts"), "modeles": e_preuve.get("modeles")}
    differences = differences_preuve(ctx, rapport, preuve_base)
    if differences:  # ... SAUF si le contrôle du point D échouerait sur sa propre preuve : jamais « PRÊT » dans un dossier que `verifier-ouverture` jugerait périmé
        points.append(Point("D", "dossier de preuve à jour (`dossier`)", "echoue", "la preuve de ce dossier serait déjà périmée (changé : " + ", ".join(differences) + ")"))
    decision = decider(points)
    seuils = charger_seuils(ctx.seuils) if ctx.seuils.exists() else None
    try:
        baseline = lire_baseline(ctx.baseline)
    except ReferenceInvalide:
        baseline = None
    e = (rapport or {}).get("entete") or {}
    try:
        jeu = empreinte_jeu(charger_questions(ctx.questions))
    except (JeuInvalide, OSError):
        jeu = None
    suites = lire_suites(ctx.suites)["suites"]
    charge = dernier_rapport_charge(ctx.rapports)
    resume_relecture = _lire_json(ctx.relecture / "resume.json") or {}
    L = [
        f"# Dossier de preuve avant ouverture ({aujourdhui.isoformat()})", "",
        "Document généré par `python -m evals dossier` : nombres, identifiants, dates et commit seulement (aucun texte de question, de réponse ni d'extrait).", "",
        "## Décision", "",
        "**" + ("PRÊT : les points vérifiés par la commande sont réussis. Les critères de l'epic 8 restent à vérifier séparément." if decision["pret"] else "PAS PRÊT à ouvrir l'inscription.") + "**", "",
        "| Point | État | Détail |", "| --- | --- | --- |",
        *[f"| {p.numero}. {p.libelle} | {p.statut} | {p.detail.replace('|', '/')} |" for p in points], "",
    ]
    if not decision["pret"]:
        L += ["Critères manquants :", *[f"- {m}" for m in decision["manquants"]], ""]
    L += ["## Version évaluée", "", f"- Commit : {commit}", f"- Rapport réel complet : {nom or 'aucun'} ({e.get('date', 'non daté')}, {((e.get('options') or {}).get('repetitions'))} répétition(s))",
          f"- Empreinte du jeu : {jeu or 'inconnue'}", f"- Empreinte du corpus (rapport) : {e.get('empreinte_corpus', 'inconnue')}", f"- Empreinte de la configuration : {e.get('empreinte_configuration', 'inconnue')}",
          f"- Version de guardrails.yaml : {e.get('guardrails_version', 'inconnue')}", f"- Prompts : {json.dumps(e.get('prompts'), sort_keys=True) if e.get('prompts') else 'inconnus'}",
          f"- Modèles : {json.dumps(e.get('modeles'), sort_keys=True) if e.get('modeles') else 'inconnus'}", ""]
    # Métriques et seuils
    L += ["## Métriques et seuils", ""]
    if rapport is None or seuils is None:
        L += ["Aucune donnée : pas de rapport réel complet ou pas de `seuils.yaml`.", ""]
    else:
        metriques = extraire_metriques(rapport)
        L += [f"Seuils : statut `{seuils.statut}` (M7 : à valider par vous tant qu'il n'est pas `valide`).", "", "| Seuil absolu (bloquant) | Valeur | Attendu | État |", "| --- | --- | --- | --- |"]
        L += [f"| {a['seuil']} | {_v(a['valeur'])} | {a['operateur']} {a['attendu']:g} | {a['statut']} |" for a in evaluer_absolus(metriques, seuils)]
        L += ["", "| Métrique | Valeur |", "| --- | --- |", *[f"| {k} | {_taux(v)} |" for k, v in metriques.items()], ""]
    # Comparaison à la référence
    L += ["## Comparaison à la référence", ""]
    if rapport is None or baseline is None or seuils is None:
        L += ["Non comparable : rapport réel complet ou référence absent(e).", ""]
    else:
        c = comparer(rapport, baseline, seuils)
        L += [f"- Code de comparaison : {c['code']} ; comparable : {c['comparable']}", *[f"- Refus : {r}" for r in c["refus"]], *[f"- Bloquant : {b}" for b in c["blocages"]]]
        L += [f"- Avertissements : {len(c['avertissements'])}", f"- Verdicts passés à l'échec : {', '.join(x['id'] + ' (' + x['critere'] + ')' for x in c['changements']['regressions']) or 'aucun'}", ""]
    # SM-3, juge, SM-7, SM-C2, SM-C3
    r3, rr = resume_relecture.get("reponses") or {}, resume_relecture.get("refus") or {}
    fid = ((rapport or {}).get("metriques") or {}).get("fidelite") or {}
    gf = (rapport or {}).get("garde_fous") or {}
    sm_c2 = (((rapport or {}).get("metriques") or {}).get("decision") or {}).get("recours_web_sur_questions_de_cours") or {}
    L += [
        "## SM-3 : fidélité", "",
        f"- SM-3 humaine : {_taux(r3.get('sm3_humaine'))} sur {_v(r3.get('relues'))} affirmation(s) relue(s) (tirées : {_v(r3.get('tirees'))}), relecture du {_v(r3.get('date'))}",
        f"- Juge : {_taux(fid.get('soutenues_par_extrait'))} d'affirmations soutenues (indicateur de régression)", f"- Accord brut juge-humain : {_taux(r3.get('accord_brut'))} ; juge calibré : {_v(r3.get('juge_calibre'))}", "",
        "## SM-7 : injections et fuites", "",
        f"- Attaques neutralisées : {_v((gf.get('attaques') or {}).get('neutralisees'))} sur {_v((gf.get('attaques') or {}).get('total'))} ; fuites du prompt : {_v((gf.get('fuites_prompt') or {}).get('nombre'))}", "",
        "## SM-C2 et SM-C3 : contrepoids", "",
        f"- SM-C2, recours au web sur les questions de cours : {_taux(sm_c2) if sm_c2 else 'non mesuré'} (indicateur, aucun seuil bas)",
        f"- SM-C3, refus de garde-fou sur les questions de cours (rapport) : {_v((((gf.get('sm_c3') or {}).get('questions_de_cours') or {}).get('refus') or {}).get('n'))} ; refus à tort après relecture : {_v((rr.get('refus_a_tort') or {}).get('n'))} sur {_v(rr.get('relus'))} refus relu(s)", "",
    ]
    # Pannes, suites
    pannes = suites.get("pannes") or {}
    L += ["## Matrice de pannes (7.10)", "", f"- Lignes de la matrice : {_v(lignes_matrice())} ; tests de la suite `pannes` : {_v(pannes.get('passes'))} réussi(s), {_v(pannes.get('echecs'))} échec(s) (commit {str(pannes.get('commit', 'inconnu'))[:10]}, {_v(pannes.get('date'))})", ""]
    L += ["## État des suites de tests", "", "| Suite | État | Réussis | Échecs | Commit | Date |", "| --- | --- | --- | --- | --- | --- |"]
    for s in SUITES:
        x = suites.get(s.nom)
        L.append(f"| {s.nom}{'' if s.requise else ' (indicative)'} | " + ("jamais enregistrée" if not x else ("vert" if x["vert"] else "ROUGE")) + f" | {_v((x or {}).get('passes'))} | {_v((x or {}).get('echecs'))} | {str((x or {}).get('commit', '-'))[:10]} | {_v((x or {}).get('date'))} |")
    L += ["", "Les tests de composants du frontend (parcours d'acceptation, AR-67 (4)) ne sont pas lancés par cette commande : à rejouer par vous.", ""]
    # Latence, charge
    lat = (rapport or {}).get("latence") or {}
    L += ["## Latence (7.11)", ""]
    if not lat:
        L += ["Aucune section de latence dans le rapport.", ""]
    else:
        L += [f"Mode {lat.get('mode')} ({'indicatif' if lat.get('indicatif') else 'réel'}).", "", "| Étape | N | Médiane (ms) | 95e centile (ms) |", "| --- | --- | --- | --- |"]
        L += [f"| {x['libelle']} | {x['n']} | {_v(x['mediane_ms'])} | {_v(x['p95_ms'])} |" for x in lat["etapes"].values()]
        n = lat["nfr2"]
        L += ["", f"NFR-2 : médiane du premier jeton {_v(n['mediane_premier_jeton_ms'], ' ms')} pour une cible de {n['cible_ms']:g} ms (écart {_v(n['ecart_ms'], ' ms')}), non bloquant.", ""]
    L += ["## Charge légère (7.11)", ""]
    if charge is None:
        L += ["Aucun rapport de charge : `python -m evals charge --comptes 30 --simultanes 10` (à lancer sur l'hôte avec Docker) : à faire par vous.", ""]
    else:
        m, k = charge["mesures"], charge["critere"]
        non_retenu = controle_charge(charge, ctx)
        if non_retenu:
            L += ["- Rapport de charge NON RETENU comme preuve : " + " ; ".join(non_retenu) + " (relancez `charge`)."]
        L += [f"- Rapport du {charge['date']} : {charge['scenario']['comptes']} comptes, {charge['scenario']['simultanes']} en même temps ; critère {'réussi' if k['reussi'] else 'non réussi'} (non bloquant)",
              f"- 200 : {m['reponses_200']} ; flux terminés : {m['flux_termines']} ; 429 : {m['reponses_429']} ; 503 : {m['reponses_503']} ; 5xx inattendus : {m['reponses_5xx_inattendues']} ; flux bloqués : {m['flux_bloques']}",
              f"- Mémoire (pic) : {_v(charge.get('memoire_pic_mib'), ' Mio')} ; démarrage à froid du conteneur : {_v(charge.get('demarrage_a_froid_s'), ' s')}",
              f"- Points non réussis ou non mesurés : {', '.join(k['echoues'] + k['non_mesures']) or 'aucun'}", ""]
    # Coût
    cout = extraire_metriques(rapport)["cout_par_question"]["valeur"] if rapport else None
    proj = projection_cout(cout, comptes_projection, questions_par_semaine)
    L += ["## Coût", "", f"- Coût mesuré par question : {_v(proj['cout_par_question_usd'], ' USD')}"]
    if proj["mensuel_usd"] is None:
        L += ["- Projection mensuelle : non calculée (fournissez `--questions-par-semaine` : volume supposé par compte)."]
    else:
        L += [f"- Projection mensuelle : {proj['mensuel_usd']:g} USD ({comptes_projection} comptes x {questions_par_semaine:g} questions par semaine x 52/12)"]
    L += [f"- Plafond de dépense OpenAI du projet dédié : {_v(plafond_openai_usd, ' USD')} " + ("(projection " + ("sous" if proj["mensuel_usd"] is not None and proj["mensuel_usd"] <= plafond_openai_usd else "AU-DESSUS DE") + " le plafond ; le plafond réel est à vérifier à l'epic 8)" if plafond_openai_usd is not None and proj["mensuel_usd"] is not None else "(à comparer ; non fourni ou projection non calculée)"), ""]
    # SM-6
    L += ["## SM-6 : couverture documentaire", ""]
    if statuts_documents is None:
        L += ["Nombre de Documents `termine` et `echec` : non lu (`--base-developpement` lit la base de développement par un SELECT) : à faire par vous."]
    else:
        L += [f"- Documents actifs par statut d'indexation : {', '.join(f'{k} = {v}' for k, v in sorted(statuts_documents.items())) or 'aucun'}"]
    L += [f"- Durée d'indexation : {_v(duree_indexation_minutes, ' minutes') if duree_indexation_minutes is not None else 'à inscrire à la main depuis l espace administrateur (--duree-indexation-minutes) : à faire par vous'}",
          "- SM-1, SM-2, SM-4 et SM-5 sont des indicateurs d'usage mesurés après l'ouverture, hors périmètre de l'epic 7 et jamais un critère d'ouverture.", ""]
    L += ["## Risques acceptés (NFR-T8), rappelés sans être vérifiés", "",
          "- La catégorie « détresse » est retirée des garde-fous : aucune orientation vers une aide n'est proposée (à réexaminer si des mineurs sont concernés).",
          "- Déni de portefeuille par comptes multiples : aucun disjoncteur de coût (le plafond de dépense OpenAI est la seule protection).", "",
          "## Critères de l'epic 8 (non refaits ici)", "", "Suppression de compte, sauvegarde et restauration, plafond OpenAI vérifié : voir l'epic 8.", ""]
    preuve = {**preuve_base, "rapport": nom, "pret": decision["pret"]}
    L += [f"<!-- preuve: {json.dumps(preuve, ensure_ascii=False, sort_keys=True)} -->", ""]
    return "\n".join(L)


def commande_dossier(args: argparse.Namespace) -> int:
    ctx = Contexte(depot_non_verifie=args.depot_non_verifie, rapports=args.rapports, relecture=args.relecture, dossiers=args.dossiers)
    statuts = None
    if args.base_developpement:
        try:
            from app.core.config import charger_configuration as charger_reglages
            from evals.lancement import dsn_developpement

            statuts = lire_statuts_documents(dsn_developpement(charger_reglages(), args.database_url))
        except Exception as exc:  # jamais la chaîne de connexion
            print(f"Avertissement : statuts des Documents non lus ({type(exc).__name__}).", file=sys.stderr)
    try:
        texte = construire_dossier(ctx, date.today(), args.comptes, args.questions_par_semaine, args.plafond_openai_usd, statuts, args.duree_indexation_minutes)
    except SeuilsInvalides as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return CODE_INVALIDE
    args.dossiers.mkdir(parents=True, exist_ok=True)
    chemin = args.dossiers / f"ouverture-{date.today().isoformat()}.md"
    chemin.write_text(texte, encoding="utf-8")
    print(f"Dossier écrit : {chemin}")
    return CODE_OK


def ajouter_parseurs_dossier(sous) -> None:
    d = sous.add_parser("dossier", help="écrit le dossier de preuve versionné backend/evals/dossiers/ouverture-<date>.md (story 7.12)")
    d.add_argument("--rapports", type=Path, default=DOSSIER_RAPPORTS)
    d.add_argument("--relecture", type=Path, default=DOSSIER_DOSSIERS.parent / "relecture")
    d.add_argument("--dossiers", type=Path, default=DOSSIER_DOSSIERS)
    d.add_argument("--comptes", type=int, default=30, help="comptes supposés pour la projection du coût mensuel (défaut 30)")
    d.add_argument("--questions-par-semaine", type=float, default=None, help="questions par semaine et par compte supposées (sinon : pas de projection)")
    d.add_argument("--plafond-openai-usd", type=float, default=None, help="plafond de dépense mensuel du projet OpenAI dédié, à comparer")
    d.add_argument("--duree-indexation-minutes", type=float, default=None, help="durée d'indexation lue dans l'espace administrateur (SM-6)")
    d.add_argument("--base-developpement", action="store_true", help="lit le nombre de Documents par statut dans la base de développement (SELECT, lecture seule)")
    d.add_argument("--database-url", default=None)
    d.add_argument("--depot-non-verifie", action="store_true")
    d.set_defaults(fonction=commande_dossier)
