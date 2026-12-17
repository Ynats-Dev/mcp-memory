"""Données jetables : DATA_DIR est fixé avant tout import de l'application (elle ouvre son dépôt à l'import)."""

import os
import tempfile

_racine = tempfile.mkdtemp(prefix="mcp-memory-tests-")
os.environ.update(DATA_DIR=_racine + "/app", MAJ_DIR=_racine + "/maj", MCP_TOKEN="jeton-de-test-0123456789abcdef")
for cle in ("GIT_REMOTE", "GIT_REMOTE_USER", "GIT_REMOTE_TOKEN", "MCP_PUBLIC_URL", "OAUTH_PASSWORD"):
    os.environ[cle] = ""

import pytest  # noqa: E402

from app.store import Store  # noqa: E402


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "donnees")


@pytest.fixture
def serveur(store, monkeypatch, tmp_path):
    """Module du serveur MCP branché sur un contexte vide."""
    from app import mcp_server
    monkeypatch.setattr(mcp_server, "store", store)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "journaux"))
    return mcp_server
