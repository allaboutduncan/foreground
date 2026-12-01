"""Jellyfin widget backend: what a Jellyfin server is playing now, and what was played before it.

The server's GET /Sessions lists every connected client with the item it is playing and how far
through it is. Recent items come from GET /Items sorted by when they were last played, which needs
a user. Cover art is loaded by the screen's browser straight from the server; Jellyfin serves
images without the API key, so the key never leaves this backend.
"""
import json
import re
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from flask import abort, jsonify, request

# Module level so tests can replace them.
clock = time.time
opener = urllib.request.urlopen
poll = None  # set by setup()

TIMEOUT_SECONDS = 8
TICK_SECONDS = 5
DEFAULT_PORT = 8096
MAX_RECENT = 20
TICKS_PER_SECOND = 10_000_000
RECENT_EVERY_SECONDS = 60       # recent items change slowly; do not ask on every poll
GIVE_UP_PLAYING_SECONDS = 300   # out of reach this long: stop saying something is playing
RECENT_TYPES = ("Audio", "Episode", "Movie", "MusicVideo", "AudioBook")
JUMP_SECONDS = 5                # a start time moving by more than this is a seek, not jitter


def base_url(address: str) -> str | None:
    """The server's address without a trailing slash. None when empty; raises ValueError for a bad one."""
    address = (address or "").strip()
    if not address:
        return None
    bare = "://" not in address
    try:
        parts = urllib.parse.urlsplit("http://" + address if bare else address)
        port = parts.port
    except ValueError:
        parts = None
    if parts is None or parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"'{address}' is not an address")
    host = parts.netloc
    if bare and port is None:
        host += f":{DEFAULT_PORT}"
    return f"{parts.scheme}://{host}{parts.path.rstrip('/')}"


def _str(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _seconds(ticks) -> int | None:
    if isinstance(ticks, (int, float)) and not isinstance(ticks, bool) and ticks >= 0:
        return int(ticks // TICKS_PER_SECOND)
    return None


def _epoch(value) -> int | None:
    """Jellyfin writes times like 2026-11-30T19:00:00.0000000Z."""
    match = re.match(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})", value) if isinstance(value, str) else None
    if not match:
        return None
    try:
        return int(datetime.fromisoformat(match.group(1)).replace(tzinfo=timezone.utc).timestamp())
    except ValueError:
        return None


def _image(base: str, item_id, tag) -> str | None:
    if not _str(item_id) or not _str(tag):
        return None
    return f"{base}/Items/{urllib.parse.quote(item_id, safe='')}/Images/Primary?maxHeight=770&quality=90&tag={urllib.parse.quote(tag, safe='')}"


def describe(item: object, base: str) -> dict | None:
    """Title, the two lines under it, and a picture, for a song, an episode, a film or anything else."""
    if not isinstance(item, dict) or not _str(item.get("Name")):
        return None
    kind = _str(item.get("Type"))
    tags = item.get("ImageTags") if isinstance(item.get("ImageTags"), dict) else {}
    own = _image(base, item.get("Id"), tags.get("Primary"))
    if kind == "Episode":
        artist = _str(item.get("SeriesName"))
        season, number = item.get("ParentIndexNumber"), item.get("IndexNumber")
        album = " · ".join(f"{word} {n}" for word, n in (("Season", season), ("Episode", number)) if isinstance(n, int) and not isinstance(n, bool))
        image = _image(base, item.get("SeriesId"), item.get("SeriesPrimaryImageTag")) or own
    elif kind in ("Audio", "MusicVideo", "AudioBook", ""):
        artists = item.get("Artists")
        artist = ", ".join(a for a in artists if _str(a)) if isinstance(artists, list) else ""
        artist = artist or _str(item.get("AlbumArtist"))
        album = _str(item.get("Album"))
        image = own or _image(base, item.get("AlbumId"), item.get("AlbumPrimaryImageTag"))
    else:
        year = item.get("ProductionYear")
        artist = str(year) if isinstance(year, int) and not isinstance(year, bool) else ""
        album, image = "", own
    return {"title": _str(item.get("Name")), "artist": artist, "album": album, "kind": kind, "image": image}


def pick_session(sessions: object, username: str) -> dict | None:
    """The session to show: one that is playing before one that is paused, then the most recently active."""
    if not isinstance(sessions, list):
        raise ValueError("the answer is not a list of sessions; is this address a Jellyfin server?")
    wanted = username.strip().lower()
    found = []
    for session in sessions:
        if not isinstance(session, dict) or not isinstance(session.get("NowPlayingItem"), dict):
            continue
        if wanted and _str(session.get("UserName")).lower() != wanted:
            continue
        state = session.get("PlayState") if isinstance(session.get("PlayState"), dict) else {}
        found.append((state.get("IsPaused") is not True, _str(session.get("LastActivityDate")), len(found), session))
    return max(found)[3] if found else None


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

    def ask(base: str, api_key: str, path: str, **params) -> object:
        url = base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        headers = {"Authorization": f'MediaBrowser Token="{api_key}"', "Accept": "application/json"}
        with opener(urllib.request.Request(url, headers=headers), timeout=TIMEOUT_SECONDS) as response:
            return json.loads(response.read().decode("utf-8"))

    def user_id(entry: dict, base: str, api_key: str, username: str) -> str:
        if not entry.get("user_id"):
            users = ask(base, api_key, "/Users")
            users = [u for u in users if isinstance(u, dict) and _str(u.get("Id"))] if isinstance(users, list) else []
            wanted = username.strip().lower()
            match = [u for u in users if not wanted or _str(u.get("Name")).lower() == wanted]
            if not match:
                raise ValueError(f"Jellyfin has no user named '{username}'" if wanted else "Jellyfin listed no users")
            entry["user_id"] = match[0]["Id"]
        return entry["user_id"]

    def recent_items(entry: dict, base: str, api_key: str, username: str, count: int) -> list:
        # One question per type. A large library answers each in a moment, but takes far longer than
        # the time limit to sort several types together, and longer still to count the matches.
        user = user_id(entry, base, api_key, username)
        recent = []
        for kind in RECENT_TYPES:
            answer = ask(base, api_key, "/Items", userId=user, sortBy="DatePlayed", sortOrder="Descending",
                         filters="IsPlayed", recursive="true", limit=count, includeItemTypes=kind,
                         enableUserData="true", enableTotalRecordCount="false")
            items = answer.get("Items") if isinstance(answer, dict) else None
            if not isinstance(items, list):
                raise ValueError("the answer has no list of items")
            for item in items:
                described = describe(item, base)
                data = item.get("UserData") if described and isinstance(item.get("UserData"), dict) else {}
                played_at = _epoch(data.get("LastPlayedDate"))
                if described and played_at is not None:
                    recent.append(dict(described, played_at=played_at))
        recent.sort(key=lambda item: item["played_at"], reverse=True)
        return recent[:count]

    def update(instance_id: str, settings: dict, now: float, force: bool) -> None:
        entry = store.setdefault(instance_id, {"track": None, "recent": [], "fetched_at": None, "error": None,
                                               "next_at": 0.0, "recent_at": None, "source": None, "claimed": False})
        api_key, username = _str(settings.get("api_key")), _str(settings.get("username"))
        source = (_str(settings.get("address")), api_key, username)
        if entry["source"] != source:  # changed on the settings page: forget the old server
            entry.update(track=None, recent=[], fetched_at=None, error=None, next_at=0.0, recent_at=None, source=source, user_id=None)
        if not source[0] or not api_key or (now < entry["next_at"] and not force):
            return
        entry["next_at"] = now + _number(settings, "poll_seconds", 10, 5, 3600)
        count = _number(settings, "recent_count", 5, 0, MAX_RECENT)
        try:
            base = base_url(source[0])
            session = pick_session(ask(base, api_key, "/Sessions"), username)
            track = None
            if session:
                track = describe(session["NowPlayingItem"], base)
            if track:
                state = session.get("PlayState") if isinstance(session.get("PlayState"), dict) else {}
                position = _seconds(state.get("PositionTicks"))
                track.update(duration=_seconds(session["NowPlayingItem"].get("RunTimeTicks")) or None, position=position,
                             paused=state.get("IsPaused") is True,
                             started_at=now - position if position is not None else None, exact=True)
            entry.update(track=track, fetched_at=now, error=None)
            due = entry["recent_at"] is None or now - entry["recent_at"] >= RECENT_EVERY_SECONDS
            if not track and count and due:
                entry.update(recent=recent_items(entry, base, api_key, username, count), recent_at=now)
        except Exception as exc:  # unreachable, wrong key, unknown user, nonsense
            error = str(exc) if isinstance(exc, ValueError) else f"{type(exc).__name__}: {exc}"
            if error != entry["error"]:  # say it once, not every few seconds
                ctx.log.warning("jellyfin fetch failed for %s: %s", instance_id, error)
            entry["error"] = error

    def view(instance_id: str) -> dict:
        settings = ctx.settings(instance_id)
        now = clock()
        configured = bool(_str(settings.get("address")) and _str(settings.get("api_key")))
        entry = store.get(instance_id) or {}
        fetched_at = entry.get("fetched_at")
        fresh = fetched_at is not None and now - fetched_at < GIVE_UP_PLAYING_SECONDS
        track = entry.get("track") if configured and fresh else None
        count = _number(settings, "recent_count", 5, 0, MAX_RECENT)
        return {
            "configured": configured,
            "playing": track is not None,
            "track": track,
            "recent": entry.get("recent", [])[:count] if configured else [],
            "now": now,
            "stale": bool(configured and fetched_at is not None and entry.get("error")),
            "error": entry.get("error") if configured else None,
        }

    def differs(before: dict | None, after: dict) -> bool:
        """Whether a frontend needs telling. The position moving on by itself is not news."""
        if before is None:
            return True
        old, new = before["track"], after["track"]
        if old and new:
            same = all(old[k] == new[k] for k in ("title", "artist", "album", "image", "duration", "paused"))
            moved = old["started_at"] is None or new["started_at"] is None or abs(old["started_at"] - new["started_at"]) > JUMP_SECONDS
            if not same or (moved and old["position"] != new["position"]):
                return True
            before = dict(before, track=new)
        return before != after

    def _poll(force: bool = False) -> None:
        """Ask Jellyfin for every placement that is due. force asks now, whatever poll_seconds says."""
        for instance_id in ctx.instances():
            settings = ctx.settings(instance_id)
            with lock:
                try:
                    update(instance_id, settings, clock(), force)
                except Exception:  # one placement must not stop the others
                    ctx.log.exception("jellyfin update failed for %s", instance_id)
                current = view(instance_id)
                entry = store.get(instance_id) or {}
                rolling = current["playing"] and not current["track"]["paused"]
                current.pop("now")
                if differs(entry.get("shown"), current):
                    changed.append(instance_id)
                entry["shown"] = current
                if rolling and settings.get("take_screen") is True:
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
