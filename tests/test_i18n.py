"""Traductions : chaque texte marqué a sa traduction anglaise, et le catalogue ne garde rien d'inutile."""

import ast
import re
from pathlib import Path

import pytest

from app import i18n
from app.locales.en import CATALOGUE

APP = Path(__file__).resolve().parents[1] / "app"
LITTERAL = r"""("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*')"""
APPEL = re.compile(r"(?:(?<![\w.])(?:_n|_mn|_m|N_|_)|\bi18n\.serveur)\(\s*" + LITTERAL + r"(?:\s*,\s*" + LITTERAL + ")?")
APPEL_JS = re.compile(r"\b(?:UI\.)?(tn?)\(\s*" + LITTERAL + r"(?:\s*,\s*" + LITTERAL + ")?")
APPEL_CONTEXTE = re.compile(r"(?<![\w.])_c\(\s*" + LITTERAL + r"\s*,\s*" + LITTERAL)
VARIABLE = re.compile(r"\{(\w*)\}")


def _textes(chemin: Path, motif: re.Pattern, pluriel) -> set[str]:
    textes = set()
    for m in motif.finditer(chemin.read_text(encoding="utf-8")):
        groupes = m.groups()
        appel = m.group(0).split("(")[0]
        litteraux = [g for g in groupes if g and g[0] in "\"'"]
        if not pluriel(appel):
            litteraux = litteraux[:1]
        textes.update(ast.literal_eval(l) for l in litteraux)
    return textes


FONCTIONS = {"_": 1, "N_": 1, "_m": 1, "_n": 2, "_mn": 2, "serveur": 1}


def _textes_python(chemin: Path) -> set[str]:
    """Appels _(), N_(), _n(), i18n.serveur()… à texte littéral (multiligne compris) et docstrings des outils MCP."""
    textes = set()
    for noeud in ast.walk(ast.parse(chemin.read_text(encoding="utf-8"))):
        if isinstance(noeud, ast.Call) and getattr(noeud.func, "id", None) == "_c":
            contexte, texte = noeud.args[:2]
            textes.add(f"{contexte.value}|{texte.value}")
        elif isinstance(noeud, ast.Call):
            nom = getattr(noeud.func, "id", None) or getattr(noeud.func, "attr", None)
            if nom in FONCTIONS and (nom != "serveur" or getattr(noeud.func, "attr", None)):
                for arg in noeud.args[:FONCTIONS[nom]]:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        textes.add(arg.value)
        elif isinstance(noeud, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if any(getattr(d, "id", None) == "outil" for d in noeud.decorator_list):
                textes.add(ast.get_docstring(noeud))
    return textes


def textes_marques() -> dict[str, set[str]]:
    trouves: dict[str, set[str]] = {}
    for f in APP.glob("*.py"):
        for t in _textes_python(f):
            trouves.setdefault(t, set()).add(f.name)
    for f in APP.glob("templates/*.html"):
        for t in _textes(f, APPEL, lambda a: a.endswith(("_n", "_mn"))):
            trouves.setdefault(t, set()).add(f.name)
        for contexte, texte in APPEL_CONTEXTE.findall(f.read_text(encoding="utf-8")):
            trouves.setdefault(f"{ast.literal_eval(contexte)}|{ast.literal_eval(texte)}", set()).add(f.name)
    for f in APP.glob("static/*.js"):
        for t in _textes(f, APPEL_JS, lambda a: a.endswith("tn")):
            trouves.setdefault(t, set()).add(f.name)
    return trouves


def test_chaque_texte_marque_est_traduit():
    manquants = {t: sorted(f) for t, f in textes_marques().items() if t not in CATALOGUE}
    assert not manquants, f"{len(manquants)} texte(s) sans traduction anglaise :\n" + "\n".join(
        f"  {f} : {t!r}" for t, f in sorted(manquants.items(), key=lambda x: x[1]))


def test_le_catalogue_ne_garde_pas_de_texte_disparu():
    utilises = textes_marques()
    inutiles = [t for t in CATALOGUE if t not in utilises]
    assert not inutiles, "Traductions sans texte correspondant dans le code :\n" + "\n".join(f"  {t!r}" for t in inutiles)


def test_les_traductions_gardent_leurs_variables():
    ecarts = [(k, v) for k, v in CATALOGUE.items() if sorted(VARIABLE.findall(k)) != sorted(VARIABLE.findall(v))]
    assert not ecarts, "\n".join(f"  {k!r} → {v!r}" for k, v in ecarts)


@pytest.mark.parametrize("cookie, entete, attendu", [
    ("en", "fr-FR,fr;q=0.9", "en"),
    (None, "fr-FR,fr;q=0.9,en;q=0.8", "fr"),
    (None, "de-DE,de;q=0.9,en-US;q=0.7,fr;q=0.5", "en"),
    (None, "en;q=0.3, fr;q=0.8", "fr"),
    ("xx", "", i18n.LANGUE_SERVEUR),
    (None, None, i18n.LANGUE_SERVEUR),
])
def test_choix_de_la_langue(cookie, entete, attendu):
    assert i18n.choisir(cookie, entete) == attendu


def test_dates_et_pluriels_selon_la_langue():
    with i18n.en("fr"):
        assert i18n.date("2026-11-23T14:05:00+01:00") == "23 nov. 2026 · 14:05"
        assert i18n._n("{n} conseil", "{n} conseils", 0) == "0 conseil"
    with i18n.en("en"):
        assert i18n.date("2026-11-23T14:05:00+01:00", heure=False) == "Nov 23, 2026"
        assert i18n._n("{n} conseil", "{n} conseils", 0) == "0 tips"
        assert i18n._n("{n} conseil", "{n} conseils", 1) == "1 tip"
