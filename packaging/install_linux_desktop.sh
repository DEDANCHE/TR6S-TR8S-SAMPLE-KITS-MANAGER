#!/usr/bin/env bash
# ============================================================================
#  Universal Linux User-Space Desktop & File Association Installer
#  Works on Ubuntu, Debian, Fedora, Arch, Mint, openSUSE without root/sudo
# ============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

BIN_DIR="$HOME/.local/bin"
APPS_DIR="$HOME/.local/share/applications"
ICON_DIR="$HOME/.local/share/icons/hicolor/256x256/apps"
MIME_DIR="$HOME/.local/share/mime/packages"

mkdir -p "$BIN_DIR" "$APPS_DIR" "$ICON_DIR" "$MIME_DIR"

if [ -f "$REPO_ROOT/dist/TR6S-TR8S-Sample-Kits-Manager-Linux-x64" ]; then
    cp "$REPO_ROOT/dist/TR6S-TR8S-Sample-Kits-Manager-Linux-x64" "$BIN_DIR/tr-sample-manager"
    chmod +x "$BIN_DIR/tr-sample-manager"
else
    cat > "$BIN_DIR/tr-sample-manager" << EOF
#!/usr/bin/env bash
export PYTHONPATH="$REPO_ROOT:\${PYTHONPATH:-}"
exec python3 -m tr_manager "\$@"
EOF
    chmod +x "$BIN_DIR/tr-sample-manager"
fi

cp "$REPO_ROOT/tr_manager/assets/tr_manager.png" "$ICON_DIR/tr-sample-manager.png"
cp "$SCRIPT_DIR/tr-sample-manager-mime.xml" "$MIME_DIR/tr-sample-manager.xml"

sed "s|^Exec=tr-sample-manager|Exec=$BIN_DIR/tr-sample-manager|" \
    "$SCRIPT_DIR/tr-sample-manager.desktop" > "$APPS_DIR/tr-sample-manager.desktop"
chmod +x "$APPS_DIR/tr-sample-manager.desktop"

if command -v update-mime-database >/dev/null 2>&1; then
    update-mime-database "$HOME/.local/share/mime" >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
fi
if command -v xdg-mime >/dev/null 2>&1; then
    xdg-mime default tr-sample-manager.desktop application/x-roland-t8k >/dev/null 2>&1 || true
    xdg-mime default tr-sample-manager.desktop application/x-roland-t6k >/dev/null 2>&1 || true
fi

echo "Installed Roland TR-8S & TR-6S Sample & Kits Manager to:"
echo "  - Binary:       $BIN_DIR/tr-sample-manager"
echo "  - Desktop Menu: $APPS_DIR/tr-sample-manager.desktop"
echo "  - Icon:         $ICON_DIR/tr-sample-manager.png"
echo "  - MIME Types:   .t8k and .t6k associated in file manager"
