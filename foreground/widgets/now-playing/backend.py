"""Now-playing backend: stores recognized tracks and tells frontends what is playing.

Events, posted to /api/events/now-playing by a capture device:
  audio  {"matched": bool, "position": seconds}  for every sample that contains sound; position is optional
  track  {"title", "artist", "album", "art_url"}  when the recognized track changes; an optional "duration"
         (seconds) is not used here but read by the collection widget
Going fullscreen and back is handled by the manifest's trigger, not here.

With the `lyrics` setting on, a new track's lyrics are looked up at LRCLIB (https://lrclib.net), a free
database that needs no key. The lookup runs on its own thread so it never holds up an event. `position`
says how far into the track playback is; with it, the page can follow timed lyrics line by line.
"""
import json
import re
import sqlite3
import threading
import time
import urllib.parse
import urllib.request

from flask import jsonify

# Module level so tests can replace them.
clock = time.time
opener = urllib.request.urlopen


def spawn(work) -> None:
    """Run work off the event's thread."""
    threading.Thread(target=work, daemon=True).start()


LRCLIB_SEARCH = "https://lrclib.net/api/search"
USER_AGENT = "Foreground (https://github.com/allaboutduncan/foreground)"
TIMEOUT_SECONDS = 8
MAX_LINES = 400
MAX_LINE = 300
MAX_POSITION = 6 * 3600
POSITION_GOOD_FOR = 90     # seconds a position is trusted without a newer one
RETRY_AFTER = 60           # seconds before a failed lookup is tried again
KEPT_LYRICS = 50           # tracks whose lyrics stay in memory

SCHEMA = """
CREATE TABLE IF NOT EXISTS plays (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    artist TEXT NOT NULL,
    album TEXT,
    art_url TEXT,
    played_at REAL NOT NULL
)
"""
MAX_TEXT = 500


def _text(value):
    """A trimmed non-empty string, or None."""
    if not isinstance(value, str):
        return None
    value = value.strip()[:MAX_TEXT]
    return value or None


_STAMP = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")


def parse_lrc(text: object) -> list:
    """Timed lines from LRC text, earliest first: [{"t": seconds, "text": str}]. Tags and untimed lines are dropped."""
    lines = []
    for raw in text.splitlines() if isinstance(text, str) else []:
        stamps, rest = [], raw.strip()
        while True:
            match = _STAMP.match(rest)
            if not match:
                break
            minutes, seconds, fraction = match.groups()
            stamps.append(int(minutes) * 60 + int(seconds) + (int(fraction) / 10 ** len(fraction) if fraction else 0.0))
            rest = rest[match.end():].lstrip()
        for stamp in stamps:
            lines.append({"t": float(stamp), "text": rest.strip()[:MAX_LINE]})
    lines.sort(key=lambda line: line["t"])
    return lines[:MAX_LINES]


def choose(results: object, album: str | None) -> dict | None:
    """The best of LRCLIB's answers: timed lyrics first, then the same album, then the order given."""
    wanted = (album or "").strip().casefold()
    best, best_rank = None, None
    for place, result in enumerate(results if isinstance(results, list) else []):
        if not isinstance(result, dict):
            continue
        synced, plain = _text_block(result.get("syncedLyrics")), _text_block(result.get("plainLyrics"))
        if not synced and not plain:
            continue
        same_album = bool(wanted) and isinstance(result.get("albumName"), str) and result["albumName"].strip().casefold() == wanted
        rank = (not synced, not same_album, place)
        if best_rank is None or rank < best_rank:
            best, best_rank = result, rank
    return best


def _text_block(value) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def lyrics_from(result: dict | None) -> dict:
    """What the page needs from one LRCLIB answer."""
    nothing = {"status": "none", "lines": [], "duration": None}
    if not result:
        return nothing
    duration = result.get("duration")
    duration = float(duration) if isinstance(duration, (int, float)) and not isinstance(duration, bool) and duration > 0 else None
    timed = parse_lrc(result.get("syncedLyrics"))
    if timed:
        return {"status": "synced", "lines": timed, "duration": duration}
    plain = _text_block(result.get("plainLyrics"))
    if plain:
        lines = [{"text": line.strip()[:MAX_LINE]} for line in plain.strip().splitlines()][:MAX_LINES]
        return {"status": "plain", "lines": lines, "duration": duration}
    return nothing


def setup(ctx):
    db_path = ctx.data_dir / "history.db"
    lock = threading.Lock()
    state = {"misses": 0, "position": None}   # position: {"key", "seconds", "at"}
    kept = {}        # (title, artist) -> lyrics, or {"status": "loading"}, or {"status": "none", "failed_at": t}

    def connect():
        # A new connection per call: handlers run on different threads.
        connection = sqlite3.connect(db_path)
        connection.row_factory = sqlite3.Row
        return connection

    with connect() as connection:
        connection.execute(SCHEMA)

    def history(limit: int) -> list:
        with connect() as connection:
            rows = connection.execute(
                "SELECT title, artist, album, art_url, played_at FROM plays ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def snapshot() -> dict:
        settings = ctx.settings()
        plays = history(max(1, int(settings.get("history_size") or 20)))
        threshold = max(1, int(settings.get("unconfirmed_after") or 3))
        return {
            "track": plays[0] if plays else None,
            "confirmed": state["misses"] < threshold,
            "history": plays,
        }

    def lyrics_on() -> bool:
        return ctx.settings().get("lyrics") is True

    def fetch(key: tuple, album: str | None) -> None:
        """Look the track up at LRCLIB and keep the answer. Runs off the event's thread."""
        query = urllib.parse.urlencode({"track_name": key[0], "artist_name": key[1]})
        request = urllib.request.Request(f"{LRCLIB_SEARCH}?{query}", headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        try:
            with opener(request, timeout=TIMEOUT_SECONDS) as response:
                found = lyrics_from(choose(json.loads(response.read().decode("utf-8")), album))
        except Exception as exc:  # unreachable, refused, nonsense: no lyrics this time
            ctx.log.warning("lyrics lookup failed for %s by %s: %s", key[0], key[1], exc)
            found = {"status": "none", "lines": [], "duration": None, "failed_at": clock()}
        with lock:
            kept.pop(key, None)        # put back at the end, so the oldest is the one dropped
            kept[key] = found
            while len(kept) > KEPT_LYRICS:
                kept.pop(next(iter(kept)))
        ctx.emit("lyrics", {"title": key[0], "artist": key[1], "status": found["status"]})

    def want_lyrics(key: tuple, album: str | None) -> None:
        """Start a lookup unless one was made, is under way, or failed a moment ago."""
        with lock:
            have = kept.get(key)
            failed_at = have.get("failed_at") if have else None
            if have and (failed_at is None or clock() - failed_at < RETRY_AFTER):
                return
            kept[key] = {"status": "loading", "lines": [], "duration": None}
        spawn(lambda: fetch(key, album))

    def on_track(data: dict) -> None:
        title, artist = _text(data.get("title")), _text(data.get("artist"))
        if not title or not artist:
            ctx.log.warning("ignored a track event without a title or artist")
            return
        with lock:
            last = history(1)
            if not last or (last[0]["title"], last[0]["artist"]) != (title, artist):
                with connect() as connection:
                    connection.execute(
                        "INSERT INTO plays (title, artist, album, art_url, played_at) VALUES (?, ?, ?, ?, ?)",
                        (title, artist, _text(data.get("album")), _text(data.get("art_url")), time.time()),
                    )
            state["misses"] = 0
            if state["position"] and state["position"]["key"] != (title, artist):
                state["position"] = None
        if lyrics_on():
            want_lyrics((title, artist), _text(data.get("album")))
        ctx.emit("now", snapshot())

    def on_audio(data: dict) -> None:
        with lock:
            before = snapshot()["confirmed"]
            if data.get("matched") is False:
                state["misses"] += 1
            else:
                state["misses"] = 0
            position = data.get("position")
            if (data.get("matched") is True and not isinstance(position, bool) and isinstance(position, (int, float))
                    and 0 <= position <= MAX_POSITION):
                last = history(1)
                if last:
                    state["position"] = {"key": (last[0]["title"], last[0]["artist"]), "seconds": float(position), "at": clock()}
            after = snapshot()
        if after["confirmed"] != before:
            ctx.emit("now", after)

    ctx.on_event("track", on_track)
    ctx.on_event("audio", on_audio)

    @ctx.blueprint.get("/now")
    def now():
        return jsonify(snapshot())

    @ctx.blueprint.get("/lyrics")
    def lyrics():
        """The current track's lyrics and how far into it playback is, as of this moment."""
        answer = {"enabled": lyrics_on(), "status": "off", "lines": [], "duration": None, "position": None, "track": None}
        if not answer["enabled"]:
            return jsonify(answer)
        answer["status"] = "none"
        last = history(1)
        if not last:
            return jsonify(answer)
        key = (last[0]["title"], last[0]["artist"])
        want_lyrics(key, last[0]["album"])       # after a restart, or when the setting was just turned on
        with lock:
            have = kept.get(key) or {}
            placed = state["position"]
            if placed and placed["key"] == key and clock() - placed["at"] < POSITION_GOOD_FOR:
                answer["position"] = round(placed["seconds"] + (clock() - placed["at"]), 2)
        answer.update(status=have.get("status", "none"), lines=have.get("lines", []), duration=have.get("duration"),
                      track={"title": key[0], "artist": key[1]})
        return jsonify(answer)
