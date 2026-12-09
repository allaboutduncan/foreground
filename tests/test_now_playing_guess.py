"""Now Playing guesses the next song on a record's side at the gap before it; the recognizer confirms or corrects."""
import json
import sys

import pytest

from .test_widget_collection import Coda, row

AUTH = {"Authorization": "Bearer secret"}
SIDES = ("A1: Opener (3:00)\nA2: Middle (4:00)\n"
         "B1: Flip Side (3:30)\nB2: Second Song (4:10)\nB3: Third Song ()\nB4: Last Song (5:00)\n")
FLIP = {"title": "Flip Side", "artist": "The Examples", "album": "Two Sides", "art_url": "https://x.example/cover.jpg"}
T0 = 1_800_000_000.0


def guess_app(make_builtin_app, now_playing="{lyrics: true}"):
    settings = {"api_token": "t0ken", "doc": "AbCdEfGh12"}
    app = make_builtin_app(
        f"widgets:\n  - {{id: now-playing, col: 1, row: 1, settings: {now_playing}}}\n"
        f"  - {{id: collection, col: 2, row: 1, settings: {json.dumps(settings)}}}\n")
    np = sys.modules["foreground_widget_now_playing"]
    col = sys.modules["foreground_widget_collection"]
    coda = Coda()
    coda.rows = [row("i-9", "Two Sides", "The Examples", SIDES, "2002")]
    col.opener = coda
    col.spawn = lambda work: work()
    np.spawn = lambda work: work()
    np.opener = lambda request, timeout=None: (_ for _ in ()).throw(OSError("no LRCLIB in tests"))
    now = [T0]
    np.clock = col.clock = lambda: now[0]
    col.tick()                       # read the collection
    return app.test_client(), np, col, now, coda


@pytest.fixture
def g(make_builtin_app):
    return guess_app(make_builtin_app)


def post(c, event, data):
    assert c.post("/api/events/now-playing", json={"event": event, "data": data}, headers=AUTH).status_code == 202


def shown(c):
    return c.get("/api/widgets/now-playing/now").get_json()


def lyrics(c):
    return c.get("/api/widgets/now-playing/lyrics").get_json()


def heard(c, title, position=None):
    data = {"matched": True, "title": title, "artist": "The Examples"}
    if position is not None:
        data["position"] = position
    post(c, "audio", data)


def playing_flip(c, now, at=10.0):
    """Flip Side announced and placed `at` seconds in, with record-pi reporting sound."""
    post(c, "sound", {})
    post(c, "track", FLIP)
    heard(c, "Flip Side", at)


def wait(c, now, seconds):
    """Let time pass while the record plays: record-pi reports sound every 30 seconds (here without asking Shazam)."""
    while seconds > 0:
        step = min(30, seconds)
        now[0] += step
        seconds -= step
        post(c, "audio", {})


def gap(c, now, quiet):
    post(c, "quiet", {"for": 1.0})
    now[0] += quiet
    post(c, "sound", {"after": quiet})


# ---- the Record Collection's answer ----

def test_collection_names_the_next_song_on_the_side_and_nothing_after_the_last(g):
    c = g[0]
    nxt = c.get("/api/widgets/collection/next?title=Flip+Side&artist=The+Examples").get_json()
    assert nxt == {"found": True, "album": "Two Sides", "artist": "The Examples", "position": "B1", "length": 210,
                   "next": {"title": "Second Song", "position": "B2", "length": 250}}
    assert c.get("/api/widgets/collection/next?title=Middle&artist=The+Examples").get_json()["next"] is None
    assert c.get("/api/widgets/collection/next?title=Last+Song&artist=The+Examples").get_json()["next"] is None
    assert c.get("/api/widgets/collection/next?title=Nope&artist=Nobody").get_json() == {"found": False}


# ---- the gap ----

def test_a_gap_near_the_end_shows_the_next_song_timed_from_when_the_sound_came_back(g):
    c, np, col, now, coda = g
    playing_flip(c, now)                     # started at T0 - 10
    wait(c, now, 190)                            # 200 s in; listed at 3:30
    gap(c, now, 6)
    n = shown(c)
    assert n["track"]["title"] == "Second Song" and n["track"]["artist"] == "The Examples"
    assert n["track"]["album"] == "Two Sides" and n["track"]["art_url"] == FLIP["art_url"]
    assert n["track"]["played_at"] == T0 + 196 and [h["title"] for h in n["history"]] == ["Second Song", "Flip Side"]
    l = lyrics(c)
    assert l["track"] == {"title": "Second Song", "artist": "The Examples"} and l["position"] == 0
    assert l["guess"] == {"confirmed": False, "age": 0}


def test_a_guess_is_not_stored_until_the_recognizer_names_it(g, make_builtin_app):
    c, np, col, now, coda = g
    playing_flip(c, now)
    wait(c, now, 195)
    gap(c, now, 3)
    assert [h["title"] for h in shown(c)["history"]] == ["Second Song", "Flip Side"]
    np_db = [h for h in shown(c)["history"]]
    assert len(np_db) == 2
    heard(c, "Second Song", 20.0)
    post(c, "track", {**FLIP, "title": "Second Song"})     # record-pi announces it
    n = shown(c)
    assert [h["title"] for h in n["history"]] == ["Second Song", "Flip Side"]
    assert n["track"]["played_at"] == T0 + 198            # stored with the time it really began


def test_a_quiet_spell_in_the_middle_of_a_song_is_not_a_gap(g):
    c, np, col, now, coda = g
    playing_flip(c, now)
    wait(c, now, 60)
    gap(c, now, 4)
    assert shown(c)["track"]["title"] == "Flip Side"


def test_lifting_the_needle_is_not_a_gap(g):
    c, np, col, now, coda = g
    playing_flip(c, now)
    wait(c, now, 185)
    gap(c, now, 45)                          # longer than any gap: the needle was up
    assert shown(c)["track"]["title"] == "Flip Side"


def test_the_last_song_of_a_side_is_followed_by_nothing(g):
    c, np, col, now, coda = g
    post(c, "sound", {})
    post(c, "track", {**FLIP, "title": "Last Song"})
    heard(c, "Last Song", 10.0)
    wait(c, now, 285)
    gap(c, now, 5)
    assert shown(c)["track"]["title"] == "Last Song"


def test_guesses_chain_through_the_side_and_a_song_with_no_length_needs_90_seconds(g):
    c, np, col, now, coda = g
    playing_flip(c, now)
    wait(c, now, 195)
    gap(c, now, 3)                           # Second Song, from T0 + 198
    wait(c, now, 245)
    gap(c, now, 3)                           # 4:05 into a 4:10 song
    assert shown(c)["track"]["title"] == "Third Song"
    wait(c, now, 60)
    gap(c, now, 3)                           # no length listed: a minute in is too soon
    assert shown(c)["track"]["title"] == "Third Song"
    wait(c, now, 60)
    gap(c, now, 3)
    assert shown(c)["track"]["title"] == "Last Song"


# ---- the recognizer has the last word ----

def test_one_match_naming_the_guess_confirms_it_and_its_position_is_used(g):
    c, np, col, now, coda = g
    playing_flip(c, now)
    wait(c, now, 195)
    gap(c, now, 3)
    wait(c, now, 20)
    heard(c, "second song (2014 remaster)", 22.0)
    l = lyrics(c)
    assert l["guess"]["confirmed"] is True and l["position"] == 22.0


def test_two_matches_in_a_row_naming_another_song_take_the_guess_back(g):
    c, np, col, now, coda = g
    playing_flip(c, now)
    wait(c, now, 195)
    gap(c, now, 3)                           # a long pause inside Flip Side, say
    heard(c, "Flip Side", 201.0)             # one disagreeing answer: kept, and its position not laid on the guess
    assert shown(c)["track"]["title"] == "Second Song" and lyrics(c)["position"] == 0
    post(c, "audio", {"matched": False})     # a miss neither confirms nor contradicts
    heard(c, "Flip Side", 216.0)
    n = shown(c)
    assert n["track"]["title"] == "Flip Side" and [h["title"] for h in n["history"]] == ["Flip Side"]
    assert lyrics(c)["position"] == 216.0


def test_a_different_track_announced_replaces_the_guess(g):
    c, np, col, now, coda = g
    playing_flip(c, now)
    wait(c, now, 195)
    gap(c, now, 3)
    post(c, "track", {**FLIP, "title": "Opener"})
    assert [h["title"] for h in shown(c)["history"]] == ["Opener", "Flip Side"]


# ---- songs that run together ----

def test_with_no_gap_a_song_moves_on_5_seconds_past_its_listed_end(g):
    c, np, col, now, coda = g
    playing_flip(c, now)                     # started T0 - 10, 210 s long
    wait(c, now, 200)
    heard(c, "Flip Side", 210.0)
    np.tick()
    assert shown(c)["track"]["title"] == "Flip Side"
    wait(c, now, 5)
    np.tick()
    n = shown(c)
    assert n["track"]["title"] == "Second Song" and n["track"]["played_at"] == T0 + 200


def test_no_guess_while_quiet_or_without_quiet_reports_or_without_recent_sound(g, make_builtin_app):
    c, np, col, now, coda = g
    playing_flip(c, now)
    post(c, "quiet", {"for": 1.0})
    wait(c, now, 210)
    heard(c, "Flip Side", 220.0)             # a stale sample: still quiet as far as the watch says
    np.tick()
    assert shown(c)["track"]["title"] == "Flip Side"

    c2, np2, col2, now2, _ = guess_app(make_builtin_app)
    post(c2, "track", FLIP)                  # an older record-pi: no quiet or sound events at all
    heard(c2, "Flip Side", 10.0)
    wait(c2, now2, 210)
    np2.tick()
    assert shown(c2)["track"]["title"] == "Flip Side"

    c3, np3, col3, now3, _ = guess_app(make_builtin_app)
    playing_flip(c3, now3)
    now3[0] += 195                         # no audio event for 3 minutes: not following a record
    gap(c3, now3, 3)
    assert shown(c3)["track"]["title"] == "Flip Side"


def test_the_setting_turns_guessing_off(make_builtin_app):
    c, np, col, now, coda = guess_app(make_builtin_app, now_playing="{guess_next: false}")
    playing_flip(c, now)
    wait(c, now, 195)
    gap(c, now, 3)
    assert shown(c)["track"]["title"] == "Flip Side"


def test_a_guess_the_recognizer_cannot_place_stays_timed_from_its_gap(g):
    c, np, col, now, coda = g
    playing_flip(c, now)
    wait(c, now, 195)
    gap(c, now, 3)
    for _ in range(4):
        wait(c, now, 30)
        post(c, "audio", {"matched": False})
        np.tick()
    assert lyrics(c)["position"] == 120.0


def test_the_next_songs_lyrics_are_looked_up_ahead(g):
    c, np, col, now, coda = g
    asked = []
    np.opener = lambda request, timeout=None: asked.append(request.full_url) or (_ for _ in ()).throw(OSError("x"))
    playing_flip(c, now)
    np.tick()
    assert any("Second+Song" in url for url in asked)


# ---- the Coda log ----

def test_a_confirmed_guess_is_logged_with_the_time_it_began(g):
    c, np, col, now, coda = g
    playing_flip(c, now)
    wait(c, now, 195)
    gap(c, now, 3)                           # Second Song from T0 + 198
    wait(c, now, 30)
    heard(c, "Second Song", 30.0)
    post(c, "track", {**FLIP, "title": "Second Song"})
    wait(c, now, 45)
    col.tick()
    logged = [r for r in coda.logged if r["Title"] == "Second Song"]
    assert len(logged) == 1 and logged[0]["Played At"] == col.stamp(T0 + 198)
    assert not [r for r in coda.logged if r["Title"] not in ("Flip Side", "Second Song")]
