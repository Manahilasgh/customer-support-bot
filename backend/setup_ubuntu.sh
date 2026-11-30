#!/usr/bin/env bash
# One-time setup on Ubuntu 22.04 or 24.04 (any Python 3.10 or newer). Run from anywhere:  bash backend/setup_ubuntu.sh
set -e
cd "$(dirname "$0")"
sudo apt-get update
sudo apt-get install -y python3-venv python3-pip git
python3 - <<'PY'
import sys
if sys.version_info < (3, 10):
    sys.exit(f"Python {sys.version.split()[0]} is too old: this project needs 3.10 or newer")
print("Using Python", sys.version.split()[0])
PY
python3 -m venv .venv
. .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
[ -f .env ] || cp .env.example .env
echo
echo "Done. Next: edit backend/.env with your real values (see the README), then run:"
echo "  source .venv/bin/activate && python -m pytest -q"