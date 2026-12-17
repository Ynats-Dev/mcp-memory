"""Fraîcheur des documents : ceux qui n'ont été ni modifiés ni confirmés depuis longtemps sont à revérifier.

La dernière confirmation est la plus récente de deux dates : la modification (`maj`) et la vérification sans
modification (`verifie`, posée par `marquer_verifie` ou le bouton de l'interface). Ne sont pas concernés :
les archives (états anciens par nature), les journaux de décisions (datés) et les directives globales.
"""

from __future__ import annotations

import os
from datetime import date, datetime

from .i18n import _, _n
from .store import DOC_DIRECTIVES, TZ, Document

DELAI_JOURS = int(os.environ.get("DELAI_VERIFICATION_JOURS") or 180)


def concerne(doc: Document) -> bool:
    nom = doc.chemin.rsplit("/", 1)[-1]
    return "archive" not in doc.tags and nom != "decisions" and doc.chemin != DOC_DIRECTIVES


def confirme_le(doc: Document) -> str:
    """Date ISO de la dernière confirmation (modification ou vérification), ou "" si inconnue."""
    return max(doc.maj, doc.verifie)


def age_jours(doc: Document, aujourd_hui: date | None = None) -> int | None:
    try:
        jour = datetime.fromisoformat(confirme_le(doc)[:10]).date()
    except ValueError:
        return None
    return ((aujourd_hui or datetime.now(TZ).date()) - jour).days


def a_reverifier(doc: Document, aujourd_hui: date | None = None) -> bool:
    age = age_jours(doc, aujourd_hui)
    return concerne(doc) and age is not None and age > DELAI_JOURS


def anciennete(doc: Document, aujourd_hui: date | None = None) -> str:
    """« 7 mois » ou « 1 an et 2 mois »."""
    mois = (age_jours(doc, aujourd_hui) or 0) // 30
    ans, mois = divmod(mois, 12)
    duree_mois = _("1 mois") if mois == 1 else _("{n} mois", n=mois)  # « mois » est invariable en français
    if not ans:
        return duree_mois
    texte = _n("{n} an", "{n} ans", ans)
    return _("{ans} et {mois}", ans=texte, mois=duree_mois) if mois else texte


def mention(doc: Document, aujourd_hui: date | None = None) -> str:
    """Mention courte pour l'index : vide si le document est à jour."""
    if not a_reverifier(doc, aujourd_hui):
        return ""
    return _("à revérifier : confirmé le {date}", date=confirme_le(doc)[:10])


def avertissement(doc: Document, aujourd_hui: date | None = None) -> str:
    """Ligne à placer en tête d'un document lu par Claude : vide si le document est à jour."""
    if not a_reverifier(doc, aujourd_hui):
        return ""
    return "> " + _("⚠ À revérifier : ni modifié ni confirmé depuis {duree} ({date}). Si la conversation s'appuie "
                    "sur ses faits, demande à l'utilisateur de confirmer ceux que tu utilises (une question courte, "
                    "en les citant) ; exacts → `marquer_verifie`, sinon corrige-les.",
                    duree=anciennete(doc, aujourd_hui), date=confirme_le(doc)[:10]) + "\n\n"
