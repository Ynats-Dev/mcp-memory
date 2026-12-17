"""Journal technique de l'application : erreurs, avertissements, lenteurs et démarrages des deux services.

Une ligne JSON par événement dans <DATA_DIR>/.journal/AAAA-MM-JJ.jsonl (hors du dépôt Git du contexte,
donc hors sauvegarde). Conservation : 30 jours. Les erreurs et lenteurs des outils MCP ne sont pas
recopiées : la page les lit dans le journal d'usage (app/usage.py).

Aucun contenu de document, paramètre d'adresse, en-tête ni corps de requête n'est journalisé. D'une
exception imprévue, on ne garde que le type et les lignes de code traversées : son message peut citer
les données traitées (il reste dans les logs Docker).
"""

from __future__ import annotations

import json
import logging
import os
import time
import traceback
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from . import usage
from .i18n import N_
from .secrets_detect import DSN
from .store import TZ

CONSERVATION_JOURS = 30
SEUIL_LENTEUR_MS = 1000
# Routes qui attendent un service distant par nature (git push) : leur durée n'est pas une lenteur.
# Un échec y est déjà signalé par un avertissement, et la durée figure dans l'état de la sauvegarde.
SANS_SEUIL = {"POST /memoire/sauvegarde"}
MAX_OCTETS_JOUR = 2 * 1024 * 1024  # une erreur en boucle ne doit pas remplir le disque
MAX_AFFICHES = 200

TYPES = {"erreur": N_("Erreur"), "avertissement": N_("Avertissement"), "lenteur": N_("Lenteur"), "demarrage": N_("Démarrage")}
PLURIELS = {"erreur": N_("Erreurs"), "avertissement": N_("Avertissements"), "lenteur": N_("Lenteurs"), "demarrage": N_("Démarrages")}
RACINE_CODE = Path(__file__).resolve().parent.parent

_service = "web"


def dossier(racine: str | os.PathLike | None = None) -> Path:
    return Path(racine or os.environ.get("DATA_DIR", "/data")) / ".journal"


def _message(texte: str) -> str:
    """Première ligne, bornée, sans identifiants dans les adresses ; jamais l'extrait d'un secret détecté."""
    ligne = (str(texte).strip().splitlines() or [""])[0]
    if "semble contenir un secret" in ligne:
        return "Écriture refusée : le texte semble contenir un secret."
    return DSN.sub("***", ligne)[:300]


def _trace(exc: BaseException) -> list[str]:
    """Dernières lignes de code traversées (fichier:ligne, fonction), sans valeur ni code source."""
    lignes = []
    for c in traceback.extract_tb(exc.__traceback__)[-8:]:
        f = Path(c.filename)
        nom = f.relative_to(RACINE_CODE).as_posix() if f.is_relative_to(RACINE_CODE / "app") else f.name
        lignes.append(f"{nom}:{c.lineno} {c.name}")
    return lignes


def enregistrer(type_: str, origine: str, message: str, exc: BaseException | None = None,
                ms: int | None = None, racine=None) -> None:
    maintenant = datetime.now(TZ)
    ligne = {"t": maintenant.isoformat(timespec="seconds"), "service": _service, "type": type_,
             "origine": origine[:200], "message": _message(message), "ms": ms,
             "trace": _trace(exc) if exc else None}
    try:
        d = dossier(racine)
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{maintenant:%Y-%m-%d}.jsonl"
        if not f.exists():
            purger(racine)
        elif f.stat().st_size > MAX_OCTETS_JOUR:
            return
        with open(f, "a", encoding="utf-8") as sortie:
            sortie.write(json.dumps({k: v for k, v in ligne.items() if v is not None}, ensure_ascii=False) + "\n")
    except OSError:
        pass  # le journal ne doit jamais faire échouer l'application


def exception(origine: str, exc: BaseException) -> None:
    enregistrer("erreur", origine, type(exc).__name__, exc)


def purger(racine=None) -> None:
    limite = (datetime.now(TZ) - timedelta(days=CONSERVATION_JOURS)).strftime("%Y-%m-%d")
    for f in dossier(racine).glob("*.jsonl"):
        if f.stem < limite:
            f.unlink(missing_ok=True)


class _Relais(logging.Handler):
    """Avertissements et erreurs émis par l'application elle-même (loggers « contexte.* »)."""

    def emit(self, record: logging.LogRecord) -> None:
        exc = record.exc_info[1] if record.exc_info else None
        enregistrer("erreur" if record.levelno >= logging.ERROR else "avertissement",
                    record.name, record.getMessage(), exc)


class _Asgi:
    """Enveloppe ASGI : démarrage, exceptions non gérées, réponses 5xx et réponses lentes."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            async def envoyer_cycle(m):
                if m["type"] == "lifespan.startup.complete":
                    version = os.environ.get("APP_VERSION", "").strip()
                    enregistrer("demarrage", "service", f"Service démarré (version {version or 'inconnue'})")
                elif m["type"] == "lifespan.startup.failed":
                    enregistrer("erreur", "service", "Échec du démarrage")
                await send(m)
            return await self.app(scope, receive, envoyer_cycle)
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        origine = f"{scope['method']} {scope['path']}"  # sans les paramètres (recherches, jetons OAuth)
        debut, premier, statut = time.monotonic(), None, 0

        async def envoyer(m):
            nonlocal premier, statut
            if m["type"] == "http.response.start" and premier is None:
                # Jusqu'au premier octet : un flux MCP reste ouvert longtemps sans être lent.
                premier, statut = int((time.monotonic() - debut) * 1000), m["status"]
            await send(m)

        try:
            await self.app(scope, receive, envoyer)
        except Exception as e:
            exception(origine, e)
            raise
        if statut >= 500:
            enregistrer("erreur", origine, f"Réponse HTTP {statut}", ms=premier)
        elif premier is not None and premier >= SEUIL_LENTEUR_MS and origine not in SANS_SEUIL:
            enregistrer("lenteur", origine, "Réponse lente", ms=premier)


def brancher(app, service: str):
    """Active le journal pour ce service et renvoie l'application enveloppée."""
    global _service
    _service = service
    logger = logging.getLogger("contexte")
    if not any(isinstance(h, _Relais) for h in logger.handlers):
        logger.addHandler(_Relais(level=logging.WARNING))
    return _Asgi(app)


def _lire_fichiers(depuis: datetime, racine=None) -> list[dict]:
    lignes = []
    for f in sorted(dossier(racine).glob("*.jsonl")):
        if f.stem < depuis.strftime("%Y-%m-%d"):
            continue
        try:
            bruts = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:  # purgé entre-temps
            continue
        for brut in bruts:
            try:
                l = json.loads(brut)
                if l["type"] in TYPES and datetime.fromisoformat(l["t"]) >= depuis:
                    lignes.append(l)
            except (ValueError, KeyError, TypeError):
                continue
    return lignes


def _outils_mcp(jours: int, racine=None) -> list[dict]:
    """Erreurs et lenteurs des outils MCP, tirées du journal d'usage."""
    lignes = []
    for u in usage.lire(jours, racine):
        lent = u.get("ms", 0) >= SEUIL_LENTEUR_MS
        if u.get("erreur") or lent:
            lignes.append({"t": u["t"], "service": "mcp", "type": "avertissement" if u.get("erreur") else "lenteur",
                           "origine": u["outil"] + (f" {u['chemin']}" if u.get("chemin") else ""),
                           "message": _message(u.get("erreur") or "Outil lent"), "ms": u.get("ms") if lent else None})
    return lignes


def synthese(jours: int = 7, type_: str = "", racine=None) -> dict:
    lignes = _lire_fichiers(datetime.now(TZ) - timedelta(days=jours), racine) + _outils_mcp(jours, racine)
    lignes.sort(key=lambda l: l["t"], reverse=True)
    choisies = [l for l in lignes if not type_ or l["type"] == type_]
    return {"jours": jours, "type": type_, "types": TYPES, "pluriels": PLURIELS, "comptes": Counter(l["type"] for l in lignes),
            "total": len(choisies), "lignes": choisies[:MAX_AFFICHES]}
