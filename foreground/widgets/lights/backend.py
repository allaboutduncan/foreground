"""Lights backend: colours lights to match the cover of whatever is playing.

Lights are reached over MQTT. They are found through Home Assistant MQTT discovery, as govee2mqtt
announces them (any light in Home Assistant's JSON schema with RGB colour works the same way), and
they are told what to do with JSON commands on their command topics. The broker is the "mqtt"
connection, entered on the settings page next to Home Assistant; its password is never sent to a
page. Without it, these environment variables are read instead:

  GOVEE_MQTT_HOST, GOVEE_MQTT_PORT (1883), GOVEE_MQTT_USER, GOVEE_MQTT_PASSWORD,
  GOVEE_MQTT_DISCOVERY_PREFIX (homeassistant)

The lights to sync and whether syncing is on are this widget's settings (`lights`, `sync`); the
settings page offers the lights it has found through GET /lights.

What is playing comes from the other widgets: now-playing (record-pi) through its events and `/now`,
spotify, jellyfin and lastfm through their `/state`. This runs whether or not the widget is placed.

On a new cover, each chosen light that is on fades to the cover's colour; its brightness is never
sent, so it keeps its own. A light ticked under `music_lights` instead turns on one of its own music
modes while the record player (now-playing) leads: lights with a microphone, such as Govee's H618A,
then move with the record by themselves, from one command. govee2mqtt lists those modes among a
light's effects as "Music: <mode>", and only when it has a Govee API key, because it sets them through
Govee's cloud (platform_api.rs); over the LAN it cannot. The state each light had before is kept, and once nothing has played for
`idle_seconds` (or syncing is switched off, or the light is unticked) the light is put back.
"""
import colorsys
import io
import json
import math
import os
import threading
import time
import urllib.request
import uuid
from collections import OrderedDict

from flask import jsonify

# Module level so tests can replace them.
clock = time.time
sleep = time.sleep
opener = urllib.request.urlopen
environ = os.environ


def spawn(work) -> None:
    """Run work off the caller's thread."""
    threading.Thread(target=work, daemon=True).start()


def make_client(client_id: str):
    """An MQTT client. Imported here so a missing package is reported on the card, not as a failed widget."""
    import paho.mqtt.client as mqtt

    return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)


SOURCES = ("now-playing", "spotify", "jellyfin", "lastfm")
SOURCE_NAMES = {"now-playing": "Now Playing", "spotify": "Spotify", "jellyfin": "Jellyfin", "lastfm": "Last.fm"}
TICK_SECONDS = 2
ASK_AGAIN_FROM_LIST = 20   # the settings page asks for the list every few seconds while it is empty
LIST_WAIT_SECONDS = 3   # how long the settings page's list waits for a broker just saved to announce its lights
HEARD_FOR = 90               # seconds a now-playing event counts as something playing
STEP_SECONDS = 0.25          # one fade step, so four commands a second to each light
MAX_FADE_SECONDS = 30
MAX_IDLE_SECONDS = 24 * 3600
COVER_MAX_BYTES = 8 * 1024 * 1024
COVER_TIMEOUT = 8
ASK_AGAIN_AFTER = 10         # seconds before asking again for lights whose state never came
ASKS_PER_CONNECTION = 3
COVER_RETRY_AFTER = 60       # seconds before a cover that could not be read is tried again
KEPT_COVERS = 64
MAX_CHOSEN = 100
MUSIC_PREFIX = "Music: "     # how govee2mqtt names a music mode among a light's effects
PREFERRED_MUSIC = ("Energic", "Rhythm", "Dynamic", "Spectrum")   # when the chosen mode is not one the light has
MAX_MUSIC_MODES = 30
USER_AGENT = "Foreground (https://github.com/allaboutduncan/foreground)"

# Colour picking.
PALETTE_SIZE = 12
MIN_SHARE = 0.02             # a colour must cover 2% of the cover to be picked as the most vivid
MIN_SATURATION = 0.22        # below this a colour is grey (or white)
MIN_VALUE = 0.18             # below this a colour is black
FALLBACK = (255, 180, 107)   # warm white, about 2700 K, for a cover with no colour at all


# -- colour ----------------------------------------------------------------------------------------

def palette(data: bytes) -> list:
    """The cover's main colours, most common first: [((r, g, b), share of the picture)]."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as image:
        image.draft("RGB", (128, 128))      # a JPEG decodes small, which is fast
        image = image.convert("RGB")
        image.thumbnail((64, 64))
        quantized = image.quantize(colors=PALETTE_SIZE, method=Image.Quantize.MEDIANCUT)
        colours = quantized.getpalette() or []
        counts = quantized.getcolors() or []
    total = sum(count for count, _ in counts) or 1
    found = [(tuple(colours[index * 3:index * 3 + 3]), count / total) for count, index in counts]
    return sorted(found, key=lambda entry: -entry[1])


def _hsv(rgb) -> tuple:
    return colorsys.rgb_to_hsv(*(channel / 255 for channel in rgb))


def neutral(rgb) -> bool:
    """Black, white or grey: nothing a light could show as a colour."""
    _, saturation, value = _hsv(rgb)
    return value < MIN_VALUE or saturation < MIN_SATURATION


def full(rgb) -> tuple:
    """The same hue and saturation at full strength. The light's brightness, not the colour, sets how bright it is."""
    hue, saturation, _ = _hsv(rgb)
    return tuple(round(channel * 255) for channel in colorsys.hsv_to_rgb(hue, saturation, 1.0))


def pick(colours: list) -> tuple:
    """(colour, how): the most common colour, else the most vivid one, else warm white."""
    if colours and not neutral(colours[0][0]):
        return full(colours[0][0]), "dominant"
    vivid = [rgb for rgb, share in colours if share >= MIN_SHARE and not neutral(rgb)]
    if vivid:
        best = max(vivid, key=lambda rgb: _hsv(rgb)[1] * _hsv(rgb)[2])
        return full(best), "vivid"
    return FALLBACK, "fallback"


def hex_colour(rgb) -> str:
    return "#%02x%02x%02x" % tuple(rgb)


def mired_rgb(mireds) -> tuple:
    """Roughly the colour of white light at a colour temperature, for the start of a fade."""
    kelvin = max(1000, min(40000, 1_000_000 / max(1, mireds))) / 100
    red = 255 if kelvin <= 66 else 329.7 * (kelvin - 60) ** -0.1332
    green = 99.47 * math.log(kelvin) - 161.12 if kelvin <= 66 else 288.12 * (kelvin - 60) ** -0.0755
    blue = 255 if kelvin >= 66 else (0 if kelvin <= 19 else 138.52 * math.log(kelvin - 10) - 305.04)
    return tuple(int(max(0, min(255, channel))) for channel in (red, green, blue))


def _rgb(value) -> tuple | None:
    if not isinstance(value, dict):
        return None
    channels = [value.get(key) for key in ("r", "g", "b")]
    if all(isinstance(c, int) and not isinstance(c, bool) and 0 <= c <= 255 for c in channels):
        return tuple(channels)
    return None


def shown(state: dict | None) -> tuple | None:
    """The colour a light shows now, as near as its state says."""
    if not state:
        return None
    rgb = _rgb(state.get("color"))
    if state.get("color_mode") == "color_temp" and isinstance(state.get("color_temp"), (int, float)):
        return mired_rgb(state["color_temp"])
    return rgb


def mix(start, end, part: float) -> tuple:
    return tuple(round(a + (b - a) * part) for a, b in zip(start, end))


# -- discovery -------------------------------------------------------------------------------------

def parse_config(payload: bytes) -> dict | None:
    """A light we can colour and read back, from its discovery config; None for anything else.

    Needs the JSON schema, RGB colour, a command topic and a state topic. Optimistic lights (govee2mqtt's
    segments) report no state, so they could not be put back, and are left out.
    """
    try:
        config = json.loads(payload)
    except ValueError:
        return None
    if not isinstance(config, dict) or config.get("schema") != "json" or config.get("optimistic") is True:
        return None
    command, state_topic = config.get("command_topic"), config.get("state_topic")
    modes = config.get("supported_color_modes")
    rgb = (isinstance(modes, list) and any(m in ("rgb", "rgbw", "rgbww", "hs", "xy") for m in modes)) or config.get("rgb") is True
    unique = config.get("unique_id")
    if not (rgb and isinstance(command, str) and command and isinstance(state_topic, str) and state_topic and isinstance(unique, str) and unique):
        return None
    if any(char in command + state_topic for char in "+#"):
        return None
    device = config.get("device") if isinstance(config.get("device"), dict) else {}
    device_name = device.get("name") if isinstance(device.get("name"), str) else ""
    own_name = config.get("name") if isinstance(config.get("name"), str) else ""
    name = " ".join(part for part in (device_name.strip(), own_name.strip()) if part) or unique
    availability = config.get("availability_topic")
    effects = config.get("effect_list") if isinstance(config.get("effect_list"), list) else []
    music = [e[len(MUSIC_PREFIX):].strip()[:60] for e in effects if isinstance(e, str) and e.startswith(MUSIC_PREFIX) and e[len(MUSIC_PREFIX):].strip()]
    return {
        "id": unique[:200],
        "name": name[:100],
        "area": device.get("suggested_area")[:100] if isinstance(device.get("suggested_area"), str) else None,
        "command": command,
        "state_topic": state_topic,
        "availability": availability if isinstance(availability, str) and availability and "+" not in availability and "#" not in availability else None,
        "online": config.get("payload_available") if isinstance(config.get("payload_available"), str) else "online",
        "music": list(dict.fromkeys(music))[:MAX_MUSIC_MODES],
    }


def music_mode(modes: list, wanted) -> str | None:
    """The music mode to use on a light with these modes: the one asked for, else a lively one it has, else its first."""
    if not modes:
        return None
    by_name = {mode.casefold(): mode for mode in modes}
    asked = wanted.strip().casefold() if isinstance(wanted, str) else ""
    for name in (asked, *(p.casefold() for p in PREFERRED_MUSIC)):
        if name and name in by_name:
            return by_name[name]
    return modes[0]


def restore_plan(saved: dict, now_state: dict | None):
    """How to put a light back: ("fade", rgb), ("send", command) or None when it is off now or nothing is known."""
    if not now_state or now_state.get("state") != "ON":
        return None   # turned off while synced: leave it off
    effect = saved.get("effect")
    if isinstance(effect, str) and effect.strip():
        return ("send", {"state": "ON", "effect": effect})
    if saved.get("color_mode") == "color_temp" and isinstance(saved.get("color_temp"), (int, float)) and not isinstance(saved.get("color_temp"), bool):
        return ("send", {"state": "ON", "color_temp": int(saved["color_temp"])})
    rgb = _rgb(saved.get("color"))
    return ("fade", rgb) if rgb else None


# -- the widget ------------------------------------------------------------------------------------

def setup(ctx):
    lock = threading.RLock()
    busy = threading.Lock()                  # one tick at a time
    catalog_path = ctx.data_dir / "lights.json"

    lights = {}       # id -> discovered light, plus "state" (dict or None) and "available" (bool or None)
    sync = {"source": None, "leader": None, "track": None, "cover": None, "color": None, "how": None, "playing_at": None,
            "taken": {}, "applied": {}, "generation": 0}
    seen = {}         # source -> (what it plays, since when)
    heard = {"at": None}
    covers = OrderedDict()   # url -> {"color", "how"} or {"failed_at"}
    link = {"client": None, "connected": False, "error": None, "subscribed": set(), "shown": None, "asked_at": None, "asks": 0,
            "broker": None, "signature": None}
    connecting = threading.Lock()

    def read_json(path, default):
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            return default

    def write_json(path, value) -> None:
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(value))
        temp.replace(path)

    for entry in read_json(catalog_path, []) if isinstance(read_json(catalog_path, []), list) else []:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str) and isinstance(entry.get("command"), str):
            music = entry.get("music") if isinstance(entry.get("music"), list) else []
            lights[entry["id"]] = {**entry, "music": [m for m in music if isinstance(m, str)], "state": None, "available": None}

    # -- the broker ----------------------------------------------------------------------------

    def from_environment() -> dict | None:
        host = (environ.get("GOVEE_MQTT_HOST") or "").strip()
        if not host:
            return None
        try:
            port = int(environ.get("GOVEE_MQTT_PORT") or 1883)
        except ValueError:
            port = 1883
        return {
            "host": host, "port": port,
            "user": (environ.get("GOVEE_MQTT_USER") or "").strip() or None,
            "password": environ.get("GOVEE_MQTT_PASSWORD") or None,
            "prefix": (environ.get("GOVEE_MQTT_DISCOVERY_PREFIX") or "homeassistant").strip().strip("/") or "homeassistant",
            "from": "environment",
        }

    def broker() -> dict | None:
        """The broker to use: the mqtt connection from the settings page, else the environment's. None when there is none."""
        connection = ctx.connection("mqtt")
        if connection is not None:
            return {"host": connection.host, "port": connection.port, "user": connection.user,
                    "password": connection.password, "prefix": connection.prefix, "from": "settings"}
        return from_environment()

    def prefix() -> str:
        return (link["broker"] or {}).get("prefix") or "homeassistant"

    def publish(topic: str, payload) -> None:
        client = link["client"]
        if client is not None:
            client.publish(topic, json.dumps(payload) if isinstance(payload, dict) else payload)

    def subscribe_light(light: dict) -> None:
        client = link["client"]
        for topic in (light["state_topic"], light.get("availability")):
            if topic and topic not in link["subscribed"] and client is not None:
                link["subscribed"].add(topic)
                client.subscribe(topic)

    def ask_for_lights() -> bool:
        """Ask govee2mqtt (and anything else that uses discovery) to announce its lights and their state again."""
        if not link["connected"]:
            return False
        link.update(asked_at=clock(), asks=link["asks"] + 1)
        publish(f"{prefix()}/status", "online")
        return True

    def ask_again_if_states_are_missing() -> None:
        """A light announced before we listened to its state topic reported its state unheard: ask once more."""
        with lock:
            missing = any(light["state"] is None for light in lights.values())
            due = link["asked_at"] is None or clock() - link["asked_at"] >= ASK_AGAIN_AFTER
            if not (missing and due and link["asks"] < ASKS_PER_CONNECTION):
                return
        ask_for_lights()

    def on_connect(client, userdata, flags, reason_code, properties=None):
        if client is not link["client"]:   # a client for a broker no longer used
            return
        if getattr(reason_code, "is_failure", False):
            with lock:
                link.update(connected=False, error=f"The broker refused the connection: {reason_code}")
            return
        with lock:
            link.update(connected=True, error=None, subscribed=set(), asks=0)
            client.subscribe(f"{prefix()}/light/+/config")
            for light in list(lights.values()):
                subscribe_light(light)
        ask_for_lights()   # govee2mqtt does not retain configs or states

    def on_disconnect(client, userdata, flags, reason_code, properties=None):
        if client is not link["client"]:
            return
        with lock:
            link["connected"] = False
            if getattr(reason_code, "is_failure", True) and not link["error"]:
                link["error"] = "Lost the broker; trying again"

    def save_catalog() -> None:
        keep = ("id", "name", "area", "command", "state_topic", "availability", "online", "music")
        try:
            write_json(catalog_path, [{k: light.get(k) for k in keep} for light in lights.values()])
        except OSError:
            ctx.log.warning("could not save the list of lights")

    def on_message(client, userdata, message):
        if client is not link["client"]:
            return
        try:
            handle(message.topic, message.payload)
        except Exception:  # one odd message must not stop the client's thread
            ctx.log.exception("could not read a message on %s", message.topic)

    def handle(topic: str, payload: bytes) -> None:
        parts = topic.split("/")
        with lock:
            if topic.startswith(f"{prefix()}/light/") and parts[-1] == "config":
                found = parse_config(payload) if payload else None
                unique = None
                if found is None and payload:
                    return
                if found is None:   # an empty config removes the light it named
                    unique = next((lid for lid, light in lights.items() if f"/{lid}/" in topic), None)
                    if unique:
                        lights.pop(unique, None)
                        save_catalog()
                    return
                old = lights.get(found["id"])
                kept = {"state": old.get("state"), "available": old.get("available")} if old else {"state": None, "available": None}
                lights[found["id"]] = {**found, **kept}
                subscribe_light(lights[found["id"]])
                if not old or any(old.get(k) != found[k] for k in found):
                    save_catalog()
                return
            text = payload.decode("utf-8", errors="replace").strip()
            for light in lights.values():
                if topic == light["state_topic"]:
                    try:
                        state = json.loads(text)
                    except ValueError:
                        continue
                    if isinstance(state, dict):
                        light["state"] = state
                        light["available"] = True if light["available"] is None else light["available"]
                if topic == light.get("availability"):
                    light["available"] = text == light.get("online", "online")

    def signature(settings: dict | None):
        return None if settings is None else tuple(settings.get(k) for k in ("host", "port", "user", "password", "prefix"))

    def configure(client, settings: dict) -> None:
        if settings["user"]:
            client.username_pw_set(settings["user"], settings["password"])

    def connect(settings: dict | None) -> None:
        link.update(broker=settings, signature=signature(settings), connected=False, error=None, subscribed=set(), asks=0)
        if settings is None:
            return
        try:
            client = make_client(f"foreground-lights-{uuid.uuid4().hex[:8]}")
        except ImportError:
            link["error"] = "The paho-mqtt package is not installed"
            ctx.log.error("lights: the paho-mqtt package is not installed")
            return
        configure(client, settings)
        client.on_connect = on_connect
        client.on_disconnect = on_disconnect
        client.on_message = on_message
        client.reconnect_delay_set(1, 30)
        link["client"] = client
        try:
            client.connect_async(settings["host"], settings["port"], keepalive=60)
            client.loop_start()
        except Exception as exc:  # a name that cannot be looked up, and the like: the loop keeps trying
            link["error"] = f"{type(exc).__name__}: {exc}"
            ctx.log.warning("lights: could not reach the broker: %s", exc)

    def disconnect() -> None:
        client, link["client"] = link["client"], None
        if client is not None:
            try:
                client.disconnect()
                client.loop_stop()
            except Exception:  # it was going away anyway
                pass

    def follow_broker() -> None:
        """Connect to the broker in use, and again whenever it is changed."""
        with connecting:
            settings = broker()
            if signature(settings) == link["signature"] and (settings is None or link["client"] is not None or link["error"]):
                return
            disconnect()
            connect(settings)

    # -- what is playing -----------------------------------------------------------------------

    def playing_now(settings: dict, now: float) -> dict | None:
        """The source that started playing last, with its cover: {"source", "cover", "title", "artist"}."""
        wanted = settings.get("sources")
        wanted = [s for s in (wanted if isinstance(wanted, list) else SOURCES) if s in SOURCES]
        found = []
        for name in wanted:
            if name == "now-playing":
                if heard["at"] is None or now - heard["at"] > HEARD_FOR:
                    continue
                answer = ctx.read("now-playing", "now") or {}
                track = answer.get("track") if isinstance(answer, dict) else None
                cover = track.get("art_url") if isinstance(track, dict) else None
            else:
                answer = ctx.read(name, "state") or {}
                track = answer.get("track") if isinstance(answer, dict) and answer.get("playing") is True else None
                if isinstance(track, dict) and track.get("paused") is True:
                    track = None
                cover = track.get("image") if isinstance(track, dict) else None
            if not isinstance(track, dict):
                continue
            cover = cover if isinstance(cover, str) and cover.startswith(("https://", "http://")) else None
            title = track.get("title") if isinstance(track.get("title"), str) else None
            artist = track.get("artist") if isinstance(track.get("artist"), str) else None
            key = (cover, title, artist)
            before = seen.get(name)
            since = before[1] if before and before[0] == key else now
            seen[name] = (key, since)
            found.append({"source": name, "cover": cover, "title": title, "artist": artist, "since": since})
        for name in list(seen):
            if name not in {entry["source"] for entry in found}:
                seen.pop(name)
        return max(found, key=lambda entry: entry["since"]) if found else None

    def colour_of(url: str):
        """(colour, how) for a cover, from memory or by fetching it; None when it cannot be read."""
        with lock:
            have = covers.get(url)
            if have and ("color" in have or clock() - have["failed_at"] < COVER_RETRY_AFTER):
                return (have["color"], have["how"]) if "color" in have else None
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "image/*"})
            with opener(req, timeout=COVER_TIMEOUT) as response:
                data = response.read(COVER_MAX_BYTES + 1)
            if len(data) > COVER_MAX_BYTES:
                raise ValueError("the cover is too large")
            colour, how = pick(palette(data))
            entry = {"color": colour, "how": how}
        except Exception as exc:  # unreachable, refused, not a picture
            ctx.log.warning("could not read a cover for its colour: %s", type(exc).__name__)
            entry = {"failed_at": clock()}
        with lock:
            covers.pop(url, None)
            covers[url] = entry
            while len(covers) > KEPT_COVERS:
                covers.popitem(last=False)
        return (entry["color"], entry["how"]) if "color" in entry else None

    # -- syncing -------------------------------------------------------------------------------

    def chosen_lights(settings: dict, key: str = "lights") -> list:
        wanted = settings.get(key)
        return list(dict.fromkeys(i for i in wanted if isinstance(i, str)))[:MAX_CHOSEN] if isinstance(wanted, list) else []

    def number(settings: dict, key: str, default: float, low: float, high: float) -> float:
        value = settings.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return default
        return max(low, min(high, float(value)))

    def usable(light: dict | None) -> bool:
        return bool(light) and light["available"] is not False and isinstance(light["state"], dict) and light["state"].get("state") == "ON"

    def give_back(lid: str, restores: dict) -> None:
        saved_state = sync["taken"].pop(lid, None)
        sync["applied"].pop(lid, None)
        light = lights.get(lid)
        if saved_state is not None and light is not None:
            plan = restore_plan(saved_state, light["state"])
            if plan:
                restores[lid] = plan

    def _tick() -> None:
        settings = ctx.settings()
        now = clock()
        # Without a broker or with sync off there is nothing to drive: other widgets are not asked.
        enabled, chosen_list = settings.get("sync") is not False, chosen_lights(settings)
        found = playing_now(settings, now) if link["broker"] is not None and enabled else None
        coloured = colour_of(found["cover"]) if found and found["cover"] else None
        targets, restores, effects = {}, {}, {}
        with lock:
            if found:
                sync.update(source=found["source"], leader=found["source"], track={"title": found["title"], "artist": found["artist"]}, playing_at=now)
                if coloured:
                    sync.update(cover=found["cover"], color=coloured[0], how=coloured[1])
            else:
                sync.update(source=None, track=None)
            idle = number(settings, "idle_seconds", 60, 0, MAX_IDLE_SECONDS)
            stopped = sync["playing_at"] is None or now - sync["playing_at"] >= idle
            if stopped:
                sync.update(cover=None, color=None, how=None, leader=None)
            if stopped or not enabled:
                for lid in list(sync["taken"]):
                    give_back(lid, restores)
            else:
                music_list = chosen_lights(settings, "music_lights")
                chosen, musical = set(chosen_list), set(music_list)
                for lid in list(sync["taken"]):
                    if lid not in chosen and lid not in musical:
                        give_back(lid, restores)
                colour = sync["color"]
                # The record leads (now, or last before a quiet spell such as turning it over): music lights dance.
                record = sync["leader"] == "now-playing"
                for lid in dict.fromkeys(chosen_list + music_list):
                    light = lights.get(lid)
                    mode = music_mode(light.get("music") or [], settings.get("music_mode")) if light and record and lid in musical else None
                    if mode:
                        want = ("music", mode)
                    elif lid in chosen and colour:
                        want = colour
                    else:
                        if lid in sync["taken"] and lid not in chosen:   # a music-only light while something else leads
                            give_back(lid, restores)
                        continue
                    if not usable(light) or sync["applied"].get(lid) == want:
                        continue
                    if lid not in sync["taken"]:
                        sync["taken"][lid] = dict(light["state"])
                    if mode:
                        effects[lid] = MUSIC_PREFIX + mode
                    else:
                        targets[lid] = (shown(light["state"]) or colour, colour)
                    sync["applied"][lid] = want
            if not (targets or restores or effects):
                return
            sync["generation"] += 1
            generation = sync["generation"]
            commands = {lid: lights[lid]["command"] for lid in list(targets) + list(restores) + list(effects) if lid in lights}
            starts = {lid: shown(lights[lid]["state"]) for lid in restores if lid in lights}
        fade = number(settings, "fade_seconds", 2, 0, MAX_FADE_SECONDS)
        spawn(lambda: change(targets, restores, starts, commands, fade, generation, effects))

    def change(targets: dict, restores: dict, starts: dict, commands: dict, seconds: float, generation: int, effects: dict | None = None) -> None:
        """Send the commands, fading colours over `seconds`. A newer change stops this one."""
        for lid, effect in (effects or {}).items():
            publish(commands[lid], {"state": "ON", "effect": effect})
        fades = dict(targets)
        for lid, (kind, value) in restores.items():
            if kind == "send":
                publish(commands[lid], value)
            else:
                fades[lid] = (starts.get(lid) or value, value)
        steps = max(1, round(seconds / STEP_SECONDS)) if seconds > 0 else 1
        for step in range(1, steps + 1):
            with lock:
                if sync["generation"] != generation:
                    return
            for lid, (start, end) in fades.items():
                r, g, b = mix(start, end, step / steps)
                publish(commands[lid], {"state": "ON", "color": {"r": r, "g": g, "b": b}})
            if step < steps:
                sleep(seconds / steps)

    def music_of(lid: str) -> str | None:
        """The music mode a light was put in, while it is in one."""
        applied = sync["applied"].get(lid)
        return applied[1] if lid in sync["taken"] and isinstance(applied, tuple) and len(applied) == 2 and applied[0] == "music" else None

    def view() -> dict:
        settings = ctx.settings()
        with lock:
            chosen = set(chosen_lights(settings))
            listed = sorted(lights.values(), key=lambda light: (light["name"].casefold(), light["id"]))
            colour = sync["color"]
            return {
                "broker": {"configured": link["broker"] is not None, "connected": link["connected"], "error": link["error"]},
                "enabled": settings.get("sync") is not False,
                "playing": sync["source"] is not None,
                "source": sync["source"],
                "source_name": SOURCE_NAMES.get(sync["source"]),
                "track": sync["track"],
                "color": hex_colour(colour) if colour else None,
                "how": sync["how"] if colour else None,
                "lights": [{
                    "id": light["id"], "name": light["name"], "area": light.get("area"),
                    "available": light["available"] is not False and light["state"] is not None,
                    "on": isinstance(light["state"], dict) and light["state"].get("state") == "ON",
                    "chosen": light["id"] in chosen, "synced": light["id"] in sync["taken"],
                    "music": music_of(light["id"]),
                } for light in listed],
                "synced": len(sync["taken"]),
                "music": sum(1 for light in listed if music_of(light["id"])),
            }

    def tell_pages() -> None:
        current = view()
        with lock:
            if current == link["shown"]:
                return
            link["shown"] = current
        ctx.emit("changed", {})

    def tick() -> None:
        if not busy.acquire(blocking=False):
            return
        try:
            follow_broker()
            ask_again_if_states_are_missing()
            _tick()
        except Exception:
            ctx.log.exception("lights: sync failed")
        finally:
            busy.release()
        tell_pages()

    def heard_now_playing(data: dict) -> None:
        heard["at"] = clock()
        spawn(tick)

    ctx.listen("now-playing", "track", heard_now_playing)
    ctx.listen("now-playing", "audio", heard_now_playing)
    ctx.every(TICK_SECONDS, tick)

    @ctx.blueprint.get("/state")
    def state():
        return jsonify(view())

    def offered_now(musical: bool = False) -> list:
        with lock:
            listed = sorted(lights.values(), key=lambda light: (light["name"].casefold(), light["id"]))
            entities = []
            for light in listed:
                if musical and not light.get("music"):
                    continue
                state = light["state"] if isinstance(light["state"], dict) else None
                where = [light["area"]] if light.get("area") else []
                where.append("not responding" if light["available"] is False or state is None else ("on" if state.get("state") == "ON" else "off"))
                if musical:
                    where.append(", ".join(light["music"]))
                entities.append({"id": light["id"], "name": light["name"], "detail": " · ".join(where)})
            return entities

    @ctx.blueprint.get("/lights")
    def offered():
        """The lights found on the broker, for the settings page's picker: {ok, entities: [{id, name, detail}], error}."""
        return offer(False)

    @ctx.blueprint.get("/music-lights")
    def offered_music():
        """The lights that have music modes, for the music picker; their modes are the detail."""
        return offer(True)

    def offer(musical: bool):
        responding = (lambda entity: "not responding" not in entity["detail"].split(" · "))
        follow_broker()                          # a broker saved a moment ago is used at once, not at the next tick
        if link["broker"] is None:
            return jsonify({"ok": False, "entities": [], "error": "Set up the MQTT broker and save, then pick from a list here."})
        waited, asked = 0.0, False
        while True:
            entities = offered_now()
            if entities and all(responding(entity) for entity in entities):
                break
            if link["connected"] and not asked and (link["asked_at"] is None or clock() - link["asked_at"] >= ASK_AGAIN_FROM_LIST):
                asked = ask_for_lights()
            if waited >= LIST_WAIT_SECONDS:
                break
            threading.Event().wait(0.2)
            waited += 0.2
        if not entities and not link["connected"]:
            return jsonify({"ok": False, "entities": [], "error": link["error"] or "Could not reach the MQTT broker yet. Open this again in a moment."})
        # govee2mqtt announces 15 seconds after it is asked, so an empty list now may fill soon: the page asks again.
        # A light's state can be unheard for a while too (it is sent once, with its config). Both make the page ask again.
        waiting = not entities or any(not responding(entity) for entity in entities)
        if musical:
            entities = offered_now(True)
            if not entities and not waiting:
                return jsonify({"ok": False, "entities": [], "error": (
                    "None of your lights offers Govee's music modes here. govee2mqtt lists them (as effects named "
                    "\"Music: …\") only when it has a Govee API key, because it sets them through Govee's cloud.")})
        return jsonify({"ok": True, "entities": entities, "error": None, "pending": waiting and link["connected"]})

    def shutdown() -> None:
        disconnect()

    globals().update(tick_now=tick, shutdown_now=shutdown, handle_now=handle)
    follow_broker()
