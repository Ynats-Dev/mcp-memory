"""Stockage du contexte partagé : fichiers Markdown versionnés par Git.

Arborescence du volume (DATA_DIR, /data par défaut) :

    /data/.git                  historique complet
    /data/.lock                 verrou partagé entre conteneurs
    /data/contexte/resume.md    documents « racine »
    /data/contexte/regles/combat.md   documents rangés par catégorie

Un document est identifié par son chemin : « resume », « maison/reseau » ou, dans
un sous-projet, « maison/nas/procedures » (trois niveaux maximum). Un projet ou un
sous-projet est un dossier qui porte un fichier `.projet.yml` (titre, description).
Un même nom ne peut pas désigner à la fois un document et un sous-projet.
Chaque fichier commence par un en-tête YAML :

    ---
    titre: Combat
    tags: [regles, des]
    maj: 2026-11-23T10:00:00+01:00
    ---
"""

from __future__ import annotations

import fcntl
import os
import re
import subprocess
import threading
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from . import i18n
from .i18n import _

CHEMIN_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}(/[a-z0-9][a-z0-9-]{0,63}){0,2}$")
SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
TZ = ZoneInfo(os.environ.get("TZ", "Europe/Paris"))

class ErreurContexte(Exception):
    """Erreur métier, renvoyée telle quelle aux clients."""


class ErreurSecret(ErreurContexte):
    """Le texte à enregistrer semble contenir un secret."""


@dataclass
class Document:
    chemin: str
    titre: str
    contenu: str
    tags: list[str] = field(default_factory=list)
    maj: str = ""
    verifie: str = ""  # dernière confirmation sans modification (date ISO), voir Store.marquer_verifie

    @property
    def categorie(self) -> str:
        """Projet de premier niveau (« general » pour un document sans projet)."""
        return self.chemin.split("/")[0] if "/" in self.chemin else "general"

    @property
    def conteneur(self) -> str:
        """Projet ou sous-projet qui contient directement le document (« maison/nas »)."""
        return self.chemin.rsplit("/", 1)[0] if "/" in self.chemin else "general"

    def dans(self, conteneur: str | None) -> bool:
        """Vrai si le document appartient au projet ou sous-projet (sous-projets compris)."""
        c = (conteneur or "").strip().strip("/").lower()
        if not c:
            return True
        if c == "general":
            return self.categorie == "general"
        return self.chemin.startswith(c + "/")


@dataclass
class Projet:
    slug: str
    titre: str
    description: str = ""
    nb: int = 0
    parent: str = ""  # projet parent pour un sous-projet (slug « parent/nom »)
    sous_projets: list["Projet"] = field(default_factory=list)


@dataclass
class Revision:
    sha: str
    auteur: str
    date: str
    message: str


def maintenant() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


SEGMENT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
FICHIER_PROJET = ".projet.yml"
FICHIER_ORDRE = ".ordre-projets.yml"  # ordre d'affichage des projets (liste de slugs)
FICHIER_NORMALES = ".contradictions-normales.yml"  # contradictions signalées à tort (clé, sujet, valeurs, raison…)
RESERVES = {"general"}  # « general » désigne les documents sans projet
# Segments d'URL de l'interface web après /projet/<slug>/ : interdits comme noms de sous-projet.
RESERVES_SOUS_PROJET = {"modifier", "supprimer", "importer", "export"}
DOC_DIRECTIVES = "directives"     # consignes globales, transmises à Claude à chaque connexion
PROJET_PROCEDURES = "procedures"  # procédures réutilisables, listées dans les instructions du serveur


def verifier_projet(slug: str) -> str:
    slug = (slug or "").strip().strip("/").lower()
    if not SEGMENT_RE.match(slug):
        raise ErreurContexte(
            _("Identifiant de projet invalide : {slug!r}. Minuscules, chiffres et tirets (ex. « maison »).", slug=slug)
        )
    if slug in RESERVES:
        raise ErreurContexte(_("« {slug} » est réservé.", slug=slug))
    return slug


def verifier_conteneur(ident: str) -> str:
    """Identifiant de projet (« maison ») ou de sous-projet (« maison/nas »)."""
    ident = (ident or "").strip().strip("/").lower()
    segments = ident.split("/")
    if len(segments) > 2:
        raise ErreurContexte(_("« {ident} » : un seul niveau de sous-projet (« projet/sous-projet »).", ident=ident))
    verifier_projet(segments[0])
    if len(segments) == 2 and not SEGMENT_RE.match(segments[1]):
        raise ErreurContexte(
            _("Identifiant de sous-projet invalide : {valeur!r}. Minuscules, chiffres et tirets.", valeur=segments[1])
        )
    return ident


def verifier_chemin(chemin: str) -> str:
    chemin = (chemin or "").strip().strip("/").lower()
    if chemin.endswith(".md"):
        chemin = chemin[:-3]
    if not CHEMIN_RE.match(chemin):
        raise ErreurContexte(
            _("Chemin invalide : {chemin!r}. Format attendu : « nom », « projet/nom » ou « projet/sous-projet/nom », en minuscules, chiffres et tirets (ex. « maison/nas/procedures »).", chemin=chemin)
        )
    return chemin


def _parser(chemin: str, brut: str) -> Document:
    meta: dict = {}
    contenu = brut
    if brut.startswith("---\n"):
        fin = brut.find("\n---\n", 4)
        if fin != -1:
            try:
                meta = yaml.safe_load(brut[4:fin]) or {}
            except yaml.YAMLError:
                meta = {}
            contenu = brut[fin + 5 :]
    tags = meta.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    return Document(
        chemin=chemin,
        titre=str(meta.get("titre") or chemin.split("/")[-1]),
        contenu=contenu.lstrip("\n"),
        tags=[str(t) for t in tags],
        maj=str(meta.get("maj") or ""),
        verifie=str(meta.get("verifie") or ""),
    )


def _serialiser(doc: Document) -> str:
    meta = {"titre": doc.titre, "tags": doc.tags, "maj": doc.maj}
    if doc.verifie:
        meta["verifie"] = doc.verifie
    entete = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False).strip()
    contenu = doc.contenu.rstrip("\n") + "\n"
    return f"---\n{entete}\n---\n\n{contenu}"


def plier(texte: str) -> str:
    """Forme de comparaison pour la recherche : minuscules, sans accents ni apostrophes typographiques."""
    texte = unicodedata.normalize("NFKD", texte or "")
    texte = "".join(c for c in texte if not unicodedata.combining(c))
    return texte.replace("’", "'").replace("œ", "oe").replace("æ", "ae").lower()


def normaliser_tags(tags) -> list[str]:
    if tags is None:
        return []
    if isinstance(tags, str):
        tags = tags.split(",")
    return sorted({str(t).strip().lower() for t in tags if str(t).strip()})


class Store:
    def __init__(self, racine: str | os.PathLike | None = None):
        self.racine = Path(racine or os.environ.get("DATA_DIR", "/data"))
        self.docs = self.racine / "contexte"
        self._verrou_local = threading.RLock()
        # Fichiers déjà analysés : chemin → (signature du fichier, valeur). L'autre conteneur écrit
        # dans le même volume : la signature est donc revérifiée à chaque lecture.
        self._cache: dict[Path, tuple[tuple, object]] = {}
        self._profondeur = 0
        self.racine.mkdir(parents=True, exist_ok=True)
        with self.verrou():
            self._initialiser()

    # ------------------------------------------------------------------ Git
    def _git(self, *args: str, check: bool = True) -> str:
        res = subprocess.run(
            ["git", "-C", str(self.racine), *args],
            capture_output=True,
            text=True,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
        if check and res.returncode != 0:
            raise ErreurContexte(_("git {commande} a échoué : {erreur}", commande=args[0], erreur=res.stderr.strip()))
        return res.stdout

    def _initialiser(self) -> None:
        if not (self.racine / ".git").exists():
            self._git("init", "-q", "-b", "main")
            self._git("config", "user.name", "contexte")
            self._git("config", "user.email", "contexte@localhost")
            (self.racine / ".gitignore").write_text(".lock\n.oauth/\n", encoding="utf-8")
            self.docs.mkdir(exist_ok=True)
            self._git("add", "-A")
            self._git("commit", "-q", "-m", i18n.serveur("Initialisation du contexte"))
        self.docs.mkdir(exist_ok=True)

    def version(self) -> str:
        """Dernier commit du contexte. Lu dans `.git` sans lancer Git : appelé souvent par l'interface web."""
        git = self.racine / ".git"
        try:
            tete = (git / "HEAD").read_text(encoding="utf-8").strip()
            return (git / tete[5:]).read_text(encoding="utf-8").strip() if tete.startswith("ref: ") else tete
        except OSError:  # référence compactée (packed-refs)
            return self._git("rev-parse", "HEAD", check=False).strip()

    def _commit(self, message: str, auteur: str) -> str | None:
        self._git("add", "-A", "contexte")
        if not self._git("status", "--porcelain", "contexte").strip():
            return None
        auteur = re.sub(r"[<>\n]", "", auteur or "inconnu").strip()[:80] or "inconnu"
        email = re.sub(r"[^a-z0-9.-]", "-", auteur.lower()) + "@contexte.local"
        self._git("commit", "-q", "-m", message[:500], "--author", f"{auteur} <{email}>")
        return self._git("rev-parse", "--short", "HEAD").strip()

    @contextmanager
    def verrou(self):
        """Verrou exclusif réentrant : thread local + fichier (partagé entre conteneurs).
        Le verrou fichier n'est pris qu'au premier niveau : flock sur un second
        descripteur du même fichier bloquerait le processus lui-même."""
        with self._verrou_local:
            if self._profondeur:
                self._profondeur += 1
                try:
                    yield
                finally:
                    self._profondeur -= 1
                return
            with open(self.racine / ".lock", "w") as f:
                fcntl.flock(f, fcntl.LOCK_EX)
                self._profondeur = 1
                try:
                    yield
                finally:
                    self._profondeur = 0
                    fcntl.flock(f, fcntl.LOCK_UN)

    # ------------------------------------------------------------ fichiers
    def _fichier(self, chemin: str) -> Path:
        return self.docs / f"{chemin}.md"

    def _ecrire_fichier(self, doc: Document) -> None:
        f = self._fichier(doc.chemin)
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".md.tmp")
        tmp.write_text(_serialiser(doc), encoding="utf-8")
        tmp.replace(f)

    # ------------------------------------------------------------- lecture
    def existe(self, chemin: str) -> bool:
        return self._fichier(verifier_chemin(chemin)).exists()

    def _analyser(self, f: Path, analyse):
        """Résultat de `analyse(texte du fichier)`, recalculé seulement si le fichier a changé."""
        s = f.stat()  # relevé avant la lecture : une écriture concurrente sera revue au prochain appel
        signature = (s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
        connu = self._cache.get(f)
        if connu and connu[0] == signature:
            return connu[1]
        valeur = analyse(f.read_text(encoding="utf-8"))
        self._cache[f] = (signature, valeur)
        return valeur

    def _document(self, f: Path, chemin: str) -> Document:
        doc = self._analyser(f, lambda brut: _parser(chemin, brut))
        return replace(doc, tags=list(doc.tags))  # copie : l'appelant peut la modifier

    def lire(self, chemin: str) -> Document:
        chemin = verifier_chemin(chemin)
        f = self._fichier(chemin)
        try:
            return self._document(f, chemin)
        except FileNotFoundError:
            raise ErreurContexte(_("Le document « {chemin} » n'existe pas.", chemin=chemin)) from None

    def lister(self, categorie: str | None = None) -> list[Document]:
        docs = []
        fichiers = sorted(self.docs.rglob("*.md"))
        for perime in set(self._cache).difference(fichiers):  # documents supprimés ou déplacés
            if perime.suffix == ".md":
                self._cache.pop(perime, None)
        for f in fichiers:
            chemin = f.relative_to(self.docs).with_suffix("").as_posix()
            if not CHEMIN_RE.match(chemin):
                continue
            try:
                doc = self._document(f, chemin)
            except FileNotFoundError:  # déplacé ou supprimé entre-temps
                continue
            if categorie and not doc.dans(categorie):
                continue
            docs.append(doc)
        docs.sort(key=lambda d: (d.categorie != "general", d.categorie, d.chemin.count("/"), d.chemin))
        return docs

    def historique(self, chemin: str | None = None, limite: int = 30) -> list[Revision]:
        args = ["log", f"-n{max(1, min(limite, 500))}", "--format=%h%x1f%an%x1f%aI%x1f%s"]
        if chemin:
            # -M100% : ne suivre que les vrais déplacements (contenu identique) ; sinon git
            # prend des documents courts aux en-têtes proches pour des copies l'un de l'autre.
            args += ["--follow", "-M100%", "--", f"contexte/{verifier_chemin(chemin)}.md"]
        lignes = self._git(*args, check=False).strip().splitlines()
        return [Revision(*l.split("\x1f", 3)) for l in lignes if l.count("\x1f") == 3]

    def lire_version(self, chemin: str, sha: str) -> Document:
        chemin = verifier_chemin(chemin)
        if not SHA_RE.match(sha or ""):
            raise ErreurContexte(_("Identifiant de version invalide."))
        for fichier in (f"contexte/{chemin}.md", self._chemin_a_version(chemin, sha)):
            if not fichier:
                continue
            res = subprocess.run(
                ["git", "-C", str(self.racine), "show", f"{sha}:{fichier}"],
                capture_output=True,
                text=True,
            )
            if res.returncode == 0:
                return _parser(chemin, res.stdout)
        raise ErreurContexte(_("« {chemin} » n'existe pas dans la version {sha}.", chemin=chemin, sha=sha))

    def _chemin_a_version(self, chemin: str, sha: str) -> str | None:
        """Chemin du fichier dans une version donnée (le document a pu être déplacé depuis)."""
        sortie = self._git("log", "--follow", "-M100%", "--name-only", "--format=%x1e%h",
                           "--", f"contexte/{chemin}.md", check=False)
        for bloc in sortie.split("\x1e"):
            lignes = [l.strip() for l in bloc.splitlines() if l.strip()]
            if len(lignes) >= 2 and (lignes[0].startswith(sha) or sha.startswith(lignes[0])):
                return lignes[1]
        return None

    def diff(self, sha: str) -> str:
        if not SHA_RE.match(sha or ""):
            raise ErreurContexte(_("Identifiant de version invalide."))
        return self._git("show", "--format=%h — %an — %aI%n%s%n", "--stat", "--patch", sha)

    # ------------------------------------------------------------ écriture
    def ecrire(
        self,
        chemin: str,
        contenu: str,
        titre: str | None = None,
        tags=None,
        message: str | None = None,
        auteur: str = "inconnu",
        version_attendue: str | None = None,
        autoriser_secrets: bool = False,
    ) -> tuple[Document, str | None]:
        """Crée ou remplace un document. `version_attendue` (empreinte du contenu
        lu avant édition) permet de refuser l'écriture si quelqu'un d'autre a
        modifié le document entre-temps."""
        chemin = verifier_chemin(chemin)
        with self.verrou():
            ancien = self.lire(chemin) if self.existe(chemin) else None
            if ancien is None:
                self._verifier_emplacement(chemin)
            if version_attendue is not None and ancien is not None:
                if empreinte(ancien) != version_attendue:
                    raise ErreurContexte(
                        _("Le document a été modifié par quelqu'un d'autre pendant l'édition. Rechargez-le avant d'enregistrer.")
                    )
            if not autoriser_secrets:
                from .secrets_detect import nouveaux

                trouves = nouveaux(f"{titre or ''}\n{contenu}", ancien.contenu if ancien else "")
                if trouves:
                    raise ErreurSecret(
                        _("Écriture refusée : le texte semble contenir un secret ({secrets}). Ne jamais enregistrer "
                          "de secret dans le contexte : remplacer la valeur par un modèle (`<secret>`, `***`) et "
                          "indiquer seulement où elle est stockée.", secrets=" ; ".join(str(s) for s in trouves))
                    )
            if not titre and not ancien:
                h1 = re.match(r"\s*# (.+)", contenu)
                titre = h1.group(1) if h1 else None
            doc = Document(
                chemin=chemin,
                titre=(titre or (ancien.titre if ancien else chemin.split("/")[-1])).strip(),
                contenu=contenu,
                tags=normaliser_tags(tags) if tags is not None else (ancien.tags if ancien else []),
                maj=maintenant(),
                verifie=ancien.verifie if ancien else "",
            )
            self._ecrire_fichier(doc)
            message = message or (i18n.serveur("Mise à jour de {chemin}", chemin=chemin) if ancien
                                  else i18n.serveur("Création de {chemin}", chemin=chemin))
            sha = self._commit(message, auteur)
            return doc, sha

    def marquer_verifie(self, chemin: str, auteur: str = "inconnu") -> tuple[Document, str | None]:
        """Confirme qu'un document est toujours exact, sans toucher à son contenu ni à sa date de modification."""
        chemin = verifier_chemin(chemin)
        with self.verrou():
            doc = replace(self.lire(chemin), verifie=maintenant())
            self._ecrire_fichier(doc)
            return doc, self._commit(i18n.serveur("Vérification de {chemin}", chemin=chemin), auteur)

    def ajouter(self, chemin: str, texte: str, message: str | None = None, auteur: str = "inconnu"):
        chemin = verifier_chemin(chemin)
        with self.verrou():
            doc = self.lire(chemin)
            contenu = doc.contenu.rstrip("\n") + "\n\n" + texte.strip("\n") + "\n"
            return self.ecrire(chemin, contenu, message=message or i18n.serveur("Ajout dans {chemin}", chemin=chemin), auteur=auteur)

    def remplacer(
        self, chemin: str, ancien: str, nouveau: str, message: str | None = None, auteur: str = "inconnu"
    ):
        return self.remplacer_plusieurs(chemin, [(ancien, nouveau)], message, auteur)

    def remplacer_plusieurs(
        self, chemin: str, paires: list[tuple[str, str]], message: str | None = None, auteur: str = "inconnu"
    ):
        """Applique les remplacements dans l'ordre, en une seule version : tous, ou aucun."""
        chemin = verifier_chemin(chemin)
        if not paires:
            raise ErreurContexte(_("Aucun remplacement demandé."))
        with self.verrou():
            contenu = self.lire(chemin).contenu
            for i, (ancien, nouveau) in enumerate(paires, 1):
                n = contenu.count(ancien) if ancien else 0
                rang = _("Remplacement {i} sur {n} (aucun n'est appliqué) : ", i=i, n=len(paires)) if len(paires) > 1 else ""
                if n == 0:
                    raise ErreurContexte(_("{rang}Texte à remplacer introuvable (la correspondance doit être exacte).", rang=rang))
                if n > 1:
                    raise ErreurContexte(
                        _("{rang}Texte à remplacer trouvé {n} fois : ajoutez du contexte pour qu'il soit unique.", rang=rang, n=n)
                    )
                contenu = contenu.replace(ancien, nouveau, 1)
            return self.ecrire(chemin, contenu, message=message or i18n.serveur("Modification de {chemin}", chemin=chemin), auteur=auteur)

    def supprimer(self, chemin: str, message: str | None = None, auteur: str = "inconnu") -> str | None:
        chemin = verifier_chemin(chemin)
        with self.verrou():
            f = self._fichier(chemin)
            if not f.exists():
                raise ErreurContexte(_("Le document « {chemin} » n'existe pas.", chemin=chemin))
            f.unlink()
            self._nettoyer_dossier(f.parent)
            return self._commit(message or i18n.serveur("Suppression de {chemin}", chemin=chemin), auteur)

    def deplacer(self, chemin: str, nouveau: str, auteur: str = "inconnu", message: str | None = None):
        """Déplace / renomme un document ; l'historique suit (git log --follow)."""
        chemin, nouveau = verifier_chemin(chemin), verifier_chemin(nouveau)
        if chemin == nouveau:
            raise ErreurContexte(_("Le nouveau chemin est identique à l'actuel."))
        if "/" in nouveau and nouveau.split("/")[0] in RESERVES:
            raise ErreurContexte(_("« general » est réservé : choisir « Sans projet » à la place."))
        with self.verrou():
            source, cible = self._fichier(chemin), self._fichier(nouveau)
            if not source.exists():
                raise ErreurContexte(_("Le document « {chemin} » n'existe pas.", chemin=chemin))
            if cible.exists():
                raise ErreurContexte(_("Un document « {nouveau} » existe déjà.", nouveau=nouveau))
            self._verifier_emplacement(nouveau)
            cible.parent.mkdir(parents=True, exist_ok=True)
            source.rename(cible)
            self._nettoyer_dossier(source.parent)
            sha = self._commit(message or i18n.serveur("Déplacement de {chemin} vers {nouveau}", chemin=chemin, nouveau=nouveau), auteur)
            return self.lire(nouveau), sha

    def _verifier_emplacement(self, chemin: str) -> None:
        """Règles de rangement d'un nouveau document : un document de sous-projet exige un
        sous-projet déclaré, et un nom ne peut pas être à la fois document et sous-projet."""
        if (self.docs / chemin).is_dir():
            raise ErreurContexte(
                _("« {chemin} » est un sous-projet : choisir un chemin « {chemin}/<nom> ».", chemin=chemin)
            )
        segments = chemin.split("/")
        if len(segments) == 3:
            conteneur = "/".join(segments[:2])
            if not (self.docs / conteneur / FICHIER_PROJET).exists():
                raise ErreurContexte(
                    _("Le sous-projet « {conteneur} » n'existe pas : le créer d'abord (creer_projet avec parent=« {valeur} »), ou ranger le document dans « {valeur}/<nom> ».", conteneur=conteneur, valeur=segments[0])
                )

    def _nettoyer_dossier(self, dossier: Path) -> None:
        """Supprime un dossier de catégorie devenu vide, sauf s'il porte un projet."""
        if dossier != self.docs and not (dossier / FICHIER_PROJET).exists():
            try:
                dossier.rmdir()
            except OSError:
                pass

    # ------------------------------------------------------------- projets
    def _meta_projet(self, slug: str) -> dict:
        f = self.docs / slug / FICHIER_PROJET
        try:
            return dict(self._analyser(f, lambda brut: yaml.safe_load(brut) or {}))
        except (FileNotFoundError, yaml.YAMLError):
            return {}

    def _ecrire_meta_projet(self, slug: str, titre: str, description: str) -> None:
        d = self.docs / slug
        d.mkdir(parents=True, exist_ok=True)
        meta = {"titre": titre.strip() or slug, "description": (description or "").strip()}
        (d / FICHIER_PROJET).write_text(yaml.safe_dump(meta, allow_unicode=True, sort_keys=False), encoding="utf-8")

    def lister_projets(self) -> list[Projet]:
        """Projets déclarés (même vides) et catégories implicites des documents."""
        compte: dict[str, int] = {}
        for d in self.lister():
            if d.categorie != "general":
                compte[d.categorie] = compte.get(d.categorie, 0) + 1
        slugs = set(compte)
        if self.docs.exists():
            slugs |= {p.name for p in self.docs.iterdir() if p.is_dir() and SEGMENT_RE.match(p.name)
                      and (p / FICHIER_PROJET).exists()}
        projets = []
        for s in slugs:
            meta = self._meta_projet(s)
            projet = Projet(s, str(meta.get("titre") or s), str(meta.get("description") or ""), compte.get(s, 0))
            projet.sous_projets = self._sous_projets(s)
            projets.append(projet)
        ordre = {s: i for i, s in enumerate(self._ordre_projets())}
        return sorted(projets, key=lambda p: (ordre.get(p.slug, len(ordre)), p.titre.lower()))

    def _sous_projets(self, parent: str) -> list[Projet]:
        """Sous-projets d'un projet : ses sous-dossiers (normalement déclarés par `.projet.yml`)."""
        d = self.docs / parent
        if not d.is_dir():
            return []
        res = []
        for x in d.iterdir():
            if x.is_dir() and SEGMENT_RE.match(x.name):
                slug = f"{parent}/{x.name}"
                meta = self._meta_projet(slug)
                nb = sum(1 for f in x.glob("*.md") if SEGMENT_RE.match(f.stem))
                res.append(Projet(slug, str(meta.get("titre") or x.name), str(meta.get("description") or ""),
                                  nb, parent=parent))
        return sorted(res, key=lambda p: p.titre.lower())

    def lister_conteneurs(self) -> list[Projet]:
        """Projets et sous-projets, à plat (chaque projet suivi de ses sous-projets)."""
        res = []
        for p in self.lister_projets():
            res.append(p)
            res += p.sous_projets
        return res

    def _ordre_projets(self) -> list[str]:
        try:
            ordre = yaml.safe_load((self.docs / FICHIER_ORDRE).read_text(encoding="utf-8")) or []
        except (FileNotFoundError, yaml.YAMLError):
            return []
        return [s for s in ordre if isinstance(s, str)] if isinstance(ordre, list) else []

    def _ecrire_ordre(self, slugs: list[str]) -> None:
        (self.docs / FICHIER_ORDRE).write_text(yaml.safe_dump(slugs, allow_unicode=True), encoding="utf-8")

    # ------------------------------------------------------------------ contradictions normales
    def contradictions_normales(self) -> list[dict]:
        """Contradictions que l'utilisateur a déclarées normales (deux valeurs justes) : plus signalées."""
        try:
            liste = yaml.safe_load((self.docs / FICHIER_NORMALES).read_text(encoding="utf-8")) or []
        except (FileNotFoundError, yaml.YAMLError):
            return []
        return [e for e in liste if isinstance(e, dict) and isinstance(e.get("cle"), str)] if isinstance(liste, list) else []

    def _ecrire_normales(self, liste: list[dict]) -> None:
        f = self.docs / FICHIER_NORMALES
        if liste:
            f.write_text(yaml.safe_dump(liste, allow_unicode=True, sort_keys=False), encoding="utf-8")
        elif f.exists():
            f.unlink()

    def classer_contradiction(self, cle: str, sujet: str, valeurs: list[str], raison: str = "",
                              auteur: str = "inconnu") -> str | None:
        """Déclare une contradiction normale. La clé inclut les valeurs : une nouvelle valeur la fait revenir."""
        with self.verrou():
            liste = [e for e in self.contradictions_normales() if e["cle"] != cle]
            liste.append({"cle": cle, "sujet": sujet, "valeurs": list(valeurs), "raison": raison.strip()[:300],
                          "par": auteur, "le": maintenant()})
            self._ecrire_normales(liste)
            return self._commit(i18n.serveur("Contradiction normale : {sujet}", sujet=sujet), auteur)

    def retablir_contradiction(self, cle: str, auteur: str = "inconnu") -> str | None:
        """La contradiction est de nouveau signalée."""
        with self.verrou():
            liste = self.contradictions_normales()
            reste = [e for e in liste if e["cle"] != cle]
            if len(reste) == len(liste):
                raise ErreurContexte(_("Contradiction normale inconnue."))
            sujet = next(e.get("sujet", "") for e in liste if e["cle"] == cle)
            self._ecrire_normales(reste)
            return self._commit(i18n.serveur("Contradiction de nouveau signalée : {sujet}", sujet=sujet), auteur)

    def ordonner_projets(self, slugs: list[str], auteur: str = "inconnu") -> str | None:
        """Enregistre l'ordre d'affichage. Les projets absents de la liste gardent l'ordre alphabétique, à la suite."""
        with self.verrou():
            existants = {p.slug for p in self.lister_projets()}
            ordre = list(dict.fromkeys(s for s in slugs if isinstance(s, str) and s in existants))
            self._ecrire_ordre(ordre)
            return self._commit(i18n.serveur("Réorganisation des projets"), auteur)

    def lire_projet(self, slug: str) -> Projet:
        """Projet (« maison ») ou sous-projet (« maison/nas »)."""
        slug = verifier_conteneur(slug)
        for p in self.lister_conteneurs():
            if p.slug == slug:
                return p
        raise ErreurContexte(_("Le sous-projet « {slug} » n'existe pas.", slug=slug) if "/" in slug
                             else _("Le projet « {slug} » n'existe pas.", slug=slug))

    def projet_existe(self, slug: str) -> bool:
        return any(p.slug == slug for p in self.lister_conteneurs())

    def creer_projet(self, slug: str, titre: str = "", description: str = "", auteur: str = "inconnu",
                     parent: str | None = None):
        """Crée un projet, ou un sous-projet si `parent` est donné (un seul niveau)."""
        slug = verifier_projet(slug)
        if parent:
            parent = verifier_projet(parent)
        with self.verrou():
            if parent:
                self._verifier_nom_sous_projet(slug)
                if not self.projet_existe(parent):
                    raise ErreurContexte(_("Le projet parent « {parent} » n'existe pas.", parent=parent))
                complet = f"{parent}/{slug}"
                if self.projet_existe(complet):
                    raise ErreurContexte(_("Le sous-projet « {complet} » existe déjà.", complet=complet))
                if self._fichier(complet).exists():
                    raise ErreurContexte(
                        _("Un document « {complet} » existe déjà : choisir un autre nom, ou déplacer d'abord ce document.", complet=complet)
                    )
            else:
                complet = slug
                if self.projet_existe(slug):
                    raise ErreurContexte(_("Le projet « {slug} » existe déjà.", slug=slug))
            self._ecrire_meta_projet(complet, titre or slug, description)
            sha = self._commit(i18n.serveur("Création du sous-projet {id}", id=complet) if parent
                               else i18n.serveur("Création du projet {id}", id=complet), auteur)
            return self.lire_projet(complet), sha

    def modifier_projet(self, slug: str, titre: str, description: str = "",
                        nouveau_slug: str | None = None, auteur: str = "inconnu"):
        """Modifie titre / description ; renomme l'identifiant (déplace tous ses documents).
        Pour un sous-projet (« maison/nas »), `nouveau_slug` est le seul nom (« stockage »)."""
        slug = verifier_conteneur(slug)
        parent, _sep, nom = slug.rpartition("/")
        nouveau_nom = verifier_projet(nouveau_slug) if nouveau_slug else nom
        if parent:
            self._verifier_nom_sous_projet(nouveau_nom)
        nouveau_slug = f"{parent}/{nouveau_nom}" if parent else nouveau_nom
        with self.verrou():
            self.lire_projet(slug)
            if nouveau_slug != slug:
                if (self.projet_existe(nouveau_slug) or (self.docs / nouveau_slug).exists()
                        or self._fichier(nouveau_slug).exists()):
                    raise ErreurContexte(_("« {nouveau_slug} » existe déjà.", nouveau_slug=nouveau_slug))
                (self.docs / slug).rename(self.docs / nouveau_slug)
                ordre = self._ordre_projets()
                if slug in ordre:
                    self._ecrire_ordre([nouveau_slug if s == slug else s for s in ordre])
            self._ecrire_meta_projet(nouveau_slug, titre, description)
            if nouveau_slug != slug:
                message = (i18n.serveur("Renommage du sous-projet {id} en {nouveau}", id=slug, nouveau=nouveau_slug)
                           if parent else i18n.serveur("Renommage du projet {id} en {nouveau}", id=slug, nouveau=nouveau_slug))
            else:
                message = (i18n.serveur("Modification du sous-projet {id}", id=slug) if parent
                           else i18n.serveur("Modification du projet {id}", id=slug))
            sha = self._commit(message, auteur)
            return self.lire_projet(nouveau_slug), sha

    @staticmethod
    def _verifier_nom_sous_projet(nom: str) -> None:
        if nom in RESERVES_SOUS_PROJET:
            raise ErreurContexte(_("« {nom} » est réservé : choisir un autre nom de sous-projet.", nom=nom))

    def supprimer_projet(self, slug: str, auteur: str = "inconnu") -> str | None:
        """Supprime un projet ou un sous-projet vide."""
        slug = verifier_conteneur(slug)
        with self.verrou():
            projet = self.lire_projet(slug)
            if projet.nb:
                raise ErreurContexte(
                    _("« {slug} » contient {nb} document(s) : les déplacer ou les supprimer d'abord.", slug=slug, nb=projet.nb)
                )
            if projet.sous_projets:
                raise ErreurContexte(
                    _("Le projet « {slug} » contient des sous-projets : les supprimer d'abord.", slug=slug)
                )
            d = self.docs / slug
            (d / FICHIER_PROJET).unlink(missing_ok=True)
            ordre = self._ordre_projets()
            if slug in ordre:
                self._ecrire_ordre([s for s in ordre if s != slug])
            try:
                d.rmdir()
            except OSError:
                pass
            return self._commit(i18n.serveur("Suppression du sous-projet {id}", id=slug) if "/" in slug
                                else i18n.serveur("Suppression du projet {id}", id=slug), auteur)

    def restaurer(self, chemin: str, sha: str, auteur: str = "inconnu"):
        ancien = self.lire_version(chemin, sha)
        return self.ecrire(
            ancien.chemin,
            ancien.contenu,
            titre=ancien.titre,
            tags=ancien.tags,
            message=i18n.serveur("Restauration de {chemin} à la version {sha}", chemin=ancien.chemin, sha=sha),
            auteur=auteur,
        )


def empreinte(doc: Document) -> str:
    import hashlib

    return hashlib.sha256(_serialiser(Document(doc.chemin, doc.titre, doc.contenu, doc.tags, "")).encode()).hexdigest()[:16]
