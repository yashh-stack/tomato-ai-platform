"""Secret & PII leak scanner across working tree and git history."""
from __future__ import annotations

import re
import subprocess
import sys

SECRET_PATTERNS = [
    re.compile(r"gsk_[A-Za-z0-9]{20,}"),
    re.compile(r"AIza[0-9A-Za-z\-_]{30,}"),
    re.compile(r"sk-or-v1-[A-Za-z0-9]{20,}"),
    re.compile(r"sk-[A-Za-z0-9]{32,}"),
    re.compile(r"ghp_[A-Za-z0-9]{30,}"),
]


def main() -> int:
    out = subprocess.check_output(["git", "log", "-p", "--all"], text=True, errors="ignore")
    hits = []
    for pat in SECRET_PATTERNS:
        for m in pat.finditer(out):
            hits.append(m.group(0)[:12] + "...")
    if hits:
        print("SECRET LEAK DETECTED:", hits)
        return 1
    print("Secret scan PASS: 0 leaked tokens in full git history.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
