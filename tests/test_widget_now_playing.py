import pytest

AUTH = {"Authorization": "Bearer secret"}
SO_WHAT = {"title": "So What", "artist": "Miles Davis", "album": "Kind of Blue", "art_url": None}
BLUE = {"title": "Blue in Green", "artist": "Miles Davis", "album": "Kind of Blue", "art_url": None}


def post(c, event, data):
    return c.post("/api/events/now-playing", json={"event": event, "data": data}, headers=AUTH)


def now(c):
    return c.get("/api/widgets/now-playing/now").get_json()


def holder(c):
    return c.get("/api/state").get_json()["focus"]["holder"]


@pytest.fixture
def np_client(builtin_client):
    return builtin_client


def test_empty_before_any_track(np_client):
    assert now(np_client) == {"track": None, "confirmed": True, "history": []}


def test_track_is_stored_and_returned(np_client):
    post(np_client, "track", {**SO_WHAT, "art_url": "https://example.com/a.jpg"})
    n = now(np_client)
    assert n["track"]["title"] == "So What" and n["track"]["art_url"] == "https://example.com/a.jpg"
    assert n["track"]["album"] == "Kind of Blue" and isinstance(n["track"]["played_at"], float)
    assert n["confirmed"] is True and len(n["history"]) == 1


def test_same_track_twice_is_stored_once_but_a_return_to_it_is_stored(np_client):
    for t in (SO_WHAT, SO_WHAT, BLUE, SO_WHAT):
        post(np_client, "track", t)
    assert [h["title"] for h in now(np_client)["history"]] == ["So What", "Blue in Green", "So What"]


@pytest.mark.parametrize(
    "bad",
    [{}, {"title": "", "artist": "x"}, {"title": "x"}, {"title": None, "artist": None}, {"title": 5, "artist": ["a"]}, {"title": "  ", "artist": "x"}],
)
def test_track_without_title_or_artist_is_ignored(np_client, bad):
    assert post(np_client, "track", bad).status_code == 202
    assert now(np_client)["track"] is None


def test_non_text_album_and_art_are_stored_as_null(np_client):
    post(np_client, "track", {"title": "T", "artist": "A", "album": 7, "art_url": {"x": 1}})
    assert (now(np_client)["track"]["album"], now(np_client)["track"]["art_url"]) == (None, None)


def test_three_misses_mark_unconfirmed_and_a_match_confirms(np_client):
    post(np_client, "track", SO_WHAT)
    for _ in range(2):
        post(np_client, "audio", {"matched": False})
    assert now(np_client)["confirmed"] is True
    post(np_client, "audio", {"matched": False})
    assert now(np_client)["confirmed"] is False
    post(np_client, "audio", {"matched": True})
    assert now(np_client)["confirmed"] is True


def test_new_track_confirms_again(np_client):
    post(np_client, "track", SO_WHAT)
    for _ in range(3):
        post(np_client, "audio", {"matched": False})
    post(np_client, "track", BLUE)
    assert now(np_client)["confirmed"] is True


def test_audio_claims_the_screen_and_track_alone_does_not(np_client):
    post(np_client, "track", SO_WHAT)
    assert holder(np_client) is None
    post(np_client, "audio", {"matched": True})
    assert holder(np_client) == "now-playing"
    claims = np_client.get("/api/state").get_json()["focus"]["claims"]
    assert claims == [{"instance_id": "now-playing", "priority": 50, "suppressed": False}]


def test_audio_without_matched_flag_is_accepted(np_client):
    assert post(np_client, "audio", {}).status_code == 202
    assert now(np_client)["confirmed"] is True


def test_history_is_limited_and_newest_first(np_client):
    for n in range(25):
        post(np_client, "track", {"title": f"T{n}", "artist": "A"})
    h = now(np_client)["history"]
    assert len(h) == 20 and h[0]["title"] == "T24"


def test_history_survives_a_restart(make_builtin_app, tmp_path):
    post(make_builtin_app(data_dir=tmp_path / "d").test_client(), "track", SO_WHAT)
    assert now(make_builtin_app(data_dir=tmp_path / "d").test_client())["track"]["title"] == "So What"


def test_now_event_is_emitted_to_frontends(builtin_app, np_client):
    sub = builtin_app.extensions["foreground"].bus.subscribe()
    post(np_client, "track", SO_WHAT)
    msgs = [sub.get(0.1), sub.get(0.1)]
    assert any(m.event == "now" and m.data["track"]["title"] == "So What" for m in msgs)
