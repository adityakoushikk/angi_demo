#!/bin/sh
set -eu
root=$(cd "$(dirname "$0")" && pwd)
PYTHONPATH="$root" exec "$root/.venv/bin/python" -m app.post "$@"
