"""Wrapper de non-régression (story 7.9, AR-55, AR-67 (2)) : lit le dernier rapport COMPLET de `evals/rapports/` et la référence `evals/baseline.json`,
échoue si un seuil absolu est franchi (ou si le rapport n'est pas comparable). Exclu de la suite par défaut (marqueur `eval_regression`) : il suppose une
exécution réelle préalable. Une CI future n'aura qu'à appeler pytest, sans fichier GitHub Actions ici :

    docker compose run --rm -T backend pytest -q -m eval_regression tests/evals/test_regression.py
"""

import pytest

from evals.reference import verifier_regression

pytestmark = pytest.mark.eval_regression


def test_le_dernier_rapport_complet_ne_regresse_pas_face_a_la_reference():
    problemes = verifier_regression()
    assert not problemes, "régression ou comparaison impossible :\n  - " + "\n  - ".join(problemes)
