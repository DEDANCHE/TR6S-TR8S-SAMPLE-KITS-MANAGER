#!/usr/bin/env bash
# ============================================================================
#  Roland TR-8S (.t8k) & TR-6S (.t6k) Sample & Kits Manager - macOS Builder
#  Builds:
#    - dist/TR6S-TR8S-Sample-Kits-Manager.app (macOS Application Bundle)
#    - dist/TR6S-TR8S-Sample-Kits-Manager-macOS.dmg (Drag-to-Applications DMG)
# ============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PYTHON_BIN="${PYTHON_BIN:-python3}"

echo "============================================================================"
echo " Roland TR-8S (.t8k) & TR-6S (.t6k) Sample & Kits Manager - macOS Builder"
echo "============================================================================"

echo "[1/3] Generating multi-resolution macOS .icns and .png icons..."
"$PYTHON_BIN" packaging/generate_icon.py

mkdir -p dist

APP_BUNDLE="dist/TR6S-TR8S-Sample-Kits-Manager.app"
DMG_PATH="dist/TR6S-TR8S-Sample-Kits-Manager-macOS.dmg"

echo "[2/3] Building macOS .app bundle..."
if ! "$PYTHON_BIN" -m PyInstaller --version >/dev/null 2>&1; then
    echo "      Error: PyInstaller is required to build the standalone application." >&2
    echo "      Install build dependencies with: $PYTHON_BIN -m pip install '.[build]'" >&2
    exit 1
fi
"$PYTHON_BIN" -m PyInstaller --noconfirm packaging/tr_manager.spec

"$PYTHON_BIN" packaging/validate_package.py macos "$APP_BUNDLE"

echo "[3/3] Creating macOS Drag-and-Drop .dmg Disk Image..."
if command -v hdiutil >/dev/null 2>&1 && [ -d "$APP_BUNDLE" ]; then
    DMG_STAGE="build/dmg_stage"
    rm -rf "$DMG_STAGE" "$DMG_PATH"
    mkdir -p "$DMG_STAGE"
    cp -R "$APP_BUNDLE" "$DMG_STAGE/"
    ln -s /Applications "$DMG_STAGE/Applications"
    hdiutil create \
        -volname "Roland TR-8S & TR-6S Sample Manager" \
        -srcfolder "$DMG_STAGE" \
        -ov -format UDZO \
        "$DMG_PATH"
    rm -rf "$DMG_STAGE"
fi

if [[ "${1:-}" == "--install" ]]; then
    TARGET_APPS="/Applications"
    if [ ! -w "$TARGET_APPS" ]; then
        TARGET_APPS="$HOME/Applications"
        mkdir -p "$TARGET_APPS"
    fi
    echo "Installing $APP_BUNDLE to $TARGET_APPS..."
    rm -rf "$TARGET_APPS/TR6S-TR8S-Sample-Kits-Manager.app"
    cp -R "$APP_BUNDLE" "$TARGET_APPS/"
    LSREGISTER="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
    if [ -x "$LSREGISTER" ]; then
        "$LSREGISTER" -f "$TARGET_APPS/TR6S-TR8S-Sample-Kits-Manager.app" || true
    fi
    echo "Installed to $TARGET_APPS/TR6S-TR8S-Sample-Kits-Manager.app"
fi

echo ""
echo "============================================================================"
echo " macOS Build Complete!"
echo " - Application Bundle: $SCRIPT_DIR/$APP_BUNDLE"
echo " - Disk Image (.dmg):  $SCRIPT_DIR/$DMG_PATH"
echo "============================================================================"
