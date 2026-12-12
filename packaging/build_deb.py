"""Build a Debian/Ubuntu .deb package for Roland TR-8S & TR-6S Sample & Kits Manager."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys


def make_executable(path: str) -> None:
    st = os.stat(path)
    os.chmod(path, st.st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def main() -> int:
    packaging_dir = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(packaging_dir)
    dist_dir = os.path.join(repo_root, "dist")
    build_dir = os.path.join(repo_root, "build", "deb_pkg")

    bin_src = os.path.join(dist_dir, "TR6S-TR8S-Sample-Kits-Manager-Linux-x64")
    if not os.path.isfile(bin_src):
        print(f"Error: Standalone Linux binary not found at {bin_src}", file=sys.stderr)
        return 1

    if os.path.exists(build_dir):
        shutil.rmtree(build_dir)

    debian_dir = os.path.join(build_dir, "DEBIAN")
    usr_bin = os.path.join(build_dir, "usr", "bin")
    usr_apps = os.path.join(build_dir, "usr", "share", "applications")
    usr_icons = os.path.join(build_dir, "usr", "share", "icons", "hicolor", "256x256", "apps")
    usr_mime = os.path.join(build_dir, "usr", "share", "mime", "packages")

    for d in (debian_dir, usr_bin, usr_apps, usr_icons, usr_mime):
        os.makedirs(d, exist_ok=True)
    for root_d, subdirs, _ in os.walk(build_dir):
        os.chmod(root_d, 0o755)
        for sd in subdirs:
            os.chmod(os.path.join(root_d, sd), 0o755)

    # Copy executable
    bin_dst = os.path.join(usr_bin, "tr-sample-manager")
    shutil.copy2(bin_src, bin_dst)
    make_executable(bin_dst)

    # Copy desktop entry, icon, and MIME definition
    shutil.copy2(
        os.path.join(packaging_dir, "tr-sample-manager.desktop"),
        os.path.join(usr_apps, "tr-sample-manager.desktop"),
    )
    shutil.copy2(
        os.path.join(repo_root, "tr_manager", "assets", "tr_manager.png"),
        os.path.join(usr_icons, "tr-sample-manager.png"),
    )
    shutil.copy2(
        os.path.join(packaging_dir, "tr-sample-manager-mime.xml"),
        os.path.join(usr_mime, "tr-sample-manager.xml"),
    )

    sys.path.insert(0, repo_root)
    try:
        from tr_manager import __version__ as app_version
    except Exception:
        app_version = "0.2.0"

    installed_kb = max(1, os.path.getsize(bin_dst) // 1024)
    control_content = f"""Package: tr6s-tr8s-sample-kits-manager
Version: {app_version}
Section: sound
Priority: optional
Architecture: amd64
Installed-Size: {installed_kb}
Depends: ffmpeg
Maintainer: DEDANCHE <https://github.com/DEDANCHE/TR6S-TR8S-SAMPLE-KITS-MANAGER>
Description: Roland TR-8S (.t8k) and TR-6S (.t6k) Sample & Kits Manager
 Cross-platform desktop application and CLI toolkit to create, inspect, edit,
 convert, and transfer sample kits (.t8k and .t6k) for the Roland TR-8S and
 Roland TR-6S Rhythm Performers via SD Card and USB MIDI SysEx.
"""
    with open(os.path.join(debian_dir, "control"), "w", encoding="utf-8", newline="\n") as f:
        f.write(control_content)

    postinst_content = """#!/bin/sh
set -e
if command -v update-mime-database >/dev/null 2>&1; then
    update-mime-database /usr/share/mime >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
exit 0
"""
    postinst_path = os.path.join(debian_dir, "postinst")
    with open(postinst_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(postinst_content)
    make_executable(postinst_path)

    postrm_path = os.path.join(debian_dir, "postrm")
    postrm_content = """#!/bin/sh
set -e
if command -v update-mime-database >/dev/null 2>&1; then
    update-mime-database /usr/share/mime >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
fi
exit 0
"""
    with open(postrm_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(postrm_content)
    make_executable(postrm_path)

    deb_out = os.path.join(dist_dir, f"tr6s-tr8s-sample-kits-manager_{app_version}_amd64.deb")
    cmd = ["dpkg-deb", "--build", "--root-owner-group", build_dir, deb_out]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print("dpkg-deb failed:", res.stderr, file=sys.stderr)
        return res.returncode

    print(f"Built Debian/Ubuntu package: {deb_out} ({os.path.getsize(deb_out):,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
