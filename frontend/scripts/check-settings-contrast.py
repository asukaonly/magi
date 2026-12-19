"""Measure rendered control contrast against the actual settings surface in WebKit."""

import argparse
from io import BytesIO

from PIL import Image
from playwright.sync_api import Locator, Page, expect, sync_playwright


def luminance(rgb: tuple[int, int, int]) -> float:
    def linear(channel: float) -> float:
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4

    r, g, b = (linear(c / 255) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ratio(a: float, b: float) -> float:
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def sample_edge(page: Page, control: Locator) -> list[float]:
    """Sample a straight section of the left edge, away from corners and text."""
    bounds = control.bounding_box()
    assert bounds
    x = round(bounds["x"])
    y = round(bounds["y"] + bounds["height"] / 2)
    pixels = Image.open(BytesIO(page.screenshot(animations="disabled", scale="css"))).convert("RGB")
    return [luminance(pixels.getpixel((x - offset, y))) for offset in range(7)]


def check_control(page: Page, control: Locator, label: str, *, picker: bool = True) -> None:
    expect(control).to_be_visible()
    control.evaluate("el => el.scrollIntoView({block: 'center'})")
    page.mouse.move(1, 1)
    before = sample_edge(page, control)
    control.focus()
    page.keyboard.press("Tab")
    page.keyboard.press("Shift+Tab")
    expect(control).to_be_focused()
    after = sample_edge(page, control)
    boundary = ratio(before[0], before[-1])
    # Compare the same pixels before/after Tab. Rings may have an offset.
    focus = max(ratio(a, b) for a, b in zip(before[1:5], after[1:5]))
    print(f"{label}: boundary {boundary:.2f}, focus {focus:.2f}")
    if min(boundary, focus) < 3:
        raise AssertionError(f"{label} needs at least 3:1 contrast for both boundary and focus")
    if picker:
        page.keyboard.press("Enter")
        expect(control).to_have_attribute("aria-expanded", "true")
        page.keyboard.press("Escape")
        expect(control).to_be_focused()


def run(page: Page, base: str, theme: str) -> None:
    page.route(
        "**/*",
        lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort(),
    )
    page.goto(base + "/src/__tests__/browser/settings.html")
    expect(page.locator("html")).to_have_class(theme)
    for section, tab, name in [
        ("陪伴与对话", "对话设置", "工具权限模式"),
        ("Agent 扩展", "代码代理", "默认工具"),
        ("插件与扩展", "插件市场", "搜索插件…"),
    ]:
        page.get_by_role("button", name=section, exact=True).click()
        page.get_by_role("button", name=tab, exact=True).click()
        picker = tab != "插件市场"
        control = page.get_by_role("button" if picker else "textbox", name=name, exact=True)
        check_control(page, control, name, picker=picker)


def check_media_permission(page: Page, base: str) -> None:
    """Change model capability across reloads without rewriting the saved permission."""
    toggle = page.get_by_role("switch", name="媒体理解", exact=True)
    hint = page.get_by_text("当前核心模型无法查看图片。", exact=False)
    for vision, allowed in (("false", True), ("true", False), ("false", False), ("true", True)):
        page.goto(base + "/src/__tests__/browser/settings.html?vision=" + vision)
        page.get_by_role("button", name="陪伴与对话", exact=True).click()
        page.get_by_role("button", name="对话设置", exact=True).click()
        expect(toggle).to_be_enabled()
        expect(toggle).to_have_attribute("aria-checked", str(allowed).lower())
        expect(hint).to_have_count(int(allowed and vision == "false"))
        if vision == "false":
            toggle.press("Space")
            expect(hint).to_have_count(int(not allowed))
            page.get_by_role("button", name="保存", exact=True).click()
            expect(page.locator("html")).to_have_attribute("data-saved-permission", str(not allowed).lower())
    print("Media permission saved, reloaded and checked across model changes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5173, help="Port of the local Vite dev server")
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.webkit.launch()
        for mode in ("light", "dark"):
            for w, h in ((1000, 700), (1280, 860)):
                print(f"{mode} {w}x{h}")
                tab = browser.new_page(
                    viewport={"width": w, "height": h},
                    color_scheme=mode,
                    locale="zh-CN",
                    reduced_motion="reduce",
                )
                run(tab, f"http://127.0.0.1:{args.port}", mode)
                check_media_permission(tab, f"http://127.0.0.1:{args.port}")
                tab.close()
        browser.close()
