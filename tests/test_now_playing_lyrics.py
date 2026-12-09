"""Lyrics on the now-playing widget: fetched from LRCLIB by the backend, followed by the position a capture device sends."""
import io
import json
import sys
import urllib.error
import urllib.parse

import pytest

AUTH = {"Authorization": "Bearer secret"}
TRACK = {"title": "Made Up Song", "artist": "The Examples", "album": "Test Pressing", "art_url": None}
OTHER = {"title": "Another One", "artist": "The Examples", "album": "Test Pressing", "art_url": None}
LRC = "[ar:The Examples]\n[00:05.00]first line\n[00:10.50] second line \n[00:15.00]\n[01:02.25][00:20.00]the refrain\nno time on this one\n"


def entry(synced=LRC, plain="first line\nsecond line\n\nthe refrain", album="Test Pressing", duration=200, instrumental=False):
    return {"id": 1, "trackName": "Made Up Song", "artistName": "The Examples", "albumName": album, "duration": duration,
            "instrumental": instrumental, "plainLyrics": plain, "syncedLyrics": synced}


class Lrclib:
    """Stands in for lrclib.net."""

    def __init__(self, results=None):
        self.results = [entry()] if results is None else results
        self.requests, self.raises, self.answer = [], None, None

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        if self.raises:
            raise self.raises
        body = self.answer if self.answer is not None else self.results
        return io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())

    def asked(self, n=-1):
        parts = urllib.parse.urlsplit(self.requests[n].full_url)
        return f"{parts.scheme}://{parts.netloc}{parts.path}", dict(urllib.parse.parse_qsl(parts.query))


def lyrics_app(make_builtin_app, lyrics=True):
    setting = "true" if lyrics else "false"
    app = make_builtin_app(f"widgets:\n  - {{id: now-playing, col: 1, row: 1, settings: {{lyrics: {setting}}}}}\n")
    module = sys.modules["foreground_widget_now_playing"]
    module.opener = Lrclib()
    module.spawn = lambda work: work()      # fetch in line, so a test sees the result at once
    now = [50_000.0]
    module.clock = lambda: now[0]
    return app.test_client(), module, now


@pytest.fixture
def lyr(make_builtin_app):
    return lyrics_app(make_builtin_app)


def post(c, event, data):
    return c.post("/api/events/now-playing", json={"event": event, "data": data}, headers=AUTH)


def lyrics(c):
    return c.get("/api/widgets/now-playing/lyrics").get_json()


# ---- reading LRC ----

def test_lrc_lines_come_out_in_time_order_with_tags_and_untimed_lines_dropped(lyr):
    assert lyr[1].parse_lrc(LRC) == [
        {"t": 5.0, "text": "first line"}, {"t": 10.5, "text": "second line"}, {"t": 15.0, "text": ""},
        {"t": 20.0, "text": "the refrain"}, {"t": 62.25, "text": "the refrain"},
    ]


@pytest.mark.parametrize("text", [None, 5, "", "no timestamps here\nat all", "[ar:x]\n[length:03:20]"])
def test_text_without_timed_lines_gives_no_lines(lyr, text):
    assert lyr[1].parse_lrc(text) == []


def test_lrc_accepts_three_digit_fractions_and_long_tracks_and_caps_line_length(lyr):
    lines = lyr[1].parse_lrc("[75:01.250]late\n[00:01]" + "x" * 900)
    assert lines[0] == {"t": 1.0, "text": "x" * 300} and lines[1] == {"t": 4501.25, "text": "late"}


# ---- choosing among LRCLIB's answers ----

def test_synced_lyrics_from_the_same_album_are_preferred(lyr):
    results = [entry(synced=None, album="Test Pressing"), entry(album="Live Somewhere", duration=300), entry(album="test pressing ", duration=201)]
    assert lyr[1].choose(results, "Test Pressing")["duration"] == 201
    assert lyr[1].choose(results[:2], "Test Pressing")["duration"] == 300      # synced beats the album
    assert lyr[1].choose(results[:1], None)["syncedLyrics"] is None
    assert lyr[1].choose([7, "x", {}, {"plainLyrics": "", "syncedLyrics": None}], "x") is None
    assert lyr[1].choose("nonsense", "x") is None


# ---- fetching ----

def test_a_new_track_fetches_its_lyrics_from_lrclib(lyr):
    c, module, now = lyr
    post(c, "track", TRACK)
    url, query = module.opener.asked()
    assert url == "https://lrclib.net/api/search" and query == {"track_name": "Made Up Song", "artist_name": "The Examples"}
    assert "Foreground" in module.opener.requests[0].get_header("User-agent")
    result = lyrics(c)
    assert result["enabled"] is True and result["status"] == "synced" and result["duration"] == 200
    assert result["track"] == {"title": "Made Up Song", "artist": "The Examples"}
    assert [line["text"] for line in result["lines"]] == ["first line", "second line", "", "the refrain", "the refrain"]


def test_lyrics_without_timings_come_as_plain_lines(lyr):
    c, module, now = lyr
    module.opener.results = [entry(synced=None)]
    post(c, "track", TRACK)
    result = lyrics(c)
    assert result["status"] == "plain" and result["lines"] == [{"text": "first line"}, {"text": "second line"}, {"text": ""}, {"text": "the refrain"}]


@pytest.mark.parametrize("results", [[], [entry(synced=None, plain=None)], [entry(synced="", plain="", instrumental=True)]])
def test_nothing_found_or_an_instrumental_is_none(lyr, results):
    c, module, now = lyr
    module.opener.results = results
    post(c, "track", TRACK)
    assert lyrics(c)["status"] == "none" and lyrics(c)["lines"] == []


@pytest.mark.parametrize("failure", ["unreachable", "not-found", "nonsense"])
def test_a_failed_lookup_is_none_and_never_stops_the_track_being_stored(lyr, failure):
    c, module, now = lyr
    if failure == "unreachable":
        module.opener.raises = OSError("no route")
    elif failure == "not-found":
        module.opener.raises = urllib.error.HTTPError("https://lrclib.net", 404, "Not Found", {}, io.BytesIO(b"{}"))
    else:
        module.opener.answer = b"<html>"
    assert post(c, "track", TRACK).status_code == 202
    assert c.get("/api/widgets/now-playing/now").get_json()["track"]["title"] == "Made Up Song"
    assert lyrics(c)["status"] == "none"


def test_a_failed_lookup_is_tried_again_later_but_not_at_once(lyr):
    c, module, now = lyr
    module.opener.raises = OSError("no route")
    post(c, "track", TRACK)
    lyrics(c); lyrics(c)
    assert len(module.opener.requests) == 1
    module.opener.raises = None
    now[0] += 61
    assert lyrics(c)["status"] == "synced" and len(module.opener.requests) == 2


def test_the_same_track_is_looked_up_once_and_a_return_to_it_uses_what_was_kept(lyr):
    c, module, now = lyr
    for track in (TRACK, TRACK, OTHER, TRACK):
        post(c, "track", track)
    lyrics(c)
    assert len(module.opener.requests) == 2


def test_the_fetch_does_not_hold_up_the_event(lyr):
    c, module, now = lyr
    waiting = []
    module.spawn = waiting.append
    assert post(c, "track", TRACK).status_code == 202
    assert lyrics(c)["status"] == "loading" and module.opener.requests == []
    waiting[0]()
    assert lyrics(c)["status"] == "synced"


def test_lyrics_that_arrive_after_the_track_changed_are_kept_for_later_not_shown(lyr):
    c, module, now = lyr
    waiting = []
    module.spawn = waiting.append
    post(c, "track", TRACK)
    post(c, "track", OTHER)
    module.opener.results = [entry(synced="[00:01.00]late answer")]
    waiting[0]()                                   # the first track's lyrics arrive now
    assert lyrics(c)["track"]["title"] == "Another One" and lyrics(c)["status"] == "loading"


def test_frontends_are_told_when_lyrics_are_ready(lyr):
    c, module, now = lyr
    sub = c.application.extensions["foreground"].bus.subscribe()
    post(c, "track", TRACK)
    messages = [sub.get(0.1) for _ in range(3)]
    ready = [m for m in messages if m and m.event == "lyrics"]
    assert ready and ready[0].data == {"title": "Made Up Song", "artist": "The Examples", "status": "synced"}


def test_after_a_restart_the_current_track_gets_its_lyrics_on_first_ask(make_builtin_app, tmp_path):
    config = "widgets:\n  - {id: now-playing, col: 1, row: 1, settings: {lyrics: true}}\n"
    post(make_builtin_app(config, data_dir=tmp_path / "d").test_client(), "track", TRACK)
    c = make_builtin_app(config, data_dir=tmp_path / "d").test_client()
    module = sys.modules["foreground_widget_now_playing"]
    module.opener, module.spawn = Lrclib(), (lambda work: work())
    assert lyrics(c)["status"] == "synced"


# ---- off by default ----

def test_with_the_setting_off_nothing_is_fetched_and_nothing_is_shown(make_builtin_app):
    c, module, now = lyrics_app(make_builtin_app, lyrics=False)
    post(c, "track", TRACK)
    post(c, "audio", {"matched": True, "position": 12})
    assert module.opener.requests == []
    assert lyrics(c) == {"enabled": False, "status": "off", "lines": [], "duration": None, "position": None, "track": None, "guess": None}


def test_lyrics_are_off_unless_asked_for(builtin_client):
    assert lyrics(builtin_client)["enabled"] is False


def test_no_track_yet_is_none(lyr):
    assert lyrics(lyr[0]) == {"enabled": True, "status": "none", "lines": [], "duration": None, "position": None, "track": None, "guess": None}


# ---- position ----

def test_position_moves_on_with_the_clock(lyr):
    c, module, now = lyr
    post(c, "track", TRACK)
    post(c, "audio", {"matched": True, "position": 88.0})
    assert lyrics(c)["position"] == 88.0
    now[0] += 12.5
    assert lyrics(c)["position"] == 100.5


def test_position_is_forgotten_when_it_has_not_been_refreshed_for_a_while(lyr):
    c, module, now = lyr
    post(c, "track", TRACK)
    post(c, "audio", {"matched": True, "position": 88.0})
    now[0] += 91
    assert lyrics(c)["position"] is None


def test_a_new_track_forgets_the_old_position_and_the_same_track_again_keeps_it(lyr):
    c, module, now = lyr
    post(c, "track", TRACK)
    post(c, "audio", {"matched": True, "position": 88.0})
    post(c, "track", TRACK)
    assert lyrics(c)["position"] == 88.0
    post(c, "track", OTHER)
    assert lyrics(c)["position"] is None


@pytest.mark.parametrize("data", [
    {"matched": True}, {"matched": True, "position": "soon"}, {"matched": True, "position": -3}, {"matched": True, "position": True},
    {"matched": True, "position": 90000}, {"matched": False, "position": 30}, {"position": 30},
])
def test_a_missing_or_odd_position_or_one_without_a_match_is_ignored(lyr, data):
    c, module, now = lyr
    post(c, "track", TRACK)
    assert post(c, "audio", data).status_code == 202
    assert lyrics(c)["position"] is None


def test_a_miss_does_not_throw_away_the_position(lyr):
    c, module, now = lyr
    post(c, "track", TRACK)
    post(c, "audio", {"matched": True, "position": 40})
    post(c, "audio", {"matched": False})
    assert lyrics(c)["position"] == 40
