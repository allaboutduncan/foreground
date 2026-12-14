"""A Yamaha AV receiver on the network, for the control page.

Two APIs, picked by asking: MusicCast units answer the JSON "Yamaha Extended Control" API
(/YamahaExtendedControl/v1), and older RX-V and RX-A units answer only the XML "YNC" API
(/YamahaRemoteControl/ctrl). MusicCast is tried first. Both are turned into one state:

    {"model", "api", "power", "input", "inputs": [{"id", "name"}], "volume": {"value", "min", "max", "step", "text"},
     "mute", "program", "programs": [{"id", "name"}], "tone": None or {"bass", "treble", "min", "max", "step"}}

What a receiver has (inputs, sound programs, ranges) is asked once and kept for FEATURE_SECONDS;
its status is asked every time.

The user can rename inputs and choose which ones the control page offers. Both live in the
connection in foreground.yaml ("names": {id: text}, "shown": [ids], see parse_inputs) and are
applied by arrange(); the receiver is always sent its own ids.
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

# Module level so tests can replace them.
opener = urllib.request.urlopen
clock = time.monotonic

TIMEOUT_SECONDS = 3
FEATURE_SECONDS = 600
PORT = 80
ACTIONS = ("power", "input", "volume", "mute", "program", "bass", "treble")

# YNC volume and tone are tenths of a dB.
YNC_VOLUME = {"min": -805, "max": 165, "step": 5}
YNC_TONE = {"min": -60, "max": 60, "step": 5}
STRAIGHT = "Straight"
# Used when a YNC receiver's desc.xml cannot be read: the programs of the RX-V x75 range.
YNC_PROGRAMS = (
    "Hall in Munich", "Hall in Vienna", "Chamber", "Cellar Club", "The Roxy Theatre", "The Bottom Line",
    "Sports", "Action Game", "Roleplaying Game", "Music Video", "Standard", "Spectacle", "Sci-Fi",
    "Adventure", "Drama", "Mono Movie", "2ch Stereo", "7ch Stereo", "Surround Decoder",
)
NAME_LONGEST = 40   # characters in a name the user gives an input
EXTRA_KEYS = ("names", "shown")   # what the connection holds besides its address
UPPER = {"hdmi", "av", "usb", "aux", "cd", "fm", "am", "dab", "tv", "phono", "optical", "coaxial"}

_lock = threading.Lock()
_known: dict[str, tuple[object, dict, float]] = {}   # base address -> (protocol, features, when asked)


class ReceiverError(Exception):
    """The receiver answered, but refused or did not understand."""


def pretty(identifier: str) -> str:
    """A name for an id the receiver gave no name for: hdmi1 -> HDMI 1, net_radio -> Net Radio."""
    words = re.sub(r"(?<=[a-z])(?=\d)", " ", identifier.replace("_", " ")).split()
    return " ".join(w.upper() if w.lower() in UPPER else w[:1].upper() + w[1:] for w in words) or identifier


def parse_inputs(raw: dict, problems: list[str], where: str) -> dict:
    """The user's input settings from the receiver's connection: {"names": {id: text}, "shown": [ids]}.

    A key is left out when it is absent: no names means the receiver's own, no "shown" means every input.
    An empty name is dropped. Never raises: problems are collected and the bad key is left out.
    """
    found: dict = {}
    names = raw.get("names")
    if names is not None:
        if not isinstance(names, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in names.items()):
            problems.append(f"{where}: 'names' must map input ids to text")
        elif any(len(v.strip()) > NAME_LONGEST for v in names.values()):
            problems.append(f"{where}: an input name is longer than {NAME_LONGEST} characters")
        else:
            found["names"] = {k.strip(): v.strip() for k, v in names.items() if k.strip() and v.strip()}
    shown = raw.get("shown")
    if shown is not None:
        if not isinstance(shown, list) or not all(isinstance(item, str) for item in shown):
            problems.append(f"{where}: 'shown' must be a list of input ids")
        else:
            found["shown"] = list(dict.fromkeys(item.strip() for item in shown if item.strip()))
    return found


def arrange(inputs: list[dict], current: str | None, names: dict | None, shown: list | None) -> list[dict]:
    """The inputs the control page offers, in the receiver's order, under the user's names.

    With "shown" set, only those; the input in use is kept though hidden (marked "hidden"), so the
    page can still show what the receiver is on.
    """
    names = names or {}
    offered = []
    for item in inputs:
        hidden = shown is not None and item["id"] not in shown
        if hidden and item["id"] != current:
            continue
        entry = {"id": item["id"], "name": names.get(item["id"]) or item["name"]}
        if hidden:
            entry["hidden"] = True
        offered.append(entry)
    return offered


def _signed(value: float, unit: str = "") -> str:
    text = f"{value:+.1f}" if isinstance(value, float) else f"{value:+d}"
    if text in ("+0", "+0.0", "-0.0"):
        text = text.lstrip("+-")
    return text + (f" {unit}" if unit else "")


def forget() -> None:
    """Drop what is known of every receiver: the next question asks again. For tests and a changed address."""
    with _lock:
        _known.clear()


# -- MusicCast: Yamaha Extended Control --------------------------------------------------


class Yxc:
    name = "musiccast"

    def __init__(self, base: str):
        self.base = base + "/YamahaExtendedControl/v1"

    def get(self, path: str, params: dict | None = None) -> dict:
        address = self.base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        with opener(urllib.request.Request(address), timeout=TIMEOUT_SECONDS) as response:
            answer = json.loads(response.read().decode("utf-8"))
        if not isinstance(answer, dict):
            raise ReceiverError("The receiver's answer is not a JSON object")
        code = answer.get("response_code")
        if code != 0:
            raise ReceiverError(f"The receiver refused that (code {code})")
        return answer

    def model(self) -> str:
        info = self.get("/system/getDeviceInfo")
        return str(info.get("model_name") or "Yamaha receiver")

    def features(self) -> dict:
        found = self.get("/system/getFeatures")
        zone = next((z for z in found.get("zone", []) if isinstance(z, dict) and z.get("id") == "main"), {})
        try:
            names = self.get("/system/getNameText")
        except Exception:   # names are a nicety: ids will do
            names = {}

        def named(ids, key):
            given = {i.get("id"): i.get("text") for i in names.get(key, []) if isinstance(i, dict)}
            return [{"id": i, "name": str(given.get(i) or pretty(i))} for i in ids if isinstance(i, str)]

        ranges = {r.get("id"): r for r in zone.get("range_step", []) if isinstance(r, dict)}
        volume = ranges.get("volume", {"min": 0, "max": 100, "step": 1})
        functions = zone.get("func_list", [])
        tone = ranges.get("tone_control") if "tone_control" in functions else None
        return {
            "model": self.model(),
            "inputs": named(zone.get("input_list", []), "input_list"),
            "programs": named(zone.get("sound_program_list", []), "sound_program_list") if "sound_program" in functions else [],
            "volume": {k: int(volume.get(k, d)) for k, d in (("min", 0), ("max", 100), ("step", 1))},
            "tone": {k: int(tone.get(k, d)) for k, d in (("min", -12), ("max", 12), ("step", 1))} if tone else None,
        }

    def status(self, features: dict) -> dict:
        status = self.get("/main/getStatus")
        volume = int(status.get("volume") or 0)
        actual = status.get("actual_volume") if isinstance(status.get("actual_volume"), dict) else None
        if actual and isinstance(actual.get("value"), (int, float)):
            text = f"{float(actual['value']):.1f} {actual.get('unit') or 'dB'}"
        else:
            text = str(volume)
        tone = status.get("tone_control") if isinstance(status.get("tone_control"), dict) else {}
        return {
            "power": status.get("power") == "on",
            "input": status.get("input"),
            "volume": volume, "volume_text": text,
            "mute": status.get("mute") is True,
            "program": status.get("sound_program"),
            "bass": int(tone.get("bass") or 0), "treble": int(tone.get("treble") or 0),
        }

    def tone_text(self, value: int) -> str:
        return _signed(value)

    def act(self, action: str, value) -> None:
        if action == "power":
            self.get("/main/setPower", {"power": "on" if value else "standby"})
        elif action == "input":
            self.get("/main/setInput", {"input": value})
        elif action == "volume":
            self.get("/main/setVolume", {"volume": value})
        elif action == "mute":
            self.get("/main/setMute", {"enable": "true" if value else "false"})
        elif action == "program":
            self.get("/main/setSoundProgram", {"program": value})
        elif action in ("bass", "treble"):
            self.get("/main/setToneControl", {"mode": "manual", action: value})


# -- older RX-V and RX-A: YNC XML ---------------------------------------------------------


class Ync:
    name = "ync"

    def __init__(self, base: str):
        self.base = base

    def send(self, cmd: str, body: str) -> ET.Element:
        payload = f'<?xml version="1.0" encoding="utf-8"?><YAMAHA_AV cmd="{cmd}">{body}</YAMAHA_AV>'.encode("utf-8")
        ask = urllib.request.Request(
            self.base + "/YamahaRemoteControl/ctrl", data=payload, headers={"Content-Type": "text/xml; charset=UTF-8"}, method="POST"
        )
        with opener(ask, timeout=TIMEOUT_SECONDS) as response:
            root = ET.fromstring(response.read())
        if root.tag != "YAMAHA_AV":
            raise ReceiverError("The receiver's answer is not YNC XML")
        if root.get("RC") not in (None, "0"):
            raise ReceiverError(f"The receiver refused that (code {root.get('RC')})")
        return root

    def model(self) -> str:
        root = self.send("GET", "<System><Config>GetParam</Config></System>")
        return (root.findtext(".//Model_Name") or "Yamaha receiver").strip()

    def programs(self) -> list[str]:
        """The Main Zone's sound programs, as its desc.xml lists them."""
        try:
            with opener(urllib.request.Request(self.base + "/YamahaRemoteControl/desc.xml"), timeout=TIMEOUT_SECONDS) as response:
                desc = ET.fromstring(response.read())
        except Exception:
            return list(YNC_PROGRAMS)
        zone = desc.find('.//*[@YNC_Tag="Main_Zone"]')
        for element in (zone if zone is not None else desc).iter():
            if element.get("Title_1") != "Program":
                continue
            for put in element:
                if not put.tag.startswith("Put"):
                    continue
                param = put.find("Param_1")
                found = [d.text.strip() for d in (param.iter("Direct") if param is not None else []) if d.text and d.text.strip()]
                if found:
                    return found
        return list(YNC_PROGRAMS)

    def features(self) -> dict:
        root = self.send("GET", "<Main_Zone><Input><Input_Sel_Item>GetParam</Input_Sel_Item></Input></Main_Zone>")
        inputs = []
        items = root.find(".//Input_Sel_Item")
        for item in list(items) if items is not None else []:
            param = (item.findtext("Param") or "").strip()
            if param:
                inputs.append({"id": param, "name": (item.findtext("Title") or "").strip() or param})
        programs = [{"id": STRAIGHT, "name": STRAIGHT}] + [{"id": p, "name": p} for p in self.programs() if p != STRAIGHT]
        status = self.send("GET", "<Main_Zone><Basic_Status>GetParam</Basic_Status></Main_Zone>")
        has_tone = status.find(".//Sound_Video/Tone/Bass/Val") is not None
        return {
            "model": self.model(),
            "inputs": inputs,
            "programs": programs,
            "volume": dict(YNC_VOLUME),
            "tone": dict(YNC_TONE) if has_tone else None,
        }

    @staticmethod
    def _number(root: ET.Element, path: str) -> int:
        try:
            return int((root.findtext(path) or "0").strip())
        except ValueError:
            return 0

    def status(self, features: dict) -> dict:
        root = self.send("GET", "<Main_Zone><Basic_Status>GetParam</Basic_Status></Main_Zone>")
        volume = self._number(root, ".//Volume/Lvl/Val")
        straight = (root.findtext(".//Program_Sel/Current/Straight") or "").strip() == "On"
        return {
            "power": (root.findtext(".//Power_Control/Power") or "").strip() == "On",
            "input": (root.findtext(".//Input/Input_Sel") or "").strip(),
            "volume": volume, "volume_text": f"{volume / 10:.1f} dB",
            "mute": (root.findtext(".//Volume/Mute") or "").strip() == "On",
            "program": STRAIGHT if straight else (root.findtext(".//Program_Sel/Current/Sound_Program") or "").strip(),
            "bass": self._number(root, ".//Sound_Video/Tone/Bass/Val"),
            "treble": self._number(root, ".//Sound_Video/Tone/Treble/Val"),
        }

    def tone_text(self, value: int) -> str:
        return _signed(value / 10, "dB")

    def act(self, action: str, value) -> None:
        zone = "<Main_Zone>{}</Main_Zone>"
        if action == "power":
            body = f"<Power_Control><Power>{'On' if value else 'Standby'}</Power></Power_Control>"
        elif action == "input":
            body = f"<Input><Input_Sel>{escape(value)}</Input_Sel></Input>"
        elif action == "volume":
            body = f"<Volume><Lvl><Val>{value}</Val><Exp>1</Exp><Unit>dB</Unit></Lvl></Volume>"
        elif action == "mute":
            body = f"<Volume><Mute>{'On' if value else 'Off'}</Mute></Volume>"
        elif action == "program":
            current = "<Straight>On</Straight>" if value == STRAIGHT else f"<Straight>Off</Straight><Sound_Program>{escape(value)}</Sound_Program>"
            body = f"<Surround><Program_Sel><Current>{current}</Current></Program_Sel></Surround>"
        else:
            tag = "Bass" if action == "bass" else "Treble"
            body = f"<Sound_Video><Tone><{tag}><Val>{value}</Val><Exp>1</Exp><Unit>dB</Unit></{tag}></Tone></Sound_Video>"
        self.send("PUT", zone.format(body))


# -- the receiver -------------------------------------------------------------------------


class Yamaha:
    """The connection's client: ping() for the settings page, state() and act() for the control page."""

    def __init__(self, url: str):
        from .connections import base_url  # here, not at the top: connections imports this module

        base = base_url(url, PORT)
        if base is None:
            raise ValueError("The receiver has no address")
        self.base = base

    def _detect(self):
        """The API this receiver answers, MusicCast first."""
        failure = None
        for kind in (Yxc, Ync):
            protocol = kind(self.base)
            try:
                protocol.model()
                return protocol
            except urllib.error.URLError as exc:
                if not isinstance(exc, urllib.error.HTTPError):
                    raise   # nothing answered at all: the other API will not either
                failure = exc
            except (ReceiverError, ValueError, ET.ParseError, UnicodeDecodeError) as exc:
                failure = exc
        raise ReceiverError("Something answered, but not as a Yamaha receiver") from failure

    def _known(self, fresh: bool = False):
        with _lock:
            known = _known.get(self.base)
        if known and not fresh and clock() - known[2] < FEATURE_SECONDS:
            return known[0], known[1]
        protocol = known[0] if known else self._detect()
        features = protocol.features()
        with _lock:
            _known[self.base] = (protocol, features, clock())
        return protocol, features

    def ping(self) -> str:
        """The model name, once the receiver has answered. Raises otherwise."""
        protocol, features = self._known(fresh=True)
        return f"{features['model']} ({'MusicCast' if protocol.name == 'musiccast' else 'YNC'})"

    def inputs(self) -> list[dict]:
        """The receiver's inputs under its own names, [{"id", "name"}]. Raises when it cannot be asked."""
        try:
            return list(self._known()[1]["inputs"])
        except Exception:
            with _lock:
                _known.pop(self.base, None)
            raise

    def state(self) -> dict:
        try:
            protocol, features = self._known()
            status = protocol.status(features)
        except Exception:
            with _lock:
                _known.pop(self.base, None)   # it may have been swapped or updated: ask again next time
            raise
        tone = features["tone"]
        return {
            "model": features["model"],
            "api": protocol.name,
            "power": status["power"],
            "input": status["input"],
            "inputs": features["inputs"],
            "volume": {**features["volume"], "value": status["volume"], "text": status["volume_text"]},
            "mute": status["mute"],
            "program": status["program"],
            "programs": features["programs"],
            "tone": None if tone is None else {
                **tone,
                "bass": {"value": status["bass"], "text": protocol.tone_text(status["bass"])},
                "treble": {"value": status["treble"], "text": protocol.tone_text(status["treble"])},
            },
        }

    def act(self, action: str, value) -> None:
        """Do one thing. ValueError when the action or value is not one this receiver takes."""
        if action not in ACTIONS:
            raise ValueError(f"unknown action '{action}'")
        protocol, features = self._known()
        if action in ("power", "mute"):
            if not isinstance(value, bool):
                raise ValueError(f"{action} takes true or false")
        elif action in ("input", "program"):
            choices = features["inputs" if action == "input" else "programs"]
            if not isinstance(value, str) or value not in {c["id"] for c in choices}:
                raise ValueError(f"this receiver has no {action} '{value}'")
        else:
            limits = features["volume"] if action == "volume" else features["tone"]
            if limits is None:
                raise ValueError("this receiver has no tone control")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{action} takes a number")
            step = limits["step"] or 1
            value = int(round((min(max(value, limits["min"]), limits["max"]) - limits["min"]) / step) * step + limits["min"])
        protocol.act(action, value)
