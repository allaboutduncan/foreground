"""Last.fm widget backend: what a Last.fm user is playing now, and what they played before it.

Last.fm says which track is playing but not how far through it is. The start time is therefore
worked out: from the scrobble once Last.fm has one for this play (scrobbles carry the time the
track started), otherwise from the moment this widget first saw the track.
"""
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import abort, jsonify, request

# Module level so tests can replace them.
clock = time.time
opener = urllib.request.urlopen
poll = None  # set by setup()

API = "https://ws.audioscrobbler.com/2.0/"
TIMEOUT_SECONDS = 8
TICK_SECONDS = 5
MAX_RECENT = 20
PLACEHOLDER_IMAGE = "2a96cbd8b46e442fc41c2b86b821562f"  # the grey star Last.fm sends when it has no art
SCROBBLE_WINDOW_SECONDS = 600   # how old a matching scrobble may be when the track's length is unknown
GIVE_UP_PLAYING_SECONDS = 300   # out of reach this long: stop saying a track is playing


def _text(value) -> str:
    if isinstance(value, dict):
        value = value.get("#text") or value.get("name")
    return value.strip() if isinstance(value, str) else ""


def _image(images) -> str | None:
    best = None
    for image in images if isinstance(images, list) else []:
        url = _text(image)
        if url.startswith("https://") and PLACEHOLDER_IMAGE not in url:
            best = url  # Last.fm lists sizes smallest first
    return best


def parse_recent(payload: object) -> dict:
    """Split Last.fm's user.getRecentTracks answer into the playing track and the ones before it."""
    if isinstance(payload, dict) and payload.get("error"):
        raise ValueError(str(payload.get("message") or f"Last.fm error {payload['error']}"))
    recent = payload.get("recenttracks") if isinstance(payload, dict) else None
    tracks = recent.get("track") if isinstance(recent, dict) else None
    if isinstance(tracks, dict):
        tracks = [tracks]  # Last.fm sends a lone track without the list
    if not isinstance(tracks, list):
        raise ValueError("the answer has no list of tracks")
    playing, played = None, []
    for item in tracks:
        if not isinstance(item, dict) or not _text(item.get("name")):
            continue
        date = item.get("date")
        try:
            played_at = int(date["uts"]) if isinstance(date, dict) else None
        except (KeyError, TypeError, ValueError):
            continue
        entry = {
            "title": _text(item.get("name")), "artist": _text(item.get("artist")), "album": _text(item.get("album")),
            "image": _image(item.get("image")), "played_at": played_at,
        }
        attr = item.get("@attr")
        if isinstance(attr, dict) and attr.get("nowplaying") == "true":
            playing = playing or entry
        else:
            played.append(entry)
    return {"playing": playing, "recent": played}


def _number(settings: dict, name: str, default: int, low: int, high: int) -> int:
    try:
        return min(high, max(low, int(settings.get(name, default))))
    except (TypeError, ValueError):
        return default


def setup(ctx):
    global poll

    lock = threading.Lock()
    store = {}      # instance_id -> what was last learned for it
    changed = []    # instance ids whose frontends need telling
    lengths = {}    # (artist, title) -> seconds, or None when Last.fm does not know

    def ask(method: str, api_key: str, **params) -> object:
        query = urllib.parse.urlencode({"method": method, "api_key": api_key, "format": "json", **params})
        try:
            with opener(urllib.request.Request(f"{API}?{query}"), timeout=TIMEOUT_SECONDS) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:  # Last.fm explains itself in the body
            body = exc.read()
        return json.loads(body.decode("utf-8"))

    def length_of(artist: str, title: str, api_key: str) -> int | None:
        key = (artist, title)
        if key not in lengths:
            try:
                info = ask("track.getInfo", api_key, artist=artist, track=title, autocorrect=0)
                seconds = int(info["track"]["duration"]) // 1000
            except Exception:
                seconds = 0
            if len(lengths) > 500:
                lengths.clear()
            lengths[key] = seconds if seconds > 0 else None
        return lengths[key]

    def update(instance_id: str, settings: dict, now: float, force: bool) -> None:
        entry = store.setdefault(instance_id, {"parsed": None, "fetched_at": None, "error": None, "key": None,
                                               "started_at": None, "exact": False, "duration": None, "seen": False,
                                               "next_at": 0.0, "source": None, "claimed": False})
        username, api_key = str(settings.get("username") or "").strip(), str(settings.get("api_key") or "").strip()
        if entry["source"] != (username, api_key):  # changed on the settings page: forget the old account
            entry.update(parsed=None, fetched_at=None, error=None, key=None, started_at=None, seen=False, next_at=0.0,
                         source=(username, api_key))
        if not username or not api_key or (now < entry["next_at"] and not force):
            return
        entry["next_at"] = now + _number(settings, "poll_seconds", 10, 5, 3600)
        limit = _number(settings, "recent_count", 5, 1, MAX_RECENT)
        try:
            parsed = parse_recent(ask("user.getrecenttracks", api_key, user=username, limit=limit))
        except Exception as exc:  # unreachable, wrong key, unknown user, nonsense
            error = str(exc) if isinstance(exc, ValueError) else f"{type(exc).__name__}: {exc}"
            if error != entry["error"]:  # say it once, not every few seconds
                ctx.log.warning("last.fm fetch failed for %s: %s", instance_id, error)
            entry["error"] = error
            return
        playing = parsed["playing"]
        if playing:
            key = (playing["artist"], playing["title"])
            duration = length_of(*key, api_key)
            latest = parsed["recent"][0] if parsed["recent"] else None
            scrobbled = latest["played_at"] if latest and (latest["artist"], latest["title"]) == key else None
            if scrobbled is not None and -60 <= now - scrobbled < (duration or SCROBBLE_WINDOW_SECONDS):
                entry.update(started_at=scrobbled, exact=True)
            elif key != entry["key"]:
                # First look after starting up: the track could be anywhere, so the start is unknown.
                entry.update(started_at=now if entry["seen"] else None, exact=False)
            entry.update(key=key, duration=duration)
        else:
            entry.update(key=None, started_at=None, exact=False, duration=None)
        entry.update(parsed=parsed, fetched_at=now, error=None, seen=True)

    def view(instance_id: str) -> dict:
        settings = ctx.settings(instance_id)
        now = clock()
        configured = bool(str(settings.get("username") or "").strip() and str(settings.get("api_key") or "").strip())
        entry = store.get(instance_id) or {}
        parsed, fetched_at = entry.get("parsed"), entry.get("fetched_at")
        fresh = fetched_at is not None and now - fetched_at < GIVE_UP_PLAYING_SECONDS
        track = None
        if configured and parsed and parsed["playing"] and fresh:
            track = dict(parsed["playing"], duration=entry["duration"], started_at=entry["started_at"], exact=entry["exact"])
            del track["played_at"]
        count = _number(settings, "recent_count", 5, 0, MAX_RECENT)
        return {
            "configured": configured,
            "playing": track is not None,
            "track": track,
            "recent": parsed["recent"][:count] if configured and parsed else [],
            "now": now,
            "stale": bool(configured and parsed and entry.get("error")),
            "error": entry.get("error") if configured else None,
        }

    def _poll(force: bool = False) -> None:
        """Ask Last.fm for every placement that is due. force asks now, whatever poll_seconds says."""
        for instance_id in ctx.instances():
            settings = ctx.settings(instance_id)
            with lock:
                try:
                    update(instance_id, settings, clock(), force)
                except Exception:  # one placement must not stop the others
                    ctx.log.exception("last.fm update failed for %s", instance_id)
                current = view(instance_id)
                playing = current["playing"]
                entry = store.get(instance_id) or {}
                current.pop("now")
                if entry.get("shown") != current:
                    changed.append(instance_id)
                entry["shown"] = current
                if playing and settings.get("take_screen") is True:
                    ctx.claim(ttl=max(60, 4 * _number(settings, "poll_seconds", 10, 5, 3600)), instance_id=instance_id)
                    entry["claimed"] = True
                elif entry.get("claimed"):
                    ctx.release(instance_id)
                    entry["claimed"] = False
        while changed:  # outside the lock: frontends answer by asking for the state
            ctx.emit("changed", {"instance": changed.pop()})

    poll = _poll
    ctx.every(TICK_SECONDS, _poll)

    @ctx.blueprint.get("/state")
    def state():
        instance_id = request.args.get("instance") or ctx.instances()[0]
        if not ctx.has_instance(instance_id):
            abort(404)
        with lock:
            return jsonify(view(instance_id))
