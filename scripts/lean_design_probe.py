"""Compatibility wrapper for the original contributor probe."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vqs.design import _bytes, run_design


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repair", action="store_true")
    args = parser.parse_args()
    result = run_design(args.report, args.out, propose=not args.repair)
    print(_bytes(result).decode("utf-8"))
    return 0 if result["verdict"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
