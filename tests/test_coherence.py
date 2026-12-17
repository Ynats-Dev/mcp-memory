import asyncio

import pytest

from app import coherence
from app.store import Document

RESUME = Document("maison/resume", "Maison", """| Machine | Nom / IP | Rôle |
|---|---|---|
| PC Atlas | `atlas` / `192.168.1.50` | Plex, Traefik |
| Mini PC Domo | `domo` / `192.168.1.40` | domotique |
| `192.168.1.0/24` | réseau principal | Box `192.168.1.254` |
""")
DOMO = Document("maison/domo/etat", "Domo", """| Hostname / IP | `domo` / `192.168.1.40` (LAN) et `10.0.0.5` (domotique) |
Accès : Domo `http://192.168.1.40/`, et Domo 10.0.0.5 depuis le réseau domotique.
""")
ARCHI = Document("maison/archi", "Architecture", """──► home : Domo 192.168.1.40 | atlas : Atlas 192.168.1.50:32400
Seul Traefik (Atlas `192.168.1.50`) joint les ports ; `ci` sur `192.168.1.50:8080`.
dig +short notes.exemple.lan @192.168.1.5
""")
COHERENTS = [RESUME, DOMO, ARCHI]


def test_documents_coherents():
    assert coherence.analyser(COHERENTS) == []


def test_machine_avec_deux_adresses_du_meme_reseau():
    erreur = Document("maison/notes", "Notes", "Le PC Atlas (192.168.1.51) héberge Plex.\n")
    [c] = coherence.analyser([*COHERENTS, erreur])
    assert c.genre == "machine" and c.sujet == "atlas (PC Atlas)"
    assert [v for v, _ in c.valeurs] == ["192.168.1.50", "192.168.1.51"]
    assert dict(c.valeurs)["192.168.1.51"] == ("maison/notes",)


def test_fleche_relie_deux_machines():
    relais = Document("maison/acces", "Accès", """| VM Apache | `apache` / `192.168.1.5` | relais |
- `https://domo.exemple.lan` : vhost de la VM Apache → `http://192.168.1.40/` ; LAN seulement.
- VM Apache -> 192.168.1.50:80, VM Apache ──► Atlas 192.168.1.50
""")
    assert coherence.analyser([*COHERENTS, relais]) == []


def test_adresses_dans_deux_reseaux_normales():
    vpn = Document("maison/vpn", "VPN", "Atlas `10.8.0.4` dans le tunnel.\n")
    assert coherence.analyser([*COHERENTS, vpn]) == []


def test_adresse_attribuee_a_deux_machines():
    erreur = Document("maison/nas", "NAS", "| Hostname / IP | `nas` / `192.168.1.40` |\n")
    [c] = coherence.analyser([*COHERENTS, erreur])
    assert c.genre == "adresse" and c.sujet == "192.168.1.40"
    assert [v for v, _ in c.valeurs] == ["domo", "nas"]


def test_nom_qualifie_et_service_avec_port_ignores():
    doc = Document("maison/x", "X", "`atlas.local` / `192.168.1.50`\n`traefik` / `192.168.1.50:80`\n")
    assert coherence.analyser([*COHERENTS, doc]) == []


def test_intitule_ambigu_ecarte():
    # « Apache » désigne deux machines : il ne permet de rattacher aucune adresse.
    docs = [Document("a/resume", "A", "| VM Apache | `vm1` / `192.168.1.5` |\n| Serveur Apache | `web` / `192.168.1.2` |\n"),
            Document("a/notes", "N", "Apache 192.168.1.3\n")]
    assert coherence.analyser(docs) == []


def test_archives_non_controlees():
    erreur = Document("maison/ancien", "Ancien", "Le PC Atlas (192.168.1.51).\n", ["archive"])
    assert coherence.analyser([*COHERENTS, erreur]) == []


def test_concernant_et_texte():
    erreur = Document("maison/notes", "Notes", "PC Atlas 192.168.1.51\n")
    liste = coherence.analyser([*COHERENTS, erreur])
    assert coherence.concernant(liste, "maison/notes") == liste
    assert coherence.concernant(liste, "maison") == liste
    assert coherence.concernant(liste, "maison/domo") == []
    assert coherence.en_texte([]) == ""
    assert "192.168.1.51 (maison/notes)" in coherence.en_texte(liste)


def test_signalees_par_les_outils_mcp(serveur, store):
    store.ecrire("maison/resume", RESUME.contenu)
    sortie = str(asyncio.run(serveur.mcp.call_tool("vue_ensemble", {})))
    assert "Contradictions" not in sortie
    reponse = str(asyncio.run(serveur.mcp.call_tool("ecrire_document",
                                                    {"chemin": "maison/notes", "contenu": "PC Atlas 192.168.1.51\n"})))
    assert "enregistré" in reponse and "atlas (PC Atlas)" in reponse
    assert "atlas (PC Atlas)" in str(asyncio.run(serveur.mcp.call_tool("vue_ensemble", {"projet": "maison"})))


def _contexte_contradictoire(store):
    store.ecrire("maison/resume", RESUME.contenu, titre="Maison")
    store.ecrire("maison/notes", "Le PC Atlas (192.168.1.51) héberge Plex.\n", titre="Notes")


def test_contradiction_signalee_a_la_lecture(serveur, store):
    _contexte_contradictoire(store)
    appeler = lambda nom, **a: str(asyncio.run(serveur.mcp.call_tool(nom, a)))
    lu = appeler("lire_document", chemin="maison/notes")
    assert "⚠ Contradiction : la machine atlas (PC Atlas) a plusieurs adresses" in lu
    assert "192.168.1.50 dans maison/resume" in lu and "192.168.1.51 dans ce document" in lu
    assert "demande à l'utilisateur" in lu and "`ignorer_contradiction`" in lu
    assert "⚠ Contradiction" in appeler("plan_document", chemin="maison/resume")
    store.ecrire("maison/reseau", "# Réseau\n\nBox.\n")
    assert "⚠" not in appeler("lire_document", chemin="maison/reseau")  # document non concerné


def test_ignorer_contradiction_puis_nouvelle_valeur(serveur, store):
    _contexte_contradictoire(store)
    appeler = lambda nom, **a: str(asyncio.run(serveur.mcp.call_tool(nom, a)))
    with pytest.raises(Exception, match="Aucune contradiction signalée pour « inconnu ».*« atlas »"):
        appeler("ignorer_contradiction", sujet="inconnu")
    assert "déclarée normale" in appeler("ignorer_contradiction", sujet="PC Atlas", raison="deux cartes réseau")
    assert coherence.du_store(store) == [] and len(coherence.du_store(store, normales=True)) == 1
    assert "⚠" not in appeler("lire_document", chemin="maison/notes")
    assert "Contradictions" not in appeler("vue_ensemble", projet="maison")
    [e] = store.contradictions_normales()
    assert e["raison"] == "deux cartes réseau" and e["valeurs"] == ["192.168.1.50", "192.168.1.51"]
    # Une troisième adresse : ce n'est plus la même contradiction, elle revient.
    store.ecrire("maison/acces", "Atlas 192.168.1.52 pour le VPN.\n")
    [c] = coherence.du_store(store)
    assert [v for v, _ in c.valeurs] == ["192.168.1.50", "192.168.1.51", "192.168.1.52"]


def test_retablir_contradiction(store):
    _contexte_contradictoire(store)
    [c] = coherence.du_store(store)
    store.classer_contradiction(c.cle, c.sujet, ["192.168.1.50", "192.168.1.51"], auteur="essai")
    assert coherence.du_store(store) == []
    store.retablir_contradiction(c.cle, auteur="essai")
    assert coherence.du_store(store) == [c] and store.contradictions_normales() == []
