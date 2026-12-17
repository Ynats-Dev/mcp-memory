import subprocess
import threading

import pytest

from app import sauvegarde


@pytest.fixture
def distant(tmp_path, monkeypatch):
    d = tmp_path / "distant.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(d)], check=True)
    monkeypatch.setenv("GIT_REMOTE", str(d))
    return d


def tete(depot):
    return subprocess.run(["git", "-C", str(depot), "rev-parse", "main"], capture_output=True, text=True).stdout.strip()


def test_sauvegarde_vers_un_depot_vide_puis_a_jour(store, distant):
    store.ecrire("notes", "un\n")
    r = sauvegarde.sauvegarder(store)
    assert r["ok"] and tete(distant) == store.version()
    r = sauvegarde.sauvegarder(store)
    assert r["ok"] and r["message"] == "Sauvegarde à jour."
    store.ecrire("notes", "deux\n")
    assert sauvegarde.sauvegarder(store)["message"] == "Sauvegarde envoyée."
    assert tete(distant) == store.version()


def test_depot_restaurable(store, distant, tmp_path):
    store.ecrire("p/notes", "contenu à retrouver\n")
    sauvegarde.sauvegarder(store)
    copie = tmp_path / "copie"
    subprocess.run(["git", "clone", "-q", str(distant), str(copie)], check=True)
    from app.store import Store
    assert "à retrouver" in Store(copie).lire("p/notes").contenu


def test_ecriture_possible_pendant_l_envoi(store, distant, monkeypatch):
    store.ecrire("notes", "un\n")
    fige = store.version()
    vrai, ecrit = subprocess.run, []

    def lent(cmd, *a, **k):
        if "push" in cmd:
            f = threading.Thread(target=lambda: (store.ecrire("notes", "pendant\n"), ecrit.append(True)))
            f.start()
            f.join(5)
        return vrai(cmd, *a, **k)

    monkeypatch.setattr(sauvegarde.subprocess, "run", lent)
    assert sauvegarde.sauvegarder(store)["ok"]
    assert ecrit == [True]
    assert tete(distant) == fige != store.version()


def test_historique_divergent_refuse(store, distant, tmp_path):
    from app.store import Store
    autre = Store(tmp_path / "autre")
    autre.ecrire("x", "autre histoire\n")
    assert sauvegarde.sauvegarder(autre)["ok"]
    store.ecrire("notes", "un\n")
    r = sauvegarde.sauvegarder(store)
    assert not r["ok"] and "Refusé" in r["message"]
