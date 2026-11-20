# Source me:  source env.sh
#
# Sets up the tool environment for this project. Works in two modes:
#   * CAEN (or anywhere VCS/Verdi/DC are on PATH): proprietary tools are used.
#   * Elsewhere: the open-source toolchain from scripts/install_oss_tools.sh
#     (OSS CAD Suite: Verilator 5, Yosys + yosys-slang, GTKWave) is put on PATH.
# The Makefile auto-detects which is available; (the Makefile uses only the open-source tools).

_LC2K_REPO="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
_OSS_PREFIX="${OSS_CAD_SUITE:-$HOME/tools/oss-cad-suite}"

# On CAEN, try to load the Synopsys modules if the module system exists.
if ! command -v vcs >/dev/null 2>&1 && command -v module >/dev/null 2>&1; then
    module load vcs verdi synopsys-synth >/dev/null 2>&1 || true
fi

# Open-source fallback: put OSS CAD Suite on PATH (only its bin/, not its
# full environment script, so the system python/gcc stay untouched).
if [ -d "$_OSS_PREFIX/bin" ]; then
    case ":$PATH:" in
        *":$_OSS_PREFIX/bin:"*) ;;
        *) export PATH="$_OSS_PREFIX/bin:$PATH" ;;
    esac
    # A stale VERILATOR_ROOT (e.g. from ~/.bashrc) breaks the bundled Verilator.
    unset VERILATOR_ROOT
fi

# Python venv for the LUT-Lock tooling (lutlock, SAT attack)
if [ -f "$_LC2K_REPO/.venv/bin/activate" ] && [ -z "${VIRTUAL_ENV:-}" ]; then
    . "$_LC2K_REPO/.venv/bin/activate"
fi

echo "lc2k env: sim=$(command -v vcs >/dev/null 2>&1 && echo vcs || echo verilator)" \
     "synth=$(command -v dc_shell-t >/dev/null 2>&1 && echo dc || echo yosys)" \
     "wave=$(command -v verdi >/dev/null 2>&1 && echo verdi || echo gtkwave)"
unset _LC2K_REPO _OSS_PREFIX
