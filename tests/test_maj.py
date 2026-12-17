import json
from datetime import datetime, timedelta, timezone

import pytest

from app import maj


def il_y_a(minutes):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()


@pytest.fixture
def hote(tmp_path, monkeypatch):
    monkeypatch.setattr(maj, "DOSSIER", tmp_path)

    def publier(**etat):
        base = {"statut": "ok", "retard": 2, "distant": "abc1234", "verifie_le": il_y_a(5),
                "depot": maj.DEPOT_DEFAUT, "depot_branche": maj.BRANCHE_DEFAUT}
        (tmp_path / "etat.json").write_text(json.dumps({**base, **etat}))
        return maj.notification()
    publier.dossier = tmp_path
    return publier


def test_service_absent(tmp_path, monkeypatch):
    monkeypatch.setattr(maj, "DOSSIER", tmp_path)
    assert maj.notification() == {}


def test_disponible(hote):
    assert hote() == {"retard": 2, "distant": "abc1234", "directe": True, "a_verifier": False}
    assert hote(retard=0)["retard"] == 0


@pytest.mark.parametrize("cas", [{"diverge": True}, {"modifs_locales": True}, {"config_erreur": "x"},
                                 {"statut": "erreur"}, {"depot": "https://ailleurs.example/x.git"}])
def test_cas_particuliers_sans_lancement_direct(hote, cas):
    n = hote(**cas)
    assert n["retard"] == 2 and not n["directe"]


def test_rien_a_proposer_pendant_une_operation(hote):
    n = hote(statut="mise_a_jour", verifie_le=il_y_a(90))
    assert n["retard"] == 0 and not n["a_verifier"]
    (hote.dossier / "demande").write_text("verifier")
    assert hote()["retard"] == 0


@pytest.mark.parametrize("etat,attendu", [({"verifie_le": il_y_a(31)}, True), ({"verifie_le": il_y_a(29)}, False),
                                          ({"verifie_le": ""}, True), ({"verifie_le": "2020-01-01T00:00:00"}, True),
                                          ({"verifie_le": il_y_a(90), "statut": "erreur"}, False)])
def test_verification_a_demander(hote, etat, attendu):
    assert hote(**etat)["a_verifier"] is attendu


def test_depots_autorises_publies_par_l_hote(hote):
    assert maj.depots_autorises() is None  # service hôte antérieur : liste inconnue
    hote(depots_autorises=["https://home.example/a.git", maj.DEPOT_DEFAUT, "https://home.example/a.git"])
    assert maj.depots_autorises() == [maj.DEPOT_DEFAUT, "https://home.example/a.git"]
    assert maj.config()["autorises"] == maj.depots_autorises()


def test_depot_hors_liste_refuse(hote):
    hote(depots_autorises=["https://home.example/a.git"])
    with pytest.raises(ValueError, match="depots-autorises"):
        maj.enregistrer_config("https://pirate.example/x.git", "master")
    assert not (hote.dossier / "depot").exists()
    maj.enregistrer_config("https://home.example/a.git", "master")
    assert "url=https://home.example/a.git" in (hote.dossier / "depot").read_text()
