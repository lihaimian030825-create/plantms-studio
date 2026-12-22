#!/usr/bin/env python
"""Check whether SIRIUS web-backed validation is currently usable."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path


FAIL_PATTERNS = (
    "Not logged in",
    "No valid refresh token",
    "Not License information found",
    "TERMS ERROR",
    "Terms of Service",
    "Bad HTTP Response Code: 403",
    "Login ERROR",
)


def run(command: list[str], timeout: int = 90) -> dict:
    proc = subprocess.run(command, text=True, capture_output=True, timeout=timeout)
    text = f"{proc.stdout}\n{proc.stderr}"
    return {
        "command": command,
        "returncode": proc.returncode,
        "ok": proc.returncode == 0 and not any(pattern in text for pattern in FAIL_PATTERNS),
        "stdout": proc.stdout,
        "stderr_tail": proc.stderr[-3000:],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Check SIRIUS login, license, and terms status.")
    parser.add_argument("--sirius-exe", required=True, help="Path to sirius.exe")
    parser.add_argument("--out", help="Optional JSON output path")
    args = parser.parse_args()

    sirius = Path(args.sirius_exe)
    if not sirius.exists():
        result = {"usable": False, "reason": f"SIRIUS executable not found: {sirius}"}
    else:
        show = run([str(sirius), "login", "--show"])
        limits = run([str(sirius), "login", "--limits"])
        usable = show["ok"] and limits["ok"] and "Active License Info" in limits["stdout"]
        if usable:
            reason = "SIRIUS login/license/terms preflight passed."
        elif "Not logged in" in show["stdout"] or "No valid refresh token" in show["stderr_tail"]:
            reason = "SIRIUS is not logged in. Re-login in SIRIUS GUI or CLI before CSI/CANOPUS."
        elif "TERMS ERROR" in limits["stdout"] + limits["stderr_tail"] or "Terms of Service" in limits["stdout"] + limits["stderr_tail"]:
            reason = "SIRIUS terms/privacy policy not accepted."
        elif "Not License information found" in limits["stdout"]:
            reason = "No active SIRIUS license information found."
        else:
            reason = "SIRIUS preflight failed; inspect stdout/stderr."
        result = {"usable": usable, "reason": reason, "show": show, "limits": limits}

    text = json.dumps(result, ensure_ascii=True, indent=2)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0 if result.get("usable") else 2


if __name__ == "__main__":
    raise SystemExit(main())
