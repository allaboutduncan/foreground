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
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import abort, jsonify, redirect, request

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


class Refused(Exception):
    """Spotify's accounts service said no. `error` is its error word, such as invalid_grant."""

    def __init__(self, error: str):
        super().__init__(f"Spotify refused the sign-in ({error})")
        self.error = error


def _str(value) -> str:
    return value.strip() if isinstance(value, str) else ""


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
    global access_token, forget_access

    lock = threading.RLock()
    tokens_path = ctx.data_dir / "tokens.json"
    tokens = {}     # token key -> {"refresh_token", "name"}; mirrors the file
    access = {}     # token key -> {"token", "expires_at"}
    pending = {}    # state -> {"instance", "redirect_uri", "expires_at"}

    def load_tokens() -> None:
        try:
            raw = json.loads(tokens_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for key, entry in raw.items() if isinstance(raw, dict) else []:
            if isinstance(entry, dict) and _str(entry.get("refresh_token")):
                tokens[key] = {"refresh_token": entry["refresh_token"], "name": _str(entry.get("name"))}

    def save_tokens() -> None:
        scratch = tokens_path.with_suffix(".tmp")
        scratch.write_text(json.dumps(tokens), encoding="utf-8")
        os.replace(scratch, tokens_path)

    load_tokens()

    def token_call(settings: dict, **form) -> dict:
        """Ask the accounts service for tokens. Raises Refused, ValueError or a network error."""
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
            raise ValueError(f"Spotify's sign-in service gave an answer that makes no sense (status {status})")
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
        with lock:  # one refresh at a time, so placements sharing a sign-in share the result
            if key is None or key not in tokens:
                return None
            held = access.get(key)
            if held and held["expires_at"] - now >= EXPIRY_MARGIN_SECONDS:
                return held["token"]
            try:
                answer = token_call(settings, grant_type="refresh_token", refresh_token=tokens[key]["refresh_token"])
            except Refused as exc:
                if exc.error != "invalid_grant":
                    raise
                ctx.log.warning("spotify sign-in for '%s' is no longer accepted; connect again", key.split("|", 1)[1] or "default")
                tokens.pop(key, None)
                access.pop(key, None)
                save_tokens()
                return None
            if _str(answer.get("refresh_token")) and answer["refresh_token"] != tokens[key]["refresh_token"]:
                tokens[key]["refresh_token"] = answer["refresh_token"]
                save_tokens()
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
                    raise ValueError("Spotify's sign-in service gave no refresh token")
            except Refused as exc:
                ctx.log.warning("spotify sign-in for %s was refused: %s", instance_id, exc.error)
                return instance_id, "refused", f"Spotify refused the sign-in ({exc.error}). Check the client ID and secret, then try again."
            except Exception as exc:
                ctx.log.warning("spotify sign-in for %s failed: %s", instance_id, type(exc).__name__)
                return instance_id, "failed", "Spotify could not be reached, or gave an answer that makes no sense. Try again."
            name = display_name(remember_access(key, answer, now))
            tokens[key] = {"refresh_token": answer["refresh_token"], "name": name}
            save_tokens()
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

    @ctx.blueprint.get("/connect/status")
    def connect_status():
        instance_id = request.args.get("instance") or ctx.instances()[0]
        if not ctx.has_instance(instance_id):
            abort(404)
        key = token_key(ctx.settings(instance_id))
        with lock:
            entry = tokens.get(key) if key else None
            return jsonify({"configured": key is not None, "connected": entry is not None, "name": entry["name"] if entry else ""})
