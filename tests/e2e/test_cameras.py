"""The cameras widget in the browser, with Home Assistant stood in for in process."""
import base64
import io
import json
import re
import sys

import pytest
from playwright.sync_api import expect

from foreground import PACKAGE_DIR

TOKEN = "s3cret-token"
# A 2x2 PNG: one picture per camera, told apart by size only.
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")
FOUND = [
    {"id": "camera.front_door", "name": "Front Door", "class": "", "device": "d1", "area": "porch"},
    {"id": "camera.driveway", "name": "Driveway", "class": "", "device": "d2", "area": "drive"},
    {"id": "binary_sensor.front_door_motion", "name": "Front Door Motion", "class": "motion", "device": "d1", "area": "porch"},
    {"id": "event.front_door_ding", "name": "Front Door Ding", "class": "doorbell", "device": "d1", "area": "porch"},
    {"id": "binary_sensor.driveway_motion", "name": "Driveway Motion", "class": "motion", "device": "d2", "area": "drive"},
]


class Answer(io.BytesIO):
    def __init__(self, body, content_type):
        super().__init__(body)
        self.headers = {"Content-Type": content_type}


@pytest.fixture
def make_cams(make_live, monkeypatch):
    from foreground import connections

    def make(settings=None, theme=None, connection=True):
        settings = {"cameras": ["camera.front_door", "camera.driveway"]} if settings is None else settings
        text = (f"theme: {theme}\n" if theme else "")
        text += f"connections:\n  home_assistant: {{url: ha.local, token: {TOKEN}}}\n" if connection else ""
        text += f"widgets:\n  - {{id: cameras, col: 1, row: 1, settings: {json.dumps(settings)}}}\n"
        live = make_live(config_text=text, widget_dirs=[PACKAGE_DIR / "widgets"])
        live.states = {"binary_sensor.front_door_motion": "off", "binary_sensor.driveway_motion": "off",
                       "event.front_door_ding": "2026-12-01T10:00:00+00:00"}
        live.down = set()

        def opener(request, timeout=None):
            assert request.get_header("Authorization") == f"Bearer {TOKEN}"
            path = request.full_url.split("8123", 1)[1].split("?")[0]
            if path == "/api/template":
                return Answer(json.dumps(FOUND).encode(), "text/plain")
            if path.startswith("/api/states/"):
                entity = path.rsplit("/", 1)[1]
                return Answer(json.dumps({"entity_id": entity, "state": live.states[entity]}).encode(), "application/json")
            if path.startswith("/api/camera_proxy/"):
                if path.rsplit("/", 1)[1] in live.down:
                    raise ConnectionError("camera off")
                return Answer(PNG, "image/png")
            raise AssertionError(path)

        monkeypatch.setattr(connections, "opener", opener)
        live.module = sys.modules["foreground_widget_cameras"]
        live.module.poll()  # learn what is normal before the test changes anything
        return live

    return make


def frame(page):
    return page.frame_locator('.fg-card[data-instance="cameras"] iframe')


def card(page):
    return page.locator('.fg-card[data-instance="cameras"]')


def test_the_card_shows_each_camera_through_foreground(page, make_cams):
    live = make_cams()
    asked = []
    page.on("request", lambda r: asked.append(r.url))
    page.goto(live.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-cam-state", "cameras")
    feeds = f.locator(".cam-feed")
    expect(feeds).to_have_count(2)
    expect(f.locator(".cam-grid")).to_have_attribute("data-count", "2")
    expect(f.locator(".cam-name")).to_have_text(["Front Door", "Driveway"])
    expect(feeds.nth(0)).to_have_attribute("data-cam-state", "live")
    expect(feeds.nth(1)).to_have_attribute("data-cam-state", "live")
    expect(f.locator(".cam-image").nth(0)).to_have_attribute("src", re.compile(r"^blob:"))
    expect(f.locator(".cam-image").nth(0)).to_have_attribute("alt", "Front Door")
    snapshots = [u for u in asked if "/snapshot?" in u]
    assert snapshots and all(u.startswith(live.url + "/api/widgets/cameras/snapshot?instance=cameras&camera=camera.") for u in snapshots)
    assert not any("ha.local" in u for u in asked)
    assert TOKEN not in page.content() and TOKEN not in f.locator("html").inner_html()


def test_a_ring_takes_the_screen_with_its_camera_alone(page, make_cams):
    live = make_cams()
    page.goto(live.url)
    f = frame(page)
    expect(f.locator(".cam-feed").nth(1)).to_have_attribute("data-cam-state", "live")
    page.wait_for_function("() => window.fgStreamOpen === true")
    live.states["event.front_door_ding"] = "2026-12-06T03:00:00+00:00"
    live.module.poll()
    expect(card(page)).to_have_attribute("data-state", "fullscreen")
    html = f.locator("html")
    expect(html).to_have_attribute("data-cam-focus", "camera.front_door")
    expect(html).to_have_attribute("data-cam-alert", "ring")
    expect(f.locator('.cam-feed[data-camera="camera.front_door"] .cam-badge')).to_have_text("Doorbell")
    expect(f.locator('.cam-feed[data-camera="camera.front_door"]')).to_be_visible()
    expect(f.locator('.cam-feed[data-camera="camera.driveway"]')).to_be_hidden()


def test_motion_the_setting_leaves_out_marks_the_card_only(page, make_cams):
    live = make_cams({"cameras": ["camera.front_door", "camera.driveway"], "takeover": "ring"})
    page.goto(live.url)
    f = frame(page)
    expect(f.locator(".cam-feed").nth(1)).to_have_attribute("data-cam-state", "live")
    page.wait_for_function("() => window.fgStreamOpen === true")
    live.states["binary_sensor.driveway_motion"] = "on"
    live.module.poll()
    feed = f.locator('.cam-feed[data-camera="camera.driveway"]')
    expect(feed).to_have_attribute("data-cam-alert", "motion")
    expect(feed.locator(".cam-badge")).to_have_text("Motion")
    expect(card(page)).not_to_have_attribute("data-state", "fullscreen")
    expect(f.locator("html")).not_to_have_attribute("data-cam-focus", "camera.driveway")


def test_a_page_opened_during_a_takeover_shows_it(page, make_cams):
    live = make_cams()
    live.states["binary_sensor.driveway_motion"] = "on"
    live.module.poll()
    page.goto(live.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-cam-focus", "camera.driveway")
    expect(card(page)).to_have_attribute("data-state", "fullscreen")


def test_a_camera_without_a_picture_says_so_and_the_other_carries_on(page, make_cams):
    live = make_cams()
    live.down.add("camera.driveway")
    page.goto(live.url)
    f = frame(page)
    expect(f.locator('.cam-feed[data-camera="camera.driveway"]')).to_have_attribute("data-cam-state", "lost")
    expect(f.locator('.cam-feed[data-camera="camera.driveway"] .cam-lost')).to_have_text("No picture")
    expect(f.locator('.cam-feed[data-camera="camera.front_door"]')).to_have_attribute("data-cam-state", "live")


@pytest.mark.parametrize("settings,connection,message", [
    ({"cameras": ["camera.front_door"]}, False, "Set up Home Assistant in Settings to show cameras."),
    ({}, True, "Choose cameras for this card in Settings."),
])
def test_what_is_missing_is_said_on_the_card(page, make_cams, settings, connection, message):
    live = make_cams(settings, connection=connection)
    page.goto(live.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-cam-state", "setup")
    expect(f.locator(".cam-empty")).to_have_text(message)


@pytest.mark.parametrize("theme", ["dusk", "instrument", "marquee"])
def test_every_theme_fills_the_card_and_shows_the_label(page, make_cams, theme):
    live = make_cams(theme=theme)
    page.set_viewport_size({"width": 1280, "height": 720})
    page.goto(live.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-style", theme)
    feed = f.locator(".cam-feed").nth(0)
    expect(feed).to_have_attribute("data-cam-state", "live")
    box = feed.bounding_box()
    grid = f.locator(".cam-grid").bounding_box()
    assert box["height"] > grid["height"] * 0.9 and box["width"] > grid["width"] * 0.4
    expect(f.locator(".cam-name").nth(0)).to_be_visible()
    live.states["event.front_door_ding"] = "2026-12-06T03:00:00+00:00"
    live.module.poll()
    expect(f.locator('.cam-feed[data-camera="camera.front_door"] .cam-badge')).to_be_visible()
    expect(card(page)).to_have_attribute("data-state", "fullscreen")
    page.wait_for_timeout(800)  # the card grows to the screen
    full = f.locator('.cam-feed[data-camera="camera.front_door"]').bounding_box()
    assert full["width"] > 1000
