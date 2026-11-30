import re

from playwright.sync_api import expect


def frame(page, instance):
    return page.frame_locator(f'.fg-card[data-instance="{instance}"] iframe')


def test_clock_shows_12_hour_time_and_date(page, live_builtin):
    page.goto(live_builtin.url)
    f = frame(page, "clock")
    expect(f.locator(".clock-time")).to_have_text(re.compile(r"^\d{1,2}:\d{2} [AP]M$"))
    expect(f.locator(".clock-date")).to_have_text(re.compile(r"^\w+, \w+ \d{1,2}$"))


def test_clock_24_hour_with_seconds(page, live_builtin):
    page.goto(live_builtin.url)
    f = frame(page, "clock-2")  # hour12: false, show_seconds: true
    expect(f.locator(".clock-time")).to_have_text(re.compile(r"^\d{2}:\d{2}:\d{2}$"))


def test_two_iframe_instances_embed_their_own_urls(page, live_builtin):
    page.goto(live_builtin.url)
    expect(frame(page, "iframe").locator("iframe.embed")).to_have_attribute("src", live_builtin.url + "/api/state")
    expect(frame(page, "iframe-2").locator("iframe.embed")).to_have_attribute("src", live_builtin.url + "/custom.css")


def test_iframe_refuses_non_http_address(page, live_builtin):
    page.goto(live_builtin.url)
    f = frame(page, "iframe-3")  # url: "javascript:alert(1)"
    expect(f.locator(".embed-error")).to_have_text("Only http and https addresses can be embedded.")
    expect(f.locator("iframe.embed")).to_have_count(0)
