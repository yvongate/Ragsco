"""Story 7.11 : scénario de charge COMPLET (conteneur Docker limité à 0,1 CPU et 512 Mo), à la demande seulement (marqueur `charge`, exclu de la suite par défaut).

À lancer depuis `backend/` sur la machine hôte avec Docker : `pytest -m charge tests/evals/test_charge.py`. Non bloquant tant que le seuil n'est pas fixé (M7) :
le test vérifie que la commande s'exécute et écrit un rapport ; le verdict du critère se lit dans le rapport.
"""

import json
import shutil

import pytest

pytestmark = pytest.mark.charge


@pytest.mark.skipif(shutil.which("docker") is None, reason="Docker est absent : la charge se lance sur l'hôte")
def test_charge_complete(tmp_path):
    from evals.__main__ import main

    assert main(["charge", "--comptes", "30", "--simultanes", "10", "--sortie", str(tmp_path)]) == 0
    rapport = json.loads(next(tmp_path.glob("charge-*/rapport-charge.json")).read_text(encoding="utf-8"))
    assert rapport["scenario"]["conteneur"] == {"cpus": 0.1, "memoire": "512m"}
    assert rapport["critere"]["bloquant"] is False
