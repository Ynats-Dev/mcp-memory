import asyncio
from datetime import date

import pytest

from app import fraicheur, indicateurs
from app.store import Document

AUJOURD_HUI = date(2026, 12, 17)


def doc(chemin="maison/nas/etat", maj="2026-03-01T10:00:00+01:00", verifie="", tags=()):
    return Document(chemin, "Doc", "texte\n", list(tags), maj, verifie)


def test_document_recent_a_jour():
    assert not fraicheur.a_reverifier(doc(maj="2026-11-01T10:00:00+01:00"), AUJOURD_HUI)
    assert fraicheur.mention(doc(maj="2026-11-01"), AUJOURD_HUI) == ""


def test_document_ancien_a_reverifier():
    d = doc()
    assert fraicheur.a_reverifier(d, AUJOURD_HUI)
    assert fraicheur.anciennete(d, AUJOURD_HUI) == "9 mois"
    assert fraicheur.mention(d, AUJOURD_HUI) == "à revérifier : confirmé le 2026-03-01"
    assert "`marquer_verifie`" in fraicheur.avertissement(d, AUJOURD_HUI)


def test_verification_recente_compte_comme_confirmation():
    assert not fraicheur.a_reverifier(doc(verifie="2026-12-01T09:00:00+01:00"), AUJOURD_HUI)


@pytest.mark.parametrize("d", [doc(tags=["archive"]), doc(chemin="maison/decisions"), doc(chemin="decisions"),
                               doc(chemin="directives"), doc(maj="")])
def test_documents_non_concernes(d):
    assert not fraicheur.a_reverifier(d, AUJOURD_HUI)


def test_anciennete_en_annees():
    assert fraicheur.anciennete(doc(maj="2025-02-01"), AUJOURD_HUI) == "1 an et 10 mois"
    assert fraicheur.anciennete(doc(maj="2024-12-01"), AUJOURD_HUI) == "2 ans"


def test_marquer_verifie_garde_contenu_et_date_de_modification(store):
    d, _ = store.ecrire("maison/etat", "# État\n\nIP 192.168.1.1\n")
    verifie, sha = store.marquer_verifie("maison/etat", auteur="essai")
    relu = store.lire("maison/etat")
    assert sha and relu.contenu == d.contenu and relu.maj == d.maj and relu.verifie == verifie.verifie
    store.remplacer("maison/etat", "192.168.1.1", "192.168.1.2")
    assert store.lire("maison/etat").verifie == verifie.verifie  # une modification ne l'efface pas


def _vieillir(store, chemin):
    """Antidate la modification d'un document, comme s'il n'avait pas été touché depuis 2025."""
    f = store._fichier(chemin)
    f.write_text(f.read_text(encoding="utf-8").replace(store.lire(chemin).maj, "2025-01-10T10:00:00+01:00"),
                 encoding="utf-8")


def test_signale_par_les_outils_mcp_et_la_sante(serveur, store):
    store.ecrire("maison/etat", "# État\n\nIP 192.168.1.1\n")
    _vieillir(store, "maison/etat")
    appeler = lambda nom, **a: str(asyncio.run(serveur.mcp.call_tool(nom, a)))
    assert "à revérifier : confirmé le 2025-01-10" in appeler("vue_ensemble", projet="maison")
    assert "⚠ À revérifier : ni modifié ni confirmé" in appeler("lire_document", chemin="maison/etat")
    alertes = [a.message for p in indicateurs.analyser(store) for a in p.alertes if a.chemin == "maison/etat"]
    assert any("ni modifié ni confirmé" in m for m in alertes)
    assert "confirmé le" in appeler("marquer_verifie", chemin="maison/etat")
    assert "à revérifier" not in appeler("vue_ensemble", projet="maison")
    assert "⚠" not in appeler("lire_document", chemin="maison/etat")
