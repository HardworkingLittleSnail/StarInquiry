#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"
if [ ! -x .venv312/bin/python ]; then python3.12 -m venv .venv312; fi
.venv312/bin/python -c 'import sys,struct; assert sys.version_info[:2]==(3,12) and struct.calcsize("P")==8, "Python 3.12 x64 required"'
.venv312/bin/python scripts/install_dependencies.py core
exec .venv312/bin/python scripts/launch.py
