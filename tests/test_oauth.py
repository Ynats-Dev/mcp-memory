import asyncio
import time

import pytest
from mcp.server.auth.provider import AuthorizationParams, RegistrationError
from mcp.shared.auth import OAuthClientInformationFull

from app import oauth


@pytest.fixture
def fournisseur(tmp_path, monkeypatch):
    monkeypatch.setattr(oauth, "CLIENTS_MAX", 5)
    monkeypatch.setattr(oauth, "DEMANDES_MAX", 3)
    return oauth.FournisseurOAuth("https://mcp.example", "mot-de-passe-oauth", "jeton-fixe", tmp_path / "oauth")


def client(n):
    return OAuthClientInformationFull(client_id=f"c{n}", client_id_issued_at=1000 + n,
                                      redirect_uris=["https://claude.ai/api/mcp/auth_callback"])


def enregistrer(f, n):
    asyncio.run(f.register_client(client(n)))


def test_clients_plafonnes_les_plus_anciens_inactifs_oublies(fournisseur):
    for n in range(5):
        enregistrer(fournisseur, n)
    fournisseur._emettre("c0", ["contexte"], None)  # c0 a un jeton actif : il reste
    enregistrer(fournisseur, 5)
    assert set(fournisseur._etat["clients"]) == {"c0", "c2", "c3", "c4", "c5"}
    # état persistant borné lui aussi
    relu = oauth.FournisseurOAuth("https://mcp.example", "x", "y", fournisseur.fichier.parent)
    assert len(relu._etat["clients"]) == 5


def test_reenregistrement_d_un_client_connu_sans_eviction(fournisseur):
    for n in range(5):
        enregistrer(fournisseur, n)
    enregistrer(fournisseur, 4)
    assert len(fournisseur._etat["clients"]) == 5 and "c0" in fournisseur._etat["clients"]


def test_inscription_refusee_si_tous_les_clients_sont_actifs(fournisseur):
    for n in range(5):
        enregistrer(fournisseur, n)
        fournisseur._emettre(f"c{n}", ["contexte"], None)
    with pytest.raises(RegistrationError):
        enregistrer(fournisseur, 9)
    assert "c9" not in fournisseur._etat["clients"]


def test_demandes_et_codes_plafonnes(fournisseur):
    enregistrer(fournisseur, 0)
    c = client(0)
    params = AuthorizationParams(state="s", scopes=["contexte"], code_challenge="x" * 43,
                                 redirect_uri="https://claude.ai/api/mcp/auth_callback",
                                 redirect_uri_provided_explicitly=True)
    urls = [asyncio.run(fournisseur.authorize(c, params)) for _ in range(10)]
    assert len(fournisseur._demandes) == 3
    assert urls[-1].split("demande=")[1] in fournisseur._demandes  # la plus récente est gardée
    assert urls[0].split("demande=")[1] not in fournisseur._demandes
    fournisseur._codes["vieux"] = oauth.AuthorizationCode(
        code="vieux", scopes=["contexte"], expires_at=time.time() - 1, client_id="c0", code_challenge="x" * 43,
        redirect_uri="https://claude.ai/api/mcp/auth_callback", redirect_uri_provided_explicitly=True)
    asyncio.run(fournisseur.authorize(c, params))
    assert "vieux" not in fournisseur._codes


@pytest.fixture
def connexion(fournisseur, monkeypatch):
    """Envoie un mot de passe sur une demande d'autorisation valide, depuis l'adresse donnée."""
    from starlette.applications import Starlette
    from starlette.routing import Route
    from starlette.testclient import TestClient

    async def pas_d_attente(_s):
        return None
    monkeypatch.setattr(oauth.asyncio, "sleep", pas_d_attente)
    monkeypatch.setattr(oauth, "DEMANDES_MAX", 100)
    app = Starlette(routes=[Route("/oauth/connexion", fournisseur.page_connexion, methods=["GET", "POST"])])
    enregistrer(fournisseur, 0)
    params = AuthorizationParams(state="s", scopes=["contexte"], code_challenge="x" * 43,
                                 redirect_uri="https://claude.ai/api/mcp/auth_callback",
                                 redirect_uri_provided_explicitly=True)

    def envoyer(ip, mdp="faux"):
        demande = asyncio.run(fournisseur.authorize(client(0), params)).split("demande=")[1]
        c = TestClient(app, client=(ip, 50000))
        return c.post("/oauth/connexion", data={"demande": demande, "mot_de_passe": mdp}, follow_redirects=False)
    return envoyer


def test_blocage_par_adresse(connexion):
    for _ in range(5):
        assert connexion("192.168.1.20").status_code == 200  # mot de passe incorrect
    assert connexion("192.168.1.20").status_code == 429
    assert connexion("192.168.1.20", "mot-de-passe-oauth").status_code == 429  # même le bon : bloqué
    # une autre adresse n'est pas touchée
    assert connexion("192.168.1.30", "mot-de-passe-oauth").status_code == 302


def test_plafond_global_toutes_adresses(connexion, fournisseur):
    for i in range(oauth.ECHECS_MAX_GLOBAL):
        assert connexion(f"10.0.0.{i}").status_code == 200
    assert connexion("10.0.1.1", "mot-de-passe-oauth").status_code == 429
    assert len(fournisseur._echecs) == oauth.ECHECS_MAX_GLOBAL  # mémoire bornée


def test_echecs_anciens_oublies(connexion, fournisseur):
    for _ in range(5):
        connexion("192.168.1.20")
    fournisseur._echecs = [(t - oauth.FENETRE_ECHECS, a) for t, a in fournisseur._echecs]
    assert connexion("192.168.1.20", "mot-de-passe-oauth").status_code == 302
