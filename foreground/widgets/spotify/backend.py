"""Spotify widget backend: what a Spotify account is playing now, and what it played before.

Spotify needs a one-time sign-in. The user creates an app at developer.spotify.com (client ID and
secret), opens this widget's connect page and approves it. Spotify then sends the browser to a
redirect address with a code in it. Spotify only redirects to https addresses or to
http://127.0.0.1, so on a plain http server the browser ends on a 127.0.0.1 page that does not
load, and the user pastes that address back; over https the sign-in returns here by itself.

The code is exchanged for a refresh token, kept in this widget's data folder under the client ID
and the placement's "account" setting (instance ids shift when placements are rearranged). The
client secret and every token stay in this backend.
"""
import base64
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from flask import abort, jsonify, redirect, request, send_from_directory

# Module level so tests can replace them.
clock = time.time
opener = urllib.request.urlopen
poll = None           # set by setup()
access_token = None   # set by setup()
forget_access = None  # set by setup()

AUTHORIZE_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API = "https://api.spotify.com/v1"
SCOPES = "user-read-currently-playing user-read-recently-played"
CALLBACK_PATH = "/api/widgets/spotify/callback"
LOOPBACK_REDIRECT = "http://127.0.0.1:8080" + CALLBACK_PATH
CONNECT_PATH = "/api/widgets/spotify/connect"
STATE_TTL_SECONDS = 600
TIMEOUT_SECONDS = 8
EXPIRY_MARGIN_SECONDS = 60   # renew an access token with less than this left
TICK_SECONDS = 5
MAX_RECENT = 20
RECENT_EVERY_SECONDS = 60       # recent tracks change slowly; do not ask on every poll
GIVE_UP_PLAYING_SECONDS = 300   # out of reach this long: stop saying something is playing
PAUSED_GIVE_UP_SECONDS = 300    # paused this long: show what played before instead
JUMP_SECONDS = 5                # a start time moving by more than this is a seek, not jitter


class Refused(Exception):
    """Spotify's accounts service said no. `error` is its error word, such as invalid_grant."""

    def __init__(self, error: str):
        super().__init__(f"Spotify refused the sign-in ({error})")
        self.error = error


def _str(value) -> str:
    return value.strip() if isinstance(value, str) else ""


class Problem(Exception):
    """Something this backend found wrong. Its text is ours, so it is safe to show and to log."""


class Forbidden(Problem):
    """Spotify answered 403: it knows the account and will not serve it."""

    def __init__(self):
        super().__init__("Spotify will not serve this account (403). Add the account under User Management in your "
                         "Spotify app, and check that the app's owner has Spotify Premium.")


class SlowDown(Exception):
    """Spotify answered 429. `seconds` is how long it asked us to wait, or None when it did not say."""

    def __init__(self, seconds: int | None):
        super().__init__("Spotify asked for fewer requests")
        self.seconds = seconds


def _number(settings: dict, name: str, default: int, low: int, high: int) -> int:
    try:
        return min(high, max(low, int(settings.get(name, default))))
    except (TypeError, ValueError):
        return default


def _seconds(milliseconds) -> int | None:
    if isinstance(milliseconds, (int, float)) and not isinstance(milliseconds, bool) and milliseconds >= 0:
        return int(milliseconds // 1000)
    return None


def _epoch(value) -> int | None:
    """Spotify writes times like 2026-11-30T19:00:00.123Z."""
    match = re.match(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})", value) if isinstance(value, str) else None
    if not match:
        return None
    try:
        return int(datetime.fromisoformat(match.group(1)).replace(tzinfo=timezone.utc).timestamp())
    except ValueError:
        return None


def _image(images) -> str | None:
    """The first https picture. Spotify lists them widest first."""
    for image in images if isinstance(images, list) else []:
        url = _str(image.get("url")) if isinstance(image, dict) else ""
        if url.startswith("https://"):
            return url
    return None


def describe(item: object) -> dict | None:
    """Title, the two lines under it, and a picture, for a track or a podcast episode."""
    if not isinstance(item, dict) or not _str(item.get("name")):
        return None
    if _str(item.get("type")) == "episode":
        show = item.get("show") if isinstance(item.get("show"), dict) else {}
        artist, album, kind = _str(show.get("name")), "", "episode"
        image = _image(item.get("images")) or _image(show.get("images"))
    else:
        record = item.get("album") if isinstance(item.get("album"), dict) else {}
        artists = item.get("artists") if isinstance(item.get("artists"), list) else []
        artist = ", ".join(_str(a.get("name")) for a in artists if isinstance(a, dict) and _str(a.get("name")))
        album, kind, image = _str(record.get("name")), "track", _image(record.get("images"))
    return {"title": _str(item.get("name")), "artist": artist, "album": album, "kind": kind, "image": image}


def redirect_ok(uri: object) -> bool:
    """Only the loopback address, or this widget's callback on an https address."""
    if not isinstance(uri, str):
        return False
    if uri == LOOPBACK_REDIRECT:
        return True
    try:
        parts = urllib.parse.urlsplit(uri)
        parts.port  # raises for a port that is not a number
    except ValueError:
        return False
    return bool(parts.scheme == "https" and parts.hostname and parts.path == CALLBACK_PATH
                and not parts.query and not parts.fragment and "#" not in uri and "?" not in uri)


def token_key(settings: dict) -> str | None:
    """What a sign-in is stored under. None when the client ID or secret is missing."""
    client_id, secret = _str(settings.get("client_id")), _str(settings.get("client_secret"))
    if not client_id or not secret:
        return None
    return f"{client_id}|{_str(settings.get('account')).lower()}"


def fetch(req: urllib.request.Request) -> tuple[int, bytes, dict]:
    """(status, body, headers). An HTTP error status is an answer, not an exception."""
    try:
        with opener(req, timeout=TIMEOUT_SECONDS) as response:
            return getattr(response, "status", 200), response.read(), dict(getattr(response, "headers", None) or {})
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers or {})


def setup(ctx):
    global access_token, forget_access, poll

    store = {}      # instance_id -> what was last learned for it
    changed = []    # instance ids whose frontends need telling
    # Three locks, so that no page waits on Spotify. `lock` guards the dictionaries below and is never
    # held across a request. `refresh_lock` makes token renewal one at a time, and `poll_lock` does the
    # same for polls; both are held across requests, and no route takes either.
    lock = threading.RLock()
    refresh_lock = threading.Lock()
    poll_lock = threading.Lock()
    tokens_path = ctx.data_dir / "tokens.json"
    tokens = {}     # token key -> {"refresh_token", "name"}; mirrors the file
    access = {}     # token key -> {"token", "expires_at"}
    pending = {}    # state -> {"instance", "redirect_uri", "expires_at"}
    unsaved = []    # non-empty once a failed save has been logged, so it is said once

    def load_tokens() -> None:
        try:
            raw = json.loads(tokens_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for key, entry in raw.items() if isinstance(raw, dict) else []:
            if isinstance(entry, dict) and _str(entry.get("refresh_token")):
                tokens[key] = {"refresh_token": entry["refresh_token"], "name": _str(entry.get("name"))}

    def save_tokens() -> bool:
        """Write the sign-ins to disk. False when the data folder cannot be written."""
        try:
            scratch = tokens_path.with_suffix(".tmp")
            scratch.write_text(json.dumps(tokens), encoding="utf-8")
            os.replace(scratch, tokens_path)
        except OSError as exc:
            if not unsaved:
                ctx.log.warning("spotify sign-ins could not be saved to %s: %s", tokens_path.name, type(exc).__name__)
                unsaved.append(True)
            return False
        del unsaved[:]
        return True

    load_tokens()

    def token_call(settings: dict, **form) -> dict:
        """Ask the accounts service for tokens. Raises Refused, Problem or a network error."""
        basic = base64.b64encode(f"{_str(settings.get('client_id'))}:{_str(settings.get('client_secret'))}".encode()).decode()
        req = urllib.request.Request(TOKEN_URL, data=urllib.parse.urlencode(form).encode(), method="POST", headers={
            "Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
        status, body, _ = fetch(req)
        try:
            answer = json.loads(body.decode("utf-8"))
        except ValueError:
            answer = None
        if isinstance(answer, dict) and _str(answer.get("error")):
            raise Refused(answer["error"][:60])
        if status != 200 or not isinstance(answer, dict) or not _str(answer.get("access_token")):
            raise Problem(f"Spotify's sign-in service gave an answer that makes no sense (status {status})")
        return answer

    def remember_access(key: str, answer: dict, now: float) -> str:
        lifetime = answer.get("expires_in")
        if not isinstance(lifetime, (int, float)) or isinstance(lifetime, bool) or lifetime <= 0:
            lifetime = 3600
        access[key] = {"token": answer["access_token"], "expires_at": now + lifetime}
        return answer["access_token"]

    def _access_token(settings: dict, now: float) -> str | None:
        """A working access token for this placement, or None when nobody has signed in."""
        key = token_key(settings)
        with refresh_lock:  # one renewal at a time, so placements sharing a sign-in share the result
            with lock:
                if key is None or key not in tokens:
                    return None
                held = access.get(key)
                if held and held["expires_at"] - now >= EXPIRY_MARGIN_SECONDS:
                    return held["token"]
                refresh_token = tokens[key]["refresh_token"]
            try:
                answer = token_call(settings, grant_type="refresh_token", refresh_token=refresh_token)
            except Refused as exc:
                if exc.error != "invalid_grant":
                    raise
                ctx.log.warning("spotify sign-in for '%s' is no longer accepted; connect again", key.split("|", 1)[1] or "default")
                with lock:
                    tokens.pop(key, None)
                    access.pop(key, None)
                    save_tokens()
                return None
            with lock:
                if key not in tokens:
                    return None
                if _str(answer.get("refresh_token")) and answer["refresh_token"] != tokens[key]["refresh_token"]:
                    tokens[key]["refresh_token"] = answer["refresh_token"]
                    save_tokens()  # if it cannot be written, the new token still serves until a restart
                return remember_access(key, answer, now)

    def _forget_access(settings: dict) -> None:
        with lock:
            access.pop(token_key(settings), None)

    access_token, forget_access = _access_token, _forget_access

    def display_name(token: str) -> str:
        try:
            status, body, _ = fetch(urllib.request.Request(API + "/me", headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}))
            answer = json.loads(body.decode("utf-8"))
            return _str(answer.get("display_name")) or _str(answer.get("id")) if status == 200 and isinstance(answer, dict) else ""
        except Exception:
            return ""

    def complete(code: str, state: str) -> tuple[str | None, str, str]:
        """Finish a sign-in. (instance id, result word, message or display name); result "ok" means signed in."""
        now = clock()
        with lock:
            for old in [s for s, entry in pending.items() if entry["expires_at"] <= now]:
                del pending[old]
            entry = pending.pop(state, None) if state else None
        if entry is None:
            return None, "expired", "That sign-in has expired. Press Connect to Spotify and try again."
        instance_id = entry["instance"]
        settings = ctx.settings(instance_id)
        key = token_key(settings)
        if key is None:
            return instance_id, "setup", "Save the Spotify client ID and secret in Settings first."
        try:
            answer = token_call(settings, grant_type="authorization_code", code=code, redirect_uri=entry["redirect_uri"])
            if not _str(answer.get("refresh_token")):
                raise Problem("Spotify's sign-in service gave no refresh token")
        except Refused as exc:
            ctx.log.warning("spotify sign-in for %s was refused: %s", instance_id, exc.error)
            return instance_id, "refused", f"Spotify refused the sign-in ({exc.error}). Check the client ID and secret, then try again."
        except Exception as exc:
            ctx.log.warning("spotify sign-in for %s failed: %s", instance_id, type(exc).__name__)
            return instance_id, "failed", "Spotify could not be reached, or gave an answer that makes no sense. Try again."
        name = display_name(answer["access_token"])
        with lock:
            previous = tokens.get(key)
            tokens[key] = {"refresh_token": answer["refresh_token"], "name": name}
            if not save_tokens():  # a sign-in that would vanish at the next restart is not a sign-in
                if previous is None:
                    del tokens[key]
                else:
                    tokens[key] = previous
                return instance_id, "unsaved", ("The sign-in worked but could not be saved on the server. "
                                                "Check that Foreground can write to its data folder, then try again.")
            remember_access(key, answer, now)
        return instance_id, "ok", name

    def refuse(message: str):
        return jsonify({"error": message}), 400

    @ctx.blueprint.post("/connect/start")
    def connect_start():
        body = request.get_json(silent=True)
        body = body if isinstance(body, dict) else {}
        instance_id, redirect_uri = body.get("instance"), body.get("redirect_uri")
        if not isinstance(instance_id, str) or not ctx.has_instance(instance_id):
            return refuse("That Spotify placement does not exist. Save your settings and open this page again.")
        if not redirect_ok(redirect_uri):
            return refuse("That redirect address cannot be used with Spotify.")
        settings = ctx.settings(instance_id)
        if token_key(settings) is None:
            return refuse("Save the Spotify client ID and secret in Settings first.")
        state = secrets.token_urlsafe(32)
        now = clock()
        with lock:
            for old in [s for s, entry in pending.items() if entry["expires_at"] <= now]:
                del pending[old]
            pending[state] = {"instance": instance_id, "redirect_uri": redirect_uri, "expires_at": now + STATE_TTL_SECONDS}
        query = urllib.parse.urlencode({"response_type": "code", "client_id": _str(settings.get("client_id")),
                                        "scope": SCOPES, "redirect_uri": redirect_uri, "state": state})
        return jsonify({"url": f"{AUTHORIZE_URL}?{query}"})

    @ctx.blueprint.post("/connect/finish")
    def connect_finish():
        body = request.get_json(silent=True)
        pasted = _str(body.get("pasted")) if isinstance(body, dict) else ""
        if not pasted:
            return refuse("Paste the address your browser ended on after approving.")
        try:
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(pasted).query))
        except ValueError:
            query = {}
        if query.get("error"):
            return refuse(f"Spotify did not grant access ({query['error'][:40]}). Press Connect to Spotify and approve it.")
        if not query.get("code") or not query.get("state"):
            return refuse("That address has no sign-in code in it. Paste the address your browser ended on after approving.")
        _, result, detail = complete(query["code"], query["state"])
        if result != "ok":
            return refuse(detail)
        return jsonify({"connected": True, "name": detail})

    @ctx.blueprint.get("/callback")
    def callback():
        code, state = request.args.get("code", ""), request.args.get("state", "")
        if request.args.get("error") or not code:
            with lock:
                entry = pending.pop(state, None)
            instance_id, result = (entry or {}).get("instance"), "denied" if request.args.get("error") else "expired"
        else:
            instance_id, result, _ = complete(code, state)
        target = {"instance": instance_id, "result": result} if instance_id else {"result": result}
        return redirect(f"{CONNECT_PATH}?{urllib.parse.urlencode(target)}", code=302)

    @ctx.blueprint.get("/connect")
    def connect_page():
        """The sign-in page. It holds nothing of its own: it asks the routes above."""
        instance_id = request.args.get("instance") or ctx.instances()[0]
        if not ctx.has_instance(instance_id):
            abort(404)
        return send_from_directory(Path(__file__).parent, "connect.html", mimetype="text/html", max_age=0)

    @ctx.blueprint.get("/connect/status")
    def connect_status():
        instance_id = request.args.get("instance") or ctx.instances()[0]
        if not ctx.has_instance(instance_id):
            abort(404)
        key = token_key(ctx.settings(instance_id))
        with lock:
            entry = tokens.get(key) if key else None
            return jsonify({"configured": key is not None, "connected": entry is not None, "name": entry["name"] if entry else ""})

    # ---- what is playing ----

    def ask(settings: dict, now: float, path: str, **params) -> object:
        """A Web API answer, or None for an empty one. LookupError when nobody is signed in."""
        url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
        for attempt in (1, 2):
            token = _access_token(settings, now)
            if token is None:
                raise LookupError("not connected")
            status, body, headers = fetch(urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}))
            if status != 401 or attempt == 2:
                break
            _forget_access(settings)  # the access token ran out early: renew it and ask once more
        if status == 429:
            wait = next((value for name, value in headers.items() if name.lower() == "retry-after"), None)
            try:
                wait = int(wait)
            except (TypeError, ValueError):
                wait = None
            raise SlowDown(min(wait, 3600) if wait and wait > 0 else None)
        if status == 403:
            raise Forbidden()
        if status >= 400:
            raise Problem(f"Spotify answered with status {status}")
        if status == 204 or not body.strip():
            return None
        try:
            return json.loads(body.decode("utf-8"))
        except ValueError:
            raise Problem("Spotify's answer is not JSON") from None

    def playing_now(entry: dict, settings: dict, now: float) -> dict | None:
        answer = ask(settings, now, "/me/player/currently-playing", additional_types="episode")
        if answer is None:
            return None
        if not isinstance(answer, dict):
            raise Problem("Spotify's answer is not what is playing")
        item = answer.get("item")
        if item is None:
            return None  # nothing, or an advert
        track = describe(item)
        if track is None:
            raise Problem("Spotify's answer has no item that can be shown")
        position, paused = _seconds(answer.get("progress_ms")), answer.get("is_playing") is not True
        key = (track["title"], track["artist"], track["album"])
        if not paused:
            entry.update(paused_key=None, paused_since=None)
        elif entry.get("paused_key") != key:
            entry.update(paused_key=key, paused_since=now)
        elif now - entry["paused_since"] >= PAUSED_GIVE_UP_SECONDS:
            return None  # paused and left: show what played before
        track.update(duration=_seconds(item.get("duration_ms")) or None, position=position, paused=paused,
                     started_at=now - position if position is not None else None, exact=True)
        return track

    def recent_tracks(settings: dict, now: float, count: int) -> list:
        answer = ask(settings, now, "/me/player/recently-played", limit=count)
        items = answer.get("items") if isinstance(answer, dict) else None
        if not isinstance(items, list):
            raise Problem("Spotify's answer has no list of tracks")
        recent = []
        for item in items:
            described = describe(item.get("track")) if isinstance(item, dict) else None
            played_at = _epoch(item.get("played_at")) if described else None
            if described and played_at is not None:
                recent.append(dict(described, played_at=played_at))
        return recent

    def update(instance_id: str, settings: dict, now: float, force: bool) -> None:
        entry = store.setdefault(instance_id, {"track": None, "recent": [], "fetched_at": None, "error": None, "next_at": 0.0,
                                               "recent_at": None, "source": None, "claimed": False, "paused_key": None, "paused_since": None})
        key = token_key(settings)
        if entry["source"] != key:  # changed on the settings page: forget the old account
            entry.update(track=None, recent=[], fetched_at=None, error=None, next_at=0.0, recent_at=None, source=key,
                         paused_key=None, paused_since=None)
        if key is None or key not in tokens or (now < entry["next_at"] and not force):
            return
        wait = _number(settings, "poll_seconds", 10, 5, 3600)
        entry["next_at"] = now + wait
        count = _number(settings, "recent_count", 5, 0, MAX_RECENT)
        try:
            track = playing_now(entry, settings, now)
            entry.update(track=track, fetched_at=now, error=None, forbidden=False)
            due = entry["recent_at"] is None or now - entry["recent_at"] >= RECENT_EVERY_SECONDS
            if not track and count and due:
                entry.update(recent=recent_tracks(settings, now, count), recent_at=now)
        except LookupError:  # the sign-in is gone; the page says to connect again
            entry.update(track=None, recent=[], fetched_at=None, error=None, recent_at=None, forbidden=False)
        except Exception as exc:  # unreachable, told to slow down, nonsense
            if isinstance(exc, SlowDown):
                entry["next_at"] = now + (exc.seconds or wait)
            if isinstance(exc, (Problem, SlowDown, Refused)):
                error = str(exc)
            elif isinstance(exc, OSError):  # the network; its text names an address, never a credential
                error = f"{type(exc).__name__}: {exc}"
            else:  # text this backend did not write is not repeated: it could quote a request header
                error = f"Spotify could not be asked ({type(exc).__name__})"
            entry["forbidden"] = isinstance(exc, Forbidden)
            if error != entry["error"]:  # say it once, not every few seconds
                ctx.log.warning("spotify fetch failed for %s: %s", instance_id, error)
            entry["error"] = error

    def view(instance_id: str) -> dict:
        settings = ctx.settings(instance_id)
        now = clock()
        key = token_key(settings)
        connected = key is not None and key in tokens
        entry = store.get(instance_id) or {}
        fetched_at = entry.get("fetched_at")
        fresh = fetched_at is not None and now - fetched_at < GIVE_UP_PLAYING_SECONDS
        track = entry.get("track") if connected and fresh else None
        count = _number(settings, "recent_count", 5, 0, MAX_RECENT)
        return {
            "configured": key is not None,
            "connected": connected,
            "playing": track is not None,
            "track": track,
            "recent": entry.get("recent", [])[:count] if connected else [],
            "now": now,
            "stale": bool(connected and fetched_at is not None and entry.get("error")),
            "error": entry.get("error") if connected else None,
            "forbidden": bool(connected and entry.get("forbidden")),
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
        """Ask Spotify for every placement that is due. force asks now, whatever poll_seconds says."""
        for instance_id in ctx.instances():
            settings = ctx.settings(instance_id)
            with poll_lock:  # across the requests; pages do not wait on this one
                try:
                    update(instance_id, settings, clock(), force)
                except Exception as exc:  # one placement must not stop the others
                    ctx.log.error("spotify update failed for %s: %s", instance_id, type(exc).__name__)
            with lock:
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
