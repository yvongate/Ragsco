"""Recherche web de l'évaluation (story 7.4) : rejeu de résultats ENREGISTRÉS (`fixtures_web/`) ou Tavily réel.

`--web rejeu` (défaut du mode simulé) lit un fichier par requête dans `backend/evals/fixtures_web/` (nom : SHA-256 tronqué de la requête
rédigée) avec titre, URL, domaine et extrait court tels que renvoyés par Tavily : ce ne sont pas des extraits de cours, ils sont
versionnés. Une requête sans fixture est signalée (`manquantes`) sans échec : la recherche rend alors aucun résultat.
`--web enregistrer` appelle Tavily et écrit les fixtures ; `--web reel` appelle Tavily sans rien écrire. `appels` compte les appels réels.
"""

import hashlib
import json
from pathlib import Path

from app.ports.web_search import ResultatWeb, WebSearch

DOSSIER_FIXTURES = Path(__file__).resolve().parent / "fixtures_web"


def cle_requete(requete: str) -> str:
    return hashlib.sha256(" ".join(requete.split()).lower().encode("utf-8")).hexdigest()[:16]


class WebRejeu:
    """Port `WebSearch` qui rejoue les fixtures du dossier."""

    def __init__(self, dossier: Path | str = DOSSIER_FIXTURES) -> None:
        self._dossier = Path(dossier)
        self.manquantes: list[str] = []  # clés des requêtes sans fixture (jamais le texte)
        self.appels = 0

    async def rechercher(self, requete: str, nombre: int = 5) -> list[ResultatWeb]:
        chemin = self._dossier / f"{cle_requete(requete)}.json"
        if not chemin.exists():
            self.manquantes.append(cle_requete(requete))
            return []
        brut = json.loads(chemin.read_text(encoding="utf-8"))
        return [ResultatWeb(r["titre"], r["url"], r["domaine"], r["extrait"], bool(r.get("extrait_partiel", False))) for r in brut["resultats"]][:nombre]


class WebEnregistreur:
    """Enveloppe d'un `WebSearch` réel : `enregistrer` écrit chaque réponse en fixture ; sinon simple comptage des appels."""

    def __init__(self, reel: WebSearch, dossier: Path | str = DOSSIER_FIXTURES, enregistrer: bool = False) -> None:
        self._reel = reel
        self._dossier = Path(dossier)
        self._enregistrer = enregistrer
        self.appels = 0
        self.manquantes: list[str] = []

    async def rechercher(self, requete: str, nombre: int = 5) -> list[ResultatWeb]:
        self.appels += 1
        resultats = await self._reel.rechercher(requete, nombre)
        if self._enregistrer:
            self._dossier.mkdir(parents=True, exist_ok=True)
            contenu = {
                "requete": " ".join(requete.split()),
                "resultats": [
                    {"titre": r.titre, "url": r.url, "domaine": r.domaine, "extrait": r.extrait, "extrait_partiel": r.extrait_partiel}
                    for r in resultats
                ],
            }
            (self._dossier / f"{cle_requete(requete)}.json").write_bytes(
                (json.dumps(contenu, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
            )
        return resultats

    async def fermer(self) -> None:
        fermer = getattr(self._reel, "fermer", None)
        if fermer is not None:
            await fermer()
