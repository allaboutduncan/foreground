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
    module.app_client = app.test_client()  # a second client, for a request made while another is under way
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


# =====================================================================================
# What is playing, what played before, and /state
# =====================================================================================

PLAYER = API + "/me/player/currently-playing"
RECENT = API + "/me/player/recently-played"


def state(c, instance="spotify"):
    return c.get(f"{ROOT}/state?instance={instance}").get_json()


def holder(c):
    return c.get("/api/state").get_json()["focus"]["holder"]


# ---- describing an item ----

def test_a_track_is_described_by_title_artists_album_and_the_largest_cover(sp):
    described = sp[1].describe(track(artists=[{"name": "Khruangbin"}, {"name": "Leon Bridges"}]))
    assert described == {"title": "Pelota", "artist": "Khruangbin, Leon Bridges", "album": "Mordechai", "kind": "track",
                         "image": "https://i.scdn.co/image/big"}


def test_an_episode_is_described_by_its_show(sp):
    assert sp[1].describe(episode()) == {"title": "Episode 12", "artist": "Song Exploder", "album": "", "kind": "episode",
                                          "image": "https://i.scdn.co/image/ep"}
    assert sp[1].describe(episode(images=[]))["image"] == "https://i.scdn.co/image/show"


@pytest.mark.parametrize("item", [
    track(album=None, artists=[]), track(album={"name": None, "images": []}, artists=None), track(album="x", artists=[7, {"name": 3}, None]),
    episode(show=None, images=None), episode(show={"images": "x"}, images=[None, 7, {"url": 3}]),
])
def test_an_item_with_missing_or_odd_parts_is_still_described(sp, item):
    described = sp[1].describe(item)
    assert described["title"] and described["artist"] == "" and described["album"] == "" and described["image"] is None


def test_only_https_pictures_are_passed_on(sp):
    item = track(album={"name": "A", "images": [{"url": "http://i.scdn.co/plain"}, {"url": "javascript:x"}, {"url": "https://i.scdn.co/ok"}]})
    assert sp[1].describe(item)["image"] == "https://i.scdn.co/ok"


@pytest.mark.parametrize("item", [None, 7, "x", [], {}, {"name": ""}, {"name": 7}])
def test_what_has_no_name_is_not_an_item(sp, item):
    assert sp[1].describe(item) is None


# ---- playing ----

def test_what_is_playing_is_reported_with_its_position(sp):
    c, module, now = sp
    module.opener.playing = now_playing(track(), position=60)
    module.poll()
    result = state(c)
    assert result["configured"] is True and result["connected"] is True and result["playing"] is True
    assert result["error"] is None and result["stale"] is False and result["now"] == 10_000.0 and result["recent"] == []
    assert result["track"] == {
        "title": "Pelota", "artist": "Khruangbin", "album": "Mordechai", "kind": "track", "image": "https://i.scdn.co/image/big",
        "duration": 200, "position": 60, "paused": False, "started_at": 9_940.0, "exact": True,
    }
    method, url, query, headers = module.opener.to(PLAYER)[0]
    assert method == "GET" and query == {"additional_types": "episode"} and headers["authorization"] == "Bearer access-token-1"
    assert module.opener.to(RECENT) == []


def test_an_episode_is_reported_as_playing(sp):
    c, module, now = sp
    module.opener.playing = now_playing(episode())
    module.poll()
    assert state(c)["track"]["artist"] == "Song Exploder" and state(c)["track"]["kind"] == "episode"


@pytest.mark.parametrize("answer", [None, b"", b'{"item": null, "is_playing": false}', b'{"currently_playing_type": "ad", "item": null, "is_playing": true}', b"{}"])
def test_no_answer_or_no_item_means_nothing_is_playing(sp, answer):
    c, module, now = sp
    module.opener.answer = answer
    module.poll()
    result = state(c)
    assert result["playing"] is False and result["track"] is None
    assert module.opener.to(PLAYER) and (answer is not None or result["error"] is None)


def test_a_paused_item_is_reported_as_paused(sp):
    c, module, now = sp
    module.opener.playing = now_playing(track(), position=30, playing=False)
    module.poll()
    result = state(c)
    assert result["playing"] is True and result["track"]["paused"] is True and result["track"]["position"] == 30
    assert module.opener.to(RECENT) == []


def test_an_item_paused_for_more_than_five_minutes_gives_way_to_what_played_before(sp):
    c, module, now = sp
    module.opener.playing = now_playing(track(), position=30, playing=False)
    module.opener.recent = [played(track("Earlier"), "2026-11-30T19:00:00Z")]
    module.poll()
    now[0] += 299
    module.poll()
    assert state(c)["playing"] is True and state(c)["track"]["paused"] is True
    now[0] += 12
    module.poll()
    result = state(c)
    assert result["playing"] is False and result["track"] is None and [t["title"] for t in result["recent"]] == ["Earlier"]
    module.opener.playing = now_playing(track(), position=31)
    now[0] += 10
    module.poll()
    assert state(c)["playing"] is True and state(c)["track"]["paused"] is False


def test_pausing_a_different_item_starts_the_five_minutes_again(sp):
    c, module, now = sp
    module.opener.playing = now_playing(track("One"), playing=False)
    module.poll()
    now[0] += 200
    module.opener.playing = now_playing(track("Two"), playing=False)
    module.poll()
    now[0] += 200
    module.poll()
    assert state(c)["playing"] is True and state(c)["track"]["title"] == "Two"


# ---- what played before ----

def test_nothing_playing_lists_what_played_last(make_builtin_app, tmp_path):
    c, module, now = spotify_app(make_builtin_app, tmp_path, dict(SETTINGS, recent_count=2))
    module.opener.recent = [played(track("A"), "2026-11-30T19:00:00.123Z"), played(track("B"), "2026-11-30T18:00:00Z"), played(track("C"), "2026-11-30T17:00:00Z")]
    module.poll()
    result = state(c)
    assert result["playing"] is False and result["track"] is None
    assert [(t["title"], t["played_at"]) for t in result["recent"]] == [("A", 1796065200), ("B", 1796061600)]
    assert set(result["recent"][0]) == {"title", "artist", "album", "kind", "image", "played_at"}
    method, url, query, headers = module.opener.to(RECENT)[0]
    assert query == {"limit": "2"} and headers["authorization"] == "Bearer access-token-1"


def test_recent_items_without_a_name_or_a_time_are_left_out(sp):
    c, module, now = sp
    module.opener.recent = [played(track("A"), "nonsense"), played({"name": ""}, "2026-11-30T18:00:00Z"), 7, {"track": 7}, played(track("D"), "2026-11-30T17:00:00Z")]
    module.poll()
    assert [t["title"] for t in state(c)["recent"]] == ["D"]


def test_recent_items_are_not_asked_for_when_recent_count_is_zero(make_builtin_app, tmp_path):
    c, module, now = spotify_app(make_builtin_app, tmp_path, dict(SETTINGS, recent_count=0))
    module.poll()
    assert module.opener.to(RECENT) == [] and state(c)["recent"] == []


def test_recent_items_are_asked_for_once_a_minute(sp):
    c, module, now = sp
    for _ in range(4):
        module.poll()
        now[0] += 10
    assert len(module.opener.to(RECENT)) == 1
    now[0] += 60
    module.poll()
    assert len(module.opener.to(RECENT)) == 2


# ---- how often, and when not at all ----

@pytest.mark.parametrize("poll_seconds,wait", [(30, 30), (1, 5), (99999, 3600), (None, 10)])
def test_spotify_is_asked_no_more_often_than_poll_seconds(make_builtin_app, tmp_path, poll_seconds, wait):
    c, module, now = spotify_app(make_builtin_app, tmp_path, dict(SETTINGS, poll_seconds=poll_seconds, recent_count=0))
    module.poll()
    now[0] += wait - 1
    module.poll()
    assert len(module.opener.to(PLAYER)) == 1
    now[0] += 1
    module.poll()
    assert len(module.opener.to(PLAYER)) == 2
    module.poll(force=True)
    assert len(module.opener.to(PLAYER)) == 3


def test_nothing_is_fetched_without_a_client_id_and_secret(make_builtin_app, tmp_path):
    c, module, now = spotify_app(make_builtin_app, tmp_path, {"client_id": "cid"}, connected=False)
    module.poll()
    assert module.opener.calls == []
    assert state(c) == {"configured": False, "connected": False, "playing": False, "track": None, "recent": [], "now": 10_000.0,
                        "stale": False, "error": None, "forbidden": False}


def test_nothing_is_fetched_until_someone_signs_in(fresh):
    c, module, now = fresh
    module.poll()
    assert module.opener.calls == []
    result = state(c)
    assert result["configured"] is True and result["connected"] is False and result["playing"] is False and result["error"] is None


def test_signing_in_is_noticed_by_the_next_poll(fresh):
    c, module, now = fresh
    module.poll()
    finish(c, f"{LOOPBACK}?code=good-code&state={state_of(start(c).get_json()['url'])}")
    module.opener.playing = now_playing(track())
    now[0] += 10
    module.poll()
    assert state(c)["connected"] is True and state(c)["playing"] is True


# ---- when it goes wrong ----

def test_a_failed_fetch_keeps_the_last_answer_and_marks_it_stale(sp):
    c, module, now = sp
    module.opener.playing = now_playing(track())
    module.poll()
    module.opener.fail = True
    now[0] += 10
    module.poll()
    result = state(c)
    assert result["playing"] is True and result["stale"] is True and "unreachable" in result["error"]
    now[0] += 300
    module.poll()
    assert state(c)["playing"] is False and state(c)["track"] is None
    module.opener.fail = False
    now[0] += 10
    module.poll()
    assert state(c)["playing"] is True and state(c)["stale"] is False and state(c)["error"] is None


def test_an_expired_access_token_is_renewed_and_the_fetch_tried_again(sp):
    c, module, now = sp
    module.opener.playing = now_playing(track())
    module.poll()
    module.opener.expire_access_tokens()
    now[0] += 10
    module.poll()
    now[0] += 10
    module.poll()
    result = state(c)
    assert result["playing"] is True and result["error"] is None
    assert module.opener.to(PLAYER)[-1][3]["authorization"] == "Bearer access-token-2"


def test_a_sign_in_spotify_no_longer_accepts_shows_as_not_connected(sp):
    c, module, now = sp
    module.opener.playing = now_playing(track())
    module.poll()
    module.opener.expire_access_tokens()
    module.opener.refresh_valid.clear()
    for _ in range(2):
        now[0] += 10
        module.poll()
    result = state(c)
    assert result["connected"] is False and result["playing"] is False and result["track"] is None and result["error"] is None


@pytest.mark.parametrize("retry_after,wait", [("120", 120), ("x", 10), (None, 10), ("-5", 10), ("999999", 3600)])
def test_told_to_slow_down_it_waits_as_long_as_spotify_says(sp, retry_after, wait):
    c, module, now = sp
    module.opener.status, module.opener.retry_after = 429, retry_after
    module.poll()
    assert state(c)["error"]
    module.opener.status = None
    now[0] += wait - 1
    module.poll()
    assert len(module.opener.to(PLAYER)) == 1
    now[0] += 1
    module.poll()
    assert len(module.opener.to(PLAYER)) == 2 and state(c)["error"] is None


@pytest.mark.parametrize("answer", [b"<html>Bad gateway</html>", b"[]", b'"x"', b'{"item": 7}', b'{"item": {"name": "A"}, "progress_ms": "x", "is_playing": true}'])
def test_an_answer_that_makes_no_sense_is_an_error_on_that_placement_only(make_builtin_app, tmp_path, answer):
    c, module, now = spotify_app(make_builtin_app, tmp_path, SETTINGS, more=[dict(SETTINGS, account="dara")])
    real = Spotify.__call__

    class Odd(Spotify):  # the first placement's player call gets the nonsense
        def __call__(self, request, timeout=None):
            self.answer = answer if request.full_url.startswith(PLAYER) and not self.to(PLAYER) else None
            return real(self, request, timeout)

    module.opener.__class__ = Odd
    module.opener.playing = now_playing(track())
    module.poll()
    first, second = state(c, "spotify"), state(c, "spotify-2")
    if answer.startswith(b'{"item": {'):
        assert first["playing"] is True and first["track"]["position"] is None and first["track"]["started_at"] is None
    else:
        assert first["error"] and first["playing"] is False
    assert second["playing"] is True and second["error"] is None


def test_an_http_error_from_spotify_is_an_error_that_names_the_status(sp):
    c, module, now = sp
    module.opener.status = 503
    module.poll()
    assert "503" in state(c)["error"]


def test_placements_sharing_a_sign_in_renew_it_once(make_builtin_app, tmp_path):
    c, module, now = spotify_app(make_builtin_app, tmp_path, SETTINGS, more=[dict(SETTINGS, recent_count=3)])
    module.opener.playing = now_playing(track())
    module.poll()
    assert len(module.opener.to(TOKEN_URL)) == 1 and len(module.opener.to(PLAYER)) == 2
    assert state(c, "spotify")["playing"] is True and state(c, "spotify-2")["playing"] is True


def test_unknown_instance_is_404(sp):
    assert sp[0].get(ROOT + "/state?instance=nope").status_code == 404


def test_state_carries_no_secret(sp):
    c, module, now = sp
    module.opener.playing = now_playing(track())
    module.poll()
    text = c.get(URL).get_data(as_text=True)
    assert "Pelota" in text and not any(secret in text for secret in SECRETS)
    module.opener.fail = True
    module.poll(force=True)
    text = c.get(URL).get_data(as_text=True)
    assert "unreachable" in text and not any(secret in text for secret in SECRETS)


def test_errors_are_logged_once_and_without_secrets(sp, caplog):
    c, module, now = sp
    module.opener.fail = True
    with caplog.at_level("DEBUG"):
        for _ in range(3):
            module.poll(force=True)
    assert caplog.text.count("spotify fetch failed") == 1 and not any(secret in caplog.text for secret in SECRETS)


# ---- taking the screen, telling frontends ----

def test_playing_does_not_take_the_screen_unless_asked(sp):
    c, module, now = sp
    module.opener.playing = now_playing(track())
    module.poll()
    assert holder(c) is None


def test_take_screen_holds_the_screen_while_playing_and_not_while_paused_or_stopped(make_builtin_app, tmp_path):
    c, module, now = spotify_app(make_builtin_app, tmp_path, dict(SETTINGS, take_screen=True, recent_count=0))
    module.opener.playing = now_playing(track())
    module.poll()
    assert holder(c) == "spotify"
    module.opener.playing = now_playing(track(), playing=False)
    module.poll(force=True)
    assert holder(c) is None
    module.opener.playing = now_playing(track())
    module.poll(force=True)
    assert holder(c) == "spotify"
    module.opener.playing = None
    module.poll(force=True)
    assert holder(c) is None


def test_frontends_are_told_when_something_changes_but_not_for_the_position_moving_on(sp, monkeypatch):
    c, module, now = sp
    import foreground.bus as bus
    sent = []
    monkeypatch.setattr(bus.EventBus, "publish", lambda self, topic, event, data: sent.append((topic, event, data)))
    module.opener.playing = now_playing(track(), position=60)
    module.poll(force=True)
    now[0] += 10
    module.opener.playing = now_playing(track(), position=70)
    module.poll(force=True)
    assert sent == [("spotify", "changed", {"instance": "spotify"})]
    now[0] += 10
    module.opener.playing = now_playing(track(), position=20)  # a seek
    module.poll(force=True)
    assert len(sent) == 2
    now[0] += 10
    module.opener.playing = now_playing(track(), position=30, playing=False)
    module.poll(force=True)
    assert len(sent) == 3
    now[0] += 10
    module.opener.playing = now_playing(track("Next"), position=1)
    module.poll(force=True)
    assert len(sent) == 4


# ---- the connect page, and theme styles ----

def test_the_connect_page_is_served_for_a_placement_and_carries_no_secret(sp):
    c, module, now = sp
    response = c.get(ROOT + "/connect?instance=spotify")
    html = response.get_data(as_text=True)
    assert response.status_code == 200 and response.mimetype == "text/html" and "sp-connect-paste" in html
    assert not any(secret in html for secret in SECRETS + ("cid",))
    assert c.get(ROOT + "/connect?instance=nope").status_code == 404
    assert c.get(ROOT + "/connect").status_code == 200  # the first placement


def test_the_connect_page_uses_theme_tokens_and_text_only(sp):
    import re
    from pathlib import Path
    html = (Path(sp[1].__file__).parent / "connect.html").read_text(encoding="utf-8")
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", html), "use theme tokens, not literal colours"
    assert "innerHTML" not in html and "document.write" not in html


@pytest.mark.parametrize("theme", ["dusk", "instrument", "marquee"])
def test_each_theme_styles_spotify_as_it_styles_jellyfin(theme):
    from pathlib import Path
    import foreground
    css = (Path(foreground.__file__).parent / "static" / "themes" / f"{theme}.css").read_text(encoding="utf-8")
    jellyfin = [line for line in css.splitlines() if 'data-widget="jellyfin"' in line or ".jf-" in line]
    assert jellyfin, "the theme styles jellyfin"
    for line in jellyfin:
        assert line.replace('data-widget="jellyfin"', 'data-widget="spotify"').replace(".jf-", ".sp-").replace("jf-", "sp-") in css, line


# ---- found in review ----

def test_a_sign_in_that_cannot_be_saved_is_refused_with_a_message(fresh, tmp_path, monkeypatch):
    c, module, now = fresh
    monkeypatch.setattr(module.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("read-only file system")))
    state = state_of(start(c).get_json()["url"])
    response = finish(c, f"{LOOPBACK}?code=good-code&state={state}")
    assert response.status_code == 400 and "could not be saved" in response.get_json()["error"]
    assert status(c)["connected"] is False and stored(tmp_path) is None


def test_a_callback_whose_sign_in_cannot_be_saved_says_so(fresh, monkeypatch):
    c, module, now = fresh
    monkeypatch.setattr(module.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    state = state_of(start(c, redirect=HTTPS_REDIRECT).get_json()["url"])
    response = c.get(f"{ROOT}/callback?code=good-code&state={state}")
    assert response.status_code == 302 and response.headers["Location"].endswith("result=unsaved")


def test_a_new_refresh_token_that_cannot_be_saved_is_still_used(sp, monkeypatch):
    c, module, now = sp
    module.opener.rotate = True
    monkeypatch.setattr(module.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    module.opener.playing = now_playing(track())
    module.poll()
    now[0] += 10
    module.poll()
    assert state(c)["playing"] is True and state(c)["error"] is None and len(module.opener.to(TOKEN_URL)) == 1
    now[0] += 4000
    module.poll()
    assert state(c)["playing"] is True and len(module.opener.to(TOKEN_URL)) == 2


def _in_time(fn, seconds=3):
    import threading
    box = {}
    thread = threading.Thread(target=lambda: box.update(result=fn()), daemon=True)
    thread.start()
    thread.join(seconds)
    return box.get("result")


def test_pages_are_answered_while_spotify_is_slow_to_answer_a_poll(sp):
    import threading
    c, module, now = sp
    module.opener.playing = now_playing(track())
    module.poll()
    entered, release, real = threading.Event(), threading.Event(), Spotify.__call__

    class Slow(Spotify):
        def __call__(self, request, timeout=None):
            entered.set()
            release.wait(10)
            return real(self, request, timeout)

    module.opener.__class__ = Slow
    now[0] += 4000  # the access token is due too, so the poll is stuck in the refresh
    poller = threading.Thread(target=module.poll, daemon=True)
    poller.start()
    assert entered.wait(3)
    try:
        answer = _in_time(lambda: c.get(URL).get_json())
        connect = _in_time(lambda: c.get(ROOT + "/connect/status?instance=spotify").get_json())
    finally:
        release.set()
        poller.join(5)
    assert answer is not None and connect == {"configured": True, "connected": True, "name": "Phillip"}


def test_pages_are_answered_while_a_sign_in_is_being_exchanged(fresh):
    import threading
    c, module, now = fresh
    state = state_of(start(c).get_json()["url"])
    entered, release, real = threading.Event(), threading.Event(), Spotify.__call__

    class Slow(Spotify):
        def __call__(self, request, timeout=None):
            entered.set()
            release.wait(10)
            return real(self, request, timeout)

    module.opener.__class__ = Slow
    finisher = threading.Thread(target=lambda: finish(c, f"{LOOPBACK}?code=good-code&state={state}"), daemon=True)
    finisher.start()
    assert entered.wait(3)
    try:
        answer = _in_time(lambda: module.app_client.get(ROOT + "/connect/status?instance=spotify").get_json())
    finally:
        release.set()
        finisher.join(5)
    assert answer == {"configured": True, "connected": False, "name": ""}
    assert status(c)["connected"] is True


def test_an_account_spotify_will_not_serve_is_explained(sp):
    c, module, now = sp
    module.opener.status = 403
    module.poll()
    result = state(c)
    assert result["forbidden"] is True and "User Management" in result["error"] and "Premium" in result["error"]
    module.opener.status = None
    now[0] += 10
    module.poll()
    assert state(c)["forbidden"] is False and state(c)["error"] is None


def test_an_error_raised_with_a_token_in_its_text_is_not_repeated(sp, caplog):
    c, module, now = sp
    real = Spotify.__call__

    class Leaky(Spotify):
        def __call__(self, request, timeout=None):
            if request.full_url.startswith(API):
                raise ValueError("Invalid header value b'Bearer access-token-1'")
            return real(self, request, timeout)

    module.opener.__class__ = Leaky
    with caplog.at_level("DEBUG"):
        module.poll()
    text = c.get(URL).get_data(as_text=True)
    assert state(c)["error"] and not any(secret in text + caplog.text for secret in SECRETS)
