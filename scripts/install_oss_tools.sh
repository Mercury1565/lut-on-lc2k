#!/usr/bin/env bash
# Install the open-source toolchain used when VCS/Verdi/DC are not available
# (i.e. anywhere off CAEN):
#   - OSS CAD Suite (pinned): Yosys, ABC, Verilator 5 (--timing), GTKWave, Icarus, ...
#   - Python venv (.venv/) with python-sat + numpy for the LUT-Lock tooling
#
# Usage:  scripts/install_oss_tools.sh [install_prefix]   (default: ~/tools)
# Then:   source env.sh
set -euo pipefail

OSS_TAG="2026-10-14"                      # pinned nightly; bump deliberately
# Pick the build for this host (Linux x86-64/arm64, macOS Apple Silicon/Intel)
case "$(uname -s)-$(uname -m)" in
    Linux-x86_64)   OSS_PLAT="linux-x64" ;;
    Linux-aarch64)  OSS_PLAT="linux-arm64" ;;
    Darwin-arm64)   OSS_PLAT="darwin-arm64" ;;
    Darwin-x86_64)  OSS_PLAT="darwin-x64" ;;
    *) echo "[oss] unsupported host $(uname -s)-$(uname -m)"; exit 1 ;;
esac
OSS_FILE="oss-cad-suite-${OSS_PLAT}-${OSS_TAG//-/}.tgz"
OSS_URL="https://github.com/YosysHQ/oss-cad-suite-build/releases/download/${OSS_TAG}/${OSS_FILE}"

PREFIX="${1:-$HOME/tools}"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

mkdir -p "$PREFIX"
if [ -x "$PREFIX/oss-cad-suite/bin/yosys" ]; then
    echo "[oss] already installed at $PREFIX/oss-cad-suite"
else
    echo "[oss] downloading $OSS_URL"
    curl -L --fail -o "$PREFIX/$OSS_FILE" "$OSS_URL"
    echo "[oss] extracting into $PREFIX"
    tar -xzf "$PREFIX/$OSS_FILE" -C "$PREFIX"
    rm -f "$PREFIX/$OSS_FILE"
    echo "$OSS_TAG" > "$PREFIX/oss-cad-suite/RELEASE_TAG"
fi

# Python venv for the locking / SAT-attack tools
# numpy 2.3 needs Python >= 3.11; macOS's /usr/bin/python3 is 3.9, so prefer a newer one.
if [ -z "${PYTHON:-}" ]; then
    for c in python3.13 python3.12 python3.11 python3; do
        if command -v "$c" >/dev/null && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
            PYTHON="$c"; break
        fi
    done
fi
PY="${PYTHON:?no Python >= 3.11 found; install one (e.g. brew install python@3.12) or set PYTHON=}"
if [ ! -x "$REPO/.venv/bin/python" ]; then
    echo "[py] creating $REPO/.venv"
    "$PY" -m venv "$REPO/.venv"
fi
"$REPO/.venv/bin/pip" install --quiet --upgrade pip
"$REPO/.venv/bin/pip" install --quiet -r "$REPO/scripts/requirements.txt"

echo "[done] now run:  source env.sh   (then: make tools)"
