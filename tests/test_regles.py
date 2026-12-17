import re

import pytest

from app.regles import COMMIT_ANGLAIS


def refuse(commande: str) -> bool:
    # Mêmes options que evaluer()
    return bool(re.search(COMMIT_ANGLAIS, commande, re.IGNORECASE | re.MULTILINE))


@pytest.mark.parametrize("commande", [
    'git commit -m "Corriger le filtre"',
    # Préfixe de type suivi de français : le préfixe n'est pas un verbe anglais.
    'git commit -m "fix: corriger le filtre"',
    'git commit -m "fix(hub): corriger le filtre"',
    'git commit -m "refactor: simplifier la lecture"',
    'git commit -m "feat!: nouvelle API"',
    "git commit -F - <<'EOF'\nfix: gérer les erreurs\nEOF",
])
def test_commit_en_francais_accepte(commande):
    assert not refuse(commande)


@pytest.mark.parametrize("commande", [
    'git commit -m "Add search"',
    'git commit -m "Fix filter"',
    'git commit -m "fix: add filter"',
    'git commit -m "feat(ui): Add search"',
    "git commit -F - <<'EOF'\nfix: handle errors\nEOF",
])
def test_commit_en_anglais_refuse(commande):
    assert refuse(commande)
