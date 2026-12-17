import asyncio
import threading
import time

import anyio
import pytest

from app.store import ErreurContexte


def appeler(serveur, nom, **args):
    return asyncio.run(serveur.mcp.call_tool(nom, args))


def test_outils_exposes_avec_leurs_parametres(serveur):
    outils = {t.name: t for t in asyncio.run(serveur.mcp.list_tools())}
    assert len(outils) == 17
    assert outils["lire_document"].input_schema["required"] == ["chemin"]
    assert set(outils["enregistrer_decision"].input_schema["properties"]) >= {"titre", "decision", "projet"}
    assert "ancien" in outils["remplacer_texte"].description


def test_lecture_par_section(serveur, store):
    store.ecrire("p/doc", "# Doc\n\n## A\n\ntexte a\n\n## B\n\ntexte b\n")
    sortie = str(appeler(serveur, "lire_document", chemin="p/doc", section="B"))
    assert "texte b" in sortie and "texte a" not in sortie


def test_remplacements(serveur, store):
    store.ecrire("p/doc", "un deux\n")
    appeler(serveur, "remplacer_texte", chemin="p/doc",
            remplacements=[{"ancien": "un", "nouveau": "1"}, {"ancien": "deux", "nouveau": "2"}])
    assert store.lire("p/doc").contenu.strip() == "1 2"
    appeler(serveur, "remplacer_texte", chemin="p/doc", ancien="1", nouveau="un")
    assert store.lire("p/doc").contenu.strip() == "un 2"


@pytest.mark.parametrize("args", [
    {"remplacements": [{"ancien": "un"}]},
    {"remplacements": [{"ancien": "un", "nouvau": "x"}]},
    {"remplacements": [{"ancien": "un", "nouveau": "x"}], "ancien": "un"},
    {"remplacements": []},
    {},
])
def test_remplacements_mal_formes(serveur, store, args):
    store.ecrire("p/doc", "un\n")
    with pytest.raises(ErreurContexte):
        serveur.remplacer_texte("p/doc", **args)
    assert store.lire("p/doc").contenu.strip() == "un"


def test_decision_dans_son_projet(serveur, store):
    store.creer_projet("maison", "Maison")
    avant = int(store._git("rev-list", "--count", "HEAD"))
    appeler(serveur, "enregistrer_decision", titre="Choix", decision="Oui", projet="maison")
    assert int(store._git("rev-list", "--count", "HEAD")) == avant + 1
    appeler(serveur, "enregistrer_decision", titre="Suite", decision="Non", projet="maison")
    contenu = store.lire("maison/decisions").contenu
    assert "Choix" in contenu and "Suite" in contenu and not store.existe("decisions")
    appeler(serveur, "enregistrer_decision", titre="Générale", decision="Oui")
    assert store.existe("decisions")


def test_decision_projet_inconnu(serveur, store):
    with pytest.raises(ErreurContexte, match="n'existe pas"):
        serveur.enregistrer_decision("T", "D", projet="absent")
    assert not store.projet_existe("absent")


def test_un_hook_repond_pendant_qu_une_ecriture_attend_le_verrou(serveur, store):
    store.ecrire("p/doc", "x\n")
    libre, pris = threading.Event(), threading.Event()

    def bloquer():
        with store.verrou():
            pris.set()
            libre.wait(10)

    fil = threading.Thread(target=bloquer)
    fil.start()
    pris.wait(5)
    # Garde-fou : libère le verrou même si l'appel du hook reste bloqué.
    garde = threading.Timer(4, libre.set)
    garde.start()
    duree = []

    async def scenario():
        async with anyio.create_task_group() as g:
            debut = time.monotonic()  # avant l'écriture : si elle fige la boucle, la pause ci-dessous s'allonge
            g.start_soon(serveur.mcp.call_tool, "ajouter_au_document", {"chemin": "p/doc", "texte": "y"})
            await anyio.sleep(0.2)
            await serveur.mcp.call_tool("controler_action", {"outil": "Bash", "commande": "ls"})
            duree.append(time.monotonic() - debut)
            libre.set()

    asyncio.run(scenario())
    garde.cancel()
    fil.join()
    assert duree[0] < 2
    assert "y" in store.lire("p/doc").contenu


@pytest.fixture
def http(serveur, monkeypatch):
    """Client du vrai transport Streamable HTTP (jeton, JSON-RPC), cycle de vie du SDK compris."""
    from starlette.testclient import TestClient
    jeton = "jeton-de-test-0123456789abcdef"
    monkeypatch.setattr(serveur, "JETON", jeton)
    entetes = {"Authorization": f"Bearer {jeton}", "Accept": "application/json, text/event-stream"}
    with TestClient(serveur.creer_app()) as client:
        def rpc(methode, params=None, id_=1):
            r = client.post("/mcp", headers=entetes, json={"jsonrpc": "2.0", "id": id_, "method": methode,
                                                           "params": params or {}})
            assert r.status_code == 200, r.text
            return r.json()
        rpc.client = client
        yield rpc


def initialiser(rpc):
    return rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                              "clientInfo": {"name": "test", "version": "1"}})["result"]


def test_instructions_dynamiques(http, store):
    """Les directives sont relues à chaque connexion (attribut privé du SDK : à revérifier à chaque version)."""
    assert "Ne jamais pousser sans accord" not in initialiser(http)["instructions"]
    store.ecrire("directives", "# Directives\n\nNe jamais pousser sans accord.\n")
    assert "Ne jamais pousser sans accord" in initialiser(http)["instructions"]


def test_transport_http_outils_et_erreurs(http, store):
    initialiser(http)
    outils = http("tools/list")["result"]["tools"]
    assert len(outils) == 17 and all("inputSchema" in o for o in outils)
    assert '"title"' not in str(next(o for o in outils if o["name"] == "lire_document")["inputSchema"])
    ok = http("tools/call", {"name": "lister_projets", "arguments": {}})["result"]
    assert ok["isError"] is False
    # le message destiné à Claude arrive intact (pas un « Error executing tool » générique)
    ko = http("tools/call", {"name": "lire_document", "arguments": {"chemin": "absent/doc"}})["result"]
    assert ko["isError"] is True and "n'existe pas" in ko["content"][0]["text"]


def test_transport_http_sans_jeton(serveur, monkeypatch):
    from starlette.testclient import TestClient
    monkeypatch.setattr(serveur, "JETON", "jeton-de-test-0123456789abcdef")
    with TestClient(serveur.creer_app()) as client:
        assert client.post("/mcp", json={}).status_code == 401
        assert client.get("/sante").text == "ok"
