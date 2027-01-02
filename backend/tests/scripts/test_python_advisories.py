"""Check Python dependency audits and packaged Pillow exclusions."""

from pathlib import Path
import subprocess
import sys

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize("failing_lock", ["", "aarch64-apple-darwin", "x86_64-pc-windows-msvc"])
def test_desktop_audit_checks_both_locks_and_propagates_failure(failing_lock: str) -> None:
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["backend"]["steps"]
    command = next(step["run"] for step in steps if step["name"] == "Audit locked desktop Python dependencies")
    probe = """
    failing_lock=$1
    python() {
        [[ "$*" == "-m pip_audit --no-deps --disable-pip -r "* ]] || exit 2
        echo "$6"
        [[ "$6" != "scripts/release-requirements/$failing_lock.txt" ]]
    }
    """
    result = subprocess.run(
        ["bash", "-euc", probe + command, "audit", failing_lock],
        cwd=ROOT, capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == (1 if failing_lock else 0), result.stderr
    if not failing_lock:
        assert set(result.stdout.splitlines()) == {
            "scripts/release-requirements/aarch64-apple-darwin.txt",
            "scripts/release-requirements/x86_64-pc-windows-msvc.txt",
        }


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
