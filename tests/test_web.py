import asyncio

import pytest
from fastapi.testclient import TestClient

from app import journal, web

ORIGINE = {"origin": "http://testserver"}


@pytest.fixture
def client(store, monkeypatch, tmp_path):
    from app.compte import Comptes
    monkeypatch.setattr(web, "store", store)
    monkeypatch.setattr(web, "comptes", Comptes(tmp_path / "compte"))
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "journaux"))
    return TestClient(web.app, raise_server_exceptions=False)


@pytest.fixture
def connecte(client):
    mdp = "mot-de-passe-de-test"
    r = client.post("/installation", data={"identifiant": "essai", "mdp": mdp, "confirmation": mdp,
                                         "jeton": web.comptes.jeton_installation()}, headers=ORIGINE)
    assert r.status_code == 200
    return client


def test_acces_refuse_sans_session(connecte):
    connecte.cookies.clear()
    for url in ("/", "/doc/x", "/version-contexte", "/admin/journal"):
        assert connecte.get(url, follow_redirects=False).status_code == 303
    assert connecte.post("/enregistrer", headers=ORIGINE).status_code == 401


def test_post_d_une_autre_origine_refuse(connecte):
    assert connecte.post("/projets/ordre", json={"ordre": []}, headers={"origin": "http://ailleurs"}).status_code == 403


@pytest.mark.parametrize("url", ["/", "/doc/p/notes", "/projet/p", "/editer/p/notes", "/claude/directives",
                                 "/claude/procedures", "/claude/hooks", "/clients/claude-code", "/admin/memoire",
                                 "/admin/memoire/sante", "/admin/memoire/usage", "/admin/historique",
                                 "/admin/journal", "/admin/sauvegarde", "/admin/mise-a-jour", "/admin/compte"])
def test_pages(connecte, store, url):
    store.ecrire("p/notes", "# Notes\n\ntexte\n")
    r = connecte.get(url)
    assert r.status_code == 200 and "MCP Memory" in r.text


def test_recherche(connecte, store):
    store.ecrire("p/notes", "# Notes\n\n## Sonnette\n\n- cmds\n")
    assert "Sonnette" in connecte.get("/?q=sonnettes").text
    assert "aucun document ne contient tous les mots" in connecte.get("/?q=sonnette+absent").text
    assert "<script>x" not in connecte.get("/?q=<script>x").text


def test_version_pour_le_bandeau(connecte, store):
    avant = connecte.get("/version-contexte").json()["version"]
    assert f'data-version="{avant}"' in connecte.get("/").text
    store.ecrire("p/notes", "x\n")
    assert connecte.get("/version-contexte").json()["version"] == store.version() != avant


def test_journal_sans_contenu_prive(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))

    async def panne(scope, receive, send):
        raise ValueError("CONTENU-PRIVE")

    async def appel():
        scope = {"type": "http", "method": "GET", "path": "/panne", "query_string": b"q=SECRET"}
        with pytest.raises(ValueError):
            await journal._Asgi(panne)(scope, None, None)

    asyncio.run(appel())
    brut = "".join(f.read_text() for f in (tmp_path / ".journal").iterdir())
    assert "ValueError" in brut and "GET /panne" in brut
    assert "CONTENU-PRIVE" not in brut and "SECRET" not in brut
    assert journal.synthese(1)["comptes"]["erreur"] == 1


@pytest.mark.parametrize("chemin, attendu", [("/lent", 1), ("/memoire/sauvegarde", 0)])
def test_lenteur_sauf_sauvegarde(monkeypatch, tmp_path, chemin, attendu):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(journal, "SEUIL_LENTEUR_MS", 0)

    async def lente(scope, receive, send):
        await send({"type": "http.response.start", "status": 200})

    async def rien(m):
        pass

    asyncio.run(journal._Asgi(lente)({"type": "http", "method": "POST", "path": chemin}, None, rien))
    assert journal.synthese(1)["comptes"].get("lenteur", 0) == attendu


def test_sante_affiche_les_contradictions(connecte, store):
    store.ecrire("maison/resume", "| PC Atlas | `atlas` / `192.168.1.50` | Plex |\n")
    assert "Aucune contradiction" in connecte.get("/admin/memoire/sante").text
    store.ecrire("maison/notes", "PC Atlas 192.168.1.51\n")
    r = connecte.get("/admin/memoire/sante")
    assert r.status_code == 200 and "atlas (PC Atlas)" in r.text and 'href="/doc/maison/notes"' in r.text


def test_marquer_verifie_depuis_la_page_document(connecte, store):
    store.ecrire("maison/etat", "# État\n\ntexte\n")
    f = store._fichier("maison/etat")
    f.write_text(f.read_text(encoding="utf-8").replace(store.lire("maison/etat").maj, "2025-01-10T10:00:00+01:00"),
                 encoding="utf-8")
    assert "À revérifier" in connecte.get("/doc/maison/etat").text
    r = connecte.post("/verifier/maison/etat", headers=ORIGINE)
    assert r.status_code == 200 and "Marqué comme vérifié" in r.text and "À revérifier" not in r.text
    assert store.lire("maison/etat").verifie


def _contradiction_et_document_ancien(store):
    store.ecrire("maison/resume", "| PC Atlas | `atlas` / `192.168.1.50` | Plex |\n")
    store.ecrire("maison/notes", "PC Atlas 192.168.1.51\n")
    store.ecrire("maison/etat", "# État\n\ntexte\n")
    f = store._fichier("maison/etat")
    f.write_text(f.read_text(encoding="utf-8").replace(store.lire("maison/etat").maj, "2025-01-10T10:00:00+01:00"),
                 encoding="utf-8")
    store._commit("Document ancien", "essai")


def test_sante_visible_dans_la_barre_et_sur_l_accueil(connecte, store):
    store.ecrire("maison/resume", "# Maison\n")
    accueil = connecte.get("/").text
    assert "nb-alerte" not in accueil and "carte-sante" not in accueil
    _contradiction_et_document_ancien(store)
    accueil = connecte.get("/").text
    assert 'class="nb-alerte"' in accueil and "À vérifier dans la mémoire" in accueil
    assert "atlas (PC Atlas)" in accueil and "1 conseil" in accueil


def test_accueil_signale_les_documents_a_reverifier(connecte, store):
    _contradiction_et_document_ancien(store)
    accueil = connecte.get("/").text
    assert accueil.count('class="tag a-reverifier"') == 1 and "depuis plus de 180 jours" in accueil
    assert '<p class="surtitre">MCP Memory</p>' not in accueil


def test_projet_signale_les_documents_a_reverifier(connecte, store):
    _contradiction_et_document_ancien(store)
    page = connecte.get("/projet/maison").text
    assert page.count('class="tag a-reverifier"') == 1 and "0 section" not in page


def test_vue_d_ensemble_reprend_le_bilan_de_sante(connecte, store):
    _contradiction_et_document_ancien(store)
    page = connecte.get("/admin/memoire").text
    bilan = connecte.get("/admin/memoire/sante").text
    import re
    nb = re.search(r'class="pastille ko">(\d+) à corriger', bilan).group(1)
    assert re.search(r'class="tuile-val">' + nb + r'</span><span class="tuile-lib">à corriger', page)
    assert "points de santé" not in page


def test_sante_propose_les_actions(connecte, store):
    _contradiction_et_document_ancien(store)
    store.creer_projet("vide", "Vide")
    store.ecrire("vide/notes", "x\n")
    page = connecte.get("/admin/memoire/sante").text
    assert 'action="/verifier/maison/etat"' in page and 'href="/nouveau?projet=vide&amp;nom=resume"' in page
    r = connecte.post("/verifier/maison/etat", data={"retour": "/admin/memoire/sante#sante-maison"}, headers=ORIGINE,
                      follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/admin/memoire/sante?fait=maison/etat%20marqu%C3%A9%20comme%20v%C3%A9rifi%C3%A9#sante-maison"
    page = connecte.get(r.headers["location"]).text
    assert 'action="/verifier/maison/etat"' not in page
    assert "maison/etat marqu" in page and "searchParams.delete(\"fait\")" in page
    assert "searchParams.delete" not in connecte.get("/admin/memoire/sante").text
    r = connecte.post("/verifier/maison/etat", data={"retour": "https://ailleurs.example"}, headers=ORIGINE,
                      follow_redirects=False)
    assert r.headers["location"].startswith("/doc/maison/etat?msg=")  # jamais vers un autre site


def test_bandeau_de_sante_sur_le_document(connecte, store):
    _contradiction_et_document_ancien(store)
    notes = connecte.get("/doc/maison/notes").text
    assert "Contradiction." in notes and 'href="/doc/maison/resume"' in notes and "192.168.1.51</code> ici" in notes
    assert "À revérifier." in connecte.get("/doc/maison/etat").text
    assert "bandeau-sante" not in connecte.get("/doc/maison/resume?version=" + store.historique("maison/resume")[0].sha).text


def test_une_seule_recherche_par_ecran_et_acces_clavier(connecte, store):
    store.ecrire("p/notes", "# Notes\n\ntexte\n")
    accueil = connecte.get("/").text
    assert 'class="aller-contenu" href="#contenu"' in accueil and 'id="contenu"' in accueil
    assert 'id="recherche-globale"' in accueil and "autofocus" not in accueil  # « / » suffit : pas de focus imposé
    assert "grande-recherche seulement-mobile" in accueil and "Que cherchez-vous" not in accueil
    resultats = connecte.get("/?q=texte").text
    assert "grande-recherche compacte seulement-mobile" in resultats


def test_palette_de_commandes(connecte, store):
    store.creer_projet("maison", "Maison")
    store.creer_projet("nas", "NAS", parent="maison")
    store.ecrire("maison/nas/etat", "# NAS\n", titre="Serveur : NAS")
    store.ecrire("maison/ancien", "x\n", titre="Ancien journal", tags=["archive"])
    page = connecte.get("/").text
    assert '/static/palette.js' in page and "data-palette" in page
    r = connecte.get("/palette")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    elements = r.json()["elements"]
    par_titre = {e["t"]: e for e in elements}
    assert par_titre["Serveur : NAS"] == {"g": "doc", "t": "Serveur : NAS", "s": "NAS · maison/nas/etat",
                                          "u": "/doc/maison/nas/etat"}
    assert par_titre["Ancien journal"]["a"] == 1
    assert par_titre["NAS"] == {"g": "projet", "t": "NAS", "s": "Sous-projet de Maison", "u": "/projet/maison/nas"}
    assert par_titre["Mémoire › Santé"]["u"] == "/admin/memoire/sante"
    assert par_titre["Hooks › Mes règles"]["s"] == "Claude"
    assert {"Nouveau document", "Nouveau projet", "Accueil"} <= set(par_titre)
    connecte.cookies.clear()
    assert connecte.get("/palette", follow_redirects=False).status_code == 303


DOC_SECTIONS = "# Réseau\n\nIntro.\n\n## Topologie\n\nBox.\n\n### Switchs\n\nDeux switchs.\n\n## DNS\n\nAdGuard.\n"


def test_liens_de_modification_par_section(connecte, store):
    store.ecrire("maison/reseau", DOC_SECTIONS, titre="Réseau")
    page = connecte.get("/doc/maison/reseau").text
    # Le titre principal est retiré de l'affichage : les liens commencent à « Topologie » (section 1.1).
    assert 'href="/editer/maison/reseau?section=1.1"' in page and 'data-sections="1.1 1.1.1 1.2"' in page


def test_modifier_une_section(connecte, store):
    store.ecrire("maison/reseau", DOC_SECTIONS, titre="Réseau", tags=["lan"])
    page = connecte.get("/editer/maison/reseau?section=1.1").text
    assert "Modifier « Topologie »" in page and 'name="section" value="1.1"' in page
    assert "Deux switchs." in page and "AdGuard" not in page  # sous-sections comprises, pas la suite
    base = page.split('name="base" value="')[1].split('"')[0]
    r = connecte.post("/enregistrer", headers=ORIGINE, data={
        "chemin": "maison/reseau", "base": base, "section": "1.1",
        "contenu": "## Topologie\r\n\r\nBox Pop.\r\n"})
    assert r.status_code == 200
    doc = store.lire("maison/reseau")
    assert doc.contenu == "# Réseau\n\nIntro.\n\n## Topologie\n\nBox Pop.\n\n## DNS\n\nAdGuard.\n"
    assert doc.titre == "Réseau" and doc.tags == ["lan"]
    assert store.historique("maison/reseau")[0].message == "Modification de la section « Topologie » de maison/reseau"


def test_section_modifiee_entre_temps_refusee(connecte, store):
    store.ecrire("maison/reseau", DOC_SECTIONS, titre="Réseau")
    base = connecte.get("/editer/maison/reseau?section=1.2").text.split('name="base" value="')[1].split('"')[0]
    store.remplacer("maison/reseau", "Intro.", "Intro modifiée par Claude.")
    r = connecte.post("/enregistrer", headers=ORIGINE, data={
        "chemin": "maison/reseau", "base": base, "section": "1.2", "contenu": "## DNS\n\nAutre.\n"})
    assert "modifié par quelqu&#39;un d&#39;autre" in r.text
    assert "AdGuard" in store.lire("maison/reseau").contenu
    assert "n&#39;existe plus" in connecte.get("/editer/maison/reseau?section=9").text


def test_apercu_markdown(connecte):
    r = connecte.post("/apercu", headers=ORIGINE, data={"contenu": "## Titre\n\n- [x] fait\n\n<script>x</script> `maison/reseau`"})
    assert r.status_code == 200 and "<h2>Titre</h2>" in r.text and "case-tache" in r.text
    assert "<script>" not in r.text  # HTML brut désactivé
    assert connecte.post("/apercu", data={"contenu": "x"}, headers={"origin": "http://ailleurs"}).status_code == 403


def test_aucun_composant_natif_dans_les_gabarits():
    """Confirmations, alertes et saisies passent par les composants de l'application (static/ui.js)."""
    import re
    from pathlib import Path
    racine = Path(web.__file__).parent
    fichiers = list((racine / "templates").glob("*.html")) + [racine / "static" / "palette.js"]
    natifs = re.compile(r"(?<![\w.])(confirm|alert|prompt)\s*\(|onsubmit=\"return confirm|onclick=\"return confirm")
    trouves = [f"{f.name}: {m.group(0)}" for f in fichiers for m in natifs.finditer(f.read_text(encoding="utf-8"))]
    assert trouves == []
    assert '<script src="/static/ui.js' in (racine / "templates" / "base.html").read_text(encoding="utf-8")


def test_ui_js_charge_avant_les_scripts_des_pages(connecte, store):
    """Les gabarits appellent UI.* dès leur lecture (ex. UI.surSortie dans l'éditeur) : ui.js ne doit pas être différé."""
    page = connecte.get("/nouveau").text
    balise = page.split('src="/static/ui.js')[1].split(">")[0]
    assert "defer" not in balise and "async" not in balise
    assert page.index('src="/static/ui.js') < page.index("UI.surSortie")


def test_ui_js_n_emprunte_pas_les_classes_des_pages():
    """Les classes posées par ui.js sont préfixées « ui- » : « vide » (état vide des pages) déformait les listes."""
    import re
    from pathlib import Path
    source = (Path(__file__).parent.parent / "app" / "static" / "ui.js").read_text(encoding="utf-8")
    etats = {"retrait", "sortie", "visible", "actif"}  # états, jamais stylés seuls dans style.css
    css = (Path(__file__).parent.parent / "app" / "static" / "style.css").read_text(encoding="utf-8")
    for classe in re.findall(r'classList\.(?:add|remove|toggle)\("([^"]+)"', source):
        assert classe.startswith("ui-") or classe in etats, classe
    for etat in etats:
        assert not re.search(r"(^|[},])\." + etat + r"[^-\w]", css, re.M), etat


def test_recherche_sans_resultat_et_menu(connecte, store):
    store.ecrire("p/notes", "# Notes\n\ntexte\n")
    vide = connecte.get("/?q=introuvable").text
    assert "Aucun résultat pour « introuvable »" in vide and "0 document" not in vide
    assert '<a href="/" class="">' in vide  # « Accueil » n'est pas surligné pendant une recherche
    assert '<a href="/" class="actif">' in connecte.get("/").text


def test_contradiction_classee_normale_depuis_la_sante(connecte, store):
    _contradiction_et_document_ancien(store)
    page = connecte.get("/admin/memoire/sante").text
    assert 'action="/contradictions/ignorer"' in page and "est pas une erreur" in page
    import re
    cle = re.search(r'name="cle" value="([^"]+)"', page).group(1).replace("&#34;", '"')
    r = connecte.post("/contradictions/ignorer", data={"cle": cle}, headers=ORIGINE, follow_redirects=False)
    from urllib.parse import unquote
    assert r.status_code == 303 and "classée comme normale" in unquote(r.headers["location"])
    page = connecte.get("/admin/memoire/sante").text
    assert "Aucune contradiction relevée" in page and "1 contradiction classée comme normale" in page
    assert "Machine <strong>atlas" not in connecte.get("/").text  # plus dans la carte de santé de l'accueil
    connecte.post("/contradictions/retablir", data={"cle": cle}, headers=ORIGINE)
    assert 'action="/contradictions/ignorer"' in connecte.get("/admin/memoire/sante").text
    assert connecte.post("/contradictions/ignorer", data={"cle": "x"}, headers=ORIGINE).status_code == 404


def test_interface_en_anglais_par_cookie(connecte, store):
    store.ecrire("maison/nas", "# NAS\n\n## Réseau\n\n192.168.1.20\n", auteur="test")
    r = connecte.get("/langue/en", params={"suite": "/"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/" and "langue=en" in r.headers["set-cookie"]
    for url in ["/", "/doc/maison/nas", "/admin/memoire/sante", "/claude/hooks", "/clients/claude-code"]:
        page = connecte.get(url).text
        assert '<html lang="en">' in page, url
        assert '"Confirmer": "Confirm"' in page  # textes de ui.js traduits pour la page
    assert "Shared context" in connecte.get("/").text
    connecte.get("/langue/fr")
    assert '<html lang="fr">' in connecte.get("/").text


def test_langue_du_navigateur_et_langue_inconnue(client):
    page = client.get("/connexion", headers={"accept-language": "en-US,en;q=0.9"}).text
    assert '<html lang="en">' in page and "Create the account" in page
    assert client.get("/langue/xx").status_code == 404
    r = client.get("/langue/en", params={"suite": "https://exemple.org/"}, follow_redirects=False)
    assert r.headers["location"] == "/"  # pas de redirection vers un autre site


def test_messages_d_erreur_traduits(connecte):
    connecte.cookies.set("langue", "en")
    r = connecte.post("/regles/simple", data={"action": "", "decision": "ask"}, headers=ORIGINE)
    assert "Choose what Claude wants to do." in r.text


def test_echecs_connexion_memoire_bornee(tmp_path, monkeypatch):
    """Des adresses forgées en masse ne font pas grossir sans fin la table des échecs."""
    from app import compte
    monkeypatch.setattr(compte, "ADRESSES_SUIVIES", 50)
    c = compte.Comptes(tmp_path / "compte")
    for i in range(5):
        c.noter_echec("10.0.0.1")
    assert c.bloque("10.0.0.1")
    for i in range(500):
        c.noter_echec(f"192.0.2.{i}")
    assert len(c._echecs) <= 50
    # les plus récentes sont gardées : la dernière adresse vue reste suivie
    assert "192.0.2.499" in c._echecs


def test_echecs_connexion_oublie_les_delais_ecoules(tmp_path, monkeypatch):
    from app import compte
    monkeypatch.setattr(compte, "ADRESSES_SUIVIES", 3)
    c = compte.Comptes(tmp_path / "compte")
    for ip in ("a", "b", "c"):
        c.noter_echec(ip)
    c._echecs = {ip: (nb, 0.0) for ip, (nb, _) in c._echecs.items()}  # délais écoulés
    c.noter_echec("d")
    assert set(c._echecs) == {"d"}


def test_entetes_de_securite(connecte):
    import re
    for url in ("/", "/static/ui.js", "/connexion"):
        r = connecte.get(url, follow_redirects=False)
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["x-frame-options"] == "DENY"
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    r = connecte.get("/")
    nonce = re.search(r"'nonce-([^']+)'", r.headers["content-security-policy"]).group(1)
    scripts = re.findall(r"<script(?![^>]*\bsrc=)(?![^>]*application/json)([^>]*)>", r.text)
    assert scripts and all(f'nonce="{nonce}"' in s for s in scripts)
    assert "'unsafe-inline'" not in r.headers["content-security-policy"].split("script-src")[1].split(";")[0]
    # un nonce par réponse
    assert nonce not in connecte.get("/").headers["content-security-policy"]


def test_entetes_de_securite_sans_session(client):
    r = client.get("/admin", follow_redirects=False)
    assert r.status_code in (302, 303) and r.headers["x-frame-options"] == "DENY"


def test_installation_exige_le_jeton(client, caplog):
    import logging
    mdp = "mot-de-passe-de-test"
    with caplog.at_level(logging.INFO, logger="contexte.compte"):
        page = client.get("/installation").text
    jeton = web.comptes.jeton_installation()
    assert 'name="jeton"' in page and "docker compose logs web" in page
    assert f"/installation?jeton={jeton}" in caplog.text  # écrit dans le journal du conteneur
    for faux in ("", "faux", jeton[:-1]):
        r = client.post("/installation", data={"identifiant": "essai", "mdp": mdp, "confirmation": mdp, "jeton": faux},
                        headers=ORIGINE, follow_redirects=False)
        assert r.status_code == 200 and "Jeton d&#39;installation incorrect" in r.text
        assert not web.comptes.existe()
    # le lien du journal pré-remplit le champ
    assert f'value="{jeton}"' in client.get(f"/installation?jeton={jeton}").text
    r = client.post("/installation", data={"identifiant": "essai", "mdp": mdp, "confirmation": mdp, "jeton": jeton},
                    headers=ORIGINE, follow_redirects=False)
    assert r.status_code == 303 and web.comptes.existe()
    assert web.comptes._jeton_installation is None  # effacé une fois le compte créé


def test_jeton_installation_redemande_apres_reinitialisation(client, connecte):
    premier = web.comptes._jeton_installation
    assert premier is None
    web.comptes.reinitialiser()
    assert web.comptes.jeton_installation() != ""
    assert client.get("/", follow_redirects=False).headers["location"] == "/installation"
