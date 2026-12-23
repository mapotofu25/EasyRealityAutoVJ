#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
arch=${1:-$(uname -m)}
case "$arch" in
  arm64|x86_64) ;;
  *) echo "Choose arm64 or x86_64"; exit 2;;
esac
python=${PYTHON312:-python3.12}
venv="$PWD/.venv-$arch"
/usr/bin/arch "-$arch" "$python" -m venv "$venv"
runpy=(/usr/bin/arch "-$arch" "$venv/bin/python")
"${runpy[@]}" -c 'import sys,platform; assert platform.machine()==sys.argv[1] and sys.version_info[:2]==(3,12)' "$arch"
"${runpy[@]}" -m pip install --only-binary=:all: -r macos/requirements.txt
"${runpy[@]}" -B macos/build.py
