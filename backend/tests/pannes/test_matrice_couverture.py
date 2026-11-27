"""Story 7.10 : couverture de la matrice des pannes. Échoue si une ligne n'a aucun test étiqueté `matrice("<identifiant>")`, si une étiquette n'a pas de ligne, si la section `ad39` de
`matrice.yaml` diverge de la table AD-39 du document d'architecture, ou si le tableau de `tests/README.md` diverge de la matrice. Sans réseau, sans base.

Lancement : `docker compose run --rm -T backend pytest -q tests/pannes/test_matrice_couverture.py`.
"""

import ast
from pathlib import Path

import pytest

from tests.pannes import matrice as m

TESTS = Path(__file__).resolve().parents[1]
MATRICE = m.charger_matrice()
IDS = [ligne["id"] for ligne in MATRICE["lignes"]]


def etiquettes() -> dict[str, list[tuple[str, str | None]]]:
    """`{identifiant: [(fichier relatif, fonction ou None)]}` : tous les `pytest.mark.matrice("<identifiant>")` des fichiers de test (analyse statique, rien n'est importé)."""
    trouvees: dict[str, list[tuple[str, str | None]]] = {}

    class Visiteur(ast.NodeVisitor):
        def __init__(self, fichier: str) -> None:
            self.fichier, self.pile = fichier, []

        def visit_FunctionDef(self, noeud: ast.FunctionDef) -> None:
            self.pile.append(noeud.name)  # les décorateurs appartiennent à la fonction
            self.generic_visit(noeud)
            self.pile.pop()

        def visit_Call(self, noeud: ast.Call) -> None:
            f = noeud.func
            if isinstance(f, ast.Attribute) and f.attr == "matrice" and isinstance(f.value, ast.Attribute) and f.value.attr == "mark":
                if noeud.args and isinstance(noeud.args[0], ast.Constant) and isinstance(noeud.args[0].value, str):
                    trouvees.setdefault(noeud.args[0].value, []).append((self.fichier, self.pile[-1] if self.pile else None))
            self.generic_visit(noeud)

    for fichier in sorted(TESTS.rglob("test_*.py")):
        relatif = fichier.relative_to(TESTS.parent).as_posix()
        Visiteur(relatif).visit(ast.parse(fichier.read_text(encoding="utf-8")))
    return trouvees


def test_la_matrice_est_bien_formee_et_couvre_plus_d_une_douzaine_de_lignes():
    assert len(IDS) > 12 and len(set(IDS)) == len(IDS)
    cles = {x["cle"] for x in MATRICE["ad39"]}
    for ligne in MATRICE["lignes"]:
        assert set(ligne) == set(m.CHAMPS), ligne["id"]
        assert ligne["ad39"] in cles and ligne["message"] in m.MESSAGES and ligne["action"] in m.ACTIONS and ligne["conserve"] in m.CONSERVE, ligne["id"]
        assert isinstance(ligne["delai_s"], (int, float)) and (ligne["tests"] == "nouveau" or all("::" in t for t in ligne["tests"])), ligne["id"]
    assert cles == {ligne["ad39"] for ligne in MATRICE["lignes"]}, "chaque ligne d'AD-39 doit avoir au moins une ligne de la matrice"


def test_chaque_ligne_de_la_matrice_a_au_moins_un_test_etiquete():
    trouvees = etiquettes()
    sans_test = [i for i in IDS if i not in trouvees]
    assert not sans_test, f"lignes sans test étiqueté matrice(\"<id>\") : {sans_test}"
    orphelines = sorted(set(trouvees) - set(IDS))
    assert not orphelines, f"étiquettes sans ligne dans matrice.yaml : {orphelines}"


def test_les_tests_existants_cites_portent_bien_l_etiquette_et_les_nouveaux_sont_dans_tests_pannes():
    trouvees = etiquettes()
    for ligne in MATRICE["lignes"]:
        if ligne["tests"] == "nouveau":
            assert any(f.startswith("tests/pannes/") for f, _ in trouvees[ligne["id"]]), ligne["id"]
            continue
        for reference in ligne["tests"]:
            fichier, fonction = reference.split("::")
            assert (fichier, fonction) in trouvees[ligne["id"]], f"{reference} ne porte pas matrice(\"{ligne['id']}\")"


def test_la_table_ad39_du_document_d_architecture_est_dans_la_matrice():
    chemin = m.chemin_architecture()
    assert chemin is not None, "document d'architecture introuvable (montage `/ARCHITECTURE-SPINE.md` du docker-compose.yml)"
    architecture = m.lire_table_ad39(chemin.read_text(encoding="utf-8"))
    assert len(architecture) == 13, "la table AD-39 a changé : mettre à jour matrice.yaml (section ad39) et ses lignes"
    assert m.ecarts_ad39(MATRICE, architecture) == []


def test_le_controle_des_ecarts_signale_une_ligne_manquante_ou_modifiee():
    architecture = [{"dependance": "Nouvelle dépendance", "delai": "1 s", "comportement": "x", "code": "`X`"}, *m.lire_table_ad39(m.chemin_architecture().read_text(encoding="utf-8"))]
    ecarts = m.ecarts_ad39(MATRICE, architecture)
    assert ecarts == ["ligne AD-39 absente de la matrice : Nouvelle dépendance"]
    modifiee = {"ad39": [{**x, "code": "`AUTRE`"} if x["cle"] == "auth" else x for x in MATRICE["ad39"]]}
    assert m.ecarts_ad39(modifiee, architecture[1:]) == ["Supabase Auth : `code` diffère entre le document et la matrice"]
    assert m.ecarts_ad39({"ad39": MATRICE["ad39"][:-1]}, architecture[1:]) == ["ligne AD-39 absente de la matrice : Storage (import)"]


def test_le_tableau_du_readme_est_celui_de_la_matrice():
    contenu = (TESTS / "README.md").read_text(encoding="utf-8")
    attendu = m.tableau_markdown(MATRICE)
    assert m.bloc_readme(contenu) == attendu, "tableau de la matrice périmé : `docker compose run --rm -T backend python -m tests.pannes.matrice --ecrire`"


@pytest.mark.parametrize("ligne", MATRICE["lignes"], ids=IDS)
def test_chaque_ligne_a_un_code_connu(ligne):
    assert ligne["code"] in {"aucun", "retrait", "ERREUR_INTERNE", "CONNEXION_EXPIREE", "AUCUNE_SOURCE_FIABLE", "FOURNISSEUR_IA_INDISPONIBLE", "RECHERCHE_INDISPONIBLE", "SERVICE_INDISPONIBLE", "AUTH_INDISPONIBLE", "VISION_INDISPONIBLE", "IA_CREDIT_EPUISE"}
