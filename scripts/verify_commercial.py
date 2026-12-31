#!/usr/bin/env python3
"""Deterministic commercial-readiness verifier (zero external dependencies)."""

import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_PATTERNS = [
    (r"\binnerHTML\b", "unsafe DOM innerHTML"),
    (r"\bouterHTML\b", "unsafe DOM outerHTML"),
    (r"\bdocument\.write\b", "unsafe document.write"),
    (r"\beval\(", "unsafe eval()"),
    (r"0\.0\.0\.0", "non-loopback bind address"),
    (r"shell\s*=\s*True", "shell=True subprocess"),
]


def check_static_security():
    failures = []
    for folder in ("src", "static"):
        for path in sorted((ROOT / folder).rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8")
            for pattern, reason in FORBIDDEN_PATTERNS:
                if re.search(pattern, text):
                    failures.append(f"{path.relative_to(ROOT)}: {reason}")
    return failures


def check_hidden_css():
    html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    if "[hidden]" not in html:
        return ["static/index.html: missing explicit [hidden] CSS rule"]
    return []


def main() -> int:
    t0 = time.perf_counter()
    issues = check_static_security() + check_hidden_css()
    if issues:
        print("STATIC_CHECKS_FAILED:")
        for item in issues:
            print(f"  - {item}")
        return 1

    proc = subprocess.run(
        [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-q"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    if proc.returncode != 0:
        print(proc.stdout)
        print(proc.stderr, file=sys.stderr)
        return proc.returncode

    summary = [line for line in proc.stderr.splitlines() if line.startswith("Ran ") or line == "OK"]
    print(f"VERIFY_COMMERCIAL_OK ({elapsed_ms} ms): {' | '.join(summary)} | static_security=0_issues")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
