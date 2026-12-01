"""The Jellyfin widget: what a Jellyfin server is playing now, or played recently."""
import io
import json
import sys
import urllib.error
import urllib.parse

import pytest

URL = "/api/widgets/jellyfin/state?instance=jellyfin"
BASE = "http://10.0.0.7:8096"
TICKS = 10_000_000


def song(title="Pelota", item_id="s1", played=None, **extra):
    item = {
        "Id": item_id, "Name": title, "Type": "Audio", "Artists": ["Khruangbin"], "AlbumArtist": "Khruangbin",
        "Album": "Mordechai", "AlbumId": "alb1", "AlbumPrimaryImageTag": "tagA", "ImageTags": {},
        "RunTimeTicks": 200 * TICKS,
    }
    if played:
        item["UserData"] = {"LastPlayedDate": played, "Played": True}
    item.update(extra)
    return item


def episode(**extra):
    item = {
        "Id": "e1", "Name": "The Gang Buys a Boat", "Type": "Episode", "SeriesName": "Sunny", "SeriesId": "ser1",
        "SeriesPrimaryImageTag": "tagS", "ParentIndexNumber": 6, "IndexNumber": 3, "ImageTags": {"Primary": "tagE"},
        "RunTimeTicks": 1320 * TICKS,
    }
    item.update(extra)
    return item


def session(item, user="phillip", position=60, paused=False, active="2026-11-30T20:00:00.0000000Z"):
    return {
        "Id": "sess-" + user, "UserName": user, "UserId": "u-" + user, "DeviceName": "Living room", "Client": "Jellyfin Web",
        "LastActivityDate": active, "NowPlayingItem": item, "PlayState": {"PositionTicks": position * TICKS, "IsPaused": paused},
    }


class Jellyfin:
    """Stands in for a Jellyfin server."""

    def __init__(self):
        self.sessions = []
        self.users = [{"Name": "admin", "Id": "u-admin"}, {"Name": "Phillip", "Id": "u-phillip"}]
        self.items = []
        self.calls = []      # (path, query)
        self.headers = []
        self.fail = False
        self.status = None   # set to answer every call with this HTTP status
        self.answer = None   # set to answer every call with this body

    def __call__(self, request, timeout=None):
        parts = urllib.parse.urlsplit(request.full_url)
        query = dict(urllib.parse.parse_qsl(parts.query))
        self.calls.append((parts.path, query))
        self.headers.append(dict(request.header_items()))
        assert request.full_url.startswith(BASE + "/")
        if self.fail:
            raise OSError("unreachable")
        if self.status:
            raise urllib.error.HTTPError(request.full_url, self.status, "Unauthorized", {}, io.BytesIO(b""))
        if self.answer is not None:
            body = self.answer
        elif parts.path == "/Sessions":
            body = self.sessions
        elif parts.path == "/Users":
            body = self.users
        elif parts.path == "/Items":
            found = [item for item in self.items if item.get("Type") in query["includeItemTypes"].split(",")]
            body = {"Items": found[: int(query["limit"])]}
        else:
            raise AssertionError("unexpected path " + parts.path)
        return io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())

    def paths(self):
        return [path for path, _ in self.calls]


def jellyfin_app(make_builtin_app, settings):
    app = make_builtin_app(f"widgets:\n  - {{id: jellyfin, col: 1, row: 1, settings: {json.dumps(settings)}}}\n")
    module = sys.modules["foreground_widget_jellyfin"]
    module.opener = Jellyfin()
    now = [10_000.0]
    module.clock = lambda: now[0]
    return app.test_client(), module, now


@pytest.fixture
def jf(make_builtin_app):
    return jellyfin_app(make_builtin_app, {"address": "10.0.0.7", "api_key": "k3y"})


def state(c):
    return c.get(URL).get_json()


def holder(c):
    return c.get("/api/state").get_json()["focus"]["holder"]


# ---- address ----

@pytest.mark.parametrize("address,expected", [
    ("10.0.0.7", "http://10.0.0.7:8096"), ("10.0.0.7:9000", "http://10.0.0.7:9000"), ("jelly.lan/", "http://jelly.lan:8096"),
    ("https://jelly.example.com", "https://jelly.example.com"), ("http://10.0.0.7:8096/jellyfin/", "http://10.0.0.7:8096/jellyfin"),
    ("", None), ("  ", None),
])
def test_base_url(jf, address, expected):
    assert jf[1].base_url(address) == expected


@pytest.mark.parametrize("address", ["ftp://10.0.0.7", "http://", "javascript:alert(1)"])
def test_base_url_refuses_what_is_not_a_web_address(jf, address):
    with pytest.raises(ValueError):
        jf[1].base_url(address)


# ---- describing an item ----

def test_a_song_is_described_by_title_artist_album_and_album_cover(jf):
    assert jf[1].describe(song(), BASE) == {
        "title": "Pelota", "artist": "Khruangbin", "album": "Mordechai", "kind": "Audio",
        "image": BASE + "/Items/alb1/Images/Primary?maxHeight=770&quality=90&tag=tagA",
    }


def test_a_song_with_its_own_cover_uses_it(jf):
    described = jf[1].describe(song(ImageTags={"Primary": "tag S"}), BASE)
    assert described["image"] == BASE + "/Items/s1/Images/Primary?maxHeight=770&quality=90&tag=tag%20S"


def test_an_episode_is_described_by_series_and_number(jf):
    described = jf[1].describe(episode(), BASE)
    assert (described["title"], described["artist"], described["album"]) == ("The Gang Buys a Boat", "Sunny", "Season 6 · Episode 3")
    assert described["image"] == BASE + "/Items/ser1/Images/Primary?maxHeight=770&quality=90&tag=tagS"


def test_a_film_is_described_by_title_and_year(jf):
    described = jf[1].describe({"Id": "m1", "Name": "Heat", "Type": "Movie", "ProductionYear": 1995, "ImageTags": {"Primary": "t"}}, BASE)
    assert (described["title"], described["artist"], described["album"]) == ("Heat", "1995", "")


def test_an_item_with_no_picture_or_odd_fields_is_still_described(jf):
    assert jf[1].describe({"Id": 5, "Name": "Bare", "Artists": "x", "ImageTags": []}, BASE) == {
        "title": "Bare", "artist": "", "album": "", "kind": "", "image": None,
    }
    assert jf[1].describe({"Name": ""}, BASE) is None and jf[1].describe("x", BASE) is None


# ---- state ----

def test_what_is_playing_is_reported_with_its_position(jf):
    c, module, now = jf
    module.opener.sessions = [{"Id": "idle", "UserName": "admin"}, session(song(), position=60)]
    module.poll()
    result = state(c)
    assert result["configured"] is True and result["playing"] is True and result["error"] is None
    track = result["track"]
    assert (track["title"], track["duration"], track["position"], track["paused"]) == ("Pelota", 200, 60, False)
    assert track["started_at"] == 9_940.0 and track["exact"] is True
    assert module.opener.paths() == ["/Sessions"]
    assert module.opener.headers[0]["Authorization"] == 'MediaBrowser Token="k3y"'


def test_a_paused_item_is_reported_as_paused(jf):
    c, module, now = jf
    module.opener.sessions = [session(song(), position=60, paused=True)]
    module.poll()
    result = state(c)
    assert result["playing"] is True and result["track"]["paused"] is True and result["track"]["position"] == 60


def test_a_session_that_is_playing_is_preferred_to_one_that_is_paused(jf):
    c, module, now = jf
    module.opener.sessions = [session(song("Paused one"), user="a", paused=True, active="2026-11-30T21:00:00Z"),
                              session(song("Playing one"), user="b", active="2026-11-30T20:00:00Z")]
    module.poll()
    assert state(c)["track"]["title"] == "Playing one"


def test_username_limits_whose_playback_is_shown(make_builtin_app):
    c, module, now = jellyfin_app(make_builtin_app, {"address": "10.0.0.7", "api_key": "k3y", "username": "Phillip"})
    module.opener.sessions = [session(song("Someone else"), user="sam"), session(song("Mine"), user="phillip", paused=True)]
    module.poll()
    assert state(c)["track"]["title"] == "Mine"
    module.opener.sessions = [session(song("Someone else"), user="sam")]
    now[0] += 10
    module.poll()
    assert state(c)["playing"] is False


def test_nothing_playing_lists_what_the_user_played_last(make_builtin_app):
    c, module, now = jellyfin_app(make_builtin_app, {"address": "10.0.0.7", "api_key": "k3y", "username": "phillip", "recent_count": 2})
    module.opener.items = [song("A", "a", played="2026-11-30T19:00:00.0000000Z"), episode(UserData={"LastPlayedDate": "2026-11-30T18:00:00Z"}), song("C", "c")]
    module.poll()
    result = state(c)
    assert result["playing"] is False and result["track"] is None
    assert [(t["title"], t["played_at"]) for t in result["recent"]] == [("A", 1796065200), ("The Gang Buys a Boat", 1796061600)]
    path, query = module.opener.calls[-1]
    assert path == "/Items" and query["userId"] == "u-phillip" and query["limit"] == "2"
    assert (query["sortBy"], query["sortOrder"], query["filters"], query["recursive"]) == ("DatePlayed", "Descending", "IsPlayed", "true")


def test_recent_items_are_asked_for_one_type_at_a_time_and_merged_newest_first(make_builtin_app):
    # A large library answers one type in a moment, but several types in one question take longer than the time limit.
    c, module, now = jellyfin_app(make_builtin_app, {"address": "10.0.0.7", "api_key": "k3y", "recent_count": 3})
    module.opener.items = [
        song("Old song", "a", played="2026-11-30T10:00:00Z"), song("New song", "b", played="2026-11-30T19:00:00Z"),
        episode(UserData={"LastPlayedDate": "2026-11-30T18:00:00Z"}),
        {"Id": "m1", "Name": "Heat", "Type": "Movie", "ProductionYear": 1995, "UserData": {"LastPlayedDate": "2026-11-30T20:00:00Z"}},
    ]
    module.poll()
    assert [t["title"] for t in state(c)["recent"]] == ["Heat", "New song", "The Gang Buys a Boat"]
    asked = [query for path, query in module.opener.calls if path == "/Items"]
    assert sorted(q["includeItemTypes"] for q in asked) == sorted(module.RECENT_TYPES)
    assert all(q["enableTotalRecordCount"] == "false" and q["limit"] == "3" for q in asked)


def test_without_a_username_recent_items_come_from_the_first_user(jf):
    c, module, now = jf
    module.poll()
    assert module.opener.calls[-1][1]["userId"] == "u-admin"


def test_an_unknown_username_is_an_error_that_names_it(make_builtin_app):
    c, module, now = jellyfin_app(make_builtin_app, {"address": "10.0.0.7", "api_key": "k3y", "username": "nobody"})
    module.poll()
    assert "nobody" in state(c)["error"]


def test_recent_items_are_not_asked_for_while_something_plays_or_when_recent_count_is_zero(make_builtin_app):
    c, module, now = jellyfin_app(make_builtin_app, {"address": "10.0.0.7", "api_key": "k3y", "recent_count": 0})
    module.poll()
    assert module.opener.paths() == ["/Sessions"] and state(c)["recent"] == []


def test_users_are_looked_up_once_and_recent_items_once_a_minute(jf):
    c, module, now = jf
    for _ in range(4):
        module.poll()
        now[0] += 10
    rounds = lambda: module.opener.paths().count("/Items") // len(module.RECENT_TYPES)
    assert module.opener.paths().count("/Users") == 1 and rounds() == 1
    now[0] += 60
    module.poll()
    assert rounds() == 2


def test_the_server_is_asked_no_more_often_than_poll_seconds(make_builtin_app):
    c, module, now = jellyfin_app(make_builtin_app, {"address": "10.0.0.7", "api_key": "k3y", "poll_seconds": 30, "recent_count": 0})
    module.poll()
    now[0] += 20
    module.poll()
    assert len(module.opener.calls) == 1
    module.poll(force=True)
    assert len(module.opener.calls) == 2


def test_without_an_address_or_key_nothing_is_fetched(make_builtin_app):
    c, module, now = jellyfin_app(make_builtin_app, {"address": "10.0.0.7"})
    module.poll()
    result = state(c)
    assert result["configured"] is False and result["playing"] is False and module.opener.calls == []


def test_a_bad_address_is_reported_not_fetched(make_builtin_app):
    c, module, now = jellyfin_app(make_builtin_app, {"address": "ftp://10.0.0.7", "api_key": "k"})
    module.poll()
    assert "not an address" in state(c)["error"] and module.opener.calls == []


def test_a_failed_fetch_keeps_the_last_answer_and_marks_it_stale(jf):
    c, module, now = jf
    module.opener.sessions = [session(song())]
    module.poll()
    module.opener.fail = True
    now[0] += 10
    module.poll()
    result = state(c)
    assert result["track"]["title"] == "Pelota" and result["stale"] is True and "unreachable" in result["error"]
    now[0] += 400
    module.poll()
    assert state(c)["playing"] is False


def test_a_refused_key_is_an_error_and_the_key_never_reaches_the_page(jf):
    c, module, now = jf
    module.opener.status = 401
    module.poll()
    result = state(c)
    assert "401" in result["error"] and "k3y" not in json.dumps(result)


@pytest.mark.parametrize("answer", [b"<html>", {"Sessions": []}, "x"])
def test_an_answer_that_makes_no_sense_is_an_error_not_a_crash(jf, answer):
    c, module, now = jf
    module.opener.answer = answer
    module.poll()
    result = state(c)
    assert result["error"] and result["playing"] is False


def test_unknown_instance_is_404(jf):
    assert jf[0].get("/api/widgets/jellyfin/state?instance=nope").status_code == 404
    assert jf[0].get("/api/widgets/jellyfin/state").status_code == 200


# ---- taking the screen, telling frontends ----

def test_playing_does_not_take_the_screen_unless_asked(jf):
    c, module, now = jf
    module.opener.sessions = [session(song())]
    module.poll()
    assert holder(c) is None


def test_take_screen_holds_the_screen_while_playing_and_not_while_paused_or_stopped(make_builtin_app):
    c, module, now = jellyfin_app(make_builtin_app, {"address": "10.0.0.7", "api_key": "k3y", "take_screen": True, "recent_count": 0})
    module.opener.sessions = [session(song())]
    module.poll()
    assert holder(c) == "jellyfin"
    module.opener.sessions = [session(song(), paused=True)]
    module.poll(force=True)
    assert holder(c) is None
    module.opener.sessions = [session(song())]
    module.poll(force=True)
    assert holder(c) == "jellyfin"
    module.opener.sessions = []
    module.poll(force=True)
    assert holder(c) is None


def test_frontends_are_told_when_something_changes_but_not_for_the_position_moving_on(jf, monkeypatch):
    c, module, now = jf
    import foreground.bus as bus
    sent = []
    monkeypatch.setattr(bus.EventBus, "publish", lambda self, topic, event, data: sent.append((topic, event, data)))
    module.opener.sessions = [session(song(), position=60)]
    module.poll(force=True)
    now[0] += 10
    module.opener.sessions = [session(song(), position=70)]
    module.poll(force=True)
    now[0] += 10
    module.opener.sessions = [session(song(), position=20)]   # the listener skipped back
    module.poll(force=True)
    assert sent == [("jellyfin", "changed", {"instance": "jellyfin"})] * 2
