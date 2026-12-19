"""Run with Python Playwright and WebKit against a local Vite server, no service required."""

import argparse

from playwright.sync_api import Locator, Page, expect, sync_playwright


def button(page: Page, name: str) -> Locator:
    return page.get_by_role("button", name=name, exact=True)


def check_focus(trigger: Locator, selected: Locator, key: str) -> None:
    """Selection keeps its checkmark as the keyboard focus outline moves independently."""
    trigger.press("Enter")
    expect(selected).to_be_focused()
    expect(selected.locator("svg")).to_be_visible()
    selected.press(key)
    focused = trigger.page.locator(":focus")
    expect(selected).not_to_be_focused()
    expect(selected.locator("svg")).to_be_visible()
    expect(focused).to_have_css("outline-style", "solid")
    expect(focused).to_have_css("outline-width", "2px")
    expect(focused).to_have_css("outline-offset", "-2px")
    focused.press("Escape")
    expect(trigger).to_be_focused()


def run(page: Page, base: str, theme: str) -> None:
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base + "/") else r.abort())
    page.goto(base + "/src/__tests__/browser/settings.html")
    expect(page.locator("html")).to_have_class(theme)
    button(page, "陪伴与对话").click()
    button(page, "对话设置").click()
    check_focus(button(page, "工具权限模式"), page.locator('[data-select-option][aria-pressed=true]'), "ArrowDown")

    fixture = base + "/src/__tests__/browser/picker-pages.html"
    page.goto(fixture + "?tasks")
    expect(page.locator("html")).to_have_class(theme)
    button(page, "添加事项").click()
    check_focus(page.get_by_role("combobox", name="状态"), page.locator('[role=option][data-state=checked]'), "ArrowDown")

    page.goto(fixture)
    expect(page.locator("html")).to_have_class(theme)
    launcher = button(page, "记一笔")
    launcher.press("Enter")
    check_focus(button(page, "刚才"), page.locator('[role=dialog] button[aria-pressed=true]'), "Tab")
    page.get_by_role("textbox", name="写下…").fill("draft")
    page.get_by_text("长文", exact=True).click()
    page.get_by_text("简单", exact=True).click()
    page.keyboard.type(" more")
    expect(page.get_by_role("textbox", name="写下…")).to_have_value("draft more")
    page.keyboard.press("Escape")
    button(page, "放弃修改").click()
    expect(launcher).to_be_focused()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5173)
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.webkit.launch()
        for mode in ("light", "dark"):
            for w, h in ((1000, 700), (1280, 860)):
                tab = browser.new_page(
                    viewport={"width": w, "height": h}, color_scheme=mode, locale="zh-CN", reduced_motion="reduce",
                )
                run(tab, f"http://127.0.0.1:{args.port}", mode)
                tab.close()
                print(f"Passed {mode} {w}x{h}")
        browser.close()
