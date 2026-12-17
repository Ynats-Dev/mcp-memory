"""Recherche plein texte : documents, puis sections de chaque document, triés par pertinence.

Sans accents ni majuscules, pluriels simples ignorés, mots-outils écartés. Un terme ne correspond qu'à un mot
entier : « nas » trouve « NAS » ou « nas.local », pas « dynastie ». Les titres comptent autant
que le texte : un élément qui n'apparaît que dans un titre est trouvé avec sa section. Si aucun document
ne contient tous les mots, les documents qui en contiennent au moins la moitié sont proposés (« partiel »).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from itertools import islice

from . import sections as sec
from .i18n import _
from .store import Document, plier

MOTS_OUTILS = frozenset("a au aux avec ce ces dans de des du en est et la le les ou par pour que qui sur un une "
                        "d' l'".split())
PONCTUATION = ".,;:!?()[]{}«»\"'`*|"


@dataclass(frozen=True)
class Passage:
    numero: str
    titre: str
    taille: int           # tokens, sous-sections comprises
    lignes: tuple[str, ...]  # lignes du texte propre contenant un mot cherché (les plus riches d'abord)
    couverture: int       # mots couverts (titre du document et titres parents compris)


@dataclass(frozen=True)
class Resultat:
    doc: Document
    passages: list[Passage]
    couverture: int
    score: int


@dataclass(frozen=True)
class _Analyse:
    """Section prête à comparer (texte « plié » une seule fois)."""
    numero: str
    titre: str
    titre_plie: str
    contexte: str
    lignes: tuple[tuple[str, str], ...]
    taille: int


def racine(mot: str) -> str:
    """Forme courte d'un mot : « volets » → « volet », « réseaux » → « reseau ». Mots avec chiffres intacts."""
    if len(mot) >= 4 and mot.isalpha():
        if mot.endswith(("aux", "eux", "oux")) or (mot.endswith("s") and not mot.endswith("ss")):
            return mot[:-1]
    return mot


_LETTRE = r"[^\W_]"  # lettre ou chiffre : « _ », « - », « . », « / » séparent les mots


@lru_cache(maxsize=512)
def motif(terme: str) -> re.Pattern:
    """Le terme en mot entier, au singulier ou au pluriel simple (« volet » : « volet », « volets »)."""
    corps = re.escape(terme)
    if len(terme) >= 3 and terme.isalpha():
        corps += "(?:s|x)?" if terme.endswith(("au", "eu", "ou")) else "s?"
    avant = f"(?<!{_LETTRE})" if re.match(_LETTRE, terme[:1]) else ""
    apres = f"(?!{_LETTRE})" if re.match(_LETTRE, terme[-1:]) else ""
    return re.compile(avant + corps + apres)


def contient(texte_plie: str, terme: str) -> bool:
    return terme in texte_plie and motif(terme).search(texte_plie) is not None  # test rapide avant le motif


def compter(texte_plie: str, terme: str, plafond: int | None = None) -> int:
    """Occurrences du terme en mot entier ; avec `plafond`, le décompte s'arrête là."""
    if terme not in texte_plie:
        return 0
    return sum(1 for _m in islice(motif(terme).finditer(texte_plie), plafond))


def position(texte_plie: str, terme: str) -> int | None:
    """Début de la première occurrence du terme en mot entier, ou None."""
    m = motif(terme).search(texte_plie) if terme in texte_plie else None
    return m.start() if m else None


@lru_cache(maxsize=4096)
def _plie(contenu: str) -> str:
    """plier() mémorisé pour le contenu des documents : le cache du Store rend le même objet chaîne
    d'une recherche à l'autre, la consultation ne coûte donc presque rien."""
    return plier(contenu)


def termes(requete: str) -> list[str]:
    mots = [m.strip(PONCTUATION) or m for m in plier(requete).split()]
    utiles = [m for m in mots if m not in MOTS_OUTILS] or mots
    return list(dict.fromkeys(racine(m) for m in utiles))


@lru_cache(maxsize=1024)
def _analyser(titre_doc: str, contenu: str) -> tuple[_Analyse, ...]:
    lignes = contenu.splitlines()
    parents: list[sec.Section] = []
    resultat = []
    for s in sec.decouper(contenu):
        while parents and parents[-1].niveau >= s.niveau:
            parents.pop()
        contexte = plier(" ".join([titre_doc, *(p.titre for p in parents)]))
        if s.niveau:
            parents.append(s)
        propres = lignes[s.debut + (1 if s.niveau else 0):s.propre]
        # Le titre principal répète souvent celui du document : déjà compté dans le contexte.
        titre_plie = "" if not s.niveau or plier(s.titre) == plier(titre_doc) else plier(s.titre)
        resultat.append(_Analyse(s.numero, s.titre, titre_plie, contexte,
                                 tuple((l.strip(), plier(l)) for l in propres if l.strip()),
                                 sec.tokens("\n".join(lignes[s.debut:s.fin]))))
    return tuple(resultat)


def _passages(doc: Document, mots: list[str]) -> list[Passage]:
    trouves = []
    for a in _analyser(doc.titre, doc.contenu):
        dans_titre = {m for m in mots if contient(a.titre_plie, m)}
        par_ligne = [(brut, {m for m in mots if contient(plie, m)}) for brut, plie in a.lignes]
        lignes = [(len(t), brut) for brut, t in par_ligne if t]
        if not dans_titre and not lignes:
            continue
        couverts = {m for m in mots if contient(a.contexte, m)} | dans_titre
        couverts = couverts.union(*(t for _, t in par_ligne))
        lignes.sort(key=lambda l: -l[0])
        trouves.append((len(couverts), len(dans_titre),
                        Passage(a.numero, a.titre, a.taille, tuple(b for _, b in lignes), len(couverts))))
    trouves.sort(key=lambda t: (-t[0], -t[1]))  # tri stable : ordre du document à égalité
    return [p for *_, p in trouves]


def chercher(docs: list[Document], requete: str) -> tuple[list[Resultat], bool]:
    """(résultats triés, partiel). `partiel` : aucun document ne contient tous les mots."""
    mots = termes(requete)
    if not mots:
        return [], False
    candidats = []
    for doc in docs:
        tete, corps = plier(f"{doc.titre} {' '.join(doc.tags)} {doc.chemin}"), _plie(doc.contenu)
        couverture = sum(1 for m in mots if contient(tete, m) or contient(corps, m))
        if couverture:
            score = sum(10 * compter(tete, m) + compter(corps, m, plafond=30) for m in mots)
            candidats.append((couverture, score, doc))
    partiel = bool(candidats) and not any(c == len(mots) for c, _, _ in candidats)
    seuil = (len(mots) + 1) // 2 if partiel else len(mots)
    resultats = [Resultat(doc, _passages(doc, mots), c, score) for c, score, doc in candidats if c >= seuil]
    resultats.sort(key=lambda r: (-r.couverture, -(r.passages[0].couverture if r.passages else 0), -r.score))
    return resultats, partiel and bool(resultats)


def extrait(ligne: str, mots: list[str], largeur: int = 160) -> str:
    """Partie de la ligne autour du premier mot trouvé."""
    if len(ligne) <= largeur:
        return ligne
    plie = plier(ligne)
    pos = min((p for m in mots if (p := position(plie, m)) is not None), default=0)
    debut = max(0, min(pos - largeur // 3, len(ligne) - largeur))
    return ("…" if debut else "") + ligne[debut:debut + largeur] + ("…" if debut + largeur < len(ligne) else "")


def en_texte(resultats: list[Resultat], partiel: bool, requete: str, limite: int) -> str:
    """Présentation compacte pour les outils MCP."""
    if not resultats:
        return _("Aucun résultat.")
    mots = termes(requete)
    sortie = [_("Résultats partiels (aucun document ne contient tous les mots) :")] if partiel else []
    for r in resultats[:limite]:
        sortie.append(f"- `{r.doc.chemin}` — {r.doc.titre} ({sec.taille(r.doc.contenu)})")
        # Si des sections contiennent tous les mots, les autres n'apportent rien.
        meilleurs = [p for p in r.passages if p.couverture == r.passages[0].couverture]
        for p in meilleurs[:4]:
            sortie.append(f"    § {p.numero} {p.titre} ({sec.taille(p.taille)})")
            sortie += [f"      > {extrait(l, mots)}" for l in p.lignes[:2]]
            if len(p.lignes) > 2:
                sortie.append("      " + _("(+{n} autre(s) passage(s))", n=len(p.lignes) - 2))
        if len(meilleurs) > 4:
            sortie.append("    " + _("(+{n} autre(s) section(s))", n=len(meilleurs) - 4))
    if len(resultats) > limite:
        sortie.append(_("({n} autre(s) document(s) : augmenter `limite` ou préciser la requête)", n=len(resultats) - limite))
    return "\n".join(sortie)
