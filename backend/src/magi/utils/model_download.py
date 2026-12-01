"""Bounded, resumable model transfers with byte-based progress and verification."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shutil
import time
from collections import deque
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from itertools import pairwise
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Literal, ParamSpec, TypeVar

import httpx
from pydantic import BaseModel, Field

Phase = Literal["connecting", "downloading", "retrying", "verifying", "completed", "cancelled", "failed"]


class DownloadProgress(BaseModel):
    phase: Phase = "connecting"
    downloaded_bytes: int = Field(default=0, ge=0)
    total_bytes: int | None = Field(default=None, ge=0)
    speed_bps: float = Field(default=0, ge=0)
    eta_seconds: float | None = Field(default=None, ge=0)
    files_completed: int = Field(default=0, ge=0)
    total_files: int = Field(default=0, ge=0)


ModelDownloadState = Literal["downloading", "completed", "failed", "cancelled", "not_found"]


class ModelDownloadStatus(BaseModel):
    model_id: str
    status: ModelDownloadState
    download: DownloadProgress | None = None
    error: str | None = None


def live_download_state(
    progress: DownloadProgress | None, *, finished: bool, error: str | None,
) -> ModelDownloadState:
    """Resolve the public state from the latest event-loop-owned transfer snapshot."""
    if error:
        return "failed"
    if progress is not None and progress.phase == "cancelled":
        return "cancelled"
    return "completed" if finished else "downloading"


@dataclass(frozen=True)
class DownloadFile:
    path: str
    url: str
    size: int
    digest: str
    algorithm: Literal["sha256", "git-sha1"] = "sha256"


class DownloadTracker:
    """Keep transfer rate separate from bytes recovered from a previous attempt."""

    def __init__(self) -> None:
        self.phase: Phase = "connecting"
        self.total: int | None = None
        self.counts: dict[str, int] = {}
        self.phases: dict[str, Phase] = {}
        self.transferred = 0
        self.samples: deque[tuple[float, int]] = deque([(time.monotonic(), 0)])
        self.last_byte = 0.0

    def received(self, name: str, count: int) -> None:
        self.counts[name] += count
        self.transferred += count
        self.last_byte = time.monotonic()
        if self.last_byte - self.samples[-1][0] >= 0.25:
            self.samples.append((self.last_byte, self.transferred))
        while len(self.samples) > 2 and self.samples[1][0] < self.last_byte - 5:
            self.samples.popleft()

    def snapshot(self) -> DownloadProgress:
        now = time.monotonic()
        phase = self.phase
        if phase not in {"completed", "failed", "cancelled"}:
            active_phases: tuple[Phase, ...] = ("downloading", "retrying", "verifying", "connecting")
            phase = next((p for p in active_phases if p in self.phases.values()), phase)
        speed = 0.0
        elapsed = now - self.samples[0][0]
        if phase == "downloading" and now - self.last_byte < 3 and elapsed >= 1:
            speed = (self.transferred - self.samples[0][1]) / elapsed
        # Avoid unstable estimates at startup or while the connection is stalled.
        rates = [(b[1] - a[1]) / (b[0] - a[0]) for a, b in pairwise(self.samples)]
        stable = len(rates) >= 4 and min(rates) > 0 and max(rates) < min(rates) * 3
        received = sum(self.counts.values())
        eta = max(0, self.total - received) / speed if self.total and speed and stable else None
        return DownloadProgress(
            phase=phase, downloaded_bytes=received, total_bytes=self.total,
            speed_bps=speed, eta_seconds=eta,
            files_completed=sum(p == "completed" for p in self.phases.values()),
            total_files=len(self.phases),
        )


def safe_path(root: Path, name: str) -> Path:
    relative = PurePosixPath(name)
    if relative.is_absolute() or not relative.parts or ".." in relative.parts or "\\" in name:
        raise ValueError("unsafe_model_path")
    path = root / name
    for parent in (path, *path.parents):
        if parent.is_symlink():
            raise ValueError("unsafe_model_path")
        if parent == root:
            break
    return path


def verified(path: Path, item: DownloadFile) -> bool:
    if path.is_symlink() or not path.is_file() or path.stat().st_size != item.size:
        return False
    digest = hashlib.sha256() if item.algorithm == "sha256" else hashlib.sha1()
    if item.algorithm == "git-sha1":
        digest.update(f"blob {item.size}\0".encode())
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest() == item.digest


def _prepare_file(staging: Path, item: DownloadFile) -> tuple[Path, Path, bool]:
    path = safe_path(staging, item.path)
    partial = safe_path(staging, item.path + ".magi-part")
    path.parent.mkdir(parents=True, exist_ok=True)
    complete = verified(path, item)
    if not complete:
        path.unlink(missing_ok=True)
    return path, partial, complete


def _partial_size(partial: Path, expected: int) -> int | None:
    try:
        size = partial.stat().st_size
    except FileNotFoundError:
        return None
    if size > expected:
        partial.unlink()
        return None
    return size


def _finish_file(partial: Path, path: Path, item: DownloadFile) -> bool:
    if partial.stat().st_size < item.size:
        raise httpx.ReadError("Model transfer ended before all bytes arrived")
    if not verified(partial, item):
        partial.unlink(missing_ok=True)
        return False
    partial.replace(path)
    return True


async def _write_response(
    response: httpx.Response, partial: Path, offset: int, item: DownloadFile, tracker: DownloadTracker,
) -> None:
    loop = asyncio.get_running_loop()
    handles = ExitStack()

    def open_partial() -> BinaryIO:
        # Register cleanup before returning in case cancellation races the open.
        return handles.enter_context(partial.open("ab" if offset else "wb"))

    def write_chunk(chunk: bytes) -> None:
        count = output.write(chunk)
        loop.call_soon_threadsafe(tracker.received, item.path, count)

    try:
        output = await run_download_mutation(open_partial)
        position = offset
        async for chunk in response.aiter_bytes():
            position += len(chunk)
            if position > item.size:
                raise ValueError("model_checksum_failed")
            await run_download_mutation(write_chunk, chunk)
    finally:
        await run_download_mutation(handles.close)


async def _transfer(
    client: httpx.AsyncClient, item: DownloadFile, staging: Path, tracker: DownloadTracker,
) -> None:
    tracker.phases[item.path] = "verifying"
    path, partial, complete = await run_download_mutation(_prepare_file, staging, item)
    if complete:
        tracker.counts[item.path] = item.size
        tracker.phases[item.path] = "completed"
        return
    for attempt in range(3):
        size = await run_download_mutation(_partial_size, partial, item.size)
        offset = size or 0
        tracker.counts[item.path] = offset
        try:
            if size is None or offset < item.size:
                tracker.phases[item.path] = "connecting"
                headers = {"Accept-Encoding": "identity"}
                if offset:
                    headers["Range"] = f"bytes={offset}-"
                async with client.stream("GET", item.url, headers=headers) as response:
                    response.raise_for_status()
                    if response.status_code == 206:
                        match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("content-range", ""))
                        if not match or tuple(map(int, match.groups())) != (offset, item.size - 1, item.size):
                            raise ValueError("invalid_download_range")
                    elif response.status_code == 200:
                        offset = 0
                        tracker.counts[item.path] = 0
                    else:
                        raise ValueError("invalid_download_response")
                    tracker.phases[item.path] = "downloading"
                    await _write_response(response, partial, offset, item, tracker)
            tracker.phases[item.path] = "verifying"
            if not await run_download_mutation(_finish_file, partial, path, item):
                tracker.counts[item.path] = 0
                raise ValueError("model_checksum_failed")
            tracker.phases[item.path] = "completed"
            return
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code not in {408, 429, 500, 502, 503, 504}:
                raise
            if attempt == 2:
                raise
            tracker.phases[item.path] = "retrying"
            await asyncio.sleep(2 ** attempt)


def _prepare_staging(staging: Path, files: list[DownloadFile]) -> None:
    manifest_path = safe_path(staging, ".download.json")
    manifest = [asdict(item) for item in files]
    if staging.exists():
        try:
            matches = json.loads(manifest_path.read_text()) == manifest
        except (OSError, ValueError):
            matches = False
        if matches:
            return
        shutil.rmtree(staging)
    staging.mkdir(mode=0o700, parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest))


async def download_files(
    files: list[DownloadFile], staging: Path, tracker: DownloadTracker,
    proxy_url: str | None = None,
) -> None:
    """Download at most four files at once; cancellation retains resumable bytes."""
    if not files or len({item.path for item in files}) != len(files):
        raise ValueError("invalid_model_manifest")
    tracker.total = sum(item.size for item in files)
    tracker.counts = {item.path: 0 for item in files}
    tracker.phases = {item.path: "connecting" for item in files}
    slots = asyncio.Semaphore(4)
    tasks: list[asyncio.Task[None]] = []
    try:
        await run_download_mutation(_prepare_staging, staging, files)
        async with httpx.AsyncClient(follow_redirects=True, timeout=30, proxy=proxy_url, trust_env=False) as client:
            async def one(item: DownloadFile) -> None:
                async with slots:
                    await _transfer(client, item, staging, tracker)
            tasks = [asyncio.create_task(one(item)) for item in files]
            await asyncio.wait_for(asyncio.gather(*tasks), timeout=1800)
        tracker.phase = "verifying"
    except asyncio.CancelledError:
        tracker.phase = "cancelled"
        raise
    except Exception:
        tracker.phase = "failed"
        raise
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def existing_download_directories(directory: Path) -> list[Path]:
    """Validate both cache roots before choosing existing directories for removal."""
    targets = (directory, directory.parent / f".{directory.name}.partial")
    for target in targets:
        safe_path(target, ".download.json")
    return [target for target in targets if target.exists()]


_Args = ParamSpec("_Args")
_Result = TypeVar("_Result")


async def run_download_mutation(
    operation: Callable[_Args, _Result], *args: _Args.args, **kwargs: _Args.kwargs,
) -> _Result:
    """Drain an admitted filesystem mutation before releasing its download owner."""
    task = asyncio.create_task(asyncio.to_thread(operation, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        completion = asyncio.gather(task, return_exceptions=True)
        while not completion.done():
            try:
                await asyncio.shield(completion)
            except asyncio.CancelledError:
                continue
        raise


async def remove_directory(directory: Path) -> None:
    """Drain filesystem cleanup before cancellation releases the job owner."""
    await run_download_mutation(shutil.rmtree, directory)
