#!/usr/bin/env python3
"""Format the C or C++ file reported by Cursor's afterFileEdit hook."""

import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
EXTENSIONS = {".c", ".h", ".cc", ".hh", ".cpp", ".hpp", ".cxx", ".hxx", ".c++", ".h++"}


def main():
    file_path = json.load(sys.stdin).get("file_path")
    if not file_path:
        return 0

    path = (ROOT / file_path).resolve()
    if path.suffix.lower() not in EXTENSIONS or not path.is_relative_to(ROOT) or not path.is_file():
        return 0

    try:
        return subprocess.run(["clang-format", "--style=gnu", "-i", str(path)]).returncode
    except OSError as error:
        print(f"clang-format hook: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
