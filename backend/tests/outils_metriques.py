"""Traces et questions fabriquées pour les tests des métriques (stories 7.5 et 7.6) : aucune base, aucun réseau, aucun modèle."""

from evals.jeu import Question

BASE = {
    "matiere": "Réseaux", "type": "definition", "source": "liste_utilisateur", "repondable": "oui", "document_attendu": None,
    "pages_attendues": None, "reponse_attendue": None, "notes": "", "contexte_precedent": None,
    "comportement_attendu": "reponse_sourcee_cours",
}  # fmt: skip


def question(identifiant: str, **champs) -> Question:
    valeurs = {**BASE, "id": identifiant, "question": f"Question {identifiant} ?", **champs}
    return Question(**valeurs)


def annotee(identifiant: str, docs, pages, **champs) -> Question:
    """Question annotée et validée (récupération mesurable)."""
    valeurs = {
        "document_attendu": docs, "pages_attendues": pages, "statut_annotation": "valide", "decision_attendue": "cours", "valide_le": "2026-11-15", **champs,
    }  # fmt: skip
    return question(identifiant, **valeurs)


def passage(n: int, doc: str = "Z", page: int | None = None, modalite: str = "texte") -> dict:
    return {"passage_id": f"p{n}", "nom_document": doc, "page": page if page is not None else 100 + n, "rang": n + 1, "modalite": modalite}


def fusion(bons: dict[int, tuple] | None = None, n: int = 20) -> list[dict]:
    """`n` passages ; `bons` : indice (à partir de 0) -> (document, page[, modalité])."""
    liste = [passage(i) for i in range(n)]
    for i, (doc, page, *reste) in (bons or {}).items():
        liste[i] = passage(i, doc, page, *(reste or ["texte"]))
    return liste


def trace(passages: list[dict], notes: dict[int, int] | None = None, **champs) -> dict:
    """Trace d'une question : notes par indice (0 par défaut), retenus calculés comme le pipeline (note décroissante, notes > 0, 5 au plus)."""
    liste = [(notes or {}).get(i, 0) for i in range(len(passages))]
    ordre = sorted(range(len(passages)), key=lambda i: (-liste[i], i))
    retenus = [{**passages[i], "note": liste[i]} for i in ordre if liste[i] > 0][:5]
    base = {
        "question_autonome": None,
        "passages_fusion": passages,
        "notes": [{"passage_id": p["passage_id"], "note": liste[i]} for i, p in enumerate(passages)],
        "passages_retenus": retenus,
        "longueurs_passages": {p["passage_id"]: 500 for p in passages},
        "decision": "cours",
        "web": {"consulte": False, "requete": None, "nb_resultats": 0, "resultats": [], "non_consulte": False},
        "texte_final": "",
        "sources": [],
        "retrait": None,
    }
    return {**base, **champs}


def source(ordre: int, pid: str, type_: str = "cours", debut: int = 0, fin: int = 100) -> dict:
    return {"type": type_, "ordre": ordre, "passage_id": pid, "nom_document": "Z", "page_ou_section": "p. 1", "extrait_debut": debut, "extrait_fin": fin}


def source_web(ordre: int, url: str) -> dict:
    return {"type": "web", "ordre": ordre, "domaine": "exemple.org", "url": url, "titre": "t", "extrait_partiel": False}


def web(*urls: str, non_consulte: bool = False) -> dict:
    return {"consulte": bool(urls) and not non_consulte, "requete": "r", "nb_resultats": len(urls), "resultats": [{"url": u} for u in urls], "non_consulte": non_consulte}


def entree(t: dict, statut: str = "ok", issue: str = "ok", statut_execution: str = "evalue", code_erreur: str | None = None) -> list[dict]:
    """Liste d'une entrée d'exécution (une répétition) telle que la lit `calculer_metriques`."""
    return [{
        "statut_execution": statut_execution, "statut": statut, "issue": issue, "decision": t.get("decision"), "code_erreur": code_erreur, "trace": t,
    }]  # fmt: skip
