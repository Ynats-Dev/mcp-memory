#!/usr/bin/env bash
# Refait les captures du README (docs/captures) avec des données fictives.
#
#   scripts/captures/captures.sh            captures en français → docs/captures
#   LANGUE=en scripts/captures/captures.sh  captures en anglais → docs/captures/en
#
# Prérequis : l'environnement Python du projet (.venv), Node.js, et Chromium pour Playwright :
#   (cd scripts/captures && npm install && npx playwright-core install chromium)
# Variables facultatives : PORT (8799 par défaut), LANGUE (fr par défaut, ou en).
set -euo pipefail

ICI="$(cd "$(dirname "$0")" && pwd)"
RACINE="$(cd "$ICI/../.." && pwd)"
PORT="${PORT:-8799}"
LANGUE="${LANGUE:-fr}"
case "$LANGUE" in fr) SORTIE="$RACINE/docs/captures" ;; en) SORTIE="$RACINE/docs/captures/en" ;; *) echo "LANGUE : fr ou en." >&2; exit 1 ;; esac
PYTHON="$RACINE/.venv/bin/python"
[ -x "$PYTHON" ] || PYTHON=python3

command -v node >/dev/null || { echo "Node.js est requis." >&2; exit 1; }
if [ ! -d "$ICI/node_modules/playwright-core" ]; then
  echo "Installation de playwright-core…"
  (cd "$ICI" && npm install --silent --no-audit --no-fund)
fi
if lsof -ti "tcp:$PORT" >/dev/null 2>&1; then
  echo "Le port $PORT est déjà utilisé (PORT=… pour en choisir un autre)." >&2; exit 1
fi

DEMO_DIR="$(mktemp -d "${TMPDIR:-/tmp}/mcp-memory-demo.XXXXXX")"
PORT="$PORT" DEMO_DIR="$DEMO_DIR" LANGUE="$LANGUE" "$PYTHON" "$ICI/donnees_demo.py" 2>/dev/null &
SERVEUR=$!
trap 'kill "$SERVEUR" 2>/dev/null; wait "$SERVEUR" 2>/dev/null || true; rm -rf "$DEMO_DIR"' EXIT

for _ in $(seq 1 30); do
  curl -fs -o /dev/null "http://127.0.0.1:$PORT/connexion" && break
  kill -0 "$SERVEUR" 2>/dev/null || { echo "Le serveur de démonstration n'a pas démarré." >&2; exit 1; }
  sleep 0.5
done

mkdir -p "$SORTIE"
echo "Captures :"
(cd "$RACINE" && node "$ICI/captures.js" "http://127.0.0.1:$PORT" "$SORTIE" "$LANGUE")
