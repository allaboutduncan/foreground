"""The Last.fm widget: what a Last.fm user is playing now, or played recently."""
import io
import json
import sys
import urllib.parse

import pytest

URL = "/api/widgets/lastfm/state?instance=lastfm"
PLACEHOLDER = "https://lastfm.freetls.fastly.net/i/u/300x300/2a96cbd8b46e442fc41c2b86b821562f.png"


def track(title, artist="Khruangbin", album="Mordechai", uts=None, image="https://lastfm.freetls.fastly.net/i/u/300x300/abc.jpg"):
    entry = {
        "name": title, "artist": {"#text": artist, "mbid": ""}, "album": {"#text": album, "mbid": ""},
        "image": [{"size": "small", "#text": image.replace("300x300", "34s") if image else ""}, {"size": "extralarge", "#text": image}],
        "url": "https://www.last.fm/music/x",
    }
    if uts is None:
        entry["@attr"] = {"nowplaying": "true"}
    else:
        entry["date"] = {"uts": str(uts), "#text": "whenever"}
    return entry


class LastFm:
    """Stands in for ws.audioscrobbler.com."""

    def __init__(self):
        self.tracks = []
        self.durations = {}      # title -> milliseconds, as Last.fm reports them
        self.calls = []
        self.fail = False
        self.answer = None       # set to answer every call with this instead

    def __call__(self, request, timeout=None):
        url = request.full_url if hasattr(request, "full_url") else request
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        self.calls.append(query)
        assert url.startswith("https://ws.audioscrobbler.com/2.0/?") and query["format"] == "json"
        if self.fail:
            raise OSError("unreachable")
        if self.answer is not None:
            body = self.answer
        elif query["method"] == "user.getrecenttracks":
            body = {"recenttracks": {"track": self.tracks[: int(query["limit"]) + 1], "@attr": {"user": query["user"]}}}
        else:
            body = {"track": {"name": query["track"], "duration": str(self.durations.get(query["track"], 0))}}
        return io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())

    def methods(self):
        return [call["method"] for call in self.calls]


def lastfm_app(make_builtin_app, settings):
    app = make_builtin_app(f"widgets:\n  - {{id: lastfm, col: 1, row: 1, settings: {json.dumps(settings)}}}\n")
    module = sys.modules["foreground_widget_lastfm"]
    module.opener = LastFm()
    now = [10_000.0]
    module.clock = lambda: now[0]
    return app.test_client(), module, now


@pytest.fixture
def fm(make_builtin_app):
    return lastfm_app(make_builtin_app, {"username": "rj", "api_key": "k3y"})


def state(c):
    return c.get(URL).get_json()


def holder(c):
    return c.get("/api/state").get_json()["focus"]["holder"]


# ---- reading Last.fm's answer ----

def test_parse_splits_the_playing_track_from_the_ones_already_played(fm):
    parsed = fm[1].parse_recent({"recenttracks": {"track": [track("Time (You and I)"), track("Pelota", uts=9000), track("So We Won't Forget", uts=8700)]}})
    assert parsed["playing"] == {
        "title": "Time (You and I)", "artist": "Khruangbin", "album": "Mordechai",
        "image": "https://lastfm.freetls.fastly.net/i/u/300x300/abc.jpg", "played_at": None,
    }
    assert [(t["title"], t["played_at"]) for t in parsed["recent"]] == [("Pelota", 9000), ("So We Won't Forget", 8700)]


def test_parse_accepts_a_single_track_that_is_not_in_a_list(fm):
    parsed = fm[1].parse_recent({"recenttracks": {"track": track("Pelota", uts=9000)}})
    assert parsed["playing"] is None and [t["title"] for t in parsed["recent"]] == ["Pelota"]


@pytest.mark.parametrize("image", ["", PLACEHOLDER, "http://plain.example/a.jpg", "javascript:alert(1)"])
def test_parse_drops_missing_placeholder_and_unsafe_images(fm, image):
    parsed = fm[1].parse_recent({"recenttracks": {"track": [track("Pelota", uts=9000, image=image)]}})
    assert parsed["recent"][0]["image"] is None


def test_parse_skips_tracks_it_cannot_read(fm):
    parsed = fm[1].parse_recent({"recenttracks": {"track": [7, {"name": ""}, {"name": "Bare"}, track("Pelota", uts="soon")]}})
    assert parsed["playing"] is None
    assert parsed["recent"] == [{"title": "Bare", "artist": "", "album": "", "image": None, "played_at": None}]


@pytest.mark.parametrize("payload", [None, [], {}, {"recenttracks": []}, {"recenttracks": {"track": "x"}}])
def test_parse_refuses_an_answer_that_is_not_recent_tracks(fm, payload):
    with pytest.raises(ValueError):
        fm[1].parse_recent(payload)


def test_parse_reports_the_error_last_fm_gives(fm):
    with pytest.raises(ValueError, match="User not found"):
        fm[1].parse_recent({"error": 6, "message": "User not found"})


# ---- state ----

def test_a_playing_track_is_reported_with_its_length(fm):
    c, module, now = fm
    module.opener.tracks = [track("Time (You and I)"), track("Pelota", uts=9000)]
    module.opener.durations = {"Time (You and I)": 342000}
    module.poll()
    result = state(c)
    assert result["configured"] is True and result["playing"] is True and result["error"] is None and result["stale"] is False
    assert result["track"]["title"] == "Time (You and I)" and result["track"]["duration"] == 342
    assert result["now"] == 10_000.0
    first = module.opener.calls[0]
    assert (first["method"], first["user"], first["api_key"]) == ("user.getrecenttracks", "rj", "k3y")


def test_where_a_track_has_got_to_is_unknown_when_first_seen_after_starting(fm):
    c, module, now = fm
    module.opener.tracks = [track("Time (You and I)"), track("Pelota", uts=9000)]
    module.poll()
    assert state(c)["track"]["started_at"] is None


def test_a_track_that_starts_while_watching_is_timed_from_when_it_was_first_seen(fm):
    c, module, now = fm
    module.opener.tracks = [track("Pelota"), track("First Class", uts=9000)]
    module.poll()
    now[0] = 10_200.0
    module.opener.tracks = [track("Time (You and I)"), track("Pelota", uts=9990)]
    module.poll()
    now[0] = 10_230.0
    module.poll()
    result = state(c)["track"]
    assert result["started_at"] == 10_200.0 and result["exact"] is False


def test_a_track_that_starts_after_silence_is_timed_from_when_it_was_first_seen(fm):
    c, module, now = fm
    module.opener.tracks = [track("Pelota", uts=5000)]
    module.poll()
    now[0] = 10_300.0
    module.opener.tracks = [track("Time (You and I)"), track("Pelota", uts=5000)]
    module.poll()
    assert state(c)["track"]["started_at"] == 10_300.0


def test_once_scrobbled_the_start_time_comes_from_last_fm(fm):
    c, module, now = fm
    module.opener.durations = {"Time (You and I)": 342000}
    module.opener.tracks = [track("Time (You and I)"), track("Time (You and I)", uts=9_880), track("Pelota", uts=9000)]
    module.poll()
    result = state(c)["track"]
    assert result["started_at"] == 9_880 and result["exact"] is True


def test_an_old_scrobble_of_the_same_song_is_not_taken_as_this_play(fm):
    c, module, now = fm
    module.opener.durations = {"Time (You and I)": 342000}
    module.opener.tracks = [track("Time (You and I)"), track("Time (You and I)", uts=9_000)]
    module.poll()
    assert state(c)["track"]["started_at"] is None


def test_length_is_looked_up_once_per_track(fm):
    c, module, now = fm
    module.opener.tracks = [track("Time (You and I)")]
    module.opener.durations = {"Time (You and I)": 342000}
    for _ in range(3):
        now[0] += 10
        module.poll()
    assert module.opener.methods().count("track.getInfo") == 1
    info = [call for call in module.opener.calls if call["method"] == "track.getInfo"][0]
    assert (info["artist"], info["track"], info["api_key"]) == ("Khruangbin", "Time (You and I)", "k3y")


def test_a_track_with_no_known_length_reports_none(fm):
    c, module, now = fm
    module.opener.tracks = [track("Time (You and I)")]
    module.poll()
    assert state(c)["track"]["duration"] is None


def test_nothing_playing_lists_recent_tracks_up_to_recent_count(make_builtin_app):
    c, module, now = lastfm_app(make_builtin_app, {"username": "rj", "api_key": "k3y", "recent_count": 2})
    module.opener.tracks = [track("A", uts=9900), track("B", uts=9600), track("C", uts=9300)]
    module.poll()
    result = state(c)
    assert result["playing"] is False and result["track"] is None
    assert [t["title"] for t in result["recent"]] == ["A", "B"]


def test_recent_count_zero_lists_nothing(make_builtin_app):
    c, module, now = lastfm_app(make_builtin_app, {"username": "rj", "api_key": "k3y", "recent_count": 0})
    module.opener.tracks = [track("A", uts=9900)]
    module.poll()
    assert state(c)["recent"] == []


def test_last_fm_is_asked_no_more_often_than_poll_seconds(make_builtin_app):
    c, module, now = lastfm_app(make_builtin_app, {"username": "rj", "api_key": "k3y", "poll_seconds": 30})
    module.poll()
    now[0] += 20
    module.poll()
    assert len(module.opener.calls) == 1
    now[0] += 11
    module.poll()
    assert len(module.opener.calls) == 2


def test_without_a_username_or_key_nothing_is_fetched(make_builtin_app):
    c, module, now = lastfm_app(make_builtin_app, {"username": "rj"})
    module.poll()
    result = state(c)
    assert result["configured"] is False and result["playing"] is False and module.opener.calls == []


def test_a_failed_fetch_keeps_the_last_answer_and_marks_it_stale(fm):
    c, module, now = fm
    module.opener.tracks = [track("Time (You and I)")]
    module.poll()
    module.opener.fail = True
    now[0] += 10
    module.poll()
    result = state(c)
    assert result["track"]["title"] == "Time (You and I)" and result["stale"] is True and "unreachable" in result["error"]


def test_a_track_stops_counting_as_playing_when_last_fm_has_been_out_of_reach_for_a_while(fm):
    c, module, now = fm
    module.opener.tracks = [track("Time (You and I)")]
    module.poll()
    module.opener.fail = True
    now[0] += 400
    module.poll()
    assert state(c)["playing"] is False


def test_the_api_key_never_reaches_the_page_or_the_error(fm):
    c, module, now = fm
    module.opener.answer = {"error": 10, "message": "Invalid API key - You must be granted a valid key by last.fm"}
    module.poll()
    result = state(c)
    assert "Invalid API key" in result["error"] and "k3y" not in json.dumps(result)


@pytest.mark.parametrize("answer", [b"<html>", {"recenttracks": "x"}, []])
def test_an_answer_that_makes_no_sense_is_an_error_not_a_crash(fm, answer):
    c, module, now = fm
    module.opener.answer = answer
    module.poll()
    result = state(c)
    assert result["error"] and result["playing"] is False


def test_unknown_instance_is_404(fm):
    assert fm[0].get("/api/widgets/lastfm/state?instance=nope").status_code == 404
    assert fm[0].get("/api/widgets/lastfm/state").status_code == 200


# ---- taking the screen ----

def test_playing_does_not_take_the_screen_unless_asked(fm):
    c, module, now = fm
    module.opener.tracks = [track("Time (You and I)")]
    module.poll()
    assert holder(c) is None


def test_playing_takes_the_screen_when_take_screen_is_on_and_gives_it_back_when_the_music_stops(make_builtin_app):
    c, module, now = lastfm_app(make_builtin_app, {"username": "rj", "api_key": "k3y", "take_screen": True})
    module.opener.tracks = [track("Time (You and I)")]
    module.poll()
    assert holder(c) == "lastfm"
    now[0] += 10
    module.opener.tracks = [track("Time (You and I)", uts=9990)]
    module.poll()
    assert holder(c) is None


def test_two_placements_follow_two_users(make_builtin_app):
    app = make_builtin_app(
        "widgets:\n"
        "  - {id: lastfm, col: 1, row: 1, settings: {username: rj, api_key: k}}\n"
        "  - {id: lastfm, col: 2, row: 1, settings: {username: sam, api_key: k}}\n"
    )
    module = sys.modules["foreground_widget_lastfm"]
    module.opener = LastFm()
    module.clock = lambda: 10_000.0
    module.poll()
    assert sorted(call["user"] for call in module.opener.calls) == ["rj", "sam"]
    assert app.test_client().get("/api/widgets/lastfm/state?instance=lastfm-2").status_code == 200


def test_poll_can_be_forced_before_poll_seconds_has_passed(fm):
    c, module, now = fm
    module.poll()
    module.poll(force=True)
    assert len(module.opener.calls) == 2


def test_frontends_are_told_when_what_is_playing_changes_and_only_then(fm, monkeypatch):
    c, module, now = fm
    sent = []
    import foreground.bus as bus
    monkeypatch.setattr(bus.EventBus, "publish", lambda self, topic, event, data: sent.append((topic, event, data)))
    module.opener.tracks = [track("Pelota")]
    module.poll(force=True)
    module.poll(force=True)
    module.opener.tracks = [track("Time (You and I)")]
    module.poll(force=True)
    assert sent == [("lastfm", "changed", {"instance": "lastfm"}), ("lastfm", "changed", {"instance": "lastfm"})]
