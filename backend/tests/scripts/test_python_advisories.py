"""Ensure only the excluded Pillow binary can qualify for the release audit exception."""

from pathlib import Path
import runpy
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[3]
audit = runpy.run_path(str(ROOT / "scripts/check-python-advisories.py"))


@pytest.mark.parametrize("change", ["none", "new_version", "fixed", "other_package", "other_id", "additional"])
def test_python_audit_requires_only_the_exact_unfixed_finding(change: str) -> None:
    issue = {"id": "CVE-2026-137940", "fix_versions": []}
    package = {"name": "pillow", "version": "13.0.0", "vulns": [issue]}
    packages = [package, {"name": "magi", "skip_reason": "distribution marked as editable"}]
    if change == "new_version":
        package["version"] = "13.0.1"
    elif change == "fixed":
        issue["fix_versions"] = ["13.0.1"]
    elif change == "other_package":
        package["name"] = "other"
    elif change == "other_id":
        issue["id"] = "CVE-OTHER"
    elif change == "additional":
        packages.append({"name": "other", "version": "1", "vulns": [{"id": "OTHER", "fix_versions": []}]})
    assert audit["only_excluded_image_math"]({"dependencies": packages}) is (change == "none")


@pytest.mark.parametrize("extension", ["cpython-313-darwin.so", "cp313-win_amd64.pyd"])
def test_bundle_probe_rejects_native_pillow_arithmetic(tmp_path: Path, extension: str) -> None:
    package = tmp_path / "sidecar-dist" / "_internal" / "PIL"
    package.mkdir(parents=True)
    (package / f"_imagingmath.{extension}").touch()
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/smoke-service-bundle.py"), "--bundle", str(tmp_path)],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode != 0
    assert "Unexpected Pillow image arithmetic module" in result.stderr
