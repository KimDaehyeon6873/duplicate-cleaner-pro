#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../translations"

if ! command -v pyside6-lrelease >/dev/null 2>&1; then
    echo "ERROR: pyside6-lrelease not found. Install: pip install -e '.[qt]'" >&2
    exit 1
fi

for ts in dcp_*.ts; do
    pyside6-lrelease "$ts" -qm "${ts%.ts}.qm"
    echo "compiled: $ts -> ${ts%.ts}.qm"
done
