#!/usr/bin/env python3
"""Enforce a line-coverage floor from a coverage.py XML report."""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="coverage.py XML report")
    parser.add_argument("--minimum", type=float, default=80.0)
    args = parser.parse_args()

    if not 0 <= args.minimum <= 100:
        parser.error("--minimum must be between 0 and 100")
    try:
        root = ET.parse(args.report).getroot()
        line_rate = float(root.attrib["line-rate"])
    except (ET.ParseError, OSError, KeyError, ValueError) as exc:
        print(f"Unable to read line coverage from {args.report}: {exc}", file=sys.stderr)
        return 2

    percent = line_rate * 100
    print(f"Line coverage: {percent:.2f}% (minimum {args.minimum:.2f}%)")
    if percent + 1e-9 < args.minimum:
        print(f"Line coverage is below the required {args.minimum:.2f}%", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
