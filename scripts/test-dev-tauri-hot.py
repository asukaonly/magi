"""Exercise desktop launch arguments without opening a WebView or a live center."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().with_name("dev-tauri-hot.sh")
CONFIG = SCRIPT.parent.parent / "frontend/src-tauri/tauri.conf.json"


class DesktopLauncher(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="magi-launcher-")
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        npm = self.home / "npm"
        npm.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "print(json.dumps([sys.argv[1:], os.environ['MAGI_HOME'], "
            "'MAGI_SECRET_EXAMPLE' in os.environ, 'OPENAI_API_KEY' in os.environ]))\n"
        )
        npm.chmod(0o755)
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "PATH": f"{self.home}:{os.environ['PATH']}",
            "MAGI_HOME": str(self.home / "existing center"),
            "MAGI_SECRET_EXAMPLE": "fixture",
            "OPENAI_API_KEY": "fixture",
        }

    def launch(self, *flags: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(SCRIPT), *flags], env=self.env, capture_output=True, text=True
        )

    def test_normal_launch_preserves_center_and_rejects_misspelled_flags(self) -> None:
        result = self.launch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout),
            [["run", "tauri:dev"], self.env["MAGI_HOME"], True, True],
        )
        self.assertEqual(self.launch("--fres").returncode, 2)

    def test_each_fresh_launch_is_independent(self) -> None:
        base = json.loads(CONFIG.read_text())
        identifiers = {base["identifier"]}
        homes = {self.env["MAGI_HOME"]}
        for _ in range(2):
            result = self.launch("--fresh")
            self.assertEqual(result.returncode, 0, result.stderr)
            argv, home, secret, key = json.loads(result.stdout)
            self.assertNotIn(home, homes)
            self.assertTrue(Path(home).name.startswith("magi-fresh."))
            self.addCleanup(Path(home).rmdir)
            homes.add(home)
            self.assertEqual(Path(home).stat().st_mode & 0o777, 0o700)
            self.assertFalse(secret or key)
            self.assertEqual(argv[:-1], ["run", "tauri:dev", "--", "--config"])
            overlay = json.loads(argv[-1])
            self.assertNotIn(overlay["identifier"], identifiers)
            identifiers.add(overlay["identifier"])
            self.assertNotEqual(overlay["productName"], base["productName"])
            self.assertEqual(
                overlay["app"]["windows"],
                [dict(window, incognito=True) for window in base["app"]["windows"]],
            )
            self.assertIn(home, result.stderr)
            self.assertIn(overlay["identifier"], result.stderr)
        self.assertFalse(Path(self.env["MAGI_HOME"]).exists())


if __name__ == "__main__":
    unittest.main()
