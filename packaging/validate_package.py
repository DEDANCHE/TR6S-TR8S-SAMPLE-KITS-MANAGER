"""Validate platform-specific PyInstaller artifacts."""

from __future__ import annotations

import argparse
import os
import sys


def validate_linux(path: str) -> None:
    if not os.path.isfile(path):
        raise ValueError(f"Linux executable missing: {path}")
    size = os.path.getsize(path)
    if size < 1024 * 1024:
        raise ValueError(f"Linux executable is unexpectedly small: {size} bytes")
    with open(path, "rb") as handle:
        magic = handle.read(4)
    if magic != b"\x7fELF":
        raise ValueError("Linux executable does not contain a valid ELF header")


def validate_windows(path: str) -> None:
    if not os.path.isfile(path):
        raise ValueError(f"Windows executable missing: {path}")
    size = os.path.getsize(path)
    if size < 1024 * 1024:
        raise ValueError(f"Windows executable is unexpectedly small: {size} bytes")
    with open(path, "rb") as handle:
        magic = handle.read(2)
    if magic != b"MZ":
        raise ValueError("Windows executable does not contain a valid PE MZ header")


def validate_macos(path: str) -> None:
    if not os.path.isdir(path):
        raise ValueError(f"macOS application bundle missing: {path}")
    executable_dir = os.path.join(path, "Contents", "MacOS")
    if not os.path.isdir(executable_dir):
        raise ValueError(f"macOS application bundle has no Contents/MacOS directory: {path}")
    executables = [
        os.path.join(executable_dir, name)
        for name in os.listdir(executable_dir)
        if os.path.isfile(os.path.join(executable_dir, name))
    ]
    if not executables:
        raise ValueError(f"macOS application bundle has no executable: {path}")
    if os.path.getsize(executables[0]) < 1024:
        raise ValueError("macOS application executable is unexpectedly small")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate standalone package artifacts")
    parser.add_argument("platform", choices=["linux", "windows", "macos"])
    parser.add_argument("path")
    args = parser.parse_args(argv)

    try:
        if args.platform == "linux":
            validate_linux(args.path)
        elif args.platform == "windows":
            validate_windows(args.path)
        else:
            validate_macos(args.path)
    except ValueError as exc:
        print(f"Package validation failed: {exc}", file=sys.stderr)
        return 1

    print(f"Package validation passed: {args.platform} artifact {args.path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
