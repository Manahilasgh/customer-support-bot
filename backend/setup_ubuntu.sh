#!/usr/bin/env bash
# One-time setup on Ubuntu 24.04 (Python 3.12). Run from anywhere:  bash backend/setup_ubuntu.sh
set -e
cd "$(dirname "$0")"
sudo apt-get update
sudo apt-get install -y python3.12-venv python3-pip git
python3 -m venv .venv
. .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
[ -f .env ] || cp .env.example .env
echo
echo "Done. Next: edit backend/.env with your real values (see the README), then run:"
echo "  source .venv/bin/activate && python -m pytest -q"
