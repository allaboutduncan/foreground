"""Stand-ins for an MQTT broker and for govee2mqtt, for tests that cannot reach real ones.

FakeBroker speaks just enough MQTT 3.1.1 for one client library: connect, subscribe with + and #
wildcards, publish at QoS 0 and 1, retained messages, ping and disconnect. It keeps every message
published to it, so a test can read what a client sent.

FakeGovee behaves like govee2mqtt as its source code describes it (wez/govee2mqtt, src/hass_mqtt and
src/service/hass.rs): it announces each light at homeassistant/light/gv2mqtt-<id>/config without
retain, announces again when "online" arrives on homeassistant/status, publishes each light's state
on gv2mqtt/light/<id>/state without retain, and obeys JSON commands on gv2mqtt/light/<id>/command.
"""
from __future__ import annotations

import json
import socket
import struct
import threading
import time


def _matches(pattern: str, topic: str) -> bool:
    want, have = pattern.split("/"), topic.split("/")
    for index, part in enumerate(want):
        if part == "#":
            return True
        if index >= len(have) or (part != "+" and part != have[index]):
            return False
    return len(want) == len(have)


def _encode_length(length: int) -> bytes:
    out = bytearray()
    while True:
        byte, length = length % 128, length // 128
        out.append(byte | (0x80 if length else 0))
        if not length:
            return bytes(out)


def _string(text: str) -> bytes:
    raw = text.encode("utf-8")
    return struct.pack("!H", len(raw)) + raw


def _publish_packet(topic: str, payload: bytes, retain: bool) -> bytes:
    body = _string(topic) + payload
    return bytes([0x30 | (1 if retain else 0)]) + _encode_length(len(body)) + body


class _Session:
    def __init__(self, broker: "FakeBroker", sock: socket.socket):
        self.broker, self.sock = broker, sock
        self.patterns: list[str] = []
        self.client_id = ""
        self.username = None
        self.password = None
        self.write_lock = threading.Lock()

    def send(self, data: bytes) -> None:
        with self.write_lock:
            try:
                self.sock.sendall(data)
            except OSError:
                pass

    def _read_exact(self, count: int) -> bytes:
        data = b""
        while len(data) < count:
            chunk = self.sock.recv(count - len(data))
            if not chunk:
                raise ConnectionError
            data += chunk
        return data

    def run(self) -> None:
        try:
            while True:
                header = self._read_exact(1)[0]
                multiplier, length = 1, 0
                while True:
                    byte = self._read_exact(1)[0]
                    length += (byte & 0x7F) * multiplier
                    multiplier *= 128
                    if not byte & 0x80:
                        break
                body = self._read_exact(length) if length else b""
                kind = header >> 4
                if kind == 1:
                    self._connect(body)
                elif kind == 3:
                    self._publish(header, body)
                elif kind == 8:
                    self._subscribe(body)
                elif kind == 10:
                    packet_id = body[:2]
                    self.send(bytes([0xB0, 2]) + packet_id)
                elif kind == 12:
                    self.send(bytes([0xD0, 0]))
                elif kind == 14:
                    break
        except (ConnectionError, OSError):
            pass
        finally:
            self.broker._drop(self)
            try:
                self.sock.close()
            except OSError:
                pass

    def _connect(self, body: bytes) -> None:
        name_length = struct.unpack("!H", body[:2])[0]
        at = 2 + name_length
        flags = body[at + 1]
        at += 4  # level, flags, keepalive
        fields = []
        while at < len(body):
            length = struct.unpack("!H", body[at:at + 2])[0]
            fields.append(body[at + 2:at + 2 + length])
            at += 2 + length
        self.client_id = fields.pop(0).decode()
        if flags & 0x04:  # a will: topic and message
            fields = fields[2:]
        if flags & 0x80:
            self.username = fields.pop(0).decode()
        if flags & 0x40:
            self.password = fields.pop(0).decode()
        broker = self.broker
        refused = broker.credentials is not None and (self.username, self.password) != broker.credentials
        self.send(bytes([0x20, 2, 0, 5 if refused else 0]))
        if refused:
            raise ConnectionError
        broker.connects.append(self.client_id)

    def _publish(self, header: int, body: bytes) -> None:
        qos, retain = (header >> 1) & 3, bool(header & 1)
        length = struct.unpack("!H", body[:2])[0]
        topic = body[2:2 + length].decode()
        at = 2 + length
        if qos:
            packet_id = body[at:at + 2]
            at += 2
            self.send(bytes([0x40, 2]) + packet_id)
        self.broker.publish(topic, body[at:], retain=retain, sender=self)

    def _subscribe(self, body: bytes) -> None:
        packet_id, at, granted, added = body[:2], 2, bytearray(), []
        while at < len(body):
            length = struct.unpack("!H", body[at:at + 2])[0]
            pattern = body[at + 2:at + 2 + length].decode()
            at += 3 + length
            self.patterns.append(pattern)
            added.append(pattern)
            granted.append(0)
        self.send(bytes([0x90]) + _encode_length(2 + len(granted)) + packet_id + bytes(granted))
        for topic, payload in list(self.broker.retained.items()):
            if any(_matches(p, topic) for p in added):
                self.send(_publish_packet(topic, payload, True))


class FakeBroker:
    """An MQTT broker on 127.0.0.1 at a free port. Use as a context manager or call close()."""

    def __init__(self, credentials: tuple[str, str] | None = None):
        self.credentials = credentials
        self.messages: list[tuple[str, bytes]] = []   # every publish, in order
        self.retained: dict[str, bytes] = {}
        self.connects: list[str] = []
        self.watchers: list = []                       # functions(topic, payload) run for every publish
        self._sessions: list[_Session] = []
        self._lock = threading.Lock()
        self._server = socket.socket()
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen()
        self.port = self._server.getsockname()[1]
        self._closed = False
        threading.Thread(target=self._accept, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _accept(self) -> None:
        while not self._closed:
            try:
                sock, _ = self._server.accept()
            except OSError:
                return
            session = _Session(self, sock)
            with self._lock:
                self._sessions.append(session)
            threading.Thread(target=session.run, daemon=True).start()

    def _drop(self, session: _Session) -> None:
        with self._lock:
            if session in self._sessions:
                self._sessions.remove(session)

    def publish(self, topic: str, payload, retain: bool = False, sender=None) -> None:
        if isinstance(payload, (dict, list)):
            payload = json.dumps(payload)
        if isinstance(payload, str):
            payload = payload.encode()
        with self._lock:
            self.messages.append((topic, payload))
            if retain:
                if payload:
                    self.retained[topic] = payload
                else:
                    self.retained.pop(topic, None)
            targets = [s for s in self._sessions if any(_matches(p, topic) for p in s.patterns)]
        packet = _publish_packet(topic, payload, False)
        for session in targets:
            session.send(packet)
        for watcher in list(self.watchers):
            watcher(topic, payload)

    def sent(self, topic_pattern: str) -> list:
        """Payloads published on topics matching the pattern, JSON decoded where possible."""
        out = []
        with self._lock:
            messages = list(self.messages)
        for topic, payload in messages:
            if _matches(topic_pattern, topic):
                try:
                    out.append(json.loads(payload))
                except ValueError:
                    out.append(payload.decode(errors="replace"))
        return out

    def subscribed(self, topic: str) -> bool:
        with self._lock:
            return any(_matches(p, topic) for s in self._sessions for p in s.patterns)

    def kick_clients(self) -> None:
        """Drop every connection, as a broker restart would."""
        with self._lock:
            sessions = list(self._sessions)
        for session in sessions:
            try:
                session.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def close(self) -> None:
        self._closed = True
        self.kick_clients()
        self._server.close()


class FakeGovee:
    """govee2mqtt on a FakeBroker: lights are {id: {"name", "state": {...}, "effects": [...]}}.

    govee2mqtt lists a light's scenes as its effects, and its music modes as "Music: <mode>" among them,
    but only when it has a Govee API key (platform_api.rs, list_scene_names)."""

    def __init__(self, broker: FakeBroker, lights: dict, prefix: str = "homeassistant", segments: int = 0, delay: float = 0):
        """delay: seconds between hearing "online" and announcing; the real one waits 15 (HASS_REGISTER_DELAY)."""
        self.broker, self.prefix, self.segments, self.delay = broker, prefix, segments, delay
        self.lights = {lid: {"name": spec["name"], "state": dict(spec["state"]), "room": spec.get("room"),
                                "effects": list(spec.get("effects", ["Sunrise"]))} for lid, spec in lights.items()}
        self.commands: list[tuple[str, dict]] = []
        broker.watchers.append(self._heard)

    def config(self, lid: str) -> dict:
        light = self.lights[lid]
        device = {"name": light["name"], "manufacturer": "Govee", "model": "H6008", "via_device": "gv2mqtt",
                  "identifiers": [f"gv2mqtt-{lid}"]}
        if light["room"]:
            device["suggested_area"] = light["room"]
        return {
            "availability_topic": "gv2mqtt/availability", "name": None, "device": device,
            "origin": {"name": "gv2mqtt", "sw_version": "2024.01.24", "url": "https://github.com/wez/govee2mqtt"},
            "unique_id": f"gv2mqtt-{lid}", "schema": "json", "command_topic": f"gv2mqtt/light/{lid}/command",
            "state_topic": f"gv2mqtt/light/{lid}/state", "supported_color_modes": ["rgb", "color_temp"],
            "brightness": True, "brightness_scale": 100, "effect": True, "effect_list": light["effects"],
            "payload_available": "online", "max_mireds": 500, "min_mireds": 111, "optimistic": False,
        }

    def announce(self) -> None:
        self.broker.publish("gv2mqtt/availability", "online")
        for lid in self.lights:
            self.broker.publish(f"{self.prefix}/light/gv2mqtt-{lid}/config", self.config(lid))
            for n in range(self.segments):
                self.broker.publish(f"{self.prefix}/light/gv2mqtt-{lid}-{n}/config", {
                    **self.config(lid), "unique_id": f"gv2mqtt-{lid}-{n}", "name": f"Segment {n + 1:03}",
                    "command_topic": f"gv2mqtt/light/{lid}/command/{n}", "state_topic": f"gv2mqtt/light/{lid}/state/{n}",
                    "supported_color_modes": ["rgb"], "optimistic": True,
                })
        for lid in self.lights:
            self.report(lid)

    def report(self, lid: str) -> None:
        self.broker.publish(f"gv2mqtt/light/{lid}/state", self.lights[lid]["state"])

    def set(self, lid: str, **state) -> None:
        """Change a light as its own app or remote would, and report it."""
        self.lights[lid]["state"] = state
        self.report(lid)

    def _heard(self, topic: str, payload: bytes) -> None:
        if topic == f"{self.prefix}/status" and payload == b"online":
            timer = threading.Timer(self.delay, self.announce)
            timer.daemon = True
            timer.start()
            return
        parts = topic.split("/")
        if len(parts) == 4 and parts[:2] == ["gv2mqtt", "light"] and parts[3] == "command" and parts[2] in self.lights:
            command = json.loads(payload)
            self.commands.append((parts[2], command))
            state = self.lights[parts[2]]["state"]
            if command.get("state") == "OFF":
                state = {"state": "OFF"}
            else:
                state = {**state, "state": "ON"}
                state.setdefault("brightness", 100)
                if "brightness" in command:
                    state["brightness"] = command["brightness"]
                if "effect" in command:
                    state.update(effect=command["effect"])
                if "color" in command:
                    state.update(color_mode="rgb", color=command["color"])
                    state.pop("color_temp", None)
                if "color_temp" in command:
                    state.update(color_mode="color_temp", color_temp=command["color_temp"])
                    state.pop("color", None)
            self.lights[parts[2]]["state"] = state
            self.report(parts[2])


def wait_for(check, timeout: float = 5.0, step: float = 0.02):
    """Return check()'s first truthy answer, or fail after timeout seconds."""
    deadline = time.monotonic() + timeout
    while True:
        answer = check()
        if answer:
            return answer
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting")
        time.sleep(step)
