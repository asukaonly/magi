"""Run pip-audit and check the single excluded native module in the release builds."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def only_excluded_image_math(report: dict) -> bool:
    """Require the exact unfixed finding and reject any additional advisory."""
    findings = [
        (package["name"], package["version"], issue["id"], issue["fix_versions"])
        for package in report["dependencies"]
        if package.get("skip_reason") != "distribution marked as editable"
        for issue in package["vulns"]
    ]
    for name, version, advisory, fixes in findings:
        print(f"{name} {version}: {advisory}, fixes: {fixes}", file=sys.stderr)
    return findings == [("pillow", "13.0.0", "CVE-2026-137940", [])]


def main() -> int:
    result = subprocess.run(
        [sys.executable, "-m", "pip_audit", "--local", "--skip-editable", "--format=json"],
        cwd=ROOT, stdout=subprocess.PIPE, text=True,
    )
    if result.returncode != 1:
        return result.returncode
    if not only_excluded_image_math(json.loads(result.stdout)):
        return 1

    # PyInstaller excludes the two modules and both installed bundle checks reject the binary.
    usage = subprocess.run(
        ["git", "grep", "-nE", "ImageMath|_imagingmath", "--", "backend/src", "chat-storage/src",
         "sdk/src", "plugins", ":(exclude)backend/src/magi/utils/sidecar_build.py"],
        cwd=ROOT,
    )
    if usage.returncode != 1:
        sys.exit("Could not verify absence of Pillow image arithmetic from application code")
    print("::warning::CVE-2026-137940 affects excluded Pillow image arithmetic. Remove this check on upgrade.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
