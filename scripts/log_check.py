"""Run one local verification command and keep its output for review."""

import argparse
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("purpose")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if not args.command:
        parser.error("Supply a command after its purpose")
    root = Path(__file__).resolve().parents[1]
    directory = root / "test-logs"
    directory.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = directory / f"{stamp}-{uuid4().hex[:8]}.log"
    print(path, flush=True)
    with path.open("x", encoding="utf-8") as log:
        print(f"UTC: {stamp}\nWorking directory: {root}\nPurpose: {args.purpose}", file=log)
        print(f"Command: {subprocess.list2cmdline(args.command)}\nOutput:", file=log, flush=True)
        try:
            result = subprocess.run(args.command, cwd=root, stdout=log, stderr=subprocess.STDOUT)
            status = result.returncode
        except OSError as exc:
            print(exc, file=log)
            status = 1
        print(f"\nExit code: {status}", file=log)
    return status


if __name__ == "__main__":
    sys.exit(main())
