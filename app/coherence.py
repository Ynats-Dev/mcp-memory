"""Contradictions entre documents : une machine avec deux adresses, une adresse pour deux machines.

Les noms de machines sont appris des paires explicites « `atlas` / `192.168.1.50` » (nom d'hôte) et de
l'intitulé de la ligne de tableau qui les contient (« | PC Atlas | `atlas` / `192.168.1.50` | »).
Ensuite, chaque nom suivi de près d'une adresse (« Atlas `192.168.1.50:32400` ») est relevé.

- Machine : un même nom relevé avec deux adresses du même réseau /24. Des adresses dans deux réseaux
  (LAN et VPN, par exemple) sont normales et ne sont pas signalées.
- Adresse : une même IP déclarée, par des paires explicites, pour deux noms d'hôte différents.

Les documents archivés ne sont pas contrôlés : ils décrivent volontairement des états anciens.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from .i18n import _
from .store import Document, plier

OCTET = r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"
IP = rf"(?<![\d.]){OCTET}(?:\.{OCTET}){{3}}(?!\.?\d)"
# « `atlas` / `192.168.1.50/24` » ; une adresse suivie d'un port désigne un service, pas la machine.
PAIRE = re.compile(rf"`([a-z0-9][\w.-]*)`\s*/\s*`?({IP})(?:/\d{{1,2}})?(?!:\d)", re.I)
# Entre un nom et son adresse. Pas de flèche (« → », « -> », « ► ») : elle relie deux machines différentes
# (« VM Apache → `http://192.168.1.40/` » : la VM relaie vers Domo).
LIEN = r"[\s`*()\[\]:=/|-]{0,8}(?:https?://)?"
NOMS_GENERIQUES = frozenset("hostname host hote ip adresse machine serveur nom mini virtuelle".split())


def hote_valide(ip: str) -> bool:
    o = [int(x) for x in ip.split(".")]
    return o[0] not in (0, 127, 255) and o[3] not in (0, 255)


def reseau(ip: str) -> str:
    return ip.rsplit(".", 1)[0]


@dataclass(frozen=True)
class Contradiction:
    genre: str                                    # "machine" ou "adresse"
    sujet: str                                    # nom d'hôte de la machine (et son intitulé), ou l'adresse
    valeurs: tuple[tuple[str, tuple[str, ...]], ...]  # (adresse ou nom, documents qui l'indiquent)

    @property
    def chemins(self) -> set[str]:
        return {c for _, chemins in self.valeurs for c in chemins}

    @property
    def cle(self) -> str:
        """Identifie la contradiction par son sujet et ses valeurs (pas par ses documents) :
        déclarée normale, elle revient si une nouvelle valeur apparaît."""
        return f"{self.genre}|{self.sujet}|" + ",".join(sorted(v for v, _c in self.valeurs))

    @property
    def hote(self) -> str:
        """Nom court du sujet : « atlas » pour « atlas (PC Atlas) »."""
        return self.sujet.split(" (")[0]

    def pour_lecture(self, chemin: str) -> str:
        """Ligne placée en tête d'un document lu par Claude : les valeurs en conflit et la conduite à tenir."""
        detail = ", ".join(_("{valeur} dans {ou}", valeur=v,
                             ou=_("ce document") if chemin in chemins else _liste(chemins))
                           for v, chemins in self.valeurs)
        quoi = (_("la machine {sujet} a plusieurs adresses", sujet=self.sujet) if self.genre == "machine"
                else _("l'adresse {sujet} est attribuée à plusieurs machines", sujet=self.sujet))
        return "> " + _("⚠ Contradiction : {quoi} ({detail}). Si la conversation s'appuie sur ce fait, demande à "
                        "l'utilisateur la bonne valeur ; puis corrige le document faux, ou `ignorer_contradiction` "
                        "(sujet « {hote} ») s'il confirme que les deux sont justes.",
                        quoi=quoi, detail=detail, hote=self.hote) + "\n"

    def message(self) -> str:
        detail = " ≠ ".join(f"{v} ({_liste(chemins)})" for v, chemins in self.valeurs)
        if self.genre == "machine":
            return _("machine « {sujet} » avec plusieurs adresses : {detail}", sujet=self.sujet, detail=detail)
        return _("adresse {sujet} attribuée à plusieurs machines : {detail}", sujet=self.sujet, detail=detail)


def _liste(chemins: tuple[str, ...], limite: int = 3) -> str:
    plus = f", +{len(chemins) - limite}" if len(chemins) > limite else ""
    return ", ".join(chemins[:limite]) + plus


def _intitule(ligne: str, debut_paire: int) -> str | None:
    """Première cellule d'une ligne de tableau, si la paire est dans une autre cellule."""
    if not ligne.lstrip().startswith("|"):
        return None
    cellules = ligne.strip().strip("|").split("|")
    if len(cellules) < 2 or ligne.find(cellules[0]) + len(cellules[0]) > debut_paire:
        return None
    texte = re.sub(r"\([^)]*\)|[`*_]", "", cellules[0]).strip()
    return texte if texte and "/" not in texte and plier(texte) not in NOMS_GENERIQUES else None


def _alias(intitule: str) -> set[str]:
    """« PC Atlas » → {« pc atlas », « atlas »} : l'intitulé et ses mots propres (majuscule, 4 lettres et plus)."""
    mots = {plier(m) for m in re.findall(r"\b[A-Z][\w-]{3,}", intitule)}
    return ({plier(intitule)} | mots) - NOMS_GENERIQUES


def _hote(nom: str) -> str:
    return plier(nom).split(".")[0]


def analyser(docs: list[Document]) -> list[Contradiction]:
    actifs = [d for d in docs if "archive" not in d.tags]
    alias: dict[str, set[str]] = {}       # nom ou intitulé → noms d'hôte qu'il désigne
    intitules: dict[str, str] = {}        # nom d'hôte → intitulé lisible (« PC Atlas »)
    hotes_par_ip: dict[str, dict[str, set[str]]] = {}
    for d in actifs:
        for ligne in d.contenu.splitlines():
            for m in PAIRE.finditer(ligne):
                nom, ip = m.group(1), m.group(2)
                if not hote_valide(ip) or re.fullmatch(r"[\d.]+", nom) or plier(nom) in NOMS_GENERIQUES:
                    continue
                hote = _hote(nom)
                alias.setdefault(hote, set()).add(hote)
                hotes_par_ip.setdefault(ip, {}).setdefault(hote, set()).add(d.chemin)
                if (intitule := _intitule(ligne, m.start())):
                    intitules.setdefault(hote, intitule)
                    for a in _alias(intitule):
                        alias.setdefault(a, set()).add(hote)
    resultat = []
    for ip, hotes in sorted(hotes_par_ip.items()):
        if len(hotes) > 1:
            resultat.append(Contradiction("adresse", ip, tuple((h, tuple(sorted(c))) for h, c in sorted(hotes.items()))))
    # Un intitulé qui désigne plusieurs hôtes (« Apache » pour deux machines) est ambigu : écarté.
    machine = {a: next(iter(h)) for a, h in alias.items() if len(h) == 1}
    resultat += _machines(actifs, machine, intitules)
    return resultat


def _machines(docs: list[Document], machine: dict[str, str], intitules: dict[str, str]) -> list[Contradiction]:
    """machine : nom ou intitulé (plié) → nom d'hôte de la machine qu'il désigne."""
    if not machine:
        return []
    noms = "|".join(sorted(map(re.escape, machine), key=len, reverse=True))
    motif = re.compile(rf"(?<![^\W_])({noms})(?![^\W_]){LIEN}({IP})")
    adresses: dict[str, dict[str, set[str]]] = {}
    for d in docs:
        for m in motif.finditer(plier(d.contenu)):
            if hote_valide(m.group(2)):
                adresses.setdefault(machine[m.group(1)], {}).setdefault(m.group(2), set()).add(d.chemin)
    resultat = []
    for hote, par_ip in sorted(adresses.items()):
        for net in sorted({reseau(ip) for ip in par_ip}):
            ips = sorted((ip, tuple(sorted(c))) for ip, c in par_ip.items() if reseau(ip) == net)
            if len(ips) > 1:
                sujet = f"{hote} ({intitules[hote]})" if hote in intitules else hote
                resultat.append(Contradiction("machine", sujet, tuple(ips)))
    return resultat


@lru_cache(maxsize=4)
def _pour_version(version: str, store) -> tuple[Contradiction, ...]:
    return tuple(analyser(store.lister()))


def du_store(store, normales: bool = False) -> list[Contradiction]:
    """Contradictions du contexte, recalculées seulement quand le dépôt change de version.
    Celles que l'utilisateur a déclarées normales sont écartées, sauf si normales=True."""
    toutes = list(_pour_version(store.version(), store))
    if normales:
        return toutes
    ignorees = {e["cle"] for e in store.contradictions_normales()}
    return [c for c in toutes if c.cle not in ignorees]


def trouver(contradictions: list[Contradiction], sujet: str) -> list[Contradiction]:
    """Contradictions désignées par leur sujet : nom d'hôte (« atlas »), intitulé (« PC Atlas ») ou adresse."""
    s = plier(sujet.strip().strip("`"))
    return [c for c in contradictions if s and s in (plier(c.sujet), plier(c.hote), plier(c.sujet.split(" (", 1)[-1].rstrip(")")))]


def concernant(contradictions: list[Contradiction], perimetre: str) -> list[Contradiction]:
    """Celles qui touchent un document (« maison/nas/etat ») ou un projet (« maison », « maison/nas »)."""
    return [c for c in contradictions if any(ch == perimetre or ch.startswith(perimetre + "/") for ch in c.chemins)]


def en_texte(contradictions: list[Contradiction], limite: int = 5) -> str:
    if not contradictions:
        return ""
    lignes = [_("⚠ Contradictions entre documents ({n}) : demander la bonne valeur à l'utilisateur puis corriger "
                "à sa place ; deux valeurs justes → `ignorer_contradiction`.", n=len(contradictions))]
    lignes += [f"- {c.message()}" for c in contradictions[:limite]]
    if len(contradictions) > limite:
        lignes.append("- " + _("(+{n} autre(s) : Administration › Santé)", n=len(contradictions) - limite))
    return "\n".join(lignes)
