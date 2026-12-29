"""Real commands for the service's platform shell."""

import itertools
import os
import shlex
import subprocess
import sys

import pytest


@pytest.fixture
def hook_command(tmp_path):
    sequence = itertools.count()

    def build(script: str) -> str:
        program = tmp_path / f"hook_{next(sequence)}.py"
        program.write_text(script, encoding="utf-8")
        argv = [sys.executable, str(program)]
        return subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)

    return build
