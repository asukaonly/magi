"""Fetch and extract page content using host-authorized transports."""

import asyncio
from html import unescape
import re
from typing import Any

from magi_plugin_sdk.capability_tools import CapabilityContext, ProviderPlan
from magi_plugin_sdk.deadline import Deadline
from magi_plugin_sdk.tools import ParameterType, ToolErrorCode, ToolParameter, ToolResult, ToolSchema

from ._provider_cache import CachedProviderTool


class WebFetchTool(CachedProviderTool):
    """Read the public or explicitly authorized page within one deadline."""

    def _parameters(self) -> list[ToolParameter]:
        return [
            ToolParameter(
                name="url",
                type=ParameterType.STRING,
                description="The webpage URL to fetch (must start with http:// or https://)",
                required=True,
            ),
            ToolParameter(
                name="mode",
                type=ParameterType.STRING,
                description="Fetch mode: auto/http/browser/curl",
                required=False,
                default="auto",
                enum=["auto", "http", "browser", "curl"],
            ),
            ToolParameter(
                name="output_format",
                type=ParameterType.STRING,
                description="Output format: markdown/text/html",
                required=False,
                default="markdown",
                enum=["markdown", "text", "html"],
            ),
            ToolParameter(
                name="wait_until",
                type=ParameterType.STRING,
                description="Browser wait strategy when mode uses browser",
                required=False,
                default="networkidle",
                enum=["domcontentloaded", "load", "networkidle"],
            ),
            ToolParameter(
                name="timeout_ms",
                type=ParameterType.INTEGER,
                description="Total milliseconds across DNS, redirects and all fetch providers (1000 to 120000)",
                required=False,
                default=15000,
                min_value=1000,
                max_value=120000,
            ),
            ToolParameter(
                name="max_chars",
                type=ParameterType.INTEGER,
                description="Maximum characters returned in content",
                required=False,
                default=20000,
                min_value=1000,
                max_value=200000,
            ),
            ToolParameter(
                name="include_metadata",
                type=ParameterType.BOOLEAN,
                description="Whether to include metadata fields in result",
                required=False,
                default=True,
            ),
        ]

    def _examples(self) -> list[dict[str, Any]]:
        return [
            {
                "input": {"url": "https://example.com"},
                "output": "Returns page main content in markdown",
            },
            {
                "input": {
                    "url": "https://news.ycombinator.com",
                    "mode": "browser",
                },
                "output": "Returns browser-rendered page content",
            },
        ]

    def _metadata(self) -> dict[str, Any]:
        return {
            "task_intents": ["research_external", "verify_external_claim"],
            "domains": ["web"],
            "operations": ["fetch", "verify"],
            "query_shapes": ["exact_url"],
            "tool_hint": (
                "Fetch a known URL from the user, prior context, or search results "
                "when you need full-page details, verification, or source text. "
                "A prior web-search call is not required."
            ),
        }

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="web-fetch",
            description=(
                "Fetch webpage content from a URL. Supports direct HTTP fetch, browser-rendered "
                "fetch for JavaScript-heavy pages, and curl fallback.\n\n"
                "Default mode is auto: http -> browser (if needed) -> curl."
            ),
            category="web",
            version="1.0.0",
            author="Magi Team",
            parameters=self._parameters(),
            examples=self._examples(),
            timeout=120,
            dangerous=False,
            effect_class="read_only",
            effect_replay_policy="read_only",
            tags=["web", "fetch", "scrape", "content"],
            metadata=self._metadata(),
        )

    async def perform(self, parameters: dict[str, Any], context: CapabilityContext) -> ToolResult:
        timeout_ms = parameters.get("timeout_ms", 15000)
        deadline = Deadline.after(timeout_ms / 1000, source="web_fetch")
        run = super().perform
        try:
            return await deadline.run(lambda: run(parameters, context))
        except asyncio.TimeoutError:
            return ToolResult(
                success=False, error_code=ToolErrorCode.TIMEOUT.value,
                error=f"Web fetch timed out ({deadline.source} limit)",
                metadata={"timeout_source": deadline.source, "requested_timeout_ms": timeout_ms},
            )

    async def resolve(self, parameters: dict[str, Any], plan: ProviderPlan) -> ToolResult:
        attempts: list[str] = []
        for candidate in plan.attempts:
            attempts.append(candidate.name)
            result = await candidate.execute()
            if not result.success:
                if plan.primary != "auto" or result.error_code == ToolErrorCode.POLICY_BLOCKED.value:
                    return result
                continue
            if not isinstance(result.data, dict):
                continue
            if plan.primary == "auto" and candidate.name == "http":
                html = str(result.data.get("html", ""))
                if self._looks_like_js_shell(html, self._to_text(html)):
                    continue
            return self._build_output(
                result.data, output_format=parameters.get("output_format", "markdown"),
                max_chars=parameters.get("max_chars", 20000), include_metadata=parameters.get("include_metadata", True),
                mode=plan.primary, attempts=attempts,
            )
        return ToolResult(
            success=False, error="No web-fetch transport returned a usable page.",
            error_code=ToolErrorCode.ALL_PROVIDERS_FAILED.value, data={"attempts": attempts},
        )

    def _build_output(
        self,
        provider_data: dict[str, Any],
        output_format: str,
        max_chars: int,
        include_metadata: bool,
        mode: str,
        attempts: list[str],
    ) -> ToolResult:
        html = str(provider_data.get("html", ""))
        if output_format == "html":
            content = html
        elif output_format == "text":
            content = self._to_text(html)
        else:
            content = self._to_markdown(html)

        content = content.strip()
        total_chars = len(content)
        if max_chars > 0 and len(content) > max_chars:
            content = content[:max_chars]

        content_data = {
            "content": content,
            "total_chars": total_chars,
            "content_truncated": len(content) < total_chars,
        }
        if not include_metadata:
            return ToolResult(success=True, data=content_data)

        return ToolResult(
            success=True,
            data={
                "url": provider_data.get("url"),
                "final_url": provider_data.get("final_url"),
                "title": provider_data.get("title", ""),
                "provider": provider_data.get("provider"),
                "status_code": provider_data.get("status_code"),
                "content_type": provider_data.get("content_type", ""),
                "rendered": bool(provider_data.get("rendered", False)),
                "mode": mode,
                "attempts": attempts,
                "output_format": output_format,
                **content_data,
            },
        )

    def _looks_like_js_shell(self, html: str, text: str) -> bool:
        html_lower = html.lower()
        text_len = len(text.strip())
        shell_markers = [
            'id="app"',
            "id='app'",
            'id="root"',
            "id='root'",
            'id="__next"',
            "id='__next'",
            "enable javascript",
            "<noscript",
            "webpack",
            "__nuxt",
        ]
        marker_hit = any(marker in html_lower for marker in shell_markers)
        script_count = len(re.findall(r"<script\b", html_lower))
        return (text_len < 180 and script_count >= 3) or (marker_hit and text_len < 600)

    def _to_text(self, html: str) -> str:
        cleaned = re.sub(r"(?is)<script.*?>.*?</script>", " ", html)
        cleaned = re.sub(r"(?is)<style.*?>.*?</style>", " ", cleaned)
        cleaned = re.sub(r"(?is)<noscript.*?>.*?</noscript>", " ", cleaned)
        cleaned = re.sub(r"(?i)<br\s*/?>", "\n", cleaned)
        cleaned = re.sub(r"(?i)</p\s*>", "\n", cleaned)
        cleaned = re.sub(r"(?i)</div\s*>", "\n", cleaned)
        cleaned = re.sub(r"(?is)<[^>]+>", " ", cleaned)
        cleaned = unescape(cleaned)
        cleaned = re.sub(r"[ \t\r\f\v]+", " ", cleaned)
        cleaned = re.sub(r"\n\s+\n", "\n\n", cleaned)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
        return cleaned.strip()

    def _to_markdown(self, html: str) -> str:
        content = html
        content = re.sub(r"(?is)<script.*?>.*?</script>", " ", content)
        content = re.sub(r"(?is)<style.*?>.*?</style>", " ", content)
        content = re.sub(r"(?is)<noscript.*?>.*?</noscript>", " ", content)

        def heading(match: re.Match[str]) -> str:
            prefix = "#" * int(match[1])
            return f"\n{prefix} {self._to_text(match[2])}\n"

        content = re.sub(r"(?is)<h([1-6])\b[^>]*>(.*?)</h\1>", heading, content)
        content = re.sub(
            r"(?is)<li[^>]*>(.*?)</li>", lambda m: f"\n- {self._to_text(m.group(1))}", content
        )
        content = re.sub(r"(?i)<br\s*/?>", "\n", content)
        content = re.sub(r"(?i)</p\s*>", "\n\n", content)
        content = re.sub(r"(?i)</div\s*>", "\n", content)
        content = re.sub(r"(?is)<[^>]+>", " ", content)
        content = unescape(content)
        content = re.sub(r"[ \t\r\f\v]+", " ", content)
        content = re.sub(r"\n[ \t]+", "\n", content)
        content = re.sub(r"\n{3,}", "\n\n", content)
        return content.strip()
