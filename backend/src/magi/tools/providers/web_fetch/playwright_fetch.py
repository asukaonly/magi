"""Fetch web page content using a Chromium rendering engine."""

import asyncio
from typing import Any, Dict

from ...utils.network_safety import WebFetchTargetPolicy, blocked_url_target_reason
from magi.tools.providers.base import Provider
from magi.config.models import ProviderConfig
from .browser_read import read_direct_page, read_page


class PlaywrightFetchProvider(Provider):
    """Browser rendering fetch provider powered by Playwright."""

    @property
    def name(self) -> str:
        return "browser"

    @property
    def display_name(self) -> str:
        return "Playwright Browser Fetch"

    def is_ready(self, config: ProviderConfig) -> bool:
        """Check the optional browser installation when the provider runs."""
        return True

    async def execute(self, params: Dict[str, Any], config: ProviderConfig) -> Dict[str, Any]:
        """Render a web page within the request deadline."""
        timeout_ms = max(1, int(params.get("timeout_ms", 15000)))
        result = await asyncio.wait_for(self._render(params, timeout_ms), timeout=timeout_ms / 1000)
        return {"provider": self.name, **result}

    async def _render(self, params: Dict[str, Any], timeout_ms: int) -> Dict[str, Any]:
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise RuntimeError(
                "Playwright is not available. Install dependency 'playwright' and run "
                "'playwright install' to enable browser mode."
            ) from exc

        url = str(params["url"]).strip()
        proxy_url = str(params.get("proxy_url") or "").strip() or None
        policy = WebFetchTargetPolicy.from_params(params)
        wait_until = str(params.get("wait_until", "networkidle")).strip().lower()
        if wait_until not in {"domcontentloaded", "load", "networkidle"}:
            wait_until = "networkidle"

        user_agent = str(
            params.get(
                "user_agent",
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            )
        )

        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(
                headless=True, proxy={"server": proxy_url} if proxy_url else None,
            )
            try:
                if not proxy_url:
                    context = await browser.new_context(user_agent=user_agent, offline=True, service_workers="block")
                    page = await context.new_page()
                    return await read_direct_page(page, url, wait_until=wait_until, timeout_ms=timeout_ms, policy=policy)

                # The configured proxy owns the upstream browser connection and its DNS.
                page = await browser.new_page(user_agent=user_agent)

                async def guard_route(route, request):
                    reason = await blocked_url_target_reason(
                        request.url,
                        allow_private_network=policy.allow_private_network,
                        private_network_allowlist=policy.private_network_allowlist,
                        allow_rfc2544_benchmark_range=policy.allow_rfc2544_benchmark_range,
                    )
                    if reason:
                        await route.abort()
                    else:
                        await route.continue_()

                await page.route("**/*", guard_route)
                return await read_page(page, url, wait_until=wait_until, timeout_ms=timeout_ms)
            finally:
                await browser.close()
