"""Serveur de démonstration pour les captures du README.

Données fictives d'une PME imaginaire (Hélianthe Industrie), en français (demo_fr.py) ou en anglais (demo_en.py)
selon LANGUE, dans le dossier DEMO_DIR (créé et supprimé par captures.sh ; à défaut, un dossier temporaire).
Écoute sur 127.0.0.1 seulement. Lancé par scripts/captures/captures.sh.
Compte : admin / demonstration.
"""
import os
import sys
import tempfile
from pathlib import Path

PORT = int(os.environ.get("PORT", "8799"))
LANGUE = os.environ.setdefault("LANGUE", "fr")  # aussi langue des messages de commit de la démonstration
racine = os.environ.get("DEMO_DIR") or tempfile.mkdtemp(prefix="mcp-memory-demo-")
os.environ.update(DATA_DIR=racine + "/app", MAJ_DIR=racine + "/maj", MCP_TOKEN="x" * 32)
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from fastapi.testclient import TestClient
from app import web
from app.store import Store
from app.compte import Comptes
web.store = Store(racine + "/donnees"); web.comptes = Comptes(racine + "/compte")
s = web.store
A = "assistant"

import demo_en, demo_fr
(demo_en if LANGUE == "en" else demo_fr).remplir(s, A)

c = TestClient(web.app)
c.post("/installation", data={"identifiant": "admin", "mdp": "demonstration", "confirmation": "demonstration",
                              "jeton": web.comptes.jeton_installation()},
       headers={"origin": "http://testserver"})
import uvicorn
uvicorn.run(web.app, host="127.0.0.1", port=PORT, log_level="warning")
