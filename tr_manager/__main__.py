"""Main entry point for `python -m tr_manager` and standalone PyInstaller builds."""

import sys

try:
    from .cli import main
except ImportError:
    from tr_manager.cli import main

if __name__ == "__main__":
    sys.exit(main())
