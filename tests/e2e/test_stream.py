"""The stream widget against a faked camera: the browser's requests to cam.test are answered here."""
import base64
import re

import pytest
from playwright.sync_api import expect

from foreground import PACKAGE_DIR

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")

CONFIG = """
widgets:
  - {id: stream, col: 1, row: 1, settings: {url: "http://cam.test/mjpeg", title: Printer}}
  - {id: stream, col: 2, row: 1, settings: {url: "http://cam.test/snap.jpg?size=1", refresh: 1, fit: cover}}
  - {id: stream, col: 3, row: 1, settings: {url: "http://cam.test/CLIP.MP4?x=1"}}
  - {id: stream, col: 4, row: 1, settings: {url: "javascript:alert(1)"}}
  - {id: stream, col: 1, row: 2, settings: {url: "http://cam.test/down"}}
  - {id: stream, col: 2, row: 2, settings: {url: "http://cam.test/feed", kind: video}}
"""


@pytest.fixture
def camera(page, make_live):
    """Opens the display with the camera answering; `camera.down` holds the paths that fail."""
    live = make_live(config_text=CONFIG, widget_dirs=[PACKAGE_DIR / "widgets"])
    down = {"/down"}

    def answer(route):
        path = route.request.url.split("cam.test", 1)[1].split("?", 1)[0]
        if path in down:
            route.abort()
        else:
            route.fulfill(status=200, content_type="image/png", body=PNG)

    page.route("http://cam.test/**", answer)
    page.goto(live.url)
    page.down = down
    return page


def frame(page, instance):
    return page.frame_locator(f'.fg-card[data-instance="{instance}"] iframe')


def object_fit(media):
    return media.evaluate("e => getComputedStyle(e).objectFit")


def test_image_stream_shows_and_fits(camera):
    f = frame(camera, "stream")
    media = f.locator("img.stream-media")
    expect(media).to_have_count(1)
    expect(media).to_have_attribute("src", "http://cam.test/mjpeg")
    expect(media).to_have_attribute("alt", "Printer")
    expect(f.locator("html")).to_have_attribute("data-stream", "playing")
    expect(f.locator("html")).to_have_attribute("data-fit", "contain")
    expect(media).to_be_visible()
    assert object_fit(media) == "contain"
    expect(f.locator(".stream-error")).to_be_hidden()


def test_snapshot_reloads_with_a_cache_buster(camera):
    f = frame(camera, "stream-2")
    media = f.locator("img.stream-media")
    expect(media).to_have_attribute("src", re.compile(r"^http://cam\.test/snap\.jpg\?size=1&_fg=\d+$"))
    first = media.get_attribute("src")
    expect(media).not_to_have_attribute("src", first)
    expect(media).to_have_attribute("src", re.compile(r"^http://cam\.test/snap\.jpg\?size=1&_fg=\d+$"))
    expect(f.locator("html")).to_have_attribute("data-fit", "cover")
    assert object_fit(media) == "cover"


@pytest.mark.parametrize("instance", ["stream-3", "stream-6"])  # by extension, and by kind: video
def test_video_addresses_get_a_muted_looping_video(camera, instance):
    f = frame(camera, instance)
    media = f.locator("video.stream-media")
    expect(media).to_have_count(1)
    expect(f.locator("img")).to_have_count(0)
    assert media.evaluate("e => [e.muted, e.autoplay, e.loop, e.playsInline, e.controls]") == [True, True, True, True, False]


def test_refuses_non_http_address(camera):
    f = frame(camera, "stream-4")
    expect(f.locator(".stream-error")).to_have_text("Only http and https addresses can be shown.")
    expect(f.locator(".stream-media")).to_have_count(0)


def test_no_signal_then_recovers(camera):
    f = frame(camera, "stream-5")
    expect(f.locator("html")).to_have_attribute("data-stream", "error")
    expect(f.locator(".stream-error")).to_have_text("No signal")
    media = f.locator("img.stream-media")
    expect(media).to_be_hidden()
    media.evaluate("e => { e.kept = true; }")
    camera.down.clear()
    expect(f.locator("html")).to_have_attribute("data-stream", "playing", timeout=15000)
    expect(f.locator(".stream-error")).to_be_hidden()
    expect(media).to_be_visible()
    assert media.evaluate("e => e.kept === true")  # the same element, not a new one


# ---- a real camera: route.fulfill cannot hold a connection open, and these cases depend on one ----

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REAL_CONFIG = """
widgets:
  - {id: stream, col: 1, row: 1, settings: {url: "__CAM__/mjpeg"}}
  - {id: stream, col: 2, row: 1, settings: {url: "__CAM__/slow.png", refresh: 1}}
  - {id: stream, col: 3, row: 1, settings: {url: "__CAM__/mjpeg", refresh: 2}}
"""


class Camera(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        cut = self.server.cut
        if self.path.startswith("/slow.png"):
            time.sleep(1.5)  # longer than the widget's refresh of 1 second
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(PNG)))
            self.end_headers()
            self.wfile.write(PNG)
            return
        if cut.is_set():
            self.send_error(503)
            return
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.end_headers()
        try:
            while not cut.is_set():
                self.wfile.write(b"--frame\r\nContent-Type: image/png\r\nContent-Length: %d\r\n\r\n" % len(PNG) + PNG + b"\r\n")
                self.wfile.flush()
                time.sleep(0.1)
        except OSError:
            pass  # the browser went away


@pytest.fixture
def real_camera(page, make_live):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Camera)
    server.daemon_threads = True
    server.cut = threading.Event()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    live = make_live(config_text=REAL_CONFIG.replace("__CAM__", f"http://127.0.0.1:{server.server_port}"),
                     widget_dirs=[PACKAGE_DIR / "widgets"])
    page.goto(live.url)
    yield server
    server.cut.set()
    server.shutdown()


def test_mjpeg_stream_with_refresh_reconnects_after_it_stops(page, real_camera):
    # A browser says nothing when a running MJPEG stream ends, so `refresh` is how one is noticed.
    f = frame(page, "stream-3")
    expect(f.locator("html")).to_have_attribute("data-stream", "playing")
    real_camera.cut.set()  # the camera closes the connection and refuses new ones
    expect(f.locator("html")).to_have_attribute("data-stream", "error")
    expect(f.locator(".stream-error")).to_have_text("No signal")
    real_camera.cut.clear()
    expect(f.locator("html")).to_have_attribute("data-stream", "playing", timeout=15000)


def test_snapshot_slower_than_refresh_still_shows(page, real_camera):
    f = frame(page, "stream-2")
    expect(f.locator("html")).to_have_attribute("data-stream", "playing")
    media = f.locator("img.stream-media")
    first = media.get_attribute("src")
    expect(media).not_to_have_attribute("src", first)  # and it goes on to ask for the next picture
    expect(f.locator("html")).to_have_attribute("data-stream", "playing")


def test_video_that_stops_moving_is_asked_for_again(camera):
    f = frame(camera, "stream-6")  # the fake camera answers a PNG, so the video itself never plays
    expect(f.locator("html")).to_have_attribute("data-stream", "error")
    f.locator("video.stream-media").evaluate("e => e.dispatchEvent(new Event('playing'))")
    expect(f.locator("html")).to_have_attribute("data-stream", "playing")
    expect(f.locator("html")).to_have_attribute("data-stream", "error", timeout=25000)  # its position did not advance
