"""Interface web de consultation et d'édition du contexte (port 8766)."""

from __future__ import annotations

import functools
import hmac
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass
import re
import os
import secrets
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlencode, urlparse

import uvicorn
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markdown_it import MarkdownIt
from markupsafe import Markup, escape

import json

from . import coherence, fichier_projet, fraicheur, i18n, indicateurs, journal, maj, recherche, regles, sauvegarde, usage
from .i18n import N_, _, _n
from .installation import CHEMIN as CHEMIN_INSTALLATION, procedure as procedure_installation
from .sections import taille as taille_tokens
from .compte import COOKIE, Comptes, ErreurCompte
from .importer import nom_document
from .store import (DOC_DIRECTIVES, PROJET_PROCEDURES, Document, ErreurContexte, ErreurSecret, Store, empreinte,
                    plier, verifier_chemin, verifier_conteneur)

ICI = Path(__file__).parent
store = Store()
md = MarkdownIt("commonmark", {"html": False, "linkify": False, "typographer": True}).enable("table").enable("strikethrough")

comptes = Comptes()
URL_MCP = (os.environ.get("MCP_PUBLIC_URL", "").strip().rstrip("/") + "/mcp") if os.environ.get("MCP_PUBLIC_URL", "").strip() else ""
# Adresse du serveur MCP vue depuis le conteneur web (vérification du jeton)
MCP_INTERNE = os.environ.get("MCP_INTERNE", "http://mcp:8765").rstrip("/")

@asynccontextmanager
async def _cycle_de_vie(_app: FastAPI):
    """Au démarrage : planificateur de la sauvegarde nocturne, purge du journal d'usage."""
    sauvegarde.demarrer_planificateur(store)
    usage.purger()
    yield


app = FastAPI(title="MCP Memory", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_cycle_de_vie)
app.mount("/static", StaticFiles(directory=ICI / "static"), name="static")
templates = Jinja2Templates(directory=ICI / "templates")
templates.env.filters["markdown"] = md.render
# Traduction dans les gabarits : _("…"), _n(singulier, pluriel, n), _m / _mn pour un texte contenant du HTML.
templates.env.globals.update(_=i18n._, _c=i18n._c, _n=i18n._n, _m=i18n._m, _mn=i18n._mn, langue=i18n.langue,
                             LANGUES=i18n.LANGUES, nombre=i18n.nombre)


def textes_js() -> dict:
    """Traductions des textes de ui.js et palette.js (UI.t("…")), pour la langue de la page."""
    return {k: i18n.traduire(k) for k in TEXTES_JS} if i18n.langue() != i18n.SOURCE else {}


def _textes_js() -> list[str]:
    motif = re.compile(r"""\b(?:UI\.)?tn?\(\s*"((?:[^"\\]|\\.)*)"(?:\s*,\s*"((?:[^"\\]|\\.)*)")?""")
    textes = []
    for f in sorted((Path(__file__).parent / "static").glob("*.js")):
        for m in motif.finditer(f.read_text(encoding="utf-8")):
            textes += [t for t in m.groups() if t]
    return textes


TEXTES_JS = _textes_js()
templates.env.globals["textes_js"] = textes_js
date_fr = i18n.date


def navigation() -> dict:
    """Projets et nombre de documents sans projet, pour la barre latérale."""
    return {"projets": store.lister_projets(),
            "sans_projet": sum(1 for d in store.lister() if d.categorie == "general" and d.chemin != DOC_DIRECTIVES)}


@dataclass(frozen=True)
class BilanSante:
    projets: list            # indicateurs.InfoProjet, avec leurs alertes
    contradictions: list     # coherence.Contradiction

    @property
    def alertes(self) -> list:
        return [a for p in self.projets for a in p.alertes]

    @property
    def a_corriger(self) -> int:
        """Contradictions et alertes importantes : ce qui mérite d'être signalé partout."""
        return len(self.contradictions) + sum(a.niveau == "important" for a in self.alertes)

    @property
    def conseils(self) -> int:
        return sum(a.niveau != "important" for a in self.alertes)

    def du_document(self, chemin: str) -> tuple[list, list]:
        """(alertes, contradictions) qui concernent un document."""
        return ([a for a in self.alertes if a.chemin == chemin],
                [c for c in self.contradictions if chemin in c.chemins])


@functools.lru_cache(maxsize=4)
def _bilan(_store_id: int, _version: str, _jour: str, _langue: str) -> BilanSante:
    return BilanSante(indicateurs.analyser(store), coherence.du_store(store))


def bilan_sante() -> BilanSante:
    """Recalculé quand le contexte change, et chaque jour (documents qui deviennent « à revérifier »)."""
    return _bilan(id(store), store.version(), datetime.now().date().isoformat(), i18n.langue())


def sans_titre(contenu: str, titre: str) -> str:
    """Retire le premier « # Titre » du contenu s'il répète le titre affiché dans l'en-tête."""
    debut = contenu.lstrip("\n")
    premiere, _sep, reste = debut.partition("\n")
    if premiere.startswith("# ") and premiere[2:].strip() == titre.strip():
        return reste
    return contenu


templates.env.filters["date_fr"] = date_fr
templates.env.filters["sans_titre"] = sans_titre
templates.env.globals["navigation"] = navigation
templates.env.globals["maj_disponible"] = maj.disponible
templates.env.globals["bilan_sante"] = bilan_sante
templates.env.filters["tokens"] = taille_tokens

RENVOI_HTML = re.compile(r"<code>([a-z0-9][a-z0-9-]{0,63}(?:/[a-z0-9][a-z0-9-]{0,63}){1,2})</code>")


def liens_documents(html: str) -> str:
    """`projet/document` cité dans un texte → lien vers le document (ou le sous-projet) s'il existe,
    marqué s'il est absent."""
    def remplacer(m):
        chemin = m.group(1)
        if store.existe(chemin):
            return f'<a class="renvoi" href="/doc/{chemin}"><code>{chemin}</code></a>'
        if chemin.count("/") == 1 and store.projet_existe(chemin):
            return f'<a class="renvoi" href="/projet/{chemin}"><code>{chemin}</code></a>'
        projet = chemin.split("/")[0]
        if store.projet_existe(projet):
            return f'<code class="renvoi-casse" title="{_("Document absent")}">{chemin}</code>'
        return m.group(0)
    return RENVOI_HTML.sub(remplacer, html)


templates.env.filters["liens_documents"] = liens_documents

TITRE_HTML = re.compile(r"<h([1-6])>")


def ancres_titres(html: str) -> str:
    """Numérote les titres (id="s-1", "s-2"…) dans l'ordre, pour le sommaire de la page document."""
    compteur = iter(range(1, 10_000))
    return TITRE_HTML.sub(lambda m: f'<h{m.group(1)} id="s-{next(compteur)}">', html)


templates.env.filters["ancres_titres"] = ancres_titres

CASE_HTML = re.compile(r"<li>(<p>)?\[([ xX])\]\s*")


def cases(html: str) -> str:
    """Listes de tâches Markdown « - [ ] » / « - [x] » affichées comme des cases (lecture seule)."""
    return CASE_HTML.sub(lambda m: f'<li class="tache{" faite" if m.group(2) in "xX" else ""}">{m.group(1) or ""}'
                         f'<span class="case-tache" aria-hidden="true"></span>', html)


templates.env.filters["cases"] = cases


def apercu(contenu: str, longueur: int = 150) -> str:
    """Premier paragraphe de texte d'un Markdown (sans titres, tableaux ni balises), tronqué."""
    for ligne in (contenu or "").splitlines():
        l = ligne.strip()
        if not l or l.startswith(("#", "|", "```", ">", "---", "_chemin")):
            continue
        l = re.sub(r"[*_`]|\[([^\]]*)\]\([^)]*\)", lambda m: m.group(1) or "", l).lstrip("-*0123456789. ")
        return l if len(l) <= longueur else l[:longueur].rsplit(" ", 1)[0] + "…"
    return ""


templates.env.filters["apercu"] = apercu
templates.env.globals["utilisateur_courant"] = lambda request: getattr(request.state, "user", "")
def base_mcp(request: Request) -> str:
    """Adresse du serveur MCP sans « /mcp ». MCP_PUBLIC_URL s'il est renseigné ; sinon l'adresse de
    cette interface (reverse proxy qui sert /mcp et l'interface sous le même nom), le port 8766
    devenant 8765 en accès direct."""
    if URL_MCP:
        return URL_MCP.removesuffix("/mcp")
    h = request.headers
    proto = (h.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip()
    hote = (h.get("x-forwarded-host") or h.get("host") or request.url.netloc).split(",")[0].strip()
    if hote.endswith(":8766"):
        hote = hote[:-5] + ":8765"
    return f"{proto}://{hote}"


# Procédure d'installation d'un poste Claude Code (app/installation.py)
templates.env.globals["url_installation"] = lambda request: base_mcp(request) + CHEMIN_INSTALLATION

# Pages accessibles sans session (le reste redirige vers /connexion)
PUBLIQUES = {"/sante", "/connexion", "/installation"}


@app.middleware("http")
async def authentification(request: Request, call_next):
    chemin = request.url.path
    request.state.langue = i18n.choisir(request.cookies.get(i18n.COOKIE), request.headers.get("accept-language"))
    i18n.definir(request.state.langue)
    # le choix de la langue sert aussi aux pages de connexion et de création du compte
    if chemin.startswith(("/static/", "/langue/")) or chemin in ("/sante", CHEMIN_INSTALLATION):
        return await call_next(request)
    if not comptes.existe():
        if chemin == "/installation":
            return await call_next(request)
        return RedirectResponse("/installation", status_code=303)
    if chemin in PUBLIQUES:
        return await call_next(request)
    user = comptes.session(request.cookies.get(COOKIE))
    if not user:
        if request.method == "GET":
            suite = chemin + (f"?{request.url.query}" if request.url.query else "")
            return RedirectResponse("/connexion?" + urlencode({"suite": suite}), status_code=303)
        return JSONResponse({"detail": _("Session expirée : rechargez la page et reconnectez-vous.")}, status_code=401)
    request.state.user = user
    if request.method == "GET" and chemin != "/version-contexte":
        # Relevée avant la lecture des données : une écriture pendant le rendu sera signalée.
        request.state.version_contexte = store.version()
    return await call_next(request)


# En-têtes de sécurité de toutes les réponses. Scripts : fichiers de /static et blocs <script>
# portant le nonce de la requête (pas de 'unsafe-inline' : un script injecté ne s'exécute pas).
# Styles : 'unsafe-inline' pour les attributs style="…" des gabarits.
CSP = ("default-src 'self'; script-src 'self' 'nonce-{nonce}'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
       "form-action 'self'; frame-ancestors 'none'")
ENTETES_SECURITE = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
}


@app.middleware("http")  # déclaré après « authentification » : l'enveloppe, redirections comprises
async def entetes_securite(request: Request, call_next):
    request.state.csp_nonce = nonce = secrets.token_urlsafe(16)
    reponse = await call_next(request)
    for nom, valeur in ENTETES_SECURITE.items():
        reponse.headers.setdefault(nom, valeur)
    reponse.headers.setdefault("Content-Security-Policy", CSP.format(nonce=nonce))
    return reponse


templates.env.globals["csp_nonce"] = lambda request: getattr(request.state, "csp_nonce", "")


def utilisateur(request: Request) -> str:
    return getattr(request.state, "user", "") or "anonyme"


def meme_origine(request: Request) -> None:
    """Protection CSRF simple : un POST doit venir de cette même interface."""
    origine = request.headers.get("origin") or request.headers.get("referer") or ""
    hote = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
    if not origine or urlparse(origine).netloc != hote:
        raise HTTPException(403, _("Requête refusée (origine différente)."))


def rendu(request: Request, nom: str, **ctx) -> HTMLResponse:
    return templates.TemplateResponse(request, nom, ctx)


# ------------------------------------------------------------------ espaces et onglets
# Trois espaces (Claude, Connexion, Administration), chacun avec ses onglets et parfois des
# sous-onglets ; une adresse par onglet. Contexte (accueil, projets) reste hors de ce schéma.
ESPACES = {
    "claude": {
        "titre": N_("Claude"), "url": "/claude",
        "onglets": [("directives", N_("Directives"), "/claude/directives"),
                    ("procedures", N_("Procédures"), "/claude/procedures"),
                    ("hooks", N_("Hooks"), "/claude/hooks")],
    },
    "connexion": {
        "titre": N_("Connexion"), "url": "/clients",
        "onglets": [("claude-code", "Claude Code", "/clients/claude-code"),
                    ("desktop", "Claude Desktop", "/clients/desktop"),
                    ("claude-ai", "claude.ai", "/clients/claude-ai"),
                    ("projet", N_("Projet Claude"), "/clients/projet"),
                    ("jeton", N_("Jeton"), "/clients/jeton")],
    },
    "admin": {
        "titre": N_("Administration"), "url": "/admin",
        "onglets": [("memoire", N_("Mémoire"), "/admin/memoire"),
                    ("historique", N_("Historique"), "/admin/historique"),
                    ("journal", N_("Journal"), "/admin/journal"),
                    ("sauvegarde", N_("Sauvegarde"), "/admin/sauvegarde"),
                    ("mise-a-jour", N_("Mise à jour"), "/admin/mise-a-jour"),
                    ("compte", N_("Compte"), "/admin/compte")],
    },
}
SOUS_ONGLETS = {
    ("claude", "hooks"): [("modeles", N_("Règles prêtes à l'emploi"), "/claude/hooks"),
                          ("mes-regles", N_("Mes règles"), "/claude/hooks/mes-regles"),
                          ("avance", N_("Avancé"), "/claude/hooks/avance"),
                          ("tester", N_("Tester"), "/claude/hooks/tester")],
    ("admin", "memoire"): [("vue", N_("Vue d'ensemble"), "/admin/memoire"),
                           ("sante", N_("Santé"), "/admin/memoire/sante"),
                           ("usage", N_("Usage par Claude"), "/admin/memoire/usage")],
    ("admin", "mise-a-jour"): [("version", N_("Version"), "/admin/mise-a-jour"),
                               ("depot", N_("Dépôt de référence"), "/admin/mise-a-jour/depot"),
                               ("journal", N_("Journal"), "/admin/mise-a-jour/journal")],
}


def rendu_espace(request: Request, gabarit: str, espace: str, onglet: str, sous_onglet: str = "",
                 sous_titre: str = "", **ctx) -> HTMLResponse:
    """Page d'un onglet : navigation de l'espace (onglets, sous-onglets) + contenu."""
    e = ESPACES[espace]
    onglets = [(cle, _(lib), url) for cle, lib, url in e["onglets"]]
    titre_onglet = next(lib for cle, lib, _url in onglets if cle == onglet)
    sous = [(cle, _(lib), url) for cle, lib, url in SOUS_ONGLETS.get((espace, onglet), [])]
    nav = dict(espace=espace, titre=_(e["titre"]), onglets=onglets, onglet=onglet, titre_onglet=titre_onglet,
               sous_onglets=sous, sous_onglet=sous_onglet or (sous[0][0] if sous else ""), sous_titre=sous_titre)
    ctx.setdefault("msg", "")
    ctx.setdefault("erreur", "")
    return rendu(request, gabarit, nav_espace=nav, **ctx)


def vers(url: str, **params) -> RedirectResponse:
    """Redirection 303 vers une page, avec message éventuel (msg=…, erreur=…) et ancre (ancre=…)."""
    ancre = params.pop("ancre", "")
    params = {k: v for k, v in params.items() if v}
    return RedirectResponse(url + (f"?{urlencode(params)}" if params else "") + (f"#{ancre}" if ancre else ""),
                            status_code=303)


def vers_doc(chemin: str, **params) -> RedirectResponse:
    url = f"/doc/{quote(chemin)}"
    if params:
        url += "?" + "&".join(f"{k}={quote(str(v))}" for k, v in params.items())
    return RedirectResponse(url, status_code=303)


@app.exception_handler(ErreurContexte)
async def erreur_contexte(request: Request, exc: ErreurContexte):
    journal.enregistrer("avertissement", f"{request.method} {request.url.path}", str(exc))
    return rendu(request, "erreur.html", message=str(exc))


def _suite_sure(suite: str) -> str:
    """Évite les redirections vers un autre site : chemin local uniquement."""
    return suite if suite.startswith("/") and not suite.startswith("//") and "\\" not in suite else "/"


def _ip(request: Request) -> str:
    return request.client.host if request.client else "?"


def _avec_session(request: Request, reponse: RedirectResponse, longue: bool) -> RedirectResponse:
    valeur, duree = comptes.ouvrir_session(longue)
    https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    reponse.set_cookie(COOKIE, valeur, max_age=duree if longue else None, httponly=True,
                       samesite="lax", secure=https, path="/")
    return reponse


@app.get("/installation", response_class=HTMLResponse)
def installation_form(request: Request, jeton: str = ""):
    if comptes.existe():
        return RedirectResponse("/connexion", status_code=303)
    comptes.jeton_installation()  # tiré (et écrit dans le journal du conteneur) dès le premier affichage
    return rendu(request, "auth.html", mode="installation", erreur="", identifiant="", jeton=jeton[:64])


@app.post("/installation", dependencies=[Depends(meme_origine)])
def installation(request: Request, identifiant: str = Form(...), mdp: str = Form(...), confirmation: str = Form(...),
                 jeton: str = Form("")):
    try:
        comptes.creer(identifiant, mdp, confirmation, jeton)
    except ErreurCompte as e:
        if comptes.existe():
            return RedirectResponse("/connexion", status_code=303)
        return rendu(request, "auth.html", mode="installation", erreur=str(e), identifiant=identifiant,
                     jeton=jeton[:64])
    return _avec_session(request, RedirectResponse("/", status_code=303), longue=True)


@app.get("/connexion", response_class=HTMLResponse)
def connexion_form(request: Request, suite: str = "/"):
    if comptes.session(request.cookies.get(COOKIE)):
        return RedirectResponse(_suite_sure(suite), status_code=303)
    return rendu(request, "auth.html", mode="connexion", erreur="", identifiant="", suite=_suite_sure(suite))


@app.post("/connexion", dependencies=[Depends(meme_origine)])
def connexion(request: Request, identifiant: str = Form(""), mdp: str = Form(""), souvenir: str = Form(""),
              suite: str = Form("/")):
    ip, suite = _ip(request), _suite_sure(suite)
    reste = comptes.bloque(ip)
    if reste:
        erreur = _("Trop d'essais : réessayez dans {n} min.", n=reste // 60 + 1)
    elif comptes.verifier(identifiant, mdp):
        comptes.noter_succes(ip)
        return _avec_session(request, RedirectResponse(suite, status_code=303), longue=bool(souvenir))
    else:
        comptes.noter_echec(ip)
        erreur = _("Identifiant ou mot de passe incorrect.")
    return rendu(request, "auth.html", mode="connexion", erreur=erreur, identifiant=identifiant, suite=suite)


@app.post("/deconnexion", dependencies=[Depends(meme_origine)])
def deconnexion():
    reponse = RedirectResponse("/connexion", status_code=303)
    reponse.delete_cookie(COOKIE, path="/")
    return reponse


@app.get("/admin", include_in_schema=False)
def espace_admin(user: str = Depends(utilisateur)):
    return vers("/admin/memoire")


def _compte(request: Request, msg: str = "", erreur: str = ""):
    return rendu_espace(request, "admin_compte.html", "admin", "compte", msg=msg, erreur=erreur,
                        sous_titre=_("Connecté en tant que {nom}.", nom=getattr(request.state, "user", "")))


@app.get("/admin/compte", response_class=HTMLResponse)
def compte_page(request: Request, msg: str = "", user: str = Depends(utilisateur)):
    return _compte(request, msg)


@app.get("/compte", include_in_schema=False)
def ancienne_page_compte(msg: str = "", user: str = Depends(utilisateur)):
    return vers("/admin/compte", msg=msg)


@app.post("/compte/mot-de-passe", dependencies=[Depends(meme_origine)])
def changer_mdp(request: Request, ancien: str = Form(...), mdp: str = Form(...), confirmation: str = Form(...),
                user: str = Depends(utilisateur)):
    try:
        comptes.changer_mdp(ancien, mdp, confirmation)
    except ErreurCompte as e:
        return _compte(request, erreur=str(e))
    # le secret a changé : nouvelle session pour ce navigateur, les autres sont déconnectés
    return _avec_session(request, vers("/admin/compte", msg=_("Mot de passe modifié")),
                         longue=True)


@app.get("/langue/{code}", include_in_schema=False)
def changer_langue(request: Request, code: str, suite: str = ""):
    """Choix de la langue de l'interface (retenu un an dans ce navigateur), puis retour à la page."""
    if code not in i18n.LANGUES:
        raise HTTPException(404)
    retour = _suite_sure(suite or urlparse(request.headers.get("referer", "")).path or "/")
    reponse = RedirectResponse(retour, status_code=303)
    reponse.set_cookie(i18n.COOKIE, code, max_age=365 * 24 * 3600, samesite="lax", path="/")
    return reponse


@app.get(CHEMIN_INSTALLATION, include_in_schema=False)
def installation_poste(request: Request):
    """Procédure d'installation d'un poste Claude Code, publique (aucun secret). Aussi servie par le
    serveur MCP : un reverse proxy qui n'envoie que /mcp au serveur MCP la sert donc quand même."""
    return PlainTextResponse(procedure_installation(base_mcp(request)), media_type="text/markdown; charset=utf-8")


def elements_palette() -> list[dict]:
    """Ce que la palette de commandes (⌘K) propose : g = groupe, t = titre, s = précision, u = adresse."""
    conteneurs = store.lister_conteneurs()
    titres = {p.slug: p.titre for p in conteneurs}
    elements = [{"g": "action", "t": _("Nouveau document"), "u": "/nouveau"},
                {"g": "action", "t": _("Nouveau projet"), "u": "/projets/nouveau"},
                {"g": "page", "t": _("Accueil"), "u": "/"}]
    for cle, e in ESPACES.items():
        for onglet, lib, url in e["onglets"]:
            sous = SOUS_ONGLETS.get((cle, onglet))
            for _cle, lib_sous, url_sous in sous or [(None, None, url)]:
                titre = f"{_(lib)} › {_(lib_sous)}" if lib_sous and lib_sous != lib else _(lib)
                elements.append({"g": "page", "t": titre, "s": _(e["titre"]), "u": url_sous})
    for p in conteneurs:
        elements.append({"g": "projet", "t": p.titre, "s": _("Sous-projet de {parent}", parent=titres.get(p.parent, p.parent))
                         if p.parent else _("Projet"), "u": f"/projet/{quote(p.slug)}"})
    for d in store.lister():
        element = {"g": "doc", "t": d.titre, "s": f"{titres.get(d.conteneur, _('Sans projet'))} · {d.chemin}",
                   "u": f"/doc/{quote(d.chemin)}"}
        if "archive" in d.tags:
            element["a"] = 1
        elements.append(element)
    return elements


@app.get("/palette", include_in_schema=False)
def palette(user: str = Depends(utilisateur)):
    return JSONResponse({"elements": elements_palette()}, headers={"Cache-Control": "no-store"})


@app.get("/version-contexte", include_in_schema=False)
def version_contexte(user: str = Depends(utilisateur)):
    """Dernier commit du contexte et mise à jour de l'application : ce que les pages ouvertes signalent."""
    return JSONResponse({"version": store.version(), "maj": maj.notification()}, headers={"Cache-Control": "no-store"})


@app.get("/sante", include_in_schema=False)
def sante():
    return PlainTextResponse("ok")


# ------------------------------------------------------------ mémoire : indicateurs et sauvegarde

SOUS_TITRE_MEMOIRE = N_("Ce que Claude charge : volumes en tokens (3,5 caractères par token), santé et usage.")


@app.get("/admin/memoire", response_class=HTMLResponse)
def memoire(request: Request, msg: str = "", user: str = Depends(utilisateur)):
    projets = indicateurs.analyser(store)
    tous = [d for p in projets for d in p.docs]
    return rendu_espace(request, "admin_memoire_vue.html", "admin", "memoire", "vue", msg=msg, projets=projets,
                        total_docs=len(tous), total_actifs=sum(p.tokens_actifs for p in projets),
                        total_archives=sum(p.tokens_archives for p in projets),
                        plus_gros=sorted((d for d in tous if not d.archive), key=lambda d: -d.tokens)[:8],
                        sous_titre=_(SOUS_TITRE_MEMOIRE))


@app.get("/admin/memoire/sante", response_class=HTMLResponse)
def memoire_sante(request: Request, fait: str = "", user: str = Depends(utilisateur)):
    return rendu_espace(request, "admin_memoire_sante.html", "admin", "memoire", "sante", fait=fait[:200],
                        projets=indicateurs.analyser(store), contradictions=coherence.du_store(store),
                        normales=store.contradictions_normales(),
                        delai_verification=fraicheur.DELAI_JOURS,
                        sous_titre=_(SOUS_TITRE_MEMOIRE))


@app.get("/admin/memoire/usage", response_class=HTMLResponse)
def memoire_usage(request: Request, jours: int = 30, user: str = Depends(utilisateur)):
    jours = jours if jours in (1, 7, 30, 90, 365) else 30
    return rendu_espace(request, "admin_memoire_usage.html", "admin", "memoire", "usage",
                        usage=usage.synthese(jours), sous_titre=_(SOUS_TITRE_MEMOIRE))


@app.get("/memoire", include_in_schema=False)
def ancienne_page_memoire(jours: int = 0, msg: str = "", user: str = Depends(utilisateur)):
    return vers("/admin/memoire/usage", jours=jours) if jours else vers("/admin/memoire", msg=msg)


@app.get("/admin/journal", response_class=HTMLResponse)
def page_journal(request: Request, jours: int = 7, type: str = "", user: str = Depends(utilisateur)):
    return rendu_espace(request, "admin_journal.html", "admin", "journal",
                        journal=journal.synthese(jours if jours in (1, 7, 30) else 7,
                                                 type if type in journal.TYPES else ""),
                        sous_titre=_("Erreurs, lenteurs et démarrages de l'interface web et du serveur MCP."))


@app.get("/admin/sauvegarde", response_class=HTMLResponse)
def page_sauvegarde(request: Request, msg: str = "", user: str = Depends(utilisateur)):
    return rendu_espace(request, "admin_sauvegarde.html", "admin", "sauvegarde", msg=msg,
                        sauvegarde=sauvegarde.etat(store),
                        sous_titre=_("Copie nocturne du contexte vers un dépôt Git, et export."))


def _zip(dossiers: list[Path], nom: str) -> Response:
    """Archive .zip des fichiers Markdown (avec leur en-tête titre / tags / maj), en mémoire."""
    import io
    import zipfile

    tampon = io.BytesIO()
    with store.verrou(), zipfile.ZipFile(tampon, "w", zipfile.ZIP_DEFLATED) as z:
        for d in dossiers:
            for f in sorted(d.rglob("*")):
                if f.is_file() and (f.suffix == ".md" or f.name == ".projet.yml"):
                    z.write(f, f.relative_to(store.docs).as_posix())
    jour = datetime.now().strftime("%Y%m%d")
    return Response(tampon.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{nom}-{jour}.zip"'})


@app.get("/export")
def exporter_tout(user: str = Depends(utilisateur)):
    return _zip([store.docs], "mcp-memory")


@app.get("/projet/{slug:path}/export")
def exporter_projet(slug: str, user: str = Depends(utilisateur)):
    projet = store.lire_projet(slug)
    return _zip([store.docs / projet.slug], f"mcp-memory-{projet.slug}")


@app.post("/memoire/sauvegarde", dependencies=[Depends(meme_origine)])
def sauvegarder_maintenant(user: str = Depends(utilisateur)):
    r = sauvegarde.sauvegarder(store)
    return vers("/admin/sauvegarde", msg=r["message"][:300])


# ------------------------------------------------------------ mise à jour de l'application
SOUS_TITRE_MAJ = N_("Compare la version en service au dépôt de référence, puis met à jour et redémarre en un clic.")


@app.get("/admin/mise-a-jour", response_class=HTMLResponse)
def mise_a_jour_page(request: Request, msg: str = "", user: str = Depends(utilisateur)):
    return rendu_espace(request, "admin_maj_version.html", "admin", "mise-a-jour", "version", msg=msg,
                        etat=maj.etat(), sous_titre=_(SOUS_TITRE_MAJ))


@app.get("/admin/mise-a-jour/depot", response_class=HTMLResponse)
def mise_a_jour_depot_page(request: Request, msg: str = "", erreur: str = "", user: str = Depends(utilisateur)):
    return rendu_espace(request, "admin_maj_depot.html", "admin", "mise-a-jour", "depot", msg=msg, erreur=erreur,
                        etat=maj.etat(), sous_titre=_(SOUS_TITRE_MAJ))


@app.get("/admin/mise-a-jour/journal", response_class=HTMLResponse)
def mise_a_jour_journal(request: Request, user: str = Depends(utilisateur)):
    return rendu_espace(request, "admin_maj_journal.html", "admin", "mise-a-jour", "journal",
                        journal=maj.journal(lignes=400), sous_titre=_(SOUS_TITRE_MAJ))


@app.get("/mise-a-jour", include_in_schema=False)
def ancienne_page_maj(user: str = Depends(utilisateur)):
    return vers("/admin/mise-a-jour")


@app.get("/mise-a-jour/etat")
def mise_a_jour_etat(user: str = Depends(utilisateur)):
    return JSONResponse({**maj.etat(), "journal": maj.journal()}, headers={"Cache-Control": "no-store"})


def _verifier_apres_config() -> str:
    """Lance une vérification sur le nouveau dépôt de référence, si le service hôte est libre."""
    try:
        maj.demander("verifier")
        return " " + _("Vérification lancée.")
    except (RuntimeError, ValueError):
        return " " + _("Cliquer sur « Vérifier maintenant » pour comparer avec ce dépôt.")


@app.post("/mise-a-jour/depot", dependencies=[Depends(meme_origine)])
def mise_a_jour_depot(url: str = Form(""), branche: str = Form(""), user: str = Depends(utilisateur)):
    try:
        maj.enregistrer_config(url, branche)
    except (ValueError, RuntimeError) as e:
        return vers("/admin/mise-a-jour/depot", erreur=str(e))
    msg = _("Dépôt de référence enregistré.") + _verifier_apres_config()
    return vers("/admin/mise-a-jour/depot", msg=msg)


@app.post("/mise-a-jour/depot/defaut", dependencies=[Depends(meme_origine)])
def mise_a_jour_depot_defaut(user: str = Depends(utilisateur)):
    try:
        maj.reinitialiser_config()
    except RuntimeError as e:
        return vers("/admin/mise-a-jour/depot", erreur=str(e))
    msg = _("Dépôt par défaut rétabli.") + _verifier_apres_config()
    return vers("/admin/mise-a-jour/depot", msg=msg)


@app.post("/mise-a-jour/{action}", dependencies=[Depends(meme_origine)])
def mise_a_jour_demande(action: str, user: str = Depends(utilisateur)):
    try:
        maj.demander(action)
    except ValueError:
        raise HTTPException(404)
    except RuntimeError as e:
        return JSONResponse({"ok": False, "message": str(e)}, status_code=409)
    return JSONResponse({"ok": True})


def _extrait(ligne: str, termes: list[str], largeur: int = 220) -> Markup:
    """Passage court autour du premier terme trouvé, sans Markdown, termes surlignés (HTML échappé)."""
    texte = re.sub(r"\*\*|__|`|^\s*[-*]\s+(\[[ xX]\]\s*)?|^#+\s*|^\s*\||\|\s*$", "", ligne.strip())
    texte = re.sub(r"\s*\|\s*", " · ", texte)
    plie = plier(texte)
    pos = min((p for t in termes if (p := recherche.position(plie, t)) is not None), default=0)
    debut = max(0, pos - largeur // 3)
    morceau = ("…" if debut else "") + texte[debut:debut + largeur] + ("…" if debut + largeur < len(texte) else "")
    plie_m = plier(morceau)
    if len(plie_m) != len(morceau):  # « œ », « æ » : pas de correspondance des positions, pas de surlignage
        return Markup(escape(morceau))
    zones = sorted((m.start(), m.end()) for t in termes for m in recherche.motif(t).finditer(plie_m))
    html, curseur = [], 0
    for d, f in zones:
        if d < curseur:
            continue
        html += [str(escape(morceau[curseur:d])), "<mark>", str(escape(morceau[d:f])), "</mark>"]
        curseur = f
    html.append(str(escape(morceau[curseur:])))
    html = "".join(html)
    return Markup(html)


@app.get("/", response_class=HTMLResponse)
def accueil(request: Request, q: str = "", archives: bool = False, msg: str = "", user: str = Depends(utilisateur)):
    projets = store.lister_projets()
    titres = {p.slug: p.titre for p in projets}
    if q:
        termes = recherche.termes(q)
        trouves, partiel = recherche.chercher(store.lister(), q)
        tous = [(r.doc, [l for p in r.passages for l in (p.lignes or (p.titre,))][:3]) for r in trouves[:200]]
        nb_archives = sum(1 for d, _ in tous if "archive" in d.tags)
        resultats = [(d, [_extrait(e, termes) for e in extraits]) for d, extraits in tous
                     if archives or "archive" not in d.tags][:50]
        return rendu(request, "recherche.html", q=q, partiel=partiel, resultats=resultats, titres=titres, archives=archives,
                     nb_archives=nb_archives,
                     tailles={d.chemin: indicateurs.sec.tokens(d.contenu) for d, _ in resultats})
    infos = {i.slug: i for i in indicateurs.analyser(store)}
    docs = store.lister()
    recents = sorted((d for d in docs if "archive" not in d.tags), key=lambda d: d.maj, reverse=True)[:8]
    directives = next((d for d in docs if d.chemin == DOC_DIRECTIVES), None)
    return rendu(request, "index.html", projets=projets, infos=infos, total=len(docs), msg=msg,
                 recents=recents, titres=titres, delai_verification=fraicheur.DELAI_JOURS, activite=store.historique(limite=6), directives=directives,
                 sans_projet=[d for d in docs if d.categorie == "general" and d.chemin != DOC_DIRECTIVES])


@app.get("/doc/{chemin:path}", response_class=HTMLResponse)
def voir(request: Request, chemin: str, version: str = "", msg: str = "", user: str = Depends(utilisateur)):
    doc = store.lire_version(chemin, version) if version else store.lire(chemin)
    projets = store.lister_projets()
    projet = next((p for p in projets if p.slug == doc.categorie), None)
    sous_projet = next((s for s in projet.sous_projets if s.slug == doc.conteneur), None) if projet else None
    texte = sans_titre(doc.contenu, doc.titre)
    lignes = texte.splitlines()
    sommaire = [(n, s.niveau, re.sub(r"[`*_]", "", s.titre), indicateurs.sec.tokens("\n".join(lignes[s.debut:s.fin])))
                for n, s in enumerate((s for s in indicateurs.sec.decouper(texte) if s.niveau), 1)]
    numeros = [] if version else numeros_sections(doc.contenu, texte, len(sommaire))
    return rendu(request, "document.html", doc=doc, version=version, msg=msg, projets=projets,
                 projet=projet, sous_projet=sous_projet, revisions=store.historique(doc.chemin, 50),
                 sommaire=sommaire, numeros=numeros, taille=indicateurs.sec.tokens(doc.contenu),
                 directives=doc.chemin == DOC_DIRECTIVES, procedure=doc.conteneur == PROJET_PROCEDURES,
                 anciennete=fraicheur.anciennete(doc), verifiable=fraicheur.concerne(doc),
                 sante_doc=bilan_sante().du_document(doc.chemin) if not version else ([], []))


@app.get("/nouveau", response_class=HTMLResponse)
def nouveau(request: Request, projet: str = "", nom: str = "", user: str = Depends(utilisateur)):
    return rendu(request, "editer.html", doc=None, base="", projets=store.lister_projets(), projet=projet, nom_doc=nom)


@app.get("/editer/{chemin:path}", response_class=HTMLResponse)
def editer(request: Request, chemin: str, section: str = "", user: str = Depends(utilisateur)):
    doc = store.lire(chemin)
    if not section:
        return rendu(request, "editer.html", doc=doc, base=empreinte(doc), texte=doc.contenu)
    s = _section(doc, section)
    return rendu(request, "editer.html", doc=doc, base=empreinte(doc), section=s, texte=indicateurs.sec.texte(doc.contenu, s))


def _section(doc: Document, numero: str):
    """Section d'un document par son numéro (« 2.3 ») ; numéro inconnu = erreur affichée."""
    s = next((s for s in indicateurs.sec.decouper(doc.contenu) if s.numero == numero and s.niveau), None)
    if s is None:
        raise ErreurContexte(_("La section {numero} n'existe plus dans « {chemin} » : rouvrez le document.",
                               numero=numero, chemin=doc.chemin))
    return s


def remplacer_section(contenu: str, s, nouveau: str) -> str:
    """Remet le texte d'une section à sa place, en gardant une ligne vide avant le titre suivant."""
    lignes = contenu.splitlines()
    suite = lignes[s.fin:]
    morceau = nouveau.replace("\r\n", "\n").strip("\n").splitlines()
    return "\n".join(lignes[:s.debut] + morceau + ([""] if suite and morceau else []) + suite).rstrip("\n") + "\n"


def numeros_sections(contenu: str, texte_affiche: str, nb_titres: int) -> list[str]:
    """Numéros de section (dans le document entier) des titres affichés, dans l'ordre du sommaire.
    Le titre principal retiré de l'affichage (sans_titre) n'a pas de lien. Liste vide si l'appariement échoue."""
    titres = [s for s in indicateurs.sec.decouper(contenu) if s.niveau]
    if texte_affiche != contenu and titres:
        titres = titres[1:]
    return [s.numero for s in titres] if len(titres) == nb_titres else []


@app.post("/apercu", response_class=HTMLResponse, dependencies=[Depends(meme_origine)])
def apercu(contenu: str = Form(""), user: str = Depends(utilisateur)):
    """Rendu Markdown de l'éditeur, avec les mêmes filtres que la page document (HTML brut désactivé)."""
    return HTMLResponse(liens_documents(cases(md.render(contenu))), headers={"Cache-Control": "no-store"})


@app.post("/enregistrer", dependencies=[Depends(meme_origine)])
def enregistrer(
    request: Request,
    chemin: str = Form(""),
    projet: str = Form(""),
    nom: str = Form(""),
    titre: str = Form(""),
    tags: str = Form(""),
    contenu: str = Form(""),
    message: str = Form(""),
    base: str = Form(""),
    autoriser_secrets: str = Form(""),
    section: str = Form(""),
    user: str = Depends(utilisateur),
):
    if not chemin:  # création : projet + nom
        chemin = f"{verifier_conteneur(projet)}/{nom}" if projet else nom
    chemin = verifier_chemin(chemin)
    if not base and store.existe(chemin):
        raise ErreurContexte(_("Le document « {chemin} » existe déjà : ouvrez-le pour le modifier.", chemin=chemin))
    contenu = contenu.replace("\r\n", "\n")
    texte_saisi, s = contenu, None
    if section:  # une seule section : la remettre à sa place dans le document actuel
        doc = store.lire(chemin)
        if empreinte(doc) != base:
            raise ErreurContexte(_("Le document a été modifié par quelqu'un d'autre pendant l'édition. Rechargez-le avant d'enregistrer."))
        s = _section(doc, section)
        contenu = remplacer_section(doc.contenu, s, contenu)
        titre, tags = doc.titre, ", ".join(doc.tags)
        message = message or i18n.serveur("Modification de la section « {titre} » de {chemin}", titre=s.titre, chemin=chemin)
    try:
        _doc, sha = store.ecrire(chemin, contenu, titre or None, tags, message or None,
                              auteur=f"web:{user}", version_attendue=base or None,
                              autoriser_secrets=bool(autoriser_secrets))
    except ErreurSecret as e:  # réafficher l'éditeur sans perdre la saisie
        brouillon = Document(chemin=chemin, titre=titre or chemin.split("/")[-1], contenu=contenu,
                             tags=[t.strip() for t in tags.split(",") if t.strip()])
        return rendu(request, "editer.html", doc=brouillon, base=base, erreur_secret=str(e), section=s,
                     texte=texte_saisi, message_saisi="" if s else message, nouveau=not base)
    return vers_doc(chemin, msg=_("Enregistré ({sha})", sha=sha) if sha else _("Aucun changement"))


@app.post("/supprimer/{chemin:path}", dependencies=[Depends(meme_origine)])
def supprimer(chemin: str, user: str = Depends(utilisateur)):
    store.supprimer(chemin, auteur=f"web:{user}")
    return RedirectResponse("/", status_code=303)


def _vers_sante(fait: str) -> RedirectResponse:
    return RedirectResponse(f"/admin/memoire/sante?fait={quote(fait)}", status_code=303)


@app.post("/contradictions/ignorer", dependencies=[Depends(meme_origine)])
def ignorer_contradiction(cle: str = Form(...), user: str = Depends(utilisateur)):
    """« Ce n'est pas une erreur » : les deux valeurs sont justes, ne plus signaler cette contradiction."""
    c = next((c for c in coherence.du_store(store) if c.cle == cle), None)
    if c is None:
        raise HTTPException(404, _("Contradiction inconnue ou déjà classée."))
    store.classer_contradiction(c.cle, c.sujet, [v for v, _ in c.valeurs], auteur=f"web:{user}")
    return _vers_sante(_("{sujet} : contradiction classée comme normale", sujet=c.sujet))


@app.post("/contradictions/retablir", dependencies=[Depends(meme_origine)])
def retablir_contradiction(cle: str = Form(...), user: str = Depends(utilisateur)):
    store.retablir_contradiction(cle, auteur=f"web:{user}")
    return _vers_sante(_("Contradiction de nouveau signalée"))


@app.post("/verifier/{chemin:path}", dependencies=[Depends(meme_origine)])
def verifier(chemin: str, retour: str = Form(""), user: str = Depends(utilisateur)):
    _doc, sha = store.marquer_verifie(chemin, auteur=f"web:{user}")
    if retour.startswith("/admin/memoire/sante"):  # depuis la page Santé : y revenir (jamais vers un autre site)
        page, _sep, ancre = retour.partition("#")
        fait = quote(_("{chemin} marqué comme vérifié", chemin=chemin))
        return RedirectResponse(f"{page}?fait={fait}" + (f"#{ancre}" if ancre else ""), status_code=303)
    return vers_doc(chemin, msg=_("Marqué comme vérifié ({sha})", sha=sha) if sha else _("Marqué comme vérifié"))


@app.post("/restaurer/{chemin:path}", dependencies=[Depends(meme_origine)])
def restaurer(chemin: str, version: str = Form(...), user: str = Depends(utilisateur)):
    _doc, sha = store.restaurer(chemin, version, auteur=f"web:{user}")
    return vers_doc(chemin, msg=_("Version {version} restaurée ({sha})", version=version, sha=sha))


@app.post("/deplacer/{chemin:path}", dependencies=[Depends(meme_origine)])
def deplacer(chemin: str, projet: str = Form(""), nom: str = Form(...), user: str = Depends(utilisateur)):
    nouveau = f"{verifier_conteneur(projet)}/{nom}" if projet else nom
    doc, sha = store.deplacer(chemin, nouveau, auteur=f"web:{user}")
    return vers_doc(doc.chemin, msg=_("Déplacé depuis « {chemin} » ({sha})", chemin=chemin, sha=sha))


# ------------------------------------------------------------------ projets
@app.get("/projets/nouveau", response_class=HTMLResponse)
def nouveau_projet(request: Request, parent: str = "", user: str = Depends(utilisateur)):
    parent_p = store.lire_projet(parent) if parent else None
    if parent_p and parent_p.parent:
        raise ErreurContexte(_("Un sous-projet ne peut pas contenir de sous-projet."))
    return rendu(request, "projet_form.html", projet=None, parent=parent_p)


@app.post("/projets/creer", dependencies=[Depends(meme_origine)])
def creer_projet(slug: str = Form(...), titre: str = Form(""), description: str = Form(""),
                 parent: str = Form(""), user: str = Depends(utilisateur)):
    p, _sha = store.creer_projet(slug, titre, description, auteur=f"web:{user}", parent=parent or None)
    msg = _("Sous-projet créé") if p.parent else _("Projet créé")
    return RedirectResponse(f"/projet/{p.slug}?msg={quote(msg)}", status_code=303)


@app.post("/projets/ordre", dependencies=[Depends(meme_origine)])
async def ordonner_projets(request: Request, user: str = Depends(utilisateur)):
    """Nouvel ordre des projets (glisser-déposer dans la barre latérale) : JSON {"ordre": [slugs]}."""
    try:
        ordre = (await request.json()).get("ordre")
    except (ValueError, AttributeError):
        ordre = None
    if not isinstance(ordre, list):
        raise HTTPException(400, _("Liste « ordre » attendue."))
    store.ordonner_projets(ordre, auteur=f"web:{user}")
    return {"ok": True, "version": store.version()}


MAX_FICHIERS, MAX_OCTETS = 100, 2 * 1024 * 1024
ETATS_IMPORT = {"créé": N_("créé"), "mis à jour": N_("mis à jour"), "ignoré": N_("ignoré"), "erreur": N_("erreur")}


@app.post("/projet/{slug:path}/importer", dependencies=[Depends(meme_origine)])
async def importer_fichiers(slug: str, fichiers: list[UploadFile] = File(...), remplacer: str = Form(""),
                            user: str = Depends(utilisateur)):
    """Dépôt de fichiers .md (glisser-déposer) dans un projet. Réponse JSON, un résultat par fichier."""
    projet = store.lire_projet(slug)
    if len(fichiers) > MAX_FICHIERS:
        raise HTTPException(400, _("{n} fichiers maximum par envoi.", n=MAX_FICHIERS))
    resultats, vus = [], set()
    for f in fichiers:
        nom_fichier = Path(f.filename or "").name
        res = {"fichier": nom_fichier}
        resultats.append(res)
        nom = nom_document(Path(nom_fichier)) if nom_fichier.lower().endswith((".md", ".markdown")) else ""
        if not nom:
            res.update(etat="erreur", detail=_("pas un fichier .md"))
            continue
        chemin = f"{projet.slug}/{nom}"
        res["chemin"] = chemin
        brut = await f.read(MAX_OCTETS + 1)
        if len(brut) > MAX_OCTETS:
            res.update(etat="erreur", detail=_("plus de 2 Mo"))
            continue
        try:
            contenu = brut.decode("utf-8-sig").replace("\r\n", "\n")
        except UnicodeDecodeError:
            res.update(etat="erreur", detail=_("encodage non UTF-8"))
            continue
        if chemin in vus:
            res.update(etat="erreur", detail=_("même nom qu'un autre fichier de l'envoi"))
            continue
        vus.add(chemin)
        existe = store.existe(chemin)
        if existe and not remplacer:
            res.update(etat="ignoré", detail=_("existe déjà"))
            continue
        try:
            store.ecrire(chemin, contenu, tags=projet.slug.split("/"), auteur=f"web:{user}",
                         message=i18n.serveur("Import de « {fichier} »", fichier=nom_fichier))
        except (ErreurContexte, ValueError) as e:
            res.update(etat="erreur", detail=str(e))
            continue
        res["etat"] = "mis à jour" if existe else "créé"
    for res in resultats:
        res["libelle"] = _(ETATS_IMPORT[res["etat"]])
    return {"resultats": resultats}


@app.get("/projet/{slug:path}/modifier", response_class=HTMLResponse)
def modifier_projet_form(request: Request, slug: str, user: str = Depends(utilisateur)):
    projet = store.lire_projet(slug)
    parent = store.lire_projet(projet.parent) if projet.parent else None
    return rendu(request, "projet_form.html", projet=projet, parent=parent)


@app.post("/projet/{slug:path}/modifier", dependencies=[Depends(meme_origine)])
def modifier_projet(slug: str, nouveau_slug: str = Form(...), titre: str = Form(""),
                    description: str = Form(""), user: str = Depends(utilisateur)):
    p, _sha = store.modifier_projet(slug, titre, description, nouveau_slug, auteur=f"web:{user}")
    return RedirectResponse(f"/projet/{p.slug}?msg={quote(_('Enregistré'))}", status_code=303)


@app.post("/projet/{slug:path}/supprimer", dependencies=[Depends(meme_origine)])
def supprimer_projet(slug: str, user: str = Depends(utilisateur)):
    projet = store.lire_projet(slug)
    store.supprimer_projet(slug, auteur=f"web:{user}")
    if projet.parent:
        return RedirectResponse(f"/projet/{projet.parent}?msg={quote(_('Sous-projet supprimé'))}", status_code=303)
    return RedirectResponse(f"/?msg={quote(_('Projet supprimé'))}", status_code=303)


# Déclarée après les routes /projet/<slug>/… : « {slug:path} » accepte aussi « maison/nas ».
@app.get("/projet/{slug:path}", response_class=HTMLResponse)
def voir_projet(request: Request, slug: str, msg: str = "", onglet: str = "documents",
                user: str = Depends(utilisateur)):
    projet = store.lire_projet(slug)
    parent = store.lire_projet(projet.parent) if projet.parent else None
    onglets = ["documents", "resume", "fichiers", "parametres"] + ([] if parent else ["sous-projets"])
    onglet = onglet if onglet in onglets else "documents"
    info = indicateurs.analyser_projet(store, projet.slug)
    lignes = sorted(info.directs if info else [], key=lambda i: i.doc.titre.lower())
    resume = info.resume if info else None
    docs = [d for d in store.lister(projet.slug) if d.conteneur == projet.slug]
    sous = {s.slug: indicateurs.analyser_projet(store, s.slug) for s in projet.sous_projets}
    return rendu(request, "projet.html", projet=projet, parent=parent, docs=docs, msg=msg, info=info,
                 delai_verification=fraicheur.DELAI_JOURS,
                 resume=resume, actifs=[i for i in lignes if not i.archive and i is not resume],
                 archives=[i for i in lignes if i.archive], infos_sous=sous,
                 procedures=projet.slug == PROJET_PROCEDURES, onglet=onglet)


# ------------------------------------------------------------ espace Claude : directives, procédures, hooks
@app.get("/claude/directives", response_class=HTMLResponse)
def claude_directives(request: Request, msg: str = "", user: str = Depends(utilisateur)):
    doc = store.lire(DOC_DIRECTIVES) if store.existe(DOC_DIRECTIVES) else None
    return rendu_espace(request, "claude_directives.html", "claude", "directives", msg=msg, directives=doc,
                        taille=indicateurs.sec.tokens(doc.contenu) if doc else 0,
                        sous_titre=_("Comment Claude se comporte, dans toutes les conversations."))


@app.get("/claude/procedures", response_class=HTMLResponse)
def claude_procedures(request: Request, msg: str = "", user: str = Depends(utilisateur)):
    docs = [d for d in store.lister(PROJET_PROCEDURES) if not d.chemin.endswith("/resume")]
    return rendu_espace(request, "claude_procedures.html", "claude", "procedures", msg=msg, procedures=docs,
                        tailles={d.chemin: indicateurs.sec.tokens(d.contenu) for d in docs},
                        sous_titre=_("Comment faire une tâche précise, étape par étape."))


def _hooks(request: Request, sous: str, **ctx):
    """Sous-onglet des Hooks : contexte commun (règles, libellés) + contexte propre."""
    liste = regles.lire(store)
    ids_modeles = {m["id"] for m in regles.MODELES}
    par_id = {r.id: r for r in liste}
    gabarit = {"modeles": "hooks_modeles.html", "mes-regles": "hooks_mes_regles.html",
               "avance": "hooks_avance.html", "tester": "hooks_tester.html"}[sous]
    simple = sous in ("modeles", "mes-regles")
    ctx.setdefault("saisie", {})
    ctx.setdefault("test", {})
    return rendu_espace(request, gabarit, "claude", "hooks", sous, regles=liste,
                        modeles=[(m, par_id.get(m["id"])) for m in regles.MODELES],
                        mes_regles=[r for r in liste if r.id not in ids_modeles], phrase=regles.phrase,
                        actions=regles.ACTIONS, champs=regles.CHAMPS,
                        decisions=regles.DECISIONS_SIMPLES if simple else regles.DECISIONS,
                        sous_titre=_("Ce que Claude Code a le droit de faire, vérifié avant chaque action."), **ctx)


@app.get("/claude/hooks", response_class=HTMLResponse)
def hooks_modeles(request: Request, msg: str = "", user: str = Depends(utilisateur)):
    return _hooks(request, "modeles", msg=msg)


@app.get("/claude/hooks/mes-regles", response_class=HTMLResponse)
def hooks_mes_regles(request: Request, msg: str = "", modifier: str = "", user: str = Depends(utilisateur)):
    saisie = {}
    if modifier:  # constructeur prérempli
        r = next((r for r in regles.lire(store) if r.id == modifier), None)
        if r and r.action:
            saisie = {"ancien_id": r.id, "action": r.action, "cible": r.cible, "decision": r.decision,
                      "message": r.message if r.message not in (f"Règle « {r.nom} ».", regles.message_defaut(r.nom)) else ""}
    return _hooks(request, "mes-regles", msg=msg, saisie=saisie)


@app.get("/claude/hooks/avance", response_class=HTMLResponse)
def hooks_avance(request: Request, msg: str = "", user: str = Depends(utilisateur)):
    return _hooks(request, "avance", msg=msg)


@app.get("/claude/hooks/tester", response_class=HTMLResponse)
def hooks_tester(request: Request, user: str = Depends(utilisateur)):
    return _hooks(request, "tester")


@app.get("/regles", include_in_schema=False)
def ancienne_page_regles(mode: str = "", modifier: str = "", user: str = Depends(utilisateur)):
    if modifier:
        return vers("/claude/hooks/mes-regles", modifier=modifier, ancre="creer")
    return vers("/claude/hooks/avance" if mode == "avance" else "/claude/hooks")


def _page_mode(mode: str) -> str:
    return "/claude/hooks/avance" if mode == "avance" else "/claude/hooks/mes-regles"


@app.post("/regles/simple", response_class=HTMLResponse, dependencies=[Depends(meme_origine)])
def regle_simple(request: Request, action: str = Form(""), cible: str = Form(""), decision: str = Form("ask"),
                 message: str = Form(""), ancien_id: str = Form(""), user: str = Depends(utilisateur)):
    """Constructeur du mode simple : « Quand Claude veut … alors … »."""
    try:
        if ancien_id:
            ancienne = next((r for r in regles.lire(store) if r.id == ancien_id), None)
            if not ancienne:
                raise ErreurContexte(_("Cette règle n'existe plus."))
            brouillon = regles.Regle(id=ancien_id, nom="", action=action, cible=cible, decision=decision)
            nom = regles.phrase_serveur(brouillon)[:120] if action in regles.ACTIONS else ""
            regle, _sha = regles.enregistrer(store, dict(id=ancien_id, nom=nom, action=action, cible=cible,
                                                       decision=decision, message=message, actif=ancienne.actif),
                                          ancien_id, auteur=f"web:{user}")
        else:
            regle = regles.creer_simple(store, action, cible, decision, message, auteur=f"web:{user}")
    except ErreurContexte as e:
        saisie = dict(action=action, cible=cible, decision=decision, message=message, ancien_id=ancien_id)
        return _hooks(request, "mes-regles", erreur=str(e), saisie=saisie)
    return vers("/claude/hooks/mes-regles", msg=_("Règle enregistrée : {phrase}.", phrase=regles.phrase(regle)), ancre=f"r-{regle.id}")


@app.post("/regles/modele/{id_}", dependencies=[Depends(meme_origine)])
def regle_modele(id_: str, user: str = Depends(utilisateur)):
    r = regles.basculer_modele(store, id_, auteur=f"web:{user}")
    return vers("/claude/hooks", msg=(_("« {nom} » activée.", nom=_(r.nom)) if r.actif else _("« {nom} » désactivée.", nom=_(r.nom))),
                ancre=f"r-{r.id}")


@app.get("/regles/nouvelle", response_class=HTMLResponse)
def nouvelle_regle(request: Request, user: str = Depends(utilisateur)):
    return rendu(request, "regle_form.html", regle=None, decisions=regles.DECISIONS, champs=regles.CHAMPS)


@app.get("/regles/{id_}/modifier", response_class=HTMLResponse)
def modifier_regle(request: Request, id_: str, user: str = Depends(utilisateur)):
    regle = next((r for r in regles.lire(store) if r.id == id_), None)
    if not regle:
        raise ErreurContexte(_("La règle « {id} » n'existe pas.", id=id_))
    return rendu(request, "regle_form.html", regle=regle, decisions=regles.DECISIONS, champs=regles.CHAMPS)


@app.post("/regles/enregistrer", dependencies=[Depends(meme_origine)])
def enregistrer_regle(request: Request, ancien_id: str = Form(""), id_: str = Form("", alias="id"),
                      nom: str = Form(""), outil: str = Form(""), champ: str = Form("commande"),
                      motif: str = Form(""), decision: str = Form("ask"), message: str = Form(""),
                      actif: str = Form(""), user: str = Depends(utilisateur)):
    donnees = dict(id=id_, nom=nom, outil=outil, champ=champ, motif=motif, decision=decision,
                   message=message, actif=bool(actif))
    try:
        regle, _sha = regles.enregistrer(store, donnees, ancien_id or None, auteur=f"web:{user}")
    except ErreurContexte as e:  # réafficher le formulaire sans perdre la saisie
        return rendu(request, "regle_form.html", regle=regles.Regle(**donnees), ancien_id=ancien_id,
                     erreur=str(e), decisions=regles.DECISIONS, champs=regles.CHAMPS)
    return vers("/claude/hooks/avance", msg=_("Règle « {nom} » enregistrée.", nom=_(regle.nom)), ancre=f"r-{regle.id}")


@app.post("/regles/{id_}/basculer", dependencies=[Depends(meme_origine)])
def basculer_regle(id_: str, mode: str = Form("simple"), user: str = Depends(utilisateur)):
    r = regles.basculer(store, id_, auteur=f"web:{user}")
    return vers(_page_mode(mode), msg=(_("Règle « {nom} » activée.", nom=_(r.nom)) if r.actif
                                      else _("Règle « {nom} » désactivée.", nom=_(r.nom))), ancre=f"r-{r.id}")


@app.post("/regles/{id_}/supprimer", dependencies=[Depends(meme_origine)])
def supprimer_regle(id_: str, mode: str = Form("simple"), user: str = Depends(utilisateur)):
    regles.supprimer(store, id_, auteur=f"web:{user}")
    return vers(_page_mode(mode), msg=_("Règle supprimée."))


@app.post("/regles/ordre", dependencies=[Depends(meme_origine)])
async def ordonner_regles(request: Request, user: str = Depends(utilisateur)):
    try:
        ordre = (await request.json()).get("ordre")
    except (ValueError, AttributeError):
        ordre = None
    if not isinstance(ordre, list):
        raise HTTPException(400, _("Liste « ordre » attendue."))
    regles.ordonner(store, [str(i) for i in ordre], auteur=f"web:{user}")
    return {"ok": True, "version": store.version()}


@app.post("/regles/git", dependencies=[Depends(meme_origine)])
def regles_git(user: str = Depends(utilisateur)):
    n = regles.ajouter_regles_git(store, auteur=f"web:{user}")
    msg = _n("{n} règle Git ajoutée.", "{n} règles Git ajoutées.", n) if n else _("Les règles Git recommandées sont déjà présentes.")
    return vers("/claude/hooks/avance", msg=msg)


@app.post("/regles/tester", response_class=HTMLResponse, dependencies=[Depends(meme_origine)])
def tester_regles(request: Request, outil: str = Form("Bash"), champ: str = Form("commande"),
                  texte: str = Form(""), user: str = Depends(utilisateur)):
    """Simule une action : ce que le hook répondrait à Claude Code."""
    outil = outil.strip() or "Bash"
    champ = champ if champ in ("commande", "fichier", "contenu") else "commande"
    sortie, declenchees = regles.evaluer(regles.lire(store), outil, **{champ: texte})
    test = {"outil": outil, "champ": champ, "texte": texte, "sortie": sortie.get("hookSpecificOutput", {}),
            "declenchees": [r.id for r in declenchees]}
    return _hooks(request, "tester", test=test)


@app.get("/admin/historique", response_class=HTMLResponse)
def historique(request: Request, user: str = Depends(utilisateur)):
    return rendu_espace(request, "admin_historique.html", "admin", "historique", revisions=store.historique(limite=200),
                        sous_titre=_("Toutes les modifications du contexte, avec leur auteur."))


@app.get("/historique", include_in_schema=False)
def ancienne_page_historique(user: str = Depends(utilisateur)):
    return vers("/admin/historique")


@app.get("/commit/{sha}", response_class=HTMLResponse)
def commit(request: Request, sha: str, user: str = Depends(utilisateur)):
    return rendu(request, "commit.html", sha=sha, diff=store.diff(sha))


def _fichier_projet(projet: str, categorie: str, autonome: bool) -> tuple[str, str]:
    categorie = fichier_projet.categorie_valide(categorie)
    if not projet.strip():
        p = next((p for p in store.lister_projets() if p.slug == categorie), None)
        projet = p.titre if p else categorie
    docs = [d for d in store.lister() if d.categorie == categorie]
    url = URL_MCP or _("(MCP_PUBLIC_URL non défini)")
    return categorie, fichier_projet.generer(projet, categorie, url, docs, autonome)


# ------------------------------------------------------------ espace Connexion
@app.get("/claude", include_in_schema=False)
def espace_claude(request: Request, user: str = Depends(utilisateur)):
    """Racine de l'espace Claude. Ancienne page « Connexion Claude » : une demande de fichier de
    projet (paramètre categorie) est renvoyée vers Connexion › Projet Claude."""
    if request.query_params.get("categorie"):
        return vers("/clients/projet", **dict(request.query_params), ancre="apercu")
    return vers("/claude/directives")


@app.get("/clients", include_in_schema=False)
def espace_connexion(user: str = Depends(utilisateur)):
    return vers("/clients/claude-code")


def _url_mcp() -> str:
    return URL_MCP or "https://mcp.example.com/mcp"


@app.get("/clients/claude-code", response_class=HTMLResponse)
def clients_claude_code(request: Request, user: str = Depends(utilisateur)):
    config = json.dumps(regles.configuration_hook(), ensure_ascii=False, indent=2)
    return rendu_espace(request, "clients_claude_code.html", "connexion", "claude-code", url=_url_mcp(),
                        config=config, sous_titre=_("Brancher Claude Code sur ce serveur, avec les hooks."))


@app.get("/clients/desktop", response_class=HTMLResponse)
def clients_desktop(request: Request, user: str = Depends(utilisateur)):
    return rendu_espace(request, "clients_desktop.html", "connexion", "desktop", url=_url_mcp(),
                        sous_titre=_("Brancher Claude Desktop par le pont mcp-remote."))


@app.get("/clients/claude-ai", response_class=HTMLResponse)
def clients_claude_ai(request: Request, user: str = Depends(utilisateur)):
    return rendu_espace(request, "clients_claude_ai.html", "connexion", "claude-ai", url=_url_mcp(),
                        url_publique=URL_MCP.removesuffix("/mcp"),
                        sous_titre=_("Connecteur claude.ai (web, mobile), si le serveur est exposé."))


@app.get("/clients/projet", response_class=HTMLResponse)
def clients_projet(request: Request, projet: str = "", categorie: str = "", autonome: str = "",
                   user: str = Depends(utilisateur)):
    ctx = dict(projet=projet, categorie=categorie, projets=store.lister_projets(),
               autonome=bool(autonome) or not categorie, contenu="")
    if categorie:
        try:
            cat, ctx["contenu"] = _fichier_projet(projet, categorie, bool(autonome))
            ctx["nom_fichier"] = f"mcp-memory-{cat}.md"
            ctx["lien_fichier"] = "/claude/fichier?" + urlencode(
                {"projet": projet, "categorie": cat, "autonome": "1" if autonome else ""})
        except ValueError as e:
            ctx["erreur"] = str(e)
    return rendu_espace(request, "clients_projet.html", "connexion", "projet",
                        sous_titre=_("Remplacer les fichiers de contexte d'un projet Claude par ce serveur."), **ctx)


@app.get("/clients/jeton", response_class=HTMLResponse)
def clients_jeton(request: Request, user: str = Depends(utilisateur)):
    return rendu_espace(request, "clients_jeton.html", "connexion", "jeton",
                        sous_titre=_("Enregistré dans ce navigateur pour préremplir les configurations."))


@app.get("/claude/fichier")
def fichier_claude(projet: str = "", categorie: str = "", autonome: str = "", user: str = Depends(utilisateur)):
    try:
        cat, contenu = _fichier_projet(projet, categorie, bool(autonome))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return PlainTextResponse(contenu, media_type="text/markdown; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="mcp-memory-{cat}.md"'})


@app.post("/claude/verifier-jeton")
async def verifier_jeton(request: Request, user: str = Depends(utilisateur)):
    """Teste un jeton auprès du serveur MCP ; le jeton n'est ni conservé ni journalisé."""
    meme_origine(request)
    try:
        jeton = str((await request.json()).get("jeton", "")).strip()
    except ValueError:
        jeton = ""
    if not jeton or len(jeton) > 512 or not jeton.isprintable():
        return {"valide": False, "message": _("Jeton vide ou invalide.")}
    req = urllib.request.Request(f"{MCP_INTERNE}/mcp", method="GET",
                                 headers={"Authorization": f"Bearer {jeton}", "Accept": "text/event-stream"})
    try:
        urllib.request.urlopen(req, timeout=5).close()
        code = 200
    except urllib.error.HTTPError as e:
        code = e.code
    except (urllib.error.URLError, OSError):
        return {"valide": False, "message": _("Serveur MCP injoignable depuis l'interface web.")}
    if code == 401:
        return {"valide": False, "message": _("Jeton refusé par le serveur MCP.")}
    return {"valide": True, "message": _("Jeton accepté par le serveur MCP.")}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    uvicorn.run(journal.brancher(app, "web"), host="0.0.0.0", port=int(os.environ.get("WEB_PORT", "8766")),
                proxy_headers=True, forwarded_allow_ips=os.environ.get("PROXIES_CONFIANCE") or "127.0.0.1")
