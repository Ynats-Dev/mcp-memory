#!/usr/bin/env python3
"""Fige les dépendances et l'image de base : à relancer après chaque mise à jour de versions.

    python3 scripts/figer_versions.py            hachages des paquets + empreinte de l'image
    python3 scripts/figer_versions.py hachages   requirements.txt et requirements-dev.txt seulement
    python3 scripts/figer_versions.py image      Dockerfile seulement

Hachages : pour chaque ligne « paquet==version », les SHA-256 de tous les fichiers publiés sur PyPI
pour cette version (roues de toutes les plateformes et sources) ; pip installe alors en mode
--require-hashes et refuse tout fichier modifié ou substitué. Les versions ne changent pas : les
choisir d'abord (README, « Dépendances et tests »).

Image : l'empreinte actuelle (index multi-architecture) du tag de la ligne FROM du Dockerfile,
ajoutée sous la forme « python:3.13-slim@sha256:… » ; le tag reste lisible, l'empreinte fait foi.
Bibliothèque standard seulement : seuls des noms de paquets et d'images publics sont envoyés.
"""

from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
FICHIERS = [RACINE / "requirements.txt", RACINE / "requirements-dev.txt"]
DOCKERFILE = RACINE / "Dockerfile"
EPINGLE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s\\;]+)")
FROM = re.compile(r"^FROM\s+([^\s@:]+):([^\s@]+)(?:@sha256:[0-9a-f]{64})?(\s.*)?$", re.M)
TYPES_INDEX = ", ".join(["application/vnd.oci.image.index.v1+json",
                         "application/vnd.docker.distribution.manifest.list.v2+json"])


def _json(url: str, entetes: dict | None = None) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url, headers=entetes or {}), timeout=30) as r:
        return json.load(r)


def hachages_pypi(paquet: str, version: str) -> list[str]:
    fichiers = _json(f"https://pypi.org/pypi/{paquet}/{version}/json")["urls"]
    if not fichiers:
        raise SystemExit(f"{paquet}=={version} : aucun fichier publié sur PyPI.")
    return sorted({f["digests"]["sha256"] for f in fichiers})


def figer_hachages() -> None:
    for fichier in FICHIERS:
        lignes, n = [], 0
        for brut in fichier.read_text(encoding="utf-8").splitlines():
            ligne = brut.strip()
            if ligne.startswith("--hash=") or not ligne:
                continue  # anciens hachages (suite d'une ligne précédente) : recalculés
            m = EPINGLE.match(ligne)
            if not m:
                lignes.append(ligne.rstrip(" \\"))  # commentaires, « -r requirements.txt »
                continue
            paquet, version = m.groups()
            lignes.append(f"{paquet}=={version} \\")
            hachages = hachages_pypi(paquet, version)
            lignes += [f"    --hash=sha256:{h}" + (" \\" if i < len(hachages) - 1 else "")
                       for i, h in enumerate(hachages)]
            n += 1
        fichier.write_text("\n".join(lignes) + "\n", encoding="utf-8")
        print(f"{fichier.name} : {n} paquets hachés")


def empreinte_image(image: str, tag: str) -> str:
    depot = image if "/" in image else f"library/{image}"
    jeton = _json(f"https://auth.docker.io/token?service=registry.docker.io&scope=repository:{depot}:pull")["token"]
    req = urllib.request.Request(f"https://registry-1.docker.io/v2/{depot}/manifests/{tag}", method="HEAD",
                                 headers={"Authorization": f"Bearer {jeton}", "Accept": TYPES_INDEX})
    with urllib.request.urlopen(req, timeout=30) as r:
        empreinte = r.headers["Docker-Content-Digest"]
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", empreinte or ""):
        raise SystemExit(f"Empreinte inattendue pour {image}:{tag} : {empreinte!r}")
    return empreinte


def figer_image() -> None:
    texte = DOCKERFILE.read_text(encoding="utf-8")
    m = FROM.search(texte)
    if not m:
        raise SystemExit("Ligne FROM image:tag introuvable dans le Dockerfile.")
    image, tag, suite = m.group(1), m.group(2), m.group(3) or ""
    empreinte = empreinte_image(image, tag)
    DOCKERFILE.write_text(texte[:m.start()] + f"FROM {image}:{tag}@{empreinte}{suite}" + texte[m.end():],
                          encoding="utf-8")
    print(f"Dockerfile : {image}:{tag}@{empreinte}")


if __name__ == "__main__":
    quoi = sys.argv[1:] or ["hachages", "image"]
    if not set(quoi) <= {"hachages", "image"}:
        raise SystemExit(__doc__)
    if "hachages" in quoi:
        figer_hachages()
    if "image" in quoi:
        figer_image()
