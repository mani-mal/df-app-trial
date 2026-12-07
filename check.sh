#!/usr/bin/env bash
# The project's checks: a fresh virtual environment, the pinned requirements, then the tests.
# DevFoundry runs this as the validation of every task.
set -euo pipefail
cd "$(dirname "$0")"
venv="${TMPDIR:-/tmp}/reading-list-venv"
rm -rf "$venv"
python3 -m venv "$venv"
"$venv/bin/python" -m pip install --quiet --disable-pip-version-check -r requirements.txt
set +e
"$venv/bin/python" -m pytest -q
code=$?
set -e
if [ "$code" -eq 5 ]; then
  echo "no tests yet"
  exit 0
fi
exit "$code"
