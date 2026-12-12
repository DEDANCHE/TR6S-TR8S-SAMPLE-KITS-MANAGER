# -*- mode: python ; coding: utf-8 -*-
import os
import sys

block_cipher = None

SPEC_DIR = os.path.abspath(SPECPATH)
REPO_ROOT = os.path.dirname(SPEC_DIR)
ICON_ICO = os.path.join(REPO_ROOT, "tr_manager", "assets", "tr_manager.ico")
ICON_ICNS = os.path.join(REPO_ROOT, "tr_manager", "assets", "tr_manager.icns")
ICON_PNG = os.path.join(REPO_ROOT, "tr_manager", "assets", "tr_manager.png")
VERSION_FILE = os.path.join(SPEC_DIR, "version_info.txt") if sys.platform == "win32" else None

BUNDLED_FFMPEG = os.environ.get("TR_MANAGER_FFMPEG")
EXTRA_BINARIES = []
if BUNDLED_FFMPEG and os.path.isfile(BUNDLED_FFMPEG):
    EXTRA_BINARIES = [(BUNDLED_FFMPEG, ".")]

if sys.platform == "win32":
    EXE_NAME = "TR6S-TR8S-Sample-Kits-Manager-Windows-x64"
    PLATFORM_ICON = ICON_ICO
elif sys.platform == "darwin":
    EXE_NAME = "TR6S-TR8S-Sample-Kits-Manager-macOS"
    PLATFORM_ICON = ICON_ICNS
else:
    EXE_NAME = "TR6S-TR8S-Sample-Kits-Manager-Linux-x64"
    PLATFORM_ICON = None

a = Analysis(
    [os.path.join(REPO_ROOT, "tr_manager", "__main__.py")],
    pathex=[REPO_ROOT],
    binaries=EXTRA_BINARIES,
    datas=[
        (ICON_ICO, os.path.join("tr_manager", "assets")),
        (ICON_ICNS, os.path.join("tr_manager", "assets")),
        (ICON_PNG, os.path.join("tr_manager", "assets")),
    ],
    hiddenimports=[
        "tr_manager",
        "tr_manager.audio",
        "tr_manager.cli",
        "tr_manager.format_t8k_t6k",
        "tr_manager.gui_qt",
        "tr_manager.gui_app",
        "tr_manager.gui_kit",
        "tr_manager.gui_library",
        "tr_manager.gui_pad_view",
        "tr_manager.gui_pattern",
        "tr_manager.gui_pattern_controller",
        "tr_manager.gui_pattern_view",
        "tr_manager.gui_sample_editor",
        "tr_manager.gui_theme",
        "tr_manager.gui_usb",
        "tr_manager.gui_workstation",
        "tr_manager.gui_workstation_builder",
        "tr_manager.gui_workstation_view",
        "PySide6",
        "tr_manager.library",
        "tr_manager.app_state",
        "tr_manager.qt_components",
        "tr_manager.services",
        "tr_manager.services.kit_service",
        "tr_manager.services.library_service",
        "tr_manager.services.pattern_service",
        "tr_manager.services.settings_service",
        "tr_manager.services.usb_service",
        "tr_manager.usb_midi",
        "scipy.signal",
        "soundfile",
        "rtmidi",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name=EXE_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=sys.platform == "darwin",
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=PLATFORM_ICON if (PLATFORM_ICON and os.path.isfile(PLATFORM_ICON)) else None,
    version=VERSION_FILE if (VERSION_FILE and os.path.isfile(VERSION_FILE)) else None,
)

if sys.platform == "darwin":
    app = BUNDLE(
        exe,
        name="TR6S-TR8S-Sample-Kits-Manager.app",
        icon=ICON_ICNS if os.path.isfile(ICON_ICNS) else None,
        bundle_identifier="com.dedanche.tr-sample-manager",
        info_plist={
            "CFBundleName": "TR-8S & TR-6S Sample Manager",
            "CFBundleDisplayName": "Roland TR-8S & TR-6S Sample & Kits Manager",
            "CFBundleShortVersionString": "0.2.0",
            "CFBundleVersion": "0.2.0",
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
            "CFBundleDocumentTypes": [
                {
                    "CFBundleTypeName": "Roland TR-8S Sample Kit (.t8k)",
                    "CFBundleTypeExtensions": ["t8k", "T8K"],
                    "CFBundleTypeRole": "Editor",
                    "LSHandlerRank": "Owner",
                },
                {
                    "CFBundleTypeName": "Roland TR-6S Sample Kit (.t6k)",
                    "CFBundleTypeExtensions": ["t6k", "T6K"],
                    "CFBundleTypeRole": "Editor",
                    "LSHandlerRank": "Owner",
                },
            ],
        },
    )
