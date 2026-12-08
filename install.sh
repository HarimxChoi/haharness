#!/usr/bin/env sh
# haharness installer wrapper (macOS, Linux, Git Bash). All arguments pass through to install.py.
set -e
cd "$(dirname "$0")"
PY=$(command -v python3 || command -v python)
exec "$PY" -B install.py "$@"
