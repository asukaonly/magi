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


def check_calendar_wheel(page: Page, name: str) -> None:
    trigger = button(page, name)
    trigger.press("Enter")
    panel = page.get_by_role("dialog", name=name, exact=True)
    panel.get_by_placeholder("YYYY-MM-DD").fill("2026-08-19")  # Six rows.
    expect(panel.locator("tbody tr")).to_have_count(6)
    apply = panel.get_by_role("button", name="确定", exact=True)
    expect(apply).to_be_enabled()
    outer = page.locator('[role="dialog"][data-state="open"]').first
    positions = """el => [scrollY, el.scrollTop, ...Array.from(el.querySelectorAll('*'),
        node => node.scrollTop).filter(Boolean)]"""
    before = outer.evaluate(positions)
    overflow = panel.evaluate("el => el.scrollHeight - el.clientHeight")
    if page.viewport_size["height"] == 700:
        assert overflow > 0, f"{name}: expected a constrained calendar"
    if overflow > 0:
        expect(apply).not_to_be_in_viewport(ratio=0.99)
        # Hover within the visible part. Playwright clicks and full-element hover can auto-scroll.
        bounds = panel.bounding_box()
        assert bounds
        page.mouse.move(bounds["x"] + 105, bounds["y"] + 160)
        page.mouse.wheel(0, 390)
        expect(apply).to_be_in_viewport(ratio=0.99)
        assert panel.evaluate("el => el.scrollTop") > 0
        assert before == outer.evaluate(positions), f"{name}: parent scrolled with calendar"
    apply.click()
    expect(trigger).to_have_text("2026-08-19")
    expect(trigger).to_be_focused()
    trigger.press("Enter")
    expect(panel).to_be_visible()
    page.keyboard.press("Escape")
    expect(trigger).to_be_focused()
    expect(page.get_by_role("dialog")).to_have_count(1)
    print(f"{name} overflow {overflow}px")


def check_skipped_hour(page: Page) -> None:
    """March 8 in New York has no 02:15. Never present a silent 03:15 substitute."""
    button(page, "记一笔").press("Enter")
    page.keyboard.type("draft")
    button(page, "刚才").click()
    button(page, "自定义…").click()
    picker = page.get_by_role("dialog", name="选择时间")
    picker.locator("table").get_by_text("8", exact=True).click()
    expect(picker.get_by_role("alert")).to_be_visible()
    page.keyboard.press("Escape")
    invalid = page.locator('button[aria-invalid=true]')
    expect(invalid).to_contain_text("02:15")
    expect(button(page, "保存")).to_be_disabled()
    invalid.press("Enter")
    hours = picker.get_by_role("group", name="时", exact=True)
    expect(hours.get_by_role("button", name="02")).to_be_disabled()
    hours.get_by_role("button", name="01").click()
    page.keyboard.press("Escape")
    expect(page.get_by_role("alert")).to_have_count(0)
    expect(page.locator("button:focus")).to_contain_text("01:15")
    expect(button(page, "保存")).to_be_enabled()
    page.keyboard.press("Escape")
    button(page, "放弃修改").click()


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
    reminder = button(page, "提醒时间")
    reminder.click()
    page.get_by_placeholder("YYYY-MM-DD").fill("2030-09-12")
    time_field = page.get_by_placeholder("HH:mm")
    time_field.fill("19:15")
    time_field.press("Enter")
    expect(reminder).to_have_text("2030-09-12 19:15")
    expect(reminder).to_be_focused()

    page.clock.set_fixed_time("2026-03-10T06:15:00Z")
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
    check_skipped_hour(page)
    button(page, "查找记录与经历").click()
    page.get_by_role("combobox", name="查找范围").click()
    page.get_by_role("option", name="指定日期").click()
    button(page, "起始日期").press("Enter")
    date = page.get_by_placeholder("YYYY-MM-DD")
    date.fill("2026-08-16")
    date.press("Enter")
    check_calendar_wheel(page, "结束日期")

    page.goto(fixture + "?source")
    expect(page.locator("html")).to_have_class(theme)
    button(page, "补旧数据").click()
    page.get_by_role("radio", name="自定义").click()
    check_calendar_wheel(page, "开始日期")
    page.keyboard.press("Escape")
    # The same field also opens from a non-modal range popover.
    button(page, "全部").click()
    button(page, "开始日期").click()
    page.get_by_placeholder("YYYY-MM-DD").fill("2026-08-19")
    page.keyboard.press("Enter")
    expect(button(page, "开始日期")).to_have_text("2026-08-19")
    expect(button(page, "应用")).to_be_enabled()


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
                    timezone_id="America/New_York",
                )
                run(tab, f"http://127.0.0.1:{args.port}", mode)
                tab.close()
                print(f"Passed {mode} {w}x{h}")
        browser.close()
