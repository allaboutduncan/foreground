"""Now-playing backend: stores recognized tracks and tells frontends what is playing.

Events, posted to /api/events/now-playing by a capture device:
  audio  {"matched": bool}                       for every sample that contains sound
  track  {"title", "artist", "album", "art_url"}  when the recognized track changes
Going fullscreen and back is handled by the manifest's trigger, not here.
"""
import sqlite3
import threading
import time

from flask import jsonify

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


def setup(ctx):
    db_path = ctx.data_dir / "history.db"
    lock = threading.Lock()
    state = {"misses": 0}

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
        ctx.emit("now", snapshot())

    def on_audio(data: dict) -> None:
        with lock:
            before = snapshot()["confirmed"]
            if data.get("matched") is False:
                state["misses"] += 1
            else:
                state["misses"] = 0
            after = snapshot()
        if after["confirmed"] != before:
            ctx.emit("now", after)

    ctx.on_event("track", on_track)
    ctx.on_event("audio", on_audio)

    @ctx.blueprint.get("/now")
    def now():
        return jsonify(snapshot())
