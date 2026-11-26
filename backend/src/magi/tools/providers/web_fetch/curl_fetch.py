"""
Curl Fetch Provider

Fallback fetch provider using curl command.
"""
import os
from typing import Any, Dict

from magi_plugin_sdk.subprocess import run_bounded_subprocess

from ...utils.network_safety import WebFetchTargetPolicy, resolve_web_fetch_target
from ..base import Provider, ProviderConfig


class CurlFetchProvider(Provider):
    """Fallback provider using curl."""

    MAX_RESPONSE_BYTES = 5 * 1024 * 1024

    @property
    def name(self) -> str:
        return "curl"

    @property
    def display_name(self) -> str:
        return "Curl Fetch"

    def is_ready(self, config: ProviderConfig) -> bool:
        """curl mode is always available when curl exists in PATH."""
        return True

    async def execute(self, params: Dict[str, Any], config: ProviderConfig) -> Dict[str, Any]:
        """Execute curl-based web fetch."""
        url = str(params["url"]).strip()
        target = await resolve_web_fetch_target(url, WebFetchTargetPolicy.from_params(params))
        timeout_ms = int(params.get("timeout_ms", 15000))
        timeout_sec = max(1, timeout_ms // 1000)
        proxy_url = str(params.get("proxy_url") or "").strip()
        user_agent = str(
            params.get(
                "user_agent",
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            )
        )

        command = [
            "curl",
            "--disable",  # Must be first to suppress the user's curl config.
            "--globoff",
            "--proto", "=http,https",
            "-sS",
            "--max-time",
            str(timeout_sec),
            "--max-filesize",
            str(self.MAX_RESPONSE_BYTES),
            "-A",
            user_agent,
        ]
        if proxy_url:
            # The configured proxy owns the upstream connection and its DNS resolution.
            command.extend(["--proxy", proxy_url])
        else:
            command.extend(["--noproxy", "*"])
            # An IPv6 literal in the URL already names the approved address.
            if ":" not in target.host:
                addresses = ",".join(f"[{ip}]" if ":" in ip else ip for ip in target.addresses)
                command.extend(["--resolve", f"{target.host}:{target.port}:{addresses}"])
        command.extend(["--url", str(target.url)])

        env = os.environ.copy()
        for key in (
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "ALL_PROXY",
            "NO_PROXY",
            "http_proxy",
            "https_proxy",
            "all_proxy",
            "no_proxy",
        ):
            env.pop(key, None)

        result = await run_bounded_subprocess(
            command,
            shell=False,
            timeout=timeout_sec,
            env=env,
            max_output_bytes=self.MAX_RESPONSE_BYTES,
            max_spill_bytes=0,
        )
        if result.timed_out:
            raise RuntimeError("curl fetch timed out")
        if result.stdout.truncated or result.returncode == 63:
            raise RuntimeError(f"curl fetch exceeds the {self.MAX_RESPONSE_BYTES}-byte response limit")
        if result.returncode != 0:
            error_text = result.stderr.tail[-8192:].decode("utf-8", errors="ignore").strip()
            raise RuntimeError(f"curl fetch failed (exit={result.returncode}): {error_text}")

        html = result.stdout.tail.decode("utf-8", errors="ignore")
        if not html.strip():
            raise RuntimeError("curl fetch returned empty content")

        return {
            "provider": self.name,
            "url": url,
            "final_url": url,
            "status_code": None,
            "content_type": "",
            "title": "",
            "html": html,
            "rendered": False,
        }
