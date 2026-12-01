"""File-type-aware verifiers used by the verify tool.

Each verifier is a small async callable that takes a file path + timeout and
returns a ``VerifyOutcome``. The dispatch table maps file extensions to
verifiers; ``get_verifier_for(path)`` returns ``None`` for unsupported
extensions so the caller can record a ``skipped`` outcome.

Subprocess verifiers honour a per-call timeout. TypeScript and JSX use the
installed project compiler without emitting files or executing package scripts.
Python, JSON, TOML, YAML and CSV are parsed in-process, including in a frozen
sidecar. Plain documents use byte readback; their content identity is checked
by the verify tool and completion gate, without claiming syntax validation.
"""
from __future__ import annotations

import asyncio
import csv
import json
import shutil
import sys
import time
import traceback
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Awaitable, Callable, Literal, Optional

import yaml

from magi_plugin_sdk.subprocess import hidden_process_kwargs
from .bash_tool import _build_subprocess_env, _decode_process_output_with_encoding


VerifyStatus = Literal["pass", "fail", "skipped", "timeout"]


@dataclass(frozen=True)
class VerifyOutcome:
    path: str
    verifier: str
    status: VerifyStatus
    exit_code: int
    stdout: str
    stderr: str
    reason: Optional[str]
    duration_ms: int
    content_sha256: str | None = None
    project_path: str | None = None
    check_kind: str = "syntax"
    input_digest: str | None = None
    command: list[str] | None = None
    expected_state: str = "present"

    def to_dict(self) -> dict:
        return asdict(self)


VerifierFn = Callable[[Path, int], Awaitable[VerifyOutcome]]


async def _run_subprocess(
    label: str,
    argv: list[str],
    *,
    rel_path: str,
    timeout_s: int,
    cwd: Path | None = None,
    input_text: str | None = None,
) -> VerifyOutcome:
    start = time.monotonic()
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE if input_text is not None else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=_build_subprocess_env(),
            cwd=cwd,
            **hidden_process_kwargs(),
        )
    except FileNotFoundError:
        return VerifyOutcome(
            path=rel_path,
            verifier=label,
            status="skipped",
            exit_code=-1,
            stdout="",
            stderr="",
            reason=f"{argv[0]} not on PATH",
            duration_ms=int((time.monotonic() - start) * 1000),
        )

    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(input_text.encode() if input_text is not None else None),
            timeout=timeout_s,
        )
    except asyncio.CancelledError:
        if process.returncode is None:
            process.kill()
        await process.wait()
        raise
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        return VerifyOutcome(
            path=rel_path,
            verifier=label,
            status="timeout",
            exit_code=-1,
            stdout="",
            stderr="",
            reason=f"timeout after {timeout_s}s",
            duration_ms=int((time.monotonic() - start) * 1000),
        )

    out_text, _ = _decode_process_output_with_encoding(stdout) if stdout else ("", "utf-8")
    err_text, _ = _decode_process_output_with_encoding(stderr) if stderr else ("", "utf-8")
    code = process.returncode if process.returncode is not None else -1
    return VerifyOutcome(
        path=rel_path,
        verifier=label,
        status="pass" if code == 0 else "fail",
        exit_code=code,
        stdout=out_text,
        stderr=err_text,
        reason=None,
        duration_ms=int((time.monotonic() - start) * 1000),
        command=argv,
    )


async def _verify_python(path: Path, timeout_s: int) -> VerifyOutcome:
    return await asyncio.to_thread(_check_python, path, timeout_s)


def _check_python(path: Path, timeout_s: int) -> VerifyOutcome:
    """Compile without execution, subprocess assumptions, or bytecode writes."""
    _ = timeout_s
    start = time.monotonic()
    error = None
    try:
        compile(path.read_bytes(), str(path), "exec")
    except (SyntaxError, ValueError, OSError) as exc:
        error = "".join(traceback.format_exception_only(exc))
    return VerifyOutcome(
        path=str(path), verifier="python.compile", status="fail" if error else "pass",
        exit_code=1 if error else 0, stdout="", stderr=error or "", reason=None,
        duration_ms=int((time.monotonic() - start) * 1000),
    )


async def _verify_typescript(path: Path, timeout_s: int) -> VerifyOutcome:
    outcomes = await verify_typescript_projects([path], workspace_root=Path(path.anchor), timeout_s=timeout_s)
    return outcomes[0]


async def verify_typescript_projects(
    paths: list[Path], *, workspace_root: Path, timeout_s: int,
) -> list[VerifyOutcome]:
    """Check project-owned files once per project using local TypeScript."""
    from dataclasses import replace

    node = shutil.which("node", path=_build_subprocess_env().get("PATH"))
    if node is None:
        return [VerifyOutcome(
            path=str(path), verifier="(none)", status="skipped", exit_code=-1,
            stdout="", stderr="", reason="Node runtime is not installed", duration_ms=0,
        ) for path in paths]
    command = [node, str(Path(__file__).with_name("_typescript_check.cjs"))]
    batch = await _run_subprocess(
        "typescript-project", command, rel_path=str(workspace_root), timeout_s=timeout_s,
        cwd=workspace_root,
        input_text=json.dumps({"workspace": str(workspace_root), "paths": [str(path) for path in paths]}),
    )
    if batch.status != "pass":
        return [replace(batch, path=str(path), verifier="(none)",
                        status="timeout" if batch.status == "timeout" else "skipped",
                        reason=batch.reason or "Project checker could not complete") for path in paths]
    try:
        rows = json.loads(batch.stdout)["results"]
        if not isinstance(rows, list) or [row["path"] for row in rows] != [str(path) for path in paths]:
            raise ValueError("Project checker returned unexpected targets")
        return [VerifyOutcome(**row, command=command, duration_ms=batch.duration_ms) for row in rows]
    except (ValueError, TypeError, KeyError):
        return [replace(batch, path=str(path), verifier="(none)", status="skipped",
                        reason="Project checker returned an invalid result") for path in paths]


async def _verify_javascript(path: Path, timeout_s: int) -> VerifyOutcome:
    if shutil.which("node") is None:
        return VerifyOutcome(
            path=str(path),
            verifier="node --check",
            status="skipped",
            exit_code=-1,
            stdout="",
            stderr="",
            reason="node not on PATH",
            duration_ms=0,
        )
    return await _run_subprocess(
        "node --check",
        ["node", "--check", str(path)],
        rel_path=str(path),
        timeout_s=timeout_s,
    )


async def _verify_json(path: Path, timeout_s: int) -> VerifyOutcome:
    return await asyncio.to_thread(_check_json, path, timeout_s)


def _check_json(path: Path, timeout_s: int) -> VerifyOutcome:
    _ = timeout_s
    start = time.monotonic()
    try:
        json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return VerifyOutcome(
            path=str(path),
            verifier="json.loads",
            status="fail",
            exit_code=1,
            stdout="",
            stderr=str(exc),
            reason=None,
            duration_ms=int((time.monotonic() - start) * 1000),
        )
    return VerifyOutcome(
        path=str(path),
        verifier="json.loads",
        status="pass",
        exit_code=0,
        stdout="",
        stderr="",
        reason=None,
        duration_ms=int((time.monotonic() - start) * 1000),
    )


async def _verify_toml(path: Path, timeout_s: int) -> VerifyOutcome:
    return await asyncio.to_thread(_check_toml, path, timeout_s)


def _check_toml(path: Path, timeout_s: int) -> VerifyOutcome:
    _ = timeout_s
    start = time.monotonic()
    try:
        if sys.version_info >= (3, 11):
            import tomllib  # type: ignore[import-not-found]
            tomllib.loads(path.read_text(encoding="utf-8"))
        else:
            import tomli
            tomli.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return VerifyOutcome(
            path=str(path),
            verifier="tomllib.loads",
            status="fail",
            exit_code=1,
            stdout="",
            stderr=str(exc),
            reason=None,
            duration_ms=int((time.monotonic() - start) * 1000),
        )
    return VerifyOutcome(
        path=str(path),
        verifier="tomllib.loads",
        status="pass",
        exit_code=0,
        stdout="",
        stderr="",
        reason=None,
        duration_ms=int((time.monotonic() - start) * 1000),
    )


async def _verify_document(path: Path, timeout_s: int) -> VerifyOutcome:
    return await asyncio.to_thread(_check_document, path, timeout_s)


def _check_document(path: Path, timeout_s: int) -> VerifyOutcome:
    _ = timeout_s
    start = time.monotonic()
    suffix = path.suffix.lower()
    verifier = "text.readback"
    check_kind = "readback"
    error = None
    try:
        if suffix in {".yaml", ".yml"}:
            verifier, check_kind = "yaml.safe_load_all", "format"
            with path.open(encoding="utf-8-sig") as source:
                for _ in yaml.safe_load_all(source):
                    pass
        elif suffix in {".csv", ".tsv"}:
            verifier, check_kind = "csv.reader", "format"
            with path.open(encoding="utf-8-sig", newline="") as source:
                for _ in csv.reader(source, delimiter="\t" if suffix == ".tsv" else ",", strict=True):
                    pass
        else:
            with path.open("rb") as source:
                while source.read(1024 * 1024):
                    pass
    except (OSError, UnicodeError, yaml.YAMLError, csv.Error) as exc:
        error = str(exc)
    return VerifyOutcome(
        path=str(path), verifier=verifier, status="fail" if error is not None else "pass",
        exit_code=1 if error is not None else 0, stdout="", stderr=error or "",
        reason="File bytes read successfully; no syntax or semantic check." if check_kind == "readback" and error is None else None,
        duration_ms=int((time.monotonic() - start) * 1000), check_kind=check_kind,
    )


_DISPATCH: dict[str, VerifierFn] = {
    ".py": _verify_python,
    ".ts": _verify_typescript,
    ".tsx": _verify_typescript,
    ".js": _verify_javascript,
    ".jsx": _verify_typescript,
    ".mjs": _verify_javascript,
    ".cjs": _verify_javascript,
    ".json": _verify_json,
    ".toml": _verify_toml,
    ".yaml": _verify_document,
    ".yml": _verify_document,
    ".csv": _verify_document,
    ".tsv": _verify_document,
    ".md": _verify_document,
    ".markdown": _verify_document,
    ".txt": _verify_document,
    ".rst": _verify_document,
}


def get_verifier_for(path: Path) -> VerifierFn | None:
    if path.name.upper() in {"README", "LICENSE", "NOTICE", "CHANGELOG"}:
        return _verify_document
    return _DISPATCH.get(path.suffix.lower())


async def verify_file(path: Path, *, timeout_s: int) -> VerifyOutcome:
    if not await asyncio.to_thread(path.exists):
        return VerifyOutcome(
            path=str(path),
            verifier="(none)",
            status="skipped",
            exit_code=-1,
            stdout="",
            stderr="",
            reason="file does not exist",
            duration_ms=0,
        )
    fn = get_verifier_for(path)
    if fn is None:
        return VerifyOutcome(
            path=str(path),
            verifier="(none)",
            status="skipped",
            exit_code=-1,
            stdout="",
            stderr="",
            reason=f"no verifier for extension {path.suffix!r}",
            duration_ms=0,
        )
    return await fn(path, timeout_s)


__all__ = [
    "VerifyOutcome",
    "VerifyStatus",
    "VerifierFn",
    "get_verifier_for",
    "verify_file",
]
