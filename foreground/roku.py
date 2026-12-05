"""A Roku TV through Roku's External Control Protocol (ECP): plain HTTP on port 8060, no sign-in.

The control page never talks to the TV itself: routes/roku.py proxies every request through this client.
"""
from __future__ import annotations

import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ElementTree

# Module level so tests can replace them.
opener = urllib.request.urlopen
clock = time.monotonic

PORT = 8060
TIMEOUT_SECONDS = 5
MAX_ANSWER_BYTES = 512 * 1024
SOURCES_SECONDS = 60   # the list of inputs and apps changes rarely

# The keys the panel may send. Roku documents all but PowerOn, which Roku TVs accept.
KEYS = frozenset({
    "Home", "Back", "Select", "Up", "Down", "Left", "Right", "Play", "Rev", "Fwd", "InstantReplay", "Info",
    "VolumeUp", "VolumeDown", "VolumeMute", "PowerOn", "PowerOff",
})
APP_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")

_sources: dict[str, tuple[float, list[dict]]] = {}   # base address -> (when, sources)
_lock = threading.Lock()


def forget() -> None:
    """Drop the cached source lists (tests, and a changed address)."""
    with _lock:
        _sources.clear()


def _text(root, tag: str) -> str:
    node = root.find(tag)
    return (node.text or "").strip() if node is not None else ""


def _input_order(source: dict) -> tuple:
    """HDMI 1 to 4, then AV, then Live TV (the tuner), then anything else."""
    match = re.fullmatch(r"tvinput\.hdmi(\d+)", source["id"])
    if match:
        return (0, int(match.group(1)))
    return (1 if source["id"].startswith("tvinput.cvbs") or source["id"].startswith("tvinput.av") else 2, 0)


class Roku:
    def __init__(self, url: str):
        from .connections import base_url  # here, not at the top: connections imports this module

        base = base_url(url, PORT)
        if base is None:
            raise ValueError("The Roku has no address")
        self.base = base

    # -- talking to the TV --

    def _ask(self, path: str, method: str = "GET"):
        request = urllib.request.Request(self.base + path, data=b"" if method == "POST" else None, method=method)
        with opener(request, timeout=TIMEOUT_SECONDS) as response:
            body = response.read(MAX_ANSWER_BYTES + 1)
        if len(body) > MAX_ANSWER_BYTES:
            raise ValueError("The Roku's answer is too large")
        return body

    def _xml(self, path: str, root_tag: str):
        try:
            root = ElementTree.fromstring(self._ask(path))
        except ElementTree.ParseError:
            raise ValueError("Something answered, but not as a Roku. Is this the right address?") from None
        if root.tag != root_tag:
            raise ValueError("Something answered, but not as a Roku. Is this the right address?")
        return root

    def device_info(self) -> dict:
        root = self._xml("/query/device-info", "device-info")
        name = _text(root, "friendly-device-name") or _text(root, "user-device-name") or _text(root, "model-name") or "Roku"
        mode = _text(root, "power-mode")
        return {
            "name": name,
            "power": "on" if mode in ("", "PowerOn") else "off",   # DisplayOff, Ready, Headless, Suspend
            "tv": _text(root, "is-tv").lower() == "true",
        }

    def sources(self) -> list[dict]:
        """The TV's inputs (HDMI order, Live TV last), then its apps by name. Cached for a minute."""
        with _lock:
            cached = _sources.get(self.base)
            if cached and clock() - cached[0] < SOURCES_SECONDS:
                return cached[1]
        root = self._xml("/query/apps", "apps")
        inputs, apps = [], []
        for app in root.findall("app"):
            app_id, name, kind = app.get("id") or "", (app.text or "").strip(), app.get("type")
            if not APP_ID.fullmatch(app_id) or not name:
                continue
            if kind == "tvin":
                inputs.append({"id": app_id, "name": name, "kind": "input"})
            elif kind == "appl":
                apps.append({"id": app_id, "name": name, "kind": "app"})
        found = sorted(inputs, key=_input_order) + sorted(apps, key=lambda a: a["name"].lower())
        with _lock:
            _sources[self.base] = (clock(), found)
        return found

    def active(self) -> dict:
        """What is on screen: {"id", "name"}; the home screen has no id."""
        app = self._xml("/query/active-app", "active-app").find("app")
        if app is None:
            return {"id": None, "name": ""}
        return {"id": app.get("id") or None, "name": (app.text or "").strip()}

    # -- what the routes use --

    def ping(self) -> str:
        """The TV's name when a Roku answers at the address. Raises otherwise."""
        return self.device_info()["name"]

    def state(self) -> dict:
        info = self.device_info()
        return {**info, "active": self.active(), "sources": self.sources()}

    def key(self, key: str) -> None:
        if key not in KEYS:
            raise ValueError(f"'{key}' is not a key the panel sends")
        self._ask("/keypress/" + key, "POST")

    @staticmethod
    def explain(exc: Exception) -> str:
        return explain(exc)

    def launch(self, app_id: str) -> None:
        if not APP_ID.fullmatch(app_id):
            raise ValueError(f"'{app_id}' is not an app id")
        self._ask("/launch/" + urllib.parse.quote(app_id, safe="."), "POST")


def explain(exc: Exception) -> str:
    """A failure in words for the panel."""
    if isinstance(exc, urllib.error.HTTPError) and exc.code in (401, 403):
        return ("The Roku refused. On the TV, turn on Settings, System, Advanced system settings, "
                "Control by mobile apps.")
    from .connections import explain as generic
    return generic(exc)
