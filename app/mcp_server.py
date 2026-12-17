"""Serveur MCP (transport Streamable HTTP) exposant le contexte partagé.

Endpoint : http://<hôte>:8765/mcp — authentification :
- en-tête « Authorization: Bearer <MCP_TOKEN> » (Claude Code, VS Code, mcp-remote) ;
- OAuth 2.1 si MCP_PUBLIC_URL et OAUTH_PASSWORD sont définis (connecteurs claude.ai).
"""

from __future__ import annotations

import functools
import hmac
import inspect
import json
import logging
import os
from pathlib import Path

import anyio
import uvicorn
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from . import coherence, fraicheur, i18n, installation, journal, recherche, regles
from . import sections as sec
from . import usage
from .i18n import N_, _, _n
from .store import DOC_DIRECTIVES, PROJET_PROCEDURES, Document, ErreurContexte, Store, empreinte

log = logging.getLogger("contexte.mcp")
store = Store()

INSTRUCTIONS = N_("""\
Source de vérité partagée des projets de l'utilisateur.
Lecture (économise le contexte) :
- Commence par `vue_ensemble` (avec `projet` si le sujet est connu) : fiche résumé + index.
- Puis `rechercher` ou `plan_document`, et `lire_document` avec `section`.
  `complet=true` seulement si tout le document est nécessaire.
Écriture :
- Tiens le contexte à jour de toi-même dès qu'un fait est établi ou change (configuration,
  adresse, version, procédure, décision), puis signale-le en une ligne.
- Corrige l'information À SA PLACE (`remplacer_texte`) : pas de nouvelle section datée,
  pas de « 🆕 », pas de journal des changements ; l'historique Git garde l'ancien état.
  Supprime ce qui est périmé. Un incident résolu se résume en une ligne de cause/solution.
- Santé : un document lu peut commencer par « ⚠ À revérifier » ou « ⚠ Contradiction ». Si la
  conversation s'appuie sur ces faits, pose à l'utilisateur UNE question courte qui cite les faits
  précis (« Le NAS est toujours en 192.168.1.20 ? »), sans la reposer ensuite ni questionner pour
  un document seulement survolé. Puis : exact → `marquer_verifie` ; faux → corrige à sa place ;
  deux valeurs justes (contradiction) → `ignorer_contradiction`.
- Tiens à jour la fiche `<projet>/resume` (~500 tokens : machines, adresses, rôles, accès)
  si un fait essentiel change ; crée-la si elle manque.
Organisation :
- Un projet peut avoir des sous-projets (`projet/sous-projet`, un seul niveau, chacun avec sa
  fiche `projet/sous-projet/resume`). Passe `projet/sous-projet` à `vue_ensemble` et
  `rechercher` pour ne charger que ce périmètre.
- Si un sujet mérite un nouveau projet ou sous-projet, PROPOSE-le (identifiant, titre,
  documents à y déplacer) et n'appelle `creer_projet` qu'après accord explicite.
- Lis la section avant de la modifier ; groupe les corrections d'un document (`remplacements`). `ecrire_document` remplace tout : à éviter.
- Décision validée → `enregistrer_decision` (avec `projet`). Renseigne `auteur` et un `message` clair.
- Uniquement des faits confirmés. Ne supprime un document que sur demande explicite.
Directives et procédures :
- Les directives globales de l'utilisateur (document `directives`) priment sur tes habitudes,
  dans toutes les conversations. Une nouvelle consigne générale validée → l'y ajouter.
- Avant une tâche couverte par une procédure (`procedures/…`), lis-la et suis-la.
""")

MAX_DIRECTIVES = 2000             # tokens estimés : au-delà, renvoi vers le document

JETON = os.environ.get("MCP_TOKEN", "")
URL_PUBLIQUE = os.environ.get("MCP_PUBLIC_URL", "").strip().rstrip("/")
MOT_DE_PASSE_OAUTH = os.environ.get("OAUTH_PASSWORD", "")
fournisseur = None
options_auth = {}
if URL_PUBLIQUE and MOT_DE_PASSE_OAUTH:
    from .oauth import PORTEE, FournisseurOAuth

    if len(MOT_DE_PASSE_OAUTH) < 12:
        raise SystemExit("OAUTH_PASSWORD trop court (12 caractères minimum).")
    fournisseur = FournisseurOAuth(URL_PUBLIQUE, MOT_DE_PASSE_OAUTH, JETON,
                                   Path(os.environ.get("DATA_DIR", "/data")) / ".oauth")
    options_auth = dict(
        auth_server_provider=fournisseur,
        auth=AuthSettings(
            issuer_url=URL_PUBLIQUE,
            resource_server_url=f"{URL_PUBLIQUE}/mcp",
            validate_token_resource=False,
            client_registration_options=ClientRegistrationOptions(
                enabled=True, valid_scopes=[PORTEE], default_scopes=[PORTEE]),
            revocation_options=RevocationOptions(enabled=True),
        ),
    )

mcp = MCPServer(
    "mcp-memory",
    instructions=i18n.serveur(INSTRUCTIONS),
    version=os.environ.get("APP_VERSION", "").strip(),  # commit déployé, annoncé aux clients
    **options_auth,
)


def instructions_dynamiques() -> str:
    """Instructions fixes + directives globales + liste des procédures, relues à chaque
    connexion : une modification dans le contexte s'applique à la session suivante."""
    morceaux = [i18n.serveur(INSTRUCTIONS)]
    try:
        if store.existe(DOC_DIRECTIVES):
            doc = store.lire(DOC_DIRECTIVES)
            contenu = doc.contenu.strip()
            if contenu.startswith(f"# {doc.titre}\n"):
                contenu = contenu.split("\n", 1)[1].strip()
            if sec.tokens(contenu) > MAX_DIRECTIVES:
                contenu = _("(document trop long pour être transmis ici : le lire avec "
                            "`lire_document(\"{chemin}\", complet=true)` dès le début)", chemin=DOC_DIRECTIVES)
            morceaux.append("\n" + _("DIRECTIVES GLOBALES DE L'UTILISATEUR (à respecter en toutes circonstances) :")
                            + f"\n{contenu}\n")
        procedures = [d for d in store.lister(PROJET_PROCEDURES) if not d.chemin.endswith("/resume")]
        if procedures:
            morceaux.append(_("Procédures disponibles (`lire_document` avant d'agir) :") + "\n"
                            + "\n".join(f"- `{d.chemin}` — {d.titre}" for d in procedures) + "\n")
    except Exception:  # le contexte ne doit jamais empêcher la connexion
        log.exception("Lecture des directives impossible")
    return "".join(morceaux)


class _ServeurInstructionsDynamiques(type(mcp._lowlevel_server)):
    """Le SDK lit `instructions` à chaque initialisation (et à chaque « server/discover ») : on les
    recalcule à la volée. Attribut privé du SDK (aucune API publique équivalente) : à revérifier à
    chaque montée de version, test_instructions_dynamiques le contrôle."""

    @property
    def instructions(self):
        return instructions_dynamiques()

    @instructions.setter
    def instructions(self, valeur):
        pass


mcp._lowlevel_server.__class__ = _ServeurInstructionsDynamiques


@mcp.custom_route("/sante", methods=["GET"])
async def sante(request: Request) -> PlainTextResponse:
    return PlainTextResponse("ok")


@mcp.custom_route(installation.CHEMIN, methods=["GET"])
async def installation_poste(request: Request) -> PlainTextResponse:
    """Procédure d'installation d'un poste Claude Code (sans secret : publique, comme /sante)."""
    if URL_PUBLIQUE:
        base = URL_PUBLIQUE
    else:  # adresse vue par le client, derrière un éventuel reverse proxy
        h = request.headers
        proto = (h.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip()
        hote = (h.get("x-forwarded-host") or h.get("host") or request.url.netloc).split(",")[0].strip()
        base = f"{proto}://{hote}"
    return PlainTextResponse(installation.procedure(base), media_type="text/markdown; charset=utf-8")


if fournisseur:
    @mcp.custom_route("/oauth/connexion", methods=["GET", "POST"])
    async def connexion_oauth(request: Request):
        return await fournisseur.page_connexion(request)


def _sante(doc: Document) -> str:
    """Lignes placées en tête d'un document lu : à revérifier, contradictions qui le concernent."""
    try:
        contradictions = coherence.concernant(coherence.du_store(store), doc.chemin)
    except Exception:
        log.exception("Analyse des contradictions impossible")
        contradictions = []
    lignes = fraicheur.avertissement(doc) + "".join(c.pour_lecture(doc.chemin) for c in contradictions)
    return f"{lignes}\n" if contradictions else lignes


def _fiche(doc: Document) -> str:
    tags = ", ".join(doc.tags) or "—"
    return (f"# {doc.titre}\n_" + _("chemin : {chemin} · tags : {tags} · maj : {maj}", chemin=doc.chemin, tags=tags,
                                       maj=doc.maj) + f"_\n\n{_sante(doc)}{doc.contenu}")


SEUIL_COMPLET = 4000  # au-delà (en tokens estimés), lire_document renvoie le plan plutôt que tout le texte


def _ligne_doc(d: Document) -> str:
    """Une ligne d'index : chemin, titre, tags utiles (hors nom du projet), taille."""
    tags = [t for t in d.tags if t not in (d.categorie, d.conteneur.split("/")[-1], "archive")]
    tags = f" [{', '.join(tags)}]" if tags else ""
    archive = " — " + _("archive, à ne lire qu'en cas de besoin") if "archive" in d.tags else ""
    a_verifier = f" — {m}" if (m := fraicheur.mention(d)) else ""
    return f"- `{d.chemin}` — {d.titre}{tags} ({sec.taille(d.contenu)}{archive}{a_verifier})"


def _ligne_sous_projet(p) -> str:
    desc = f" : {p.description}" if p.description else ""
    return f"- 📁 `{p.slug}` — {p.titre} ({_('{n} doc.', n=p.nb)}){desc}"


def _index(projet: str | None = None) -> str:
    """Index des documents. Les sous-projets n'y figurent qu'en une ligne : leur contenu
    s'obtient avec `vue_ensemble(projet="projet/sous-projet")`."""
    conteneurs = {p.slug: p for p in store.lister_conteneurs()}
    filtre = projet.strip().strip("/").lower() if projet else None
    if filtre and filtre not in conteneurs and filtre != "general":
        connus = ", ".join(conteneurs) or _("aucun")
        raise ErreurContexte(_("Projet « {projet} » inconnu. Projets et sous-projets : {connus}.", projet=filtre,
                               connus=connus))
    par_conteneur: dict[str, list[Document]] = {}
    for d in store.lister(filtre):
        par_conteneur.setdefault(d.conteneur, []).append(d)
    lignes = []
    if filtre:
        affiches = [filtre]
    else:
        affiches = ["general"] * ("general" in par_conteneur) + [s for s in conteneurs if "/" not in s]
    for cle in affiches:
        p = conteneurs.get(cle)
        if p is None:
            lignes.append("\n## " + _("Sans projet"))
        else:
            genre = _("sous-projet `{id}`", id=cle) if p.parent else _("projet `{id}`", id=cle)
            lignes.append(f"\n## {p.titre} ({genre})")
            if p.description:
                lignes.append(f"_{p.description}_")
        docs = [d for d in par_conteneur.get(cle, []) if not (filtre and d.chemin == f"{filtre}/resume")]
        sous = p.sous_projets if p else []
        lignes += [_ligne_doc(d) for d in docs]
        lignes += [_ligne_sous_projet(s) for s in sous]
        if not docs and not sous:
            lignes.append("- " + _("(aucun document)"))
    return "# " + _("Index du contexte") + "\n" + "\n".join(lignes)


def _contradictions(perimetre: str | None = None) -> str:
    """Avertissement sur les contradictions du périmètre ; une erreur d'analyse ne doit pas faire échouer l'outil."""
    try:
        liste = coherence.du_store(store)
        return coherence.en_texte(coherence.concernant(liste, perimetre) if perimetre else liste)
    except Exception:
        log.exception("Analyse des contradictions impossible")
        return ""


def _ok(doc: Document, sha: str | None) -> str:
    ok = (_("OK : « {chemin} » enregistré (version {sha}).", chemin=doc.chemin, sha=sha) if sha
          else _("OK : « {chemin} » enregistré (aucun changement).", chemin=doc.chemin))
    alerte = _contradictions(doc.chemin)
    return f"{ok}\n{alerte}" if alerte else ok


# ------------------------------------------------------------------ outils
# Descriptions volontairement courtes : elles sont chargées dans chaque conversation.
# Restauration, suppression et renommage de projet se font dans l'interface web.
def outil(fn):
    """Déclare un outil MCP exécuté dans un thread : une écriture qui attend le verrou (ou Git) ne doit pas
    bloquer les autres requêtes, dont les hooks. La fonction d'origine reste appelable directement."""
    @functools.wraps(fn)
    async def hors_boucle(*args, **kwargs):
        try:
            return await anyio.to_thread.run_sync(functools.partial(fn, *args, **kwargs))
        except ErreurContexte as e:
            raise ToolError(str(e)) from e
        except Exception as e:  # SDK 2.x : hors ToolError, Claude ne verrait que « Error executing tool »
            log.exception("Outil %s", fn.__name__)
            raise ToolError(str(e)) from e
    # Description dans la langue du serveur (LANGUE) : la docstring française sert de clé de traduction.
    mcp.tool(structured_output=False, description=i18n.serveur(inspect.cleandoc(fn.__doc__)))(hors_boucle)
    return fn


def _resume(projet: str | None) -> str:
    chemin = f"{projet.strip().strip('/').lower()}/resume" if projet else "resume"
    if store.existe(chemin):
        doc = store.lire(chemin)
        contenu = doc.contenu.strip()
        if contenu.startswith(f"# {doc.titre}\n"):  # titre déjà affiché
            contenu = contenu.split("\n", 1)[1].strip()
        return f"# {doc.titre}\n_" + _("chemin : {chemin} · maj : {maj}", chemin=doc.chemin, maj=doc.maj[:10]) + f"_\n\n{contenu}"
    return (_("(pas de fiche `{chemin}` : la créer, ~500 tokens, avec l'essentiel du projet)", chemin=chemin)
            if projet else _("(pas de résumé général)"))


@outil
@usage.journaliser
def vue_ensemble(projet: str | None = None) -> str:
    """À appeler en premier. Fiche résumé + index des documents (avec taille).
    projet : projet (maison) ou sous-projet (maison/nas) pour se limiter à ce périmètre."""
    texte = f"{_resume(projet)}\n\n---\n\n{_index(projet)}"
    alerte = _contradictions(projet.strip().strip("/").lower() if projet else None)
    return f"{texte}\n\n{alerte}" if alerte else texte


@outil
@usage.journaliser
def lister_documents(categorie: str | None = None) -> str:
    """Documents (chemin, titre, taille). categorie : projet, projet/sous-projet, ou general."""
    docs = store.lister(categorie)
    return "\n".join(_ligne_doc(d) for d in docs) or _("Aucun document.")


@outil
@usage.journaliser
def plan_document(chemin: str) -> str:
    """Sommaire numéroté d'un document, avec la taille de chaque section."""
    doc = store.lire(chemin)
    return (f"# {doc.titre}\n_" + _("chemin : {chemin} · {taille} · maj : {maj}", chemin=doc.chemin,
                                       taille=sec.taille(doc.contenu), maj=doc.maj)
            + f"_\n\n{_sante(doc)}{sec.plan(doc.contenu)}")


@outil
@usage.journaliser
def lire_document(chemin: str, section: str | None = None, complet: bool = False) -> str:
    """Lit un document (chemin : projet/nom ou projet/sous-projet/nom). section : numéro (2.3) ou titre, sous-sections
    comprises. Sans section, un document long renvoie son sommaire sauf si complet=true."""
    doc = store.lire(chemin)
    if section:
        try:
            s = sec.trouver(doc.contenu, section)
        except LookupError as e:
            raise ErreurContexte(str(e)) from None
        return (f"# {doc.titre} › {s.numero} {s.titre}\n_"
                + _("chemin : {chemin} · maj : {maj}", chemin=doc.chemin, maj=doc.maj)
                + f"_\n\n{_sante(doc)}{sec.texte(doc.contenu, s)}")
    if not complet and sec.tokens(doc.contenu) > SEUIL_COMPLET:
        return (_("Document long ({taille}) : lire la section utile avec `lire_document(chemin, section=…)`, "
                  "ou tout le document avec `complet=true`.", taille=sec.taille(doc.contenu)) + "\n\n"
                + plan_document(chemin))
    return _fiche(doc)


@outil
@usage.journaliser
def rechercher(requete: str, projet: str | None = None, limite: int = 8, archives: bool = False) -> str:
    """Recherche plein texte (titres compris), triée par pertinence ; donne la section de chaque passage.
    projet : projet ou projet/sous-projet (sous-projets compris).
    archives=true inclut les documents archivés (journaux, historiques)."""
    docs = [d for d in store.lister() if d.dans(projet) and (archives or "archive" not in d.tags)]
    resultats, partiel = recherche.chercher(docs, requete)
    return recherche.en_texte(resultats, partiel, requete, limite)


@outil
@usage.journaliser
def ecrire_document(
    chemin: str,
    contenu: str,
    titre: str | None = None,
    tags: list[str] | None = None,
    message: str | None = None,
    auteur: str = "assistant",
) -> str:
    """Crée un document ou remplace TOUT son contenu (Markdown sans en-tête YAML)."""
    return _ok(*store.ecrire(chemin, contenu, titre, tags, message, auteur))


@outil
@usage.journaliser
def ajouter_au_document(
    chemin: str, texte: str, section: str | None = None, message: str | None = None, auteur: str = "assistant"
) -> str:
    """Ajoute du texte à la fin du document, ou de la section indiquée (numéro ou titre)."""
    if not section:
        return _ok(*store.ajouter(chemin, texte, message, auteur))
    doc = store.lire(chemin)
    try:
        s = sec.trouver(doc.contenu, section)
    except LookupError as e:
        raise ErreurContexte(str(e)) from None
    lignes = doc.contenu.splitlines()
    fin = s.fin
    while fin > s.debut + 1 and not lignes[fin - 1].strip():
        fin -= 1
    nouveau = lignes[:fin] + ["", texte.strip("\n"), ""] + lignes[fin:]
    contenu = "\n".join(nouveau).rstrip("\n") + "\n"
    return _ok(*store.ecrire(chemin, contenu, None, None,
                             message or i18n.serveur("Ajout dans « {titre} »", titre=s.titre), auteur, version_attendue=empreinte(doc)))


@outil
@usage.journaliser
def remplacer_texte(
    chemin: str, ancien: str = "", nouveau: str = "", remplacements: list[dict[str, str]] | None = None,
    message: str | None = None, auteur: str = "assistant"
) -> str:
    """Remplace un passage exact et unique par un nouveau texte (nouveau vide = supprimer le passage).
    remplacements : [{ancien, nouveau}, …] à la place d'ancien/nouveau, pour plusieurs passages en une version."""
    if remplacements is None:
        return _ok(*store.remplacer(chemin, ancien, nouveau, message, auteur))
    if ancien or nouveau:
        raise ErreurContexte(_("Donner soit ancien et nouveau, soit remplacements."))
    for r in remplacements:
        if set(r) != {"ancien", "nouveau"}:  # une faute de frappe sur « nouveau » supprimerait le passage
            raise ErreurContexte(_("Chaque remplacement doit avoir exactement les champs ancien et nouveau."))
    return _ok(*store.remplacer_plusieurs(chemin, [(r["ancien"], r["nouveau"]) for r in remplacements],
                                          message, auteur))


@outil
@usage.journaliser
def enregistrer_decision(
    titre: str, decision: str, justification: str | None = None, projet: str | None = None,
    auteur: str = "assistant"
) -> str:
    """Ajoute une décision datée à `<projet>/decisions` (projet ou projet/sous-projet concerné),
    ou au journal général « decisions » sans projet."""
    from .store import maintenant

    conteneur = (projet or "").strip().strip("/").lower()
    if conteneur:
        store.lire_projet(conteneur)  # erreur claire si le projet n'existe pas
    chemin = f"{conteneur}/decisions" if conteneur else "decisions"
    s_ = i18n.serveur  # le journal et le commit sont écrits dans la langue du serveur
    bloc = f"## {maintenant()[:10]} — {titre}\n\n" + s_("**Décision :** {decision}", decision=decision) + "\n"
    if justification:
        bloc += "\n" + s_("**Pourquoi :** {justification}", justification=justification) + "\n"
    bloc += "\n_" + s_("par {auteur}", auteur=auteur) + "_\n"
    with store.verrou():  # une seule version, même pour la première décision
        message = s_("Décision : {titre}", titre=titre)
        if store.existe(chemin):
            return _ok(*store.ajouter(chemin, bloc, message, auteur))
        journal_titre = s_("Journal des décisions")
        return _ok(*store.ecrire(chemin, f"# {journal_titre}\n\n{bloc}", journal_titre,
                                 ["decisions"], message, auteur))


@outil
@usage.journaliser
def marquer_verifie(chemin: str, auteur: str = "assistant") -> str:
    """Confirme qu'un document est toujours exact, après avoir vérifié ses faits (contenu inchangé)."""
    doc, sha = store.marquer_verifie(chemin, auteur)
    if sha:
        return _("OK : « {chemin} » confirmé le {date} (version {sha}).", chemin=doc.chemin, date=doc.verifie[:10], sha=sha)
    return _("OK : « {chemin} » confirmé le {date}.", chemin=doc.chemin, date=doc.verifie[:10])


@outil
@usage.journaliser
def ignorer_contradiction(sujet: str, raison: str = "", auteur: str = "assistant") -> str:
    """Contradiction signalée à tort (les deux valeurs sont justes, confirmé par l'utilisateur) : ne plus la signaler.
    sujet : nom d'hôte, intitulé ou adresse indiqué dans l'alerte. Elle revient si une nouvelle valeur apparaît."""
    actives = coherence.du_store(store)
    trouvees = coherence.trouver(actives, sujet)
    if not trouvees:
        connus = ", ".join(f"« {c.hote} »" for c in actives) or _("aucune")
        raise ErreurContexte(_("Aucune contradiction signalée pour « {sujet} ». Contradictions actuelles : {connus}.",
                               sujet=sujet, connus=connus))
    sha = None
    for c in trouvees:
        sha = store.classer_contradiction(c.cle, c.sujet, [v for v, _o in c.valeurs], raison, auteur) or sha
    noms = ", ".join(c.sujet for c in trouvees)
    if sha:
        return _("OK : contradiction « {sujet} » déclarée normale (version {sha}).", sujet=noms, sha=sha)
    return _("OK : contradiction « {sujet} » déclarée normale.", sujet=noms)


@outil
@usage.journaliser
def deplacer_document(chemin: str, nouveau_chemin: str, auteur: str = "assistant") -> str:
    """Déplace ou renomme un document (l'historique suit), y compris vers un sous-projet."""
    doc, sha = store.deplacer(chemin, nouveau_chemin, auteur)
    return _("OK : « {chemin} » déplacé vers « {nouveau} » (version {sha}).", chemin=chemin, nouveau=doc.chemin, sha=sha)


@outil
@usage.journaliser
def lister_projets() -> str:
    """Projets et sous-projets : identifiant (= préfixe des chemins), titre, nombre de documents."""
    lignes = []
    for p in store.lister_projets():
        lignes.append(f"- `{p.slug}` — {p.titre} ({_('{n} doc.', n=p.nb)})" + (f" : {p.description}" if p.description else ""))
        lignes += ["  " + _ligne_sous_projet(s) for s in p.sous_projets]
    return "\n".join(lignes) or _("Aucun projet.")


@outil
@usage.journaliser
def creer_projet(
    identifiant: str, titre: str, description: str = "", parent: str | None = None, auteur: str = "assistant"
) -> str:
    """Crée un projet, ou un sous-projet si parent est donné (un seul niveau).
    UNIQUEMENT après accord explicite de l'utilisateur sur la proposition (identifiant, titre).
    identifiant : minuscules, chiffres, tirets (ex. nas). Ensuite : fiche <id>/resume, déplacements."""
    projet, sha = store.creer_projet(identifiant, titre, description, auteur, parent=parent)
    cree = (_("OK : sous-projet « {id} » créé", id=projet.slug) if projet.parent
            else _("OK : projet « {id} » créé", id=projet.slug))
    return (cree + (f" (version {sha})." if sha else ".") + " "
            + _("Documents : « {id}/<nom> » ; fiche résumé : « {id}/resume ».", id=projet.slug))


@outil
@usage.journaliser
def historique(chemin: str | None = None, limite: int = 20) -> str:
    """Dernières modifications (de tout le contexte ou d'un document)."""
    revs = store.historique(chemin, limite)
    return "\n".join(f"{r.sha}  {r.date}  {r.auteur} — {r.message}" for r in revs) or _("Aucun historique.")


@outil
@usage.journaliser
def lire_version(chemin: str, version: str, section: str | None = None, complet: bool = False) -> str:
    """Lit une ancienne version d'un document (version : identifiant donné par historique), sans rien modifier.
    section et complet : comme lire_document. Restauration : par l'utilisateur, dans l'interface web."""
    doc = store.lire_version(chemin, version)
    entete = "_" + _("chemin : {chemin} · version {version} (pas forcément l'état actuel) · maj : {maj}",
                     chemin=doc.chemin, version=version, maj=doc.maj) + "_"
    if section:
        try:
            s = sec.trouver(doc.contenu, section)
        except LookupError as e:
            raise ErreurContexte(str(e)) from None
        return f"# {doc.titre} › {s.numero} {s.titre}\n{entete}\n\n{sec.texte(doc.contenu, s)}"
    if not complet and sec.tokens(doc.contenu) > SEUIL_COMPLET:
        return (_("Version longue ({taille}) : lire la section utile avec `lire_version(chemin, version, section=…)`, "
                  "ou tout avec `complet=true`.", taille=sec.taille(doc.contenu))
                + f"\n\n# {doc.titre}\n{entete}\n\n{sec.plan(doc.contenu)}")
    return f"# {doc.titre}\n{entete}\n\n{doc.contenu}"


@outil
def controler_action(outil: str, commande: str = "", fichier: str = "", contenu: str = "",
                     nouveau: str = "") -> str:
    """Réservé au hook Claude Code (règles administrées dans l'interface) : ne pas appeler soi-même."""
    try:
        sortie, _declenchees = regles.evaluer(regles.lire(store), outil, commande, fichier, contenu, nouveau)
    except Exception as e:  # outil absent du journal d'usage : sans cela, des hooks en panne passent inaperçus
        journal.exception("controler_action", e)
        raise
    return json.dumps(sortie, ensure_ascii=False)


def _alleger_schemas() -> None:
    """Retire les « title » générés automatiquement des schémas d'outils (≈ 25 % de leur taille)."""
    def nettoyer(o):
        if isinstance(o, dict):
            o.pop("title", None)
            for v in o.values():
                nettoyer(v)
        elif isinstance(o, list):
            for v in o:
                nettoyer(v)
    for outil in mcp._tool_manager.list_tools():
        nettoyer(outil.parameters)


_alleger_schemas()


# --------------------------------------------------------------- ressources
@mcp.resource("contexte://index", mime_type="text/markdown")
def ressource_index() -> str:
    """Index de tous les documents du contexte."""
    return _index()


@mcp.resource("contexte://doc/{nom}", mime_type="text/markdown")
def ressource_doc(nom: str) -> str:
    """Document sans catégorie (ex. contexte://doc/resume)."""
    return _fiche(store.lire(nom))


@mcp.resource("contexte://doc/{categorie}/{nom}", mime_type="text/markdown")
def ressource_doc_categorie(categorie: str, nom: str) -> str:
    """Document rangé dans une catégorie (ex. contexte://doc/regles/combat)."""
    return _fiche(store.lire(f"{categorie}/{nom}"))


@mcp.resource("contexte://doc/{categorie}/{sous_projet}/{nom}", mime_type="text/markdown")
def ressource_doc_sous_projet(categorie: str, sous_projet: str, nom: str) -> str:
    """Document d'un sous-projet (ex. contexte://doc/maison/nas/procedures)."""
    return _fiche(store.lire(f"{categorie}/{sous_projet}/{nom}"))


@mcp.prompt()
def charger_contexte() -> str:
    """Charge le contexte partagé dans la conversation."""
    return _("Voici le contexte partagé actuel :") + f"\n\n{vue_ensemble()}"


# ------------------------------------------------------------ application
class AuthBearer:
    """Middleware ASGI (mode sans OAuth) : exige « Authorization: Bearer <jeton> » sauf sur /sante."""

    def __init__(self, app, jeton: str):
        self.app = app
        self.jeton = jeton.encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"] not in ("/sante", installation.CHEMIN):
            entetes = dict(scope.get("headers") or [])
            valeur = entetes.get(b"authorization", b"")
            fourni = valeur[7:].strip() if valeur[:7].lower() == b"bearer " else b""
            if not hmac.compare_digest(fourni, self.jeton):
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"application/json"),
                                        (b"www-authenticate", b"Bearer")]})
                await send({"type": "http.response.body", "body": b'{"erreur":"jeton invalide"}'})
                return
        await self.app(scope, receive, send)


def creer_app():
    if len(JETON) < 24:
        raise SystemExit("MCP_TOKEN absent ou trop court (24 caractères minimum).")
    app = mcp.streamable_http_app(
        stateless_http=True,
        json_response=True,
        # Le contrôle de l'en-tête Host est fait par le jeton ; on accepte l'IP et les noms du LAN.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    if fournisseur:  # le SDK gère jeton fixe + OAuth via le fournisseur
        log.info("OAuth activé pour %s", URL_PUBLIQUE)
        return app
    return AuthBearer(app, JETON)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    uvicorn.run(journal.brancher(creer_app(), "mcp"), host="0.0.0.0", port=int(os.environ.get("MCP_PORT", "8765")),
                proxy_headers=True, forwarded_allow_ips=os.environ.get("PROXIES_CONFIANCE") or "127.0.0.1")
