"""Langues de l'application : français (langue source) et anglais.

Les textes sont écrits en français dans le code et marqués par `_()` (ou `_n()` pour un pluriel) ;
`app/locales/<langue>.py` donne leur traduction (`CATALOGUE = {"texte français": "translation"}`).
Un texte absent du catalogue reste en français ; le test `test_i18n.py` vérifie qu'il n'en manque aucun.

Langue en cours :
- interface web : choisie à chaque requête (cookie `langue`, sinon langue du navigateur, sinon `LANGUE`) ;
- serveur MCP, messages de commit et autres textes destinés à Claude : variable `LANGUE` (fr par défaut).

Variables : `_("{n} documents", n=3)` (syntaxe de str.format). Dans un gabarit, `_m()` accepte du HTML
dans le texte traduit (les valeurs, elles, sont échappées).
"""

from __future__ import annotations

import contextvars
import importlib
import os
from contextlib import contextmanager
from datetime import datetime

from markupsafe import Markup

LANGUES = {"fr": "Français", "en": "English"}
SOURCE = "fr"
COOKIE = "langue"


def _langue_serveur() -> str:
    valeur = os.environ.get("LANGUE", SOURCE).strip().lower()[:2]
    return valeur if valeur in LANGUES else SOURCE


LANGUE_SERVEUR = _langue_serveur()
_courante: contextvars.ContextVar[str] = contextvars.ContextVar("langue", default=LANGUE_SERVEUR)
_catalogues: dict[str, dict[str, str]] = {}


def catalogue(langue: str) -> dict[str, str]:
    if langue == SOURCE:
        return {}
    if langue not in _catalogues:
        _catalogues[langue] = importlib.import_module(f"app.locales.{langue}").CATALOGUE
    return _catalogues[langue]


def langue() -> str:
    return _courante.get()


def definir(code: str) -> contextvars.Token:
    return _courante.set(code if code in LANGUES else LANGUE_SERVEUR)


@contextmanager
def en(code: str):
    """Exécute un bloc dans une langue donnée (ex. texte destiné à Claude depuis l'interface web)."""
    jeton = definir(code)
    try:
        yield
    finally:
        _courante.reset(jeton)


def choisir(cookie: str | None, accept_language: str | None) -> str:
    """Langue d'une requête web : cookie, puis préférences du navigateur, puis langue du serveur."""
    if cookie in LANGUES:
        return cookie
    preferences = []
    for i, morceau in enumerate((accept_language or "").split(",")):
        code, _, param = morceau.strip().partition(";")
        try:
            q = float(param.strip()[2:]) if param.strip().startswith("q=") else 1.0
        except ValueError:
            q = 0.0
        preferences.append((-q, i, code.strip().lower()[:2]))
    for _q, _i, code in sorted(preferences):
        if code in LANGUES:
            return code
    return LANGUE_SERVEUR


def traduire(texte: str, code: str | None = None) -> str:
    return catalogue(code or langue()).get(texte, texte)


def _(texte: str, **valeurs) -> str:
    t = traduire(texte)
    return t.format(**valeurs) if valeurs else t


def _c(contexte: str, texte: str, **valeurs) -> str:
    """Texte dont la traduction dépend du contexte (« Connexion » : page d'authentification ou espace).
    Clé du catalogue : « contexte|texte » ; sans traduction, le texte français est rendu tel quel."""
    t = catalogue(langue()).get(f"{contexte}|{texte}", texte)
    return t.format(**valeurs) if valeurs else t


def _n(singulier: str, pluriel: str, n: int, **valeurs) -> str:
    """Accord selon n (français : 0 et 1 au singulier ; anglais : 1 seulement). {n} est disponible."""
    code = langue()
    un = n in (0, 1) if code == "fr" else n == 1
    return traduire(singulier if un else pluriel, code).format(n=n, **valeurs)


def _m(texte: str, **valeurs) -> Markup:
    """Texte traduit contenant du HTML (gabarits) ; les valeurs sont échappées."""
    t = Markup(traduire(texte))
    return t.format(**valeurs) if valeurs else t


def _mn(singulier: str, pluriel: str, n: int, **valeurs) -> Markup:
    code = langue()
    un = n in (0, 1) if code == "fr" else n == 1
    return Markup(traduire(singulier if un else pluriel, code)).format(n=n, **valeurs)


# ------------------------------------------------------------------ dates
MOIS = {
    "fr": ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."],
    "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
}


def date(iso: str, heure: bool = True) -> str:
    """« 2026-11-23T14:05:00+01:00 » → « 23 nov. 2026 · 14:05 » (fr) ou « Nov 23, 2026 · 14:05 » (en)."""
    try:
        d = datetime.fromisoformat(iso) if isinstance(iso, str) else iso
        mois = MOIS.get(langue(), MOIS["fr"])[d.month - 1]
    except (TypeError, ValueError, AttributeError):
        return iso or ""
    texte = f"{mois} {d.day}, {d.year}" if langue() == "en" else f"{d.day} {mois} {d.year}"
    return f"{texte} · {d:%H:%M}" if heure else texte


def nombre(n: float, decimales: int = 0) -> str:
    """Séparateurs propres à la langue : « 1 234,5 » (fr) ou « 1,234.5 » (en)."""
    texte = f"{n:,.{decimales}f}"
    return texte.replace(",", " ").replace(".", ",") if langue() == "fr" else texte


def N_(texte: str) -> str:
    """Marque un texte à traduire plus tard (libellé d'une constante) : le renvoie tel quel."""
    return texte


def serveur(texte: str, **valeurs) -> str:
    """Texte dans la langue du serveur (LANGUE) : messages de commit, textes destinés à Claude."""
    t = traduire(texte, LANGUE_SERVEUR)
    return t.format(**valeurs) if valeurs else t
