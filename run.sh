#!/usr/bin/env bash
# Start Xcution. First run creates a virtual environment and installs dependencies.
set -e
cd "$(dirname "$0")"

# remove a half-created environment left by an earlier failed run
if [ -d .venv ] && [ ! -x .venv/bin/pip ]; then
  rm -rf .venv
fi

if [ ! -d .venv ]; then
  if ! python3 -m venv .venv 2>/dev/null; then
    rm -rf .venv
    PYVER=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
    echo
    echo "  Python's venv module is missing. Install it with:"
    echo
    echo "    sudo apt install python${PYVER}-venv"
    echo
    echo "  then run ./run.sh again."
    exit 1
  fi
  echo "Installing dependencies (first run only)..."
  .venv/bin/pip install -q -r requirements.txt
fi

exec .venv/bin/python -m xcution
