#!/usr/bin/env bash
# ============================================================================
#  Roland TR-8S (.t8k) & TR-6S (.t6k) Sample & Kits Manager - Linux Builder
#  Builds:
#    - dist/TR6S-TR8S-Sample-Kits-Manager-Linux-x64 (Standalone Binary)
#    - dist/tr6s-tr8s-sample-kits-manager_0.2.0_amd64.deb (Debian/Ubuntu Installer)
# ============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PYTHON_BIN="${PYTHON_BIN:-python3}"

echo "============================================================================"
echo " Roland TR-8S (.t8k) & TR-6S (.t6k) Sample & Kits Manager - Linux Builder"
echo "============================================================================"

echo "[1/3] Generating multi-resolution icons..."
"$PYTHON_BIN" packaging/generate_icon.py

mkdir -p dist
LINUX_BIN="dist/TR6S-TR8S-Sample-Kits-Manager-Linux-x64"

echo "[2/3] Building standalone Linux executable..."
if ! "$PYTHON_BIN" -m PyInstaller --version >/dev/null 2>&1; then
    echo "      Error: PyInstaller is required to build the standalone executable." >&2
    echo "      Install build dependencies with: $PYTHON_BIN -m pip install '.[build]'" >&2
    exit 1
fi
"$PYTHON_BIN" -m PyInstaller --noconfirm packaging/tr_manager.spec

"$PYTHON_BIN" packaging/validate_package.py linux "$LINUX_BIN"

echo "[3/3] Building Debian / Ubuntu .deb installer package..."
if command -v dpkg-deb >/dev/null 2>&1 && [ -f "$LINUX_BIN" ]; then
    "$PYTHON_BIN" packaging/build_deb.py
fi

if [[ "${1:-}" == "--install" ]]; then
    bash packaging/install_linux_desktop.sh
fi

echo ""
echo "============================================================================"
echo " Linux Build Complete!"
echo " - Standalone Binary:  $SCRIPT_DIR/$LINUX_BIN"
echo " - Debian/Ubuntu .deb: $SCRIPT_DIR/dist/tr6s-tr8s-sample-kits-manager_${APP_VERSION:-0.2.0}_amd64.deb"
echo " - Desktop Installer:  bash packaging/install_linux_desktop.sh"
echo "============================================================================"
