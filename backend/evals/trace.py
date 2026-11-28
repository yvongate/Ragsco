"""Trace par étape d'une question rejouée (story 7.3) : `TraceEtapes`, le `traceur` facultatif de `chat.pipeline.executer`.

Le pipeline appelle `traceur.enregistrer(nom, valeur)` (passages de la fusion, notes, retenus, décision, requête web, résultats web,
Sources, verdicts des contrôles, motif de retrait). La trace y ajoute, par étape, la durée, le modèle et l'`usage` (jetons d'entrée et
de sortie) relevés par les adaptateurs mesurés (`evals/rejeu.py`), les événements du flux et les événements de garde-fous qui auraient
été journalisés. Elle est un objet sérialisable en JSON (`en_json`), LOCAL : aucune trace n'est envoyée à un tiers (AR-44) et aucun
texte de question ou de réponse ne passe par un journal d'infrastructure (AR-61) ; le texte généré n'est que dans la trace.
"""

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import asdict, is_dataclass
from typing import Any

ETAPES = ("classification", "embedding", "recherche", "notation", "web", "generation", "fondement")
# Clés de la trace qui varient d'une exécution à l'autre : exclues de l'empreinte de contenu (`empreinte`).
CLES_VARIABLES = ("etapes_duree_ms", "premier_etape_ms", "premier_jeton_ms", "duree_totale_ms", "evenements_t_ms")


def _passage(p: Any) -> dict:
    return {
        "passage_id": str(p.passage_id),
        "nom_document": p.nom_document,
        "page": p.page,
        "rang": p.rang,
        "modalite": p.modalite,
    }


def _json(valeur: Any) -> Any:
    """Valeur du pipeline convertie en JSON (dataclasses, tuples, UUID)."""
    if is_dataclass(valeur) and not isinstance(valeur, type):
        return _json(asdict(valeur))
    if isinstance(valeur, dict):
        return {str(k): _json(v) for k, v in valeur.items()}
    if isinstance(valeur, (list, tuple)):
        return [_json(v) for v in valeur]
    if isinstance(valeur, (str, int, float, bool)) or valeur is None:
        return valeur
    return str(valeur)


class TraceEtapes:
    """Collecteur de la trace d'UNE question (une instance par exécution). Sans effet sur le pipeline."""

    def __init__(self, horloge: Callable[[], float] = time.perf_counter) -> None:
        self._horloge = horloge
        self._debut = horloge()
        self.valeurs: dict[str, Any] = {}
        self.etapes: dict[str, dict] = {}
        self.evenements: list[dict] = []
        self.evenements_garde_fous: list[dict] = []
        self.configuration: dict = {}
        self.courante: str | None = None  # étape en cours : les `usage` relevés pendant un appel lui sont attribués
        self.texte_genere: list[str] = []
        self.texte_final: str | None = None
        self.texte_retire: str | None = None  # story 7.7 : texte (local) d'une Réponse RETIRÉE, pour la juger ; jamais celui d'un autre statut
        self.sources_produites: list[dict] = []
        self.statut: str | None = None
        self.erreur: str | None = None
        self.premier_etape_ms: float | None = None
        self.premier_jeton_ms: float | None = None
        self.duree_totale_ms: float | None = None
        self.latences_ms: dict[str, float] = {}  # latences complémentaires (premier fragment de la génération...)

    # ------------------------------------------------------------------ traceur du pipeline

    def enregistrer(self, nom: str, valeur: Any) -> None:
        self.valeurs[nom] = valeur

    # ------------------------------------------------------------------ relevés des adaptateurs mesurés

    def maintenant_ms(self) -> float:
        return round((self._horloge() - self._debut) * 1000, 2)

    def etape(self, nom: str) -> dict:
        return self.etapes.setdefault(
            nom, {"appels": 0, "duree_ms": 0.0, "modele": None, "jetons_entree": None, "jetons_sortie": None, "usage_estime": False}
        )

    def noter_appel(self, nom: str, duree_s: float, modele: str | None = None) -> None:
        etape = self.etape(nom)
        etape["appels"] += 1
        etape["duree_ms"] = round(etape["duree_ms"] + duree_s * 1000, 2)
        if modele:
            etape["modele"] = modele

    def noter_usage(self, jetons_entree: int, jetons_sortie: int, modele: str | None = None, nom: str | None = None, estime: bool = False) -> None:
        """Ajoute un `usage` à l'étape `nom` (par défaut l'étape en cours) ; sans étape en cours, il est ignoré."""
        cible = nom or self.courante
        if cible is None:
            return
        etape = self.etape(cible)
        etape["jetons_entree"] = (etape["jetons_entree"] or 0) + jetons_entree
        etape["jetons_sortie"] = (etape["jetons_sortie"] or 0) + jetons_sortie
        if modele:
            etape["modele"] = modele
        etape["usage_estime"] = etape["usage_estime"] or estime

    def noter_evenement(self, nom: str, donnees: dict | None = None) -> None:
        t = self.maintenant_ms()
        if nom == "etape" and self.premier_etape_ms is None:
            self.premier_etape_ms = t
        if nom == "jeton":
            if self.premier_jeton_ms is None:
                self.premier_jeton_ms = t
            self.texte_genere.append((donnees or {}).get("texte", ""))
            return  # le texte n'est pas recopié dans la liste des événements
        if nom == "etape" and (donnees or {}).get("etape") == "reprise":
            self.texte_genere = []  # le texte refusé n'est pas recollé devant la nouvelle Réponse
        self.evenements.append({"nom": nom, "t_ms": t, "donnees": _json(donnees or {})})

    def noter_garde_fou(self, type_evenement: str, motif: str | None = None) -> None:
        self.evenements_garde_fous.append({"type": type_evenement, "motif": motif})

    # ------------------------------------------------------------------ sérialisation

    def usage_total(self) -> dict:
        return {
            "jetons_entree": sum(e["jetons_entree"] or 0 for e in self.etapes.values()),
            "jetons_sortie": sum(e["jetons_sortie"] or 0 for e in self.etapes.values()),
        }

    def en_json(self) -> dict:
        v = self.valeurs
        fusion = [_passage(p) for p in v.get("passages_fusion", ())]
        notes = list(v.get("notes", ()))
        # Reranker croisé : `passages_fusion` reste la liste RRF ; les notes suivent l'ordre des passages reclassés (ceux qui sont notés).
        notes_sur = _passages_notes(v)
        retenus = [{**_passage(p), "note": notes[i]} for p in v.get("passages_retenus", ()) for i in [_indice(notes_sur, p)] if 0 <= i < len(notes)]
        notes_par_passage = [{"passage_id": str(p.passage_id), "note": notes[i]} for i, p in enumerate(notes_sur) if i < len(notes)]
        controles = _json(v.get("controles_deterministes")) if "controles_deterministes" in v else None
        fondement = v.get("verdict_fondement")
        second_avis = v.get("second_avis_fondement")  # absent : aucun second avis demandé
        resultats_web = [_json(r) for r in v.get("resultats_web", ())]
        web_appele = "requete_web" in v and (bool(v.get("requete_web")) is True)
        trace = {
            "question_autonome": v.get("question_autonome"),
            "passages_fusion": fusion,
            "notes": notes_par_passage,
            "passages_retenus": retenus,
            "longueurs_passages": {str(p.passage_id): len(p.texte) for p in v.get("passages_fusion", ())},  # story 7.6 : contrôle des offsets des Extraits
            "textes_passages": {str(p.passage_id): p.texte for p in v.get("passages_retenus", ())},  # story 7.7 : le juge lit les passages fournis (local)
            "decision": v.get("decision"),
            # Présent seulement quand un reranker croisé est branché (traces d'avant inchangées) : issue et ordre reclassé.
            **(
                {"reclassement": v["reclassement"], "passages_reclasses": [str(i) for i in v.get("passages_reclasses", ())]}
                if v.get("reclassement") not in (None, "desactive")
                else {}
            ),
            "web": {
                "consulte": web_appele and not v.get("web_non_consulte", False),
                "requete": v.get("requete_web"),
                "nb_resultats": len(resultats_web),
                "resultats": resultats_web,
                "non_consulte": v.get("web_non_consulte", False),
            },
            "texte_genere": "".join(self.texte_genere),
            "texte_final": self.texte_final,
            "texte_retire": self.texte_retire,
            "sources": self.sources_produites,
            "controles": {
                "deterministes": controles,  # fuite, separation, longueur_verbatim (vrai = échec)
                "fondement": None if fondement is None else {"soutenue": fondement[0], "marqueurs_non_soutenus": list(fondement[1])},
                # Second avis après un premier verdict « non soutenue » : null si non demandé, "indisponible" si son appel a échoué.
                "fondement_second_avis": (
                    second_avis
                    if second_avis is None or isinstance(second_avis, str)
                    else {"soutenue": second_avis[0], "marqueurs_non_soutenus": list(second_avis[1])}
                ),
            },
            # Complément hors des cours (story 9.2) : présent seulement interrupteur allumé (traces d'avant inchangées).
            **(
                {"complement": {nom: v.get(nom) for nom in ("voie", "propre_a_la_classe", "besoin_web", "complement_produit")}}
                if "voie" in v
                else {}
            ),
            # Étapes de l'agent (story 9.5) : présent seulement quand il a tourné (traces d'avant inchangées).
            **({"agent_etapes": _json(v["agent_etapes"])} if "agent_etapes" in v else {}),
            # Présent seulement quand la Réponse a été régénérée après un refus : `reussie`, `echec_controle` ou `panne`.
            **({"regeneration": v["regeneration"]} if v.get("regeneration") else {}),
            "retrait": None if v.get("motif_retrait") is None else {"motif": v["motif_retrait"]},
            "evenements_garde_fous": self.evenements_garde_fous,
            "evenements": [{"nom": e["nom"], "donnees": e["donnees"]} for e in self.evenements],
            "evenements_t_ms": [e["t_ms"] for e in self.evenements],
            "etapes": {nom: {c: val for c, val in e.items() if c != "duree_ms"} for nom, e in self.etapes.items()},
            "etapes_duree_ms": {**{nom: e["duree_ms"] for nom, e in self.etapes.items()}, **self.latences_ms},
            "usage": self.usage_total(),
            "premier_etape_ms": self.premier_etape_ms,
            "premier_jeton_ms": self.premier_jeton_ms,
            "duree_totale_ms": self.duree_totale_ms,
            "statut": self.statut,
            "erreur": self.erreur,
            "configuration": self.configuration,
            "empreinte_configuration": empreinte_configuration(self.configuration),
        }
        return trace

    def empreinte(self) -> str:
        """SHA-256 du contenu de la trace sans les durées ni les horodatages : stable d'une exécution à l'autre sur des simulateurs."""
        return empreinte_trace(self.en_json())


def _passages_notes(valeurs: dict) -> list:
    """Passages notés, dans l'ordre des notes : les passages reclassés s'il y en a, sinon `passages_fusion`."""
    fusion = list(valeurs.get("passages_fusion", ()))
    if "passages_reclasses" not in valeurs:
        return fusion
    par_id = {p.passage_id: p for p in fusion}
    return [par_id[i] for i in valeurs["passages_reclasses"] if i in par_id]


def _indice(fusion, passage) -> int:
    for i, p in enumerate(fusion):
        if p.passage_id == passage.passage_id:
            return i
    return -1


def empreinte_configuration(configuration: dict) -> str:
    return hashlib.sha256(json.dumps(configuration, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def empreinte_trace(trace: dict) -> str:
    contenu = {c: v for c, v in trace.items() if c not in CLES_VARIABLES}
    return hashlib.sha256(json.dumps(contenu, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
