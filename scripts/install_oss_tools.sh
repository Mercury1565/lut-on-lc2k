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
OSS_FILE="oss-cad-suite-linux-x64-${OSS_TAG//-/}.tgz"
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
PY="${PYTHON:-python3}"
if [ ! -x "$REPO/.venv/bin/python" ]; then
    echo "[py] creating $REPO/.venv"
    "$PY" -m venv "$REPO/.venv"
fi
"$REPO/.venv/bin/pip" install --quiet --upgrade pip
"$REPO/.venv/bin/pip" install --quiet -r "$REPO/scripts/requirements.txt"

echo "[done] now run:  source env.sh   (then: make tools)"
