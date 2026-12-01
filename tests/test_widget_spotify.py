"""The Spotify widget: signing in, and what a Spotify account is playing now or played recently."""
import base64
import io
import json
import sys
import urllib.error
import urllib.parse

import pytest

URL = "/api/widgets/spotify/state?instance=spotify"
ROOT = "/api/widgets/spotify"
LOOPBACK = "http://127.0.0.1:8080/api/widgets/spotify/callback"
HTTPS_REDIRECT = "https://fg.example.com/api/widgets/spotify/callback"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API = "https://api.spotify.com/v1"
SETTINGS = {"client_id": "cid", "client_secret": "s3cret"}
SECRETS = ("s3cret", "access-token-", "refresh-token-")


def track(title="Pelota", **extra):
    item = {
        "type": "track", "name": title, "duration_ms": 200_000,
        "artists": [{"name": "Khruangbin"}],
        "album": {"name": "Mordechai", "images": [{"url": "https://i.scdn.co/image/big", "width": 640}, {"url": "https://i.scdn.co/image/small", "width": 64}]},
    }
    item.update(extra)
    return item


def episode(**extra):
    item = {
        "type": "episode", "name": "Episode 12", "duration_ms": 1_800_000,
        "images": [{"url": "https://i.scdn.co/image/ep"}],
        "show": {"name": "Song Exploder", "images": [{"url": "https://i.scdn.co/image/show"}]},
    }
    item.update(extra)
    return item


def now_playing(item, position=60, playing=True):
    return {"is_playing": playing, "progress_ms": position * 1000, "item": item, "currently_playing_type": item.get("type", "track") if isinstance(item, dict) else "unknown"}


def played(item, at):
    return {"track": item, "played_at": at}


class Response(io.BytesIO):
    def __init__(self, body: bytes, status: int = 200):
        super().__init__(body)
        self.status = status


class Spotify:
    """Stands in for Spotify's accounts service and Web API."""

    def __init__(self):
        self.playing = None        # what currently-playing answers; None answers 204
        self.recent = []
        self.calls = []            # (method, url without query, query or form as a dict, headers)
        self.fail = False          # every call raises, as when the network is down
        self.status = None         # answer every API call with this HTTP status
        self.retry_after = None    # the Retry-After header sent with that status
        self.token_error = None    # answer token calls with 400 and this error
        self.token_answer = None   # answer token calls with this body
        self.rotate = False        # hand out a new refresh token on every refresh
        self.answer = None         # answer every API call with this body
        self.name = "Phillip"
        self.refresh_valid = {"refresh-token-0"}
        self.access_valid = set()
        self.issued = 0

    def expire_access_tokens(self):
        self.access_valid.clear()

    def _issue(self, refresh=None):
        self.issued += 1
        token = f"access-token-{self.issued}"
        self.access_valid.add(token)
        body = {"access_token": token, "token_type": "Bearer", "expires_in": 3600, "scope": "x"}
        if refresh:
            body["refresh_token"] = refresh
        return body

    def _refuse(self, url, status, body, headers=None):
        raise urllib.error.HTTPError(url, status, "refused", headers or {}, io.BytesIO(json.dumps(body).encode()))

    def __call__(self, request, timeout=None):
        url = request.full_url
        parts = urllib.parse.urlsplit(url)
        bare = f"{parts.scheme}://{parts.netloc}{parts.path}"
        headers = {k.lower(): v for k, v in request.header_items()}
        form = dict(urllib.parse.parse_qsl((request.data or b"").decode())) if request.data else dict(urllib.parse.parse_qsl(parts.query))
        self.calls.append((request.get_method(), bare, form, headers))
        if self.fail:
            raise OSError("unreachable")
        if bare == TOKEN_URL:
            assert request.get_method() == "POST"
            assert headers["authorization"] == "Basic " + base64.b64encode(b"cid:s3cret").decode()
            if self.token_answer is not None:
                return Response(self.token_answer)
            if self.token_error:
                self._refuse(url, 400, {"error": self.token_error, "error_description": "no"})
            if form.get("grant_type") == "authorization_code":
                if form.get("code") != "good-code":
                    self._refuse(url, 400, {"error": "invalid_grant"})
                refresh = f"refresh-token-{len(self.refresh_valid)}"
                self.refresh_valid.add(refresh)
                return Response(json.dumps(self._issue(refresh)).encode())
            if form.get("grant_type") == "refresh_token":
                if form.get("refresh_token") not in self.refresh_valid:
                    self._refuse(url, 400, {"error": "invalid_grant"})
                refresh = None
                if self.rotate:
                    self.refresh_valid.discard(form["refresh_token"])
                    refresh = "refresh-token-rotated-" + str(self.issued)
                    self.refresh_valid.add(refresh)
                return Response(json.dumps(self._issue(refresh)).encode())
            self._refuse(url, 400, {"error": "unsupported_grant_type"})
        assert bare.startswith(API + "/"), bare
        if self.status:
            self._refuse(url, self.status, {"error": {"status": self.status}}, {"Retry-After": self.retry_after} if self.retry_after is not None else {})
        if headers.get("authorization", "")[len("Bearer "):] not in self.access_valid:
            self._refuse(url, 401, {"error": {"status": 401, "message": "The access token expired"}})
        if self.answer is not None:
            return Response(self.answer)
        if bare == API + "/me":
            return Response(json.dumps({"display_name": self.name, "id": "u1"}).encode())
        if bare == API + "/me/player/currently-playing":
            if self.playing is None:
                return Response(b"", 204)
            return Response(json.dumps(self.playing).encode())
        if bare == API + "/me/player/recently-played":
            return Response(json.dumps({"items": self.recent[: int(form["limit"])]}).encode())
        raise AssertionError("unexpected call " + url)

    def to(self, url):
        return [call for call in self.calls if call[1] == url]


def token_file(tmp_path):
    return tmp_path / "data" / "spotify" / "tokens.json"


def spotify_app(make_builtin_app, tmp_path, settings=SETTINGS, connected=True, more=()):
    """An app with one Spotify placement per settings mapping. connected signs each of them in beforehand."""
    placements = [settings, *more]
    if connected:
        module_keys = {f"{s.get('client_id', '')}|{str(s.get('account', '')).strip().lower()}" for s in placements}
        token_file(tmp_path).parent.mkdir(parents=True, exist_ok=True)
        token_file(tmp_path).write_text(json.dumps({key: {"refresh_token": "refresh-token-0", "name": "Phillip"} for key in module_keys}))
    lines = "".join(f"  - {{id: spotify, col: {i + 1}, row: 1, settings: {json.dumps(s)}}}\n" for i, s in enumerate(placements))
    app = make_builtin_app("widgets:\n" + lines)
    module = sys.modules["foreground_widget_spotify"]
    module.opener = Spotify()
    now = [10_000.0]
    module.clock = lambda: now[0]
    return app.test_client(), module, now


@pytest.fixture
def sp(make_builtin_app, tmp_path):
    return spotify_app(make_builtin_app, tmp_path)


@pytest.fixture
def fresh(make_builtin_app, tmp_path):
    """Configured, but nobody has signed in."""
    return spotify_app(make_builtin_app, tmp_path, connected=False)


def start(c, instance="spotify", redirect=LOOPBACK):
    return c.post(ROOT + "/connect/start", json={"instance": instance, "redirect_uri": redirect})


def state_of(url):
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["state"]


def finish(c, pasted):
    return c.post(ROOT + "/connect/finish", json={"pasted": pasted})


def status(c, instance="spotify"):
    return c.get(ROOT + "/connect/status?instance=" + instance).get_json()


def stored(tmp_path):
    return json.loads(token_file(tmp_path).read_text()) if token_file(tmp_path).exists() else None


# ---- which redirect addresses are allowed ----

@pytest.mark.parametrize("uri", [LOOPBACK, HTTPS_REDIRECT, "https://fg.example.com:8443/api/widgets/spotify/callback"])
def test_the_loopback_address_and_an_https_callback_are_allowed(sp, uri):
    assert sp[1].redirect_ok(uri) is True


@pytest.mark.parametrize("uri", [
    "http://192.168.1.5:8080/api/widgets/spotify/callback", "http://localhost:8080/api/widgets/spotify/callback",
    "http://127.0.0.1:9999/api/widgets/spotify/callback", "https://evil.example/other", HTTPS_REDIRECT + "?x=1", HTTPS_REDIRECT + "#x",
    "https:///api/widgets/spotify/callback", "javascript:alert(1)", "", None, 7, "https://[bad/api/widgets/spotify/callback",
])
def test_any_other_redirect_address_is_refused(sp, uri):
    assert sp[1].redirect_ok(uri) is False


def test_token_key_is_the_client_id_and_the_account_name(sp):
    key = sp[1].token_key
    assert key({"client_id": " cid ", "client_secret": "x", "account": " Dara "}) == "cid|dara"
    assert key({"client_id": "cid", "client_secret": "x"}) == "cid|"
    assert key({"client_id": "cid", "client_secret": ""}) is None and key({"client_secret": "x"}) is None and key({}) is None


# ---- starting the sign-in ----

def test_start_gives_spotifys_authorize_address(fresh):
    c, module, now = fresh
    url = start(c).get_json()["url"]
    assert url.startswith("https://accounts.spotify.com/authorize?")
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    assert query["response_type"] == "code" and query["client_id"] == "cid" and query["redirect_uri"] == LOOPBACK
    assert query["scope"] == "user-read-currently-playing user-read-recently-played"
    assert len(query["state"]) >= 32 and query["state"] != state_of(start(c).get_json()["url"])
    assert "s3cret" not in url and module.opener.calls == []


@pytest.mark.parametrize("body", [
    {"instance": "nope", "redirect_uri": LOOPBACK}, {"instance": "spotify", "redirect_uri": "http://192.168.1.5:8080/x"},
    {"instance": "spotify"}, {"redirect_uri": LOOPBACK, "instance": 7}, [], "x",
])
def test_start_refuses_an_unknown_placement_or_a_redirect_address_it_does_not_allow(fresh, body):
    response = fresh[0].post(ROOT + "/connect/start", json=body)
    assert response.status_code == 400 and response.get_json()["error"]


def test_start_needs_the_client_id_and_secret(make_builtin_app, tmp_path):
    c, module, now = spotify_app(make_builtin_app, tmp_path, {"client_id": "cid"}, connected=False)
    response = start(c)
    assert response.status_code == 400 and "Settings" in response.get_json()["error"]


# ---- finishing it by pasting the address ----

def test_pasting_the_address_exchanges_the_code_and_stores_the_sign_in(fresh, tmp_path):
    c, module, now = fresh
    assert status(c) == {"configured": True, "connected": False, "name": ""}
    state = state_of(start(c).get_json()["url"])
    response = finish(c, f"  {LOOPBACK}?code=good-code&state={state} \n")
    assert response.status_code == 200 and response.get_json() == {"connected": True, "name": "Phillip"}
    method, url, form, headers = module.opener.to(TOKEN_URL)[0]
    assert form == {"grant_type": "authorization_code", "code": "good-code", "redirect_uri": LOOPBACK}
    assert headers["content-type"] == "application/x-www-form-urlencoded"
    assert stored(tmp_path) == {"cid|": {"refresh_token": "refresh-token-1", "name": "Phillip"}}
    assert status(c) == {"configured": True, "connected": True, "name": "Phillip"}


def test_a_state_works_once(fresh):
    c, module, now = fresh
    state = state_of(start(c).get_json()["url"])
    assert finish(c, f"{LOOPBACK}?code=good-code&state={state}").status_code == 200
    again = finish(c, f"{LOOPBACK}?code=good-code&state={state}")
    assert again.status_code == 400 and "expired" in again.get_json()["error"]


def test_a_state_expires_after_ten_minutes(fresh, tmp_path):
    c, module, now = fresh
    state = state_of(start(c).get_json()["url"])
    now[0] += 601
    assert finish(c, f"{LOOPBACK}?code=good-code&state={state}").status_code == 400
    assert stored(tmp_path) is None and module.opener.calls == []


def test_a_state_from_another_run_of_the_server_is_unknown(fresh, make_builtin_app, tmp_path):
    state = state_of(start(fresh[0]).get_json()["url"])
    c, module, now = spotify_app(make_builtin_app, tmp_path, connected=False)
    assert finish(c, f"{LOOPBACK}?code=good-code&state={state}").status_code == 400


@pytest.mark.parametrize("pasted", [
    "", "   ", "https://accounts.spotify.com/authorize?client_id=x", LOOPBACK, LOOPBACK + "?code=good-code",
    LOOPBACK + "?error=access_denied&state=STATE", LOOPBACK + "?code=good-code&state=stale", "not an address at all",
    7, None, ["x"], LOOPBACK + "?state=STATE",
])
def test_pasting_anything_else_gets_a_plain_message_and_stores_nothing(fresh, tmp_path, pasted):
    c, module, now = fresh
    state = state_of(start(c).get_json()["url"])
    if isinstance(pasted, str):
        pasted = pasted.replace("STATE", state)
    response = finish(c, pasted)
    assert response.status_code == 400 and len(response.get_json()["error"]) > 10
    assert stored(tmp_path) is None and module.opener.calls == []
    assert status(c)["connected"] is False


def test_a_code_spotify_refuses_is_a_message_not_a_crash(fresh, tmp_path):
    c, module, now = fresh
    state = state_of(start(c).get_json()["url"])
    response = finish(c, f"{LOOPBACK}?code=bad-code&state={state}")
    assert response.status_code == 400 and response.get_json()["error"] and stored(tmp_path) is None


@pytest.mark.parametrize("answer", [b"<html>Bad gateway</html>", b"{}", b"[]", b"", b'{"access_token": 7, "refresh_token": "r"}', b'{"access_token": "a"}'])
def test_a_token_answer_that_makes_no_sense_is_a_message_not_a_crash(fresh, tmp_path, answer):
    c, module, now = fresh
    module.opener.token_answer = answer
    state = state_of(start(c).get_json()["url"])
    response = finish(c, f"{LOOPBACK}?code=good-code&state={state}")
    assert response.status_code == 400 and response.get_json()["error"] and stored(tmp_path) is None


def test_spotify_out_of_reach_while_finishing_is_a_message(fresh):
    c, module, now = fresh
    state = state_of(start(c).get_json()["url"])
    module.opener.fail = True
    assert finish(c, f"{LOOPBACK}?code=good-code&state={state}").status_code == 400


def test_the_sign_in_is_kept_when_the_display_name_cannot_be_read(fresh, tmp_path):
    c, module, now = fresh
    module.opener.answer = b"nonsense"
    state = state_of(start(c).get_json()["url"])
    assert finish(c, f"{LOOPBACK}?code=good-code&state={state}").get_json() == {"connected": True, "name": ""}
    assert stored(tmp_path)["cid|"]["refresh_token"] == "refresh-token-1"


# ---- finishing it by coming back over https ----

def test_the_https_callback_stores_the_sign_in_and_returns_to_the_connect_page(fresh, tmp_path):
    c, module, now = fresh
    state = state_of(start(c, redirect=HTTPS_REDIRECT).get_json()["url"])
    response = c.get(f"{ROOT}/callback?code=good-code&state={state}")
    assert response.status_code == 302 and response.headers["Location"] == ROOT + "/connect?instance=spotify&result=ok"
    assert module.opener.to(TOKEN_URL)[0][2]["redirect_uri"] == HTTPS_REDIRECT
    assert stored(tmp_path)["cid|"]["refresh_token"] == "refresh-token-1"


@pytest.mark.parametrize("query", ["error=access_denied&state=STATE", "code=good-code&state=stale", "code=bad-code&state=STATE", ""])
def test_a_callback_that_did_not_work_returns_to_the_connect_page_saying_so(fresh, tmp_path, query):
    c, module, now = fresh
    state = state_of(start(c, redirect=HTTPS_REDIRECT).get_json()["url"])
    response = c.get(f"{ROOT}/callback?" + query.replace("STATE", state))
    location = response.headers["Location"]
    assert response.status_code == 302 and location.startswith(ROOT + "/connect?") and "result=" in location and "result=ok" not in location
    assert stored(tmp_path) is None


# ---- the access token ----

def test_an_access_token_is_reused_until_it_is_about_to_expire(sp):
    c, module, now = sp
    assert module.access_token(SETTINGS, now[0]) == "access-token-1"
    now[0] += 3600 - 61
    assert module.access_token(SETTINGS, now[0]) == "access-token-1"
    now[0] += 2
    assert module.access_token(SETTINGS, now[0]) == "access-token-2"
    refreshes = module.opener.to(TOKEN_URL)
    assert len(refreshes) == 2 and refreshes[0][2] == {"grant_type": "refresh_token", "refresh_token": "refresh-token-0"}


def test_a_new_refresh_token_replaces_the_stored_one(sp, tmp_path):
    c, module, now = sp
    module.opener.rotate = True
    module.access_token(SETTINGS, now[0])
    assert stored(tmp_path)["cid|"] == {"refresh_token": "refresh-token-rotated-0", "name": "Phillip"}
    now[0] += 4000
    assert module.access_token(SETTINGS, now[0]) == "access-token-2"


def test_a_refresh_without_a_new_refresh_token_keeps_the_old_one(sp, tmp_path):
    c, module, now = sp
    module.access_token(SETTINGS, now[0])
    assert stored(tmp_path)["cid|"]["refresh_token"] == "refresh-token-0"


def test_a_refused_refresh_token_is_forgotten(sp, tmp_path):
    c, module, now = sp
    module.opener.refresh_valid.clear()
    assert module.access_token(SETTINGS, now[0]) is None
    assert stored(tmp_path) == {} and status(c)["connected"] is False


def test_other_refresh_failures_keep_the_sign_in(sp, tmp_path):
    c, module, now = sp
    module.opener.fail = True
    with pytest.raises(Exception):
        module.access_token(SETTINGS, now[0])
    module.opener.fail, module.opener.token_error = False, "server_error"
    with pytest.raises(Exception):
        module.access_token(SETTINGS, now[0])
    assert stored(tmp_path)["cid|"]["refresh_token"] == "refresh-token-0" and status(c)["connected"] is True


def test_forgetting_the_access_token_asks_for_a_new_one(sp):
    c, module, now = sp
    module.access_token(SETTINGS, now[0])
    module.forget_access(SETTINGS)
    assert module.access_token(SETTINGS, now[0]) == "access-token-2"


def test_not_connected_or_not_configured_has_no_access_token(fresh):
    c, module, now = fresh
    assert module.access_token(SETTINGS, now[0]) is None and module.access_token({"client_id": "cid"}, now[0]) is None
    assert module.opener.calls == []


def test_the_sign_in_survives_a_restart(fresh, make_builtin_app, tmp_path):
    c, module, now = fresh
    state = state_of(start(c).get_json()["url"])
    finish(c, f"{LOOPBACK}?code=good-code&state={state}")
    c2, module2, now2 = spotify_app(make_builtin_app, tmp_path, connected=False)
    assert status(c2) == {"configured": True, "connected": True, "name": "Phillip"}


def test_accounts_keep_separate_sign_ins(make_builtin_app, tmp_path):
    dara = dict(SETTINGS, account="Dara")
    c, module, now = spotify_app(make_builtin_app, tmp_path, SETTINGS, connected=False, more=[dara])
    module.opener.name = "Dara"
    state = state_of(start(c, instance="spotify-2").get_json()["url"])
    assert finish(c, f"{LOOPBACK}?code=good-code&state={state}").get_json()["name"] == "Dara"
    assert status(c, "spotify-2")["connected"] is True and status(c, "spotify")["connected"] is False
    assert list(stored(tmp_path)) == ["cid|dara"]


def test_a_changed_client_id_or_account_is_not_connected_and_deletes_nothing(sp, tmp_path):
    c, module, now = sp
    assert module.access_token(dict(SETTINGS, client_id="other"), now[0]) is None
    assert module.access_token(dict(SETTINGS, account="dara"), now[0]) is None
    assert stored(tmp_path)["cid|"]["refresh_token"] == "refresh-token-0"


@pytest.mark.parametrize("content", ["", "nonsense", "[]", '"x"', '{"cid|": "x"}', '{"cid|": {"refresh_token": 7}}', None])
def test_a_token_file_that_makes_no_sense_means_not_connected_and_the_next_sign_in_rewrites_it(make_builtin_app, tmp_path, content):
    if content is not None:
        token_file(tmp_path).parent.mkdir(parents=True, exist_ok=True)
        token_file(tmp_path).write_text(content)
    c, module, now = spotify_app(make_builtin_app, tmp_path, connected=False)
    assert status(c)["connected"] is False and module.access_token(SETTINGS, now[0]) is None
    state = state_of(start(c).get_json()["url"])
    assert finish(c, f"{LOOPBACK}?code=good-code&state={state}").status_code == 200
    assert stored(tmp_path) == {"cid|": {"refresh_token": "refresh-token-1", "name": "Phillip"}}


def test_connect_status_of_an_unknown_placement_is_404(sp):
    assert sp[0].get(ROOT + "/connect/status?instance=nope").status_code == 404


def test_no_answer_and_no_log_line_carries_a_secret(fresh, caplog):
    c, module, now = fresh
    bodies = []
    with caplog.at_level("DEBUG"):
        first = start(c)
        state = state_of(first.get_json()["url"])
        bodies += [first.get_data(as_text=True), finish(c, f"{LOOPBACK}?code=good-code&state={state}").get_data(as_text=True)]
        bodies.append(c.get(ROOT + "/connect/status?instance=spotify").get_data(as_text=True))
        state = state_of(start(c).get_json()["url"])
        bodies.append(finish(c, f"{LOOPBACK}?code=bad-code&state={state}").get_data(as_text=True))
        module.opener.refresh_valid.clear()
        module.forget_access(SETTINGS)
        module.access_token(SETTINGS, now[0])
        module.opener.token_answer = b"<html>"
        state = state_of(start(c).get_json()["url"])
        bodies.append(finish(c, f"{LOOPBACK}?code=good-code&state={state}").get_data(as_text=True))
    for text in bodies + [caplog.text]:
        assert not any(secret in text for secret in SECRETS), text
