#!/usr/bin/env python3
"""Set package version fields for a release tag."""

from __future__ import annotations

import re
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: set_release_version.py vX.Y.Z", file=sys.stderr)
        return 2

    tag = sys.argv[1].strip()
    version = tag[1:] if tag.startswith("v") else tag
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?", version):
        print(f"Invalid release version/tag: {tag}", file=sys.stderr)
        return 2

    root = Path(__file__).resolve().parent.parent

    init_path = root / "tr_manager" / "__init__.py"
    init_text = init_path.read_text(encoding="utf-8")
    init_text = re.sub(
        r'os\.environ\.get\("TR_MANAGER_VERSION", "[^"]*"\)',
        f'os.environ.get("TR_MANAGER_VERSION", "{version}")',
        init_text,
        count=1,
    )
    init_path.write_text(init_text, encoding="utf-8")

    installer = root / "packaging" / "installer.iss"
    installer_text = installer.read_text(encoding="utf-8")
    installer_text = re.sub(
        r'#define MyAppVersion "[^"]*"',
        f'#define MyAppVersion "{version}"',
        installer_text,
        count=1,
    )
    installer.write_text(installer_text, encoding="utf-8")

    spec = root / "packaging" / "tr_manager.spec"
    spec_text = spec.read_text(encoding="utf-8")
    spec_text = re.sub(
        r'"0\.2\.0"',
        f'"{version}"',
        spec_text,
    )
    spec.write_text(spec_text, encoding="utf-8")

    version_info = root / "packaging" / "version_info.txt"
    version_text = version_info.read_text(encoding="utf-8")
    numeric = re.match(r"(\d+)\.(\d+)\.(\d+)", version)
    if numeric:
        major, minor, patch = numeric.groups()
        tuple_value = f"({major}, {minor}, {patch}, 0)"
        version_text = re.sub(r"filevers=\([^)]*\)", f"filevers={tuple_value}", version_text)
        version_text = re.sub(r"prodvers=\([^)]*\)", f"prodvers={tuple_value}", version_text)
        version_text = re.sub(
            r"StringStruct\('FileVersion', '[^']*'\)",
            f"StringStruct('FileVersion', '{major}.{minor}.{patch}.0')",
            version_text,
        )
        version_text = re.sub(
            r"StringStruct\('ProductVersion', '[^']*'\)",
            f"StringStruct('ProductVersion', '{major}.{minor}.{patch}.0')",
            version_text,
        )
    version_info.write_text(version_text, encoding="utf-8")

    print(version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
