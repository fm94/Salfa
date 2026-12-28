"""PyInstaller entry point for the standalone Salfa binary."""

import sys

from salfa.cli import main

if __name__ == "__main__":
    sys.exit(main())
