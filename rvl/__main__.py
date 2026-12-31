"""CLI / GUI entry point for RVL."""

from __future__ import annotations

import os
import sys

# Ensure C numeric locale before any C/libmpv calls
os.environ["LC_NUMERIC"] = "C"

from rvl.app import run_app


def main() -> int:
    return run_app()


if __name__ == "__main__":
    sys.exit(main())
