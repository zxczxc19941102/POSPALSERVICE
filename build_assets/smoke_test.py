"""Fail-closed entry point for isolated, offline executable smoke checks."""
from __future__ import annotations

import argparse
import json
import sys
from typing import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    """Run only the isolated smoke path; ordinary foreground mode is disabled."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", help="Path to the built executable")
    parser.add_argument("--silent", action="store_true",
                        help="Required: run on a verified noninteractive station")
    args = parser.parse_args(argv)
    if not args.silent:
        print(json.dumps({
            "RESULT": "BLOCKED",
            "reason": "Foreground smoke testing is disabled; pass --silent to use isolation.",
        }, ensure_ascii=False))
        return 2

    try:
        from silent_smoke import run_silent
        report = run_silent(args.executable)
    except (OSError, RuntimeError, ValueError, TimeoutError) as exc:
        report = {"RESULT": "BLOCKED", "reason": str(exc)}
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report.get("RESULT") == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
