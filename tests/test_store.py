import threading

import pytest

from app.store import ErreurContexte, ErreurSecret, Store


def nb_versions(store):
    return int(store._git("rev-list", "--count", "HEAD"))


def test_ecrire_lire_historique(store):
    _, sha = store.ecrire("notes", "# Notes\n\nun\n")
    store.ecrire("notes", "# Notes\n\ndeux\n")
    assert "deux" in store.lire("notes").contenu
    assert "un" in store.lire_version("notes", sha).contenu
    assert len(store.historique("notes")) == 2


def test_remplacements_groupes_en_une_version(store):
    store.ecrire("notes", "a b c\n")
    avant = nb_versions(store)
    store.remplacer_plusieurs("notes", [("a", "A"), ("b", "B"), ("A", "AA")])
    assert store.lire("notes").contenu.strip() == "AA B c"
    assert nb_versions(store) == avant + 1


@pytest.mark.parametrize("paires", [[("a", "A"), ("absent", "x")], [("a", "A"), ("c", "x")], [("a", "A"), ("", "x")], []])
def test_remplacements_tous_ou_aucun(store, paires):
    store.ecrire("notes", "a c c\n")
    avant = nb_versions(store)
    with pytest.raises(ErreurContexte):
        store.remplacer_plusieurs("notes", paires)
    assert store.lire("notes").contenu.strip() == "a c c" and nb_versions(store) == avant


def test_modification_concurrente_refusee(store):
    store.ecrire("notes", "un\n")
    with pytest.raises(ErreurContexte, match="modifié"):
        store.ecrire("notes", "deux\n", version_attendue="perimee")


def test_secret_refuse(store):
    with pytest.raises(ErreurSecret):
        store.ecrire("notes", "jeton ghp_" + "a1B2" * 9)
    assert not store.existe("notes")


@pytest.mark.parametrize("chemin", ["../x", "a/b/c/d", "a_b", "a b", ""])
def test_chemins_invalides(store, chemin):
    with pytest.raises(ErreurContexte):
        store.ecrire(chemin, "x")


def test_cache_voit_les_ecritures_d_un_autre_processus(store):
    autre = Store(store.racine)
    store.ecrire("p/notes", "un\n")
    assert "un" in autre.lire("p/notes").contenu
    store.ecrire("p/notes", "de\n")
    assert "de" in autre.lire("p/notes").contenu
    store.deplacer("p/notes", "p/autre")
    assert [d.chemin for d in autre.lister()] == ["p/autre"]
    store.supprimer("p/autre")
    assert autre.lister() == []


def test_documents_lus_independants_du_cache(store):
    store.ecrire("notes", "un\n", tags=["a"])
    d = store.lire("notes")
    d.tags.append("b")
    d.contenu = "pollué"
    assert store.lire("notes").tags == ["a"] and store.lire("notes").contenu.strip() == "un"


def test_version_change_a_chaque_ecriture_et_apres_compactage(store):
    store.ecrire("notes", "un\n")
    v = store.version()
    store._git("pack-refs", "--all")
    assert store.version() == v == store._git("rev-parse", "HEAD").strip()
    store.ecrire("notes", "deux\n")
    assert store.version() != v


def test_lectures_pendant_des_deplacements(store):
    store.ecrire("p/a", "x\n")
    erreurs, fin = [], threading.Event()

    def lire():
        while not fin.is_set():
            try:
                store.lister()
            except Exception as e:
                erreurs.append(repr(e))

    fils = [threading.Thread(target=lire) for _ in range(4)]
    [f.start() for f in fils]
    for i in range(15):
        store.deplacer("p/a" if i % 2 == 0 else "p/b", "p/b" if i % 2 == 0 else "p/a")
    fin.set()
    [f.join() for f in fils]
    assert erreurs == []
