#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v pyside6-lupdate >/dev/null 2>&1; then
    echo "ERROR: pyside6-lupdate not found. Install: pip install -e '.[qt]'" >&2
    exit 1
fi

pyside6-lupdate translations/dcp.pro

echo "Updated .ts files in translations/. Open with Qt Linguist:"
echo "  pyside6-linguist translations/dcp_en.ts"
echo "Then run scripts/lrelease.sh to compile .qm files."
