"""Run-scoped, authenticated loopback relay for the public paired benchmark."""

from __future__ import annotations

import json
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import urlsplit

import httpx
import yaml

from magi.core.secret_store import OSSecretStore, is_secret_ref


# The reserved host identifies the remote recipient while HTTPX connects through loopback.
CLOUD_API = "http://magi-benchmark.invalid/v1"


def configured_cloud(path: Path, selection: str) -> tuple[str, str, str]:
    """Resolve only the selected provider, keeping its real credential in memory."""
    settings = yaml.safe_load(path.read_text())
    selected = settings["selections"][selection]
    provider = settings["providers"][selected["provider_id"]]
    chat = provider.get("services", {}).get("chat", {})
    if not provider.get("enabled") or not chat.get("enabled", True):
        raise ValueError("Selected cloud service is disabled")
    kind = provider.get("provider_type", "openai")
    if kind not in {"openai", "custom"} or provider.get("api_format") not in (None, "openai"):
        raise ValueError("Paired cloud requires a configured OpenAI-compatible chat provider")
    base = chat.get("base_url") or provider.get("base_url")
    if not base and kind != "openai":
        raise ValueError("A custom provider must specify its own HTTPS endpoint")
    url = (base or "https://api.openai.com/v1").rstrip("/")
    if urlsplit(url).scheme != "https":
        raise ValueError("The cloud provider must use HTTPS")
    for value in (chat.get("api_key"), provider.get("api_key")):
        if value:
            secret = (
                OSSecretStore(magi_home=path.resolve().parent.parent).get(value)
                if is_secret_ref(value)
                else value
            )
            if secret:
                return url, secret, selected["model"]
    raise RuntimeError("Selected provider has no available credential")


def isolated_llm_settings(config: Path, selection: str, registry: Path, recipient_url: str, token: str) -> dict:
    """Copy the model's resolved public metadata, using only the run's relay credential."""
    from magi.config.llm_registry import LLMProviderRegistryModel, resolve_llm_profile
    from magi.config.models import LLMProviderSettings, LLMSelectionSettings

    source = yaml.safe_load(config.read_text())
    selected = LLMSelectionSettings.model_validate(source["selections"][selection])
    provider = LLMProviderSettings.model_validate(source["providers"][selected.provider_id])
    catalog = LLMProviderRegistryModel.model_validate(yaml.safe_load(registry.read_text()))
    profile = resolve_llm_profile(selected, catalog, provider)
    if not profile.limits.context_window or not profile.limits.max_output_tokens:
        raise ValueError("Cloud comparison requires explicit model window and output limits")
    settings = {
        "provider_type": provider.provider_type.value,
        "api_format": "openai",
        "display_name": "Paired cloud benchmark",
        "enabled": True,
        "api_key": token,
        "base_url": recipient_url,
    }
    if provider.provider_type.value == "custom":
        settings.update(custom_models=[selected.model], custom_default_model=selected.model)
        metadata = provider.model_metadata_overrides.get(selected.model)
        if metadata and metadata.vendor:
            settings["model_metadata_overrides"] = {selected.model: {"vendor": metadata.vendor.value}}
    model = {
        "provider_id": selected.provider_id,
        "model": selected.model,
        "capability_override_enabled": True,
        "limits": profile.limits.model_dump(exclude_none=True),
        "capabilities": profile.capabilities.model_dump(),
    }
    return {
        "providers": {selected.provider_id: settings},
        "selections": {k: model for k in ("core", "auxiliary", "memory_summarizer")},
        "temperature": 0.0,
    }


def reported_usage(body: bytes) -> dict | None:
    """Read the provider's final usage in either the JSON or SSE response format."""
    try:
        messages = [json.loads(body)]
    except (ValueError, UnicodeDecodeError):
        messages = []
        for line in body.splitlines():
            if line.startswith(b"data:"):
                try:
                    messages.append(json.loads(line[5:]))
                except ValueError:
                    continue
    for message in reversed(messages):
        if isinstance(message, dict):
            usage = message.get("usage") or (message.get("response") or {}).get("usage")
            if isinstance(usage, dict):
                return usage
    return None


@contextmanager
def meter(upstream: str, secret: str, model: str, work: Path, stage: str) -> Iterator[tuple[str, str]]:
    token = secrets.token_urlsafe(32)
    lock = Lock()
    with httpx.Client(timeout=300, follow_redirects=False) as client:

        class Relay(BaseHTTPRequestHandler):
            def log_message(self, *_args: object) -> None:
                pass

            def do_POST(self) -> None:
                if not secrets.compare_digest(self.headers.get("Authorization", ""), "Bearer " + token):
                    self.send_error(403)
                    return
                destination = urlsplit(self.path)
                allowed = {CLOUD_API + "/chat/completions", CLOUD_API + "/responses"}
                if self.path not in allowed or self.headers.get("Host") != destination.netloc:
                    self.send_error(404)
                    return
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 8 * 1024 * 1024:
                    self.send_error(400)
                    return
                body = self.rfile.read(length)
                if json.loads(body).get("model") != model:
                    self.send_error(400, "Unexpected benchmark model")
                    return
                started = time.time()
                status = 502
                usage = None
                try:
                    with client.stream(
                        "POST",
                        upstream + destination.path.removeprefix("/v1"),
                        content=body,
                        headers={"Authorization": "Bearer " + secret, "Content-Type": "application/json"},
                    ) as response:
                        status = response.status_code
                        self.send_response(status)
                        self.send_header(
                            "Content-Type", response.headers.get("Content-Type", "application/json")
                        )
                        self.end_headers()
                        received = bytearray()
                        connected = True
                        for chunk in response.iter_bytes():
                            received.extend(chunk)
                            if connected:
                                try:
                                    self.wfile.write(chunk)
                                except (BrokenPipeError, ConnectionResetError):
                                    connected = False
                        usage = reported_usage(bytes(received))
                except httpx.RequestError:
                    self.send_error(502, "Upstream request failed")
                finally:
                    entry = dict(
                        stage=stage,
                        path=destination.path,
                        model=model,
                        status=status,
                        start=started,
                        end=time.time(),
                        usage=usage,
                    )
                    with lock, (work / "usage.jsonl").open("a") as ledger:
                        ledger.write(json.dumps(entry) + "\n")

        with ThreadingHTTPServer(("127.0.0.1", 0), Relay) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                yield f"http://127.0.0.1:{server.server_port}", token
            finally:
                server.shutdown()
                thread.join()
