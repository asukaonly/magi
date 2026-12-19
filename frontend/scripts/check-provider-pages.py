"""Run provider checks in the settings and onboarding pages with a fixture catalog in WebKit."""

import argparse
import re

from playwright.sync_api import Page, expect, sync_playwright


def check_settings(page: Page) -> None:
    page.get_by_role("button", name="模型与语音", exact=True).click()
    page.get_by_role("button", name="服务连接", exact=True).click()
    page.get_by_test_id("llm-provider-row-openai").get_by_role("button", name="编辑").click()
    editor = page.get_by_role("dialog", name="编辑", exact=True)
    editor.get_by_label("API Key", exact=True).fill("fixture-key")
    chat = editor.get_by_role("button", name=re.compile("^对话"))
    chat.click()
    trigger = editor.get_by_role("button", name="测试", exact=True)
    trigger.click()
    panel = page.get_by_role("dialog", name="连接测试")
    model = panel.get_by_role("button", name="测试模型")
    model.click()
    picker = page.get_by_role("dialog", name="测试模型", exact=True)
    picker.get_by_role("button", name="fast", exact=True).click()
    expect(model).to_be_focused()
    submit = panel.get_by_role("button", name="测试", exact=True)
    submit.click()
    expect(submit).to_be_disabled()
    page.keyboard.press("Escape")
    expect(trigger).to_be_focused()
    chat.click()
    expect(trigger).to_have_count(0)
    chat.click()
    trigger.click()
    expect(model).to_have_text("fast")
    expect(submit).to_be_disabled()
    page.evaluate("window.dispatchEvent(new Event('finish-check'))")
    expect(panel.get_by_role("status")).to_contain_text("fixture-fast")
    expect(page.locator("html")).to_have_attribute("data-checks", "1")


def check_onboarding(page: Page) -> None:
    page.get_by_test_id("llm-setup-provider-openai").click()
    key = page.get_by_test_id("llm-setup-api-key")
    key.fill("fixture-key")
    next_step = page.get_by_role("button", name="下一步", exact=True)
    expect(next_step).to_be_enabled()
    change = page.get_by_test_id("llm-setup-provider-change")
    change.click()
    expect(next_step).to_be_disabled()
    page.get_by_test_id("llm-setup-provider-custom").click()
    expect(page.get_by_role("dialog")).to_be_visible()
    page.keyboard.press("Escape")
    expect(key).to_be_focused()
    expect(key).to_have_value("fixture-key")
    expect(next_step).to_be_enabled()
    key.clear()
    change.click()
    page.get_by_test_id("llm-setup-provider-custom").click()
    expect(page.get_by_test_id("llm-setup-custom-model")).to_be_visible()
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(page.locator("html")).to_have_attribute("data-checks", "0")
    expect(page.locator("html")).to_have_attribute("data-saves", "0")

    change.click()
    page.get_by_test_id("llm-setup-provider-openai").click()
    key.fill("fixture-key")
    page.get_by_role("button", name="验证连接", exact=True).click()
    expect(page.locator("html")).to_have_attribute("data-saves", "1")
    change.click()
    page.get_by_test_id("llm-setup-provider-custom").click()
    confirmation = page.get_by_role("dialog")
    expect(confirmation).to_contain_text("之前保存的配置会保留")
    confirmation.get_by_role("button", name="更换服务商", exact=True).click()
    expect(page.get_by_test_id("llm-setup-custom-model")).to_be_visible()
    expect(key).to_have_value("")
    expect(page.locator("html")).to_have_attribute("data-checks", "1")
    expect(page.locator("html")).to_have_attribute("data-saves", "1")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5173)
    args = parser.parse_args()
    base = f"http://127.0.0.1:{args.port}"
    with sync_playwright() as playwright:
        browser = playwright.webkit.launch()
        for mode in ("light", "dark"):
            for w, h in ((1000, 700), (1280, 860)):
                for query, check in [("", check_settings), ("?onboarding", check_onboarding)]:
                    tab = browser.new_page(
                        viewport={"width": w, "height": h}, color_scheme=mode, locale="zh-CN", reduced_motion="reduce",
                    )
                    tab.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base + "/") else r.abort())
                    tab.goto(base + "/src/__tests__/browser/providers.html" + query)
                    expect(tab.locator("html")).to_have_class(mode)
                    check(tab)
                    tab.close()
                    print(f"Passed {check.__name__} {mode} {w}x{h}")
        browser.close()
