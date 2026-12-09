"""The collection widget: match what plays to a record collection kept in Coda, and log plays there."""
import io
import json
import sys
import urllib.error
import urllib.parse

import pytest

AUTH = {"Authorization": "Bearer secret"}
STATE = "/api/widgets/collection/state"
DOC = "AbCdEfGh12"
BASE = f"https://coda.io/apis/v1/docs/{DOC}/tables"

TRACKS_A = "A1: Opening Number (3:10)\nA2: Second Song (4:02)\nB1: Flip Side (5:00)\nB2: The Closer ()\n"
TRACKS_LIVE = "A1: Opening Number (6:10)\nA2: Crowd Noise (1:00)\n"
TRACKS_COMP = ": Disc One ()\nA1: Borrowed Tune (2:55)\nA2: Somebody Else's Hit (3:23)\n"


def row(row_id, album, artist, tracks, key, plays=0, last=None, cover="https://codahosted.io/docs/x/blobs/cover.jpg"):
    return {"id": row_id, "name": album, "values": {
        "Album": album, "Artist": artist, "Track List": tracks, "Discogs ID": key, "Plays": plays,
        "Last Played": last or "", "Cover": cover, "Label": "Somewhere Records"}}


def collection():
    return [
        row("i-1", "First Album", "The Examples", TRACKS_A, "1001", plays=4, last="2026-11-20T00:00:00.000-06:00"),
        row("i-2", "Live At The Hall", "The Examples", TRACKS_LIVE, "1002"),
        row("i-3", "Movie Soundtrack", "Various", TRACKS_COMP, "1003", plays=1, last="2026-10-01T00:00:00.000-05:00"),
        row("i-4", "Other People", "Someone Else (4)", "A1: Their Song (3:00)\nA2: Opening Number (2:00)\n", "1004", plays=9, last="2026-12-01T00:00:00.000-06:00"),
        row("i-5", "No Tracks Yet", "The Examples", "", ""),
    ]


class Coda:
    """Stands in for the Coda API."""

    def __init__(self):
        self.rows = collection()
        self.logged = []          # cells of every song row inserted, as {column: value}
        self.requests = []
        self.fail = None          # an exception to raise for every call
        self.fail_posts = None
        self.page_size = 500
        self.lrclib = []          # LRCLIB's answer to every search; an exception to raise instead
        self.no_column = None     # a column the songs table does not have: a row naming it is refused

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        if self.fail:
            raise self.fail
        parts = urllib.parse.urlsplit(request.full_url)
        query = dict(urllib.parse.parse_qsl(parts.query))
        if parts.netloc == "lrclib.net":
            assert parts.path == "/api/search" and request.get_header("Authorization") is None
            if isinstance(self.lrclib, Exception):
                raise self.lrclib
            return io.BytesIO(json.dumps(self.lrclib).encode())
        assert request.get_header("Authorization") == "Bearer t0ken"
        path = urllib.parse.unquote(parts.path)
        if request.get_method() == "GET" and path == f"/apis/v1/docs/{DOC}/tables/Records/rows":
            assert query["useColumnNames"] == "true"
            start = int(query.get("pageToken", 0))
            page = self.rows[start:start + self.page_size]
            body = {"items": page}
            if start + self.page_size < len(self.rows):
                body["nextPageToken"] = str(start + self.page_size)
            return io.BytesIO(json.dumps(body).encode())
        if request.get_method() == "POST" and path == f"/apis/v1/docs/{DOC}/tables/Songs Played/rows":
            if self.fail_posts:
                raise self.fail_posts
            for item in json.loads(request.data)["rows"]:
                if self.no_column in [cell["column"] for cell in item["cells"]]:
                    raise urllib.error.HTTPError(request.full_url, 400, "Bad Request", {}, io.BytesIO(
                        json.dumps({"message": f"Could not find a column named '{self.no_column}'"}).encode()))
            for item in json.loads(request.data)["rows"]:
                self.logged.append({cell["column"]: cell["value"] for cell in item["cells"]})
            response = io.BytesIO(b'{"requestId": "abc"}')
            response.status = 202
            return response
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, io.BytesIO(b'{"message": "no such table"}'))

    def gets(self):
        return [r for r in self.requests if r.get_method() == "GET" and "lrclib.net" not in r.full_url]

    def searches(self):
        return [dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(r.full_url).query)) for r in self.requests if "lrclib.net" in r.full_url]


SETTINGS = {"api_token": "t0ken", "doc": DOC}


def collection_app(make_builtin_app, settings=SETTINGS):
    app = make_builtin_app(
        "widgets:\n  - {id: now-playing, col: 1, row: 1}\n"
        f"  - {{id: collection, col: 2, row: 1, settings: {json.dumps(settings)}}}\n")
    module = sys.modules["foreground_widget_collection"]
    module.opener = Coda()
    module.spawn = lambda work: work()      # do the network work in line, so a test sees the result at once
    now = [1_800_000_000.0]
    module.clock = lambda: now[0]
    return app.test_client(), module, now


@pytest.fixture
def col(make_builtin_app):
    return collection_app(make_builtin_app)


def play(c, title, artist="The Examples", album=None, **more):
    data = {"title": title, "artist": artist, "album": album, **more}
    return c.post("/api/events/now-playing", json={"event": "track", "data": data}, headers=AUTH)


def settle(module, now, seconds=45):
    """Let the track on show stand long enough to be believed, then run the widget's timer."""
    now[0] += seconds
    module.tick()


def state(c):
    return c.get(STATE).get_json()


# ---- small pieces ----

@pytest.mark.parametrize("text,expected", [
    (DOC, DOC), (f"https://coda.io/d/My-Doc_d{DOC}/Records_suAbC#_luXyz", DOC),
    ("https://docs.superhuman.com/d/My-Space_d_FoXx_k-jo/Record-Collection_su__PSgu#_lu5JlyXJ", "_FoXx_k-jo"),
    (f"https://coda.io/d/_d{DOC}", DOC), ("", None), ("   ", None), ("https://example.com/nothing", None), ("has spaces", None),
])
def test_doc_id_is_read_from_an_id_or_a_link(col, text, expected):
    assert col[1].doc_id(text) == expected


def test_track_list_lines_become_positions_and_titles_and_headings_are_skipped(col):
    assert col[1].parse_tracks(TRACKS_COMP) == [("A1", "Borrowed Tune"), ("A2", "Somebody Else's Hit")]
    assert col[1].parse_tracks("1: Numbered (1:00)\nNo colon line\nB: Whole Side ()\nA2: Has (Parens) Inside (2:00)") == [
        ("1", "Numbered"), ("", "No colon line"), ("B", "Whole Side"), ("A2", "Has (Parens) Inside")]
    assert col[1].parse_tracks(None) == [] and col[1].parse_tracks(7) == []


@pytest.mark.parametrize("tracks,position,expected", [
    (TRACKS_A, "A2", {"track": 2, "tracks": 2}),
    (TRACKS_A, "B1", {"track": 1, "tracks": 2}),
    ("A1: a ()\nA2: b ()\nA3: c ()\nB1: d ()\n", "A3", {"track": 3, "tracks": 3}),
    ("1: One ()\n2: Two ()\n3: Three ()\n", "2", {"track": 2, "tracks": 3}),
    ("a1: Lower ()\nA2: Upper ()\n", "A2", {"track": 2, "tracks": 2}),
    (TRACKS_A, "", None), (TRACKS_A, None, None), (TRACKS_A, "C1", None), ("", "A1", None),
])
def test_the_side_says_which_groove_the_track_is_and_how_many_there_are(col, tracks, position, expected):
    assert col[1].side_of(col[1].parse_tracks(tracks), position) == expected


@pytest.mark.parametrize("a,b", [
    ("Opening Number", "opening number"), ("Opening Number - Remastered 2011", "Opening Number"),
    ("Opening Number (Live)", "Opening Number"), ("Opening Number [Mono]", "Opening Number"),
    ("Rock & Roll", "Rock and Roll"), ("Don't Stop", "Dont Stop"), ("Café Song", "Cafe Song"),
    ("The Closer", "Closer"), ("Opening Number (feat. A Guest)", "Opening Number"), ("Someone Else (4)", "Someone Else"),
])
def test_names_that_differ_only_in_dressing_compare_equal(col, a, b):
    assert col[1].norm(a) == col[1].norm(b)


def test_a_name_that_is_all_brackets_keeps_its_words(col):
    assert col[1].norm("(Untitled)") == "untitled" and col[1].norm("Up - Down") == "up down"


# ---- matching a song to a record ----

def records(module):
    return [module.record_from(item, "Discogs ID") for item in collection()]


def matched(module, title, artist="The Examples", album=None, current=None):
    found = module.match({"title": title, "artist": artist, "album": album}, records(module), current)
    return (found[0]["album"], found[1]) if found else None


def test_a_song_is_matched_by_title_and_artist(col):
    assert matched(col[1], "Second Song") == ("First Album", "A2")
    assert matched(col[1], "second song - Remastered", artist="EXAMPLES") == ("First Album", "A2")


def test_a_song_on_two_records_by_the_artist_goes_to_the_album_shazam_named(col):
    assert matched(col[1], "Opening Number", album="Live at the Hall (Deluxe)") == ("Live At The Hall", "A1")
    assert matched(col[1], "Opening Number", album="First Album") == ("First Album", "A1")


def test_a_song_on_two_records_goes_to_the_one_already_playing(col):
    assert matched(col[1], "Opening Number", album="First Album", current="1002") == ("Live At The Hall", "A1")


def test_a_song_on_two_records_with_nothing_to_choose_by_is_left_unmatched(col):
    assert matched(col[1], "Opening Number", album="Greatest Hits") is None


def test_another_artists_record_with_the_same_title_is_not_matched(col):
    assert matched(col[1], "Their Song") is None
    assert matched(col[1], "Opening Number", artist="Someone Else") == ("Other People", "A2")


def test_a_compilation_is_matched_by_title_alone(col):
    assert matched(col[1], "Borrowed Tune", artist="A Famous Band") == ("Movie Soundtrack", "A1")


def test_an_artists_own_record_beats_a_compilation(col):
    module = col[1]
    recs = records(module) + [module.record_from(row("i-9", "Hits Of The Year", "Various", "A1: Second Song (4:00)\n", "1009"), "Discogs ID")]
    assert module.match({"title": "Second Song", "artist": "The Examples", "album": None}, recs, None)[0]["album"] == "First Album"


def test_a_song_not_in_the_collection_is_unmatched(col):
    assert matched(col[1], "Never Owned This") is None and matched(col[1], "", artist="") is None


# ---- logging ----

def test_a_song_is_logged_to_coda_once_it_has_stood_for_a_while(col):
    c, module, now = col
    play(c, "Second Song", album="First Album")
    assert module.opener.logged == []                       # too soon: it could still be a wrong guess
    settle(module, now)
    assert module.opener.logged == [{
        "Played At": module.stamp(1_800_000_000.0), "Title": "Second Song", "Artist": "The Examples", "Album": "First Album",
        "Discogs ID": "1001", "Position": "A2", "New Play": False, "Seconds": 242,
    }]
    request = [r for r in module.opener.requests if r.get_method() == "POST"][0]
    assert request.full_url == f"{BASE}/Songs%20Played/rows" and request.get_header("Content-type") == "application/json"


def test_a_guess_replaced_within_seconds_is_never_logged(col):
    c, module, now = col
    play(c, "Wrong Guess", artist="Nobody")
    now[0] += 15
    play(c, "Second Song")
    settle(module, now)
    assert [song["Title"] for song in module.opener.logged] == ["Second Song"]


def test_a_song_that_stood_is_logged_when_the_next_one_arrives(col):
    c, module, now = col
    play(c, "Opening Number", album="First Album")
    now[0] += 190
    play(c, "Second Song")
    assert [song["Title"] for song in module.opener.logged] == ["Opening Number"]


def test_the_same_song_announced_again_is_logged_once(col):
    c, module, now = col
    play(c, "Second Song")
    settle(module, now)
    play(c, "Second Song")                  # record-pi announces it again after a pause
    settle(module, now)
    assert len(module.opener.logged) == 1
    now[0] += 3600
    play(c, "Second Song")                  # an hour later it is a new play of the song
    settle(module, now)
    assert len(module.opener.logged) == 2


def test_a_song_that_is_on_no_record_is_logged_without_one(col):
    c, module, now = col
    play(c, "Never Owned This", artist="Radio Band", album="Their Album")
    settle(module, now)
    assert module.opener.logged == [{"Played At": module.stamp(1_800_000_000.0), "Title": "Never Owned This", "Artist": "Radio Band",
                                     "Album": "Their Album", "Discogs ID": "", "Position": "", "New Play": False}]


@pytest.mark.parametrize("bad", [{}, {"title": "", "artist": "x"}, {"title": 5, "artist": ["a"]}, {"title": "x"}])
def test_a_track_event_without_title_and_artist_is_ignored(col, bad):
    c, module, now = col
    c.post("/api/events/now-playing", json={"event": "track", "data": bad}, headers=AUTH)
    settle(module, now)
    assert module.opener.logged == []


# ---- song lengths ----

@pytest.mark.parametrize("text,expected", [
    ("A1: Opening Number (3:10)", ("A1", "Opening Number", 190)), ("Long One (1:02:03)", ("", "Long One", 3723)),
    ("B2: The Closer ()", ("B2", "The Closer", None)), ("No Length", ("", "No Length", None)), ("Odd (3:99)", ("", "Odd", None)),
    ("Zero (0:00)", ("", "Zero", None)), ("Spaced ( 4:02 )", ("", "Spaced", 242)),
])
def test_a_track_list_line_gives_its_length_in_seconds(col, text, expected):
    assert col[1].parse_timed(text) == [expected]
    assert col[1].parse_tracks(text) == [expected[:2]]


def test_the_length_comes_from_the_records_track_list(col):
    c, module, now = col
    play(c, "Opening Number", album="First Album")
    settle(module, now)
    assert module.opener.logged[0]["Seconds"] == 190 and module.opener.searches() == []


def test_a_length_posted_with_the_track_is_used_when_the_track_list_has_none(col):
    c, module, now = col
    play(c, "The Closer", album="First Album", duration=301.6)      # "B2: The Closer ()"
    settle(module, now)
    assert module.opener.logged[0]["Seconds"] == 302 and module.opener.searches() == []


def test_the_track_list_length_beats_a_posted_one(col):
    c, module, now = col
    play(c, "Opening Number", album="First Album", duration=200)
    settle(module, now)
    assert module.opener.logged[0]["Seconds"] == 190


def test_otherwise_the_length_is_looked_up_at_lrclib_preferring_the_same_album(col):
    c, module, now = col
    module.opener.lrclib = [{"albumName": "Live Somewhere", "duration": 400.0}, {"albumName": "their album", "duration": 215.4},
                            {"albumName": "Their Album", "duration": None}]
    play(c, "Never Owned This", artist="Radio Band", album="Their Album")
    settle(module, now)
    assert module.opener.logged[0]["Seconds"] == 215
    assert module.opener.searches() == [{"track_name": "Never Owned This", "artist_name": "Radio Band"}]
    module.opener.lrclib = [{"albumName": "Elsewhere", "duration": 199}]
    now[0] += 3600
    play(c, "Also Not Owned", artist="Radio Band")
    settle(module, now)
    assert module.opener.logged[1]["Seconds"] == 199


@pytest.mark.parametrize("answer", [[], [{"albumName": "x", "duration": "long"}], [{"duration": -3}], OSError("no route"), {"not": "a list"}])
def test_a_song_whose_length_cannot_be_found_is_logged_without_one_and_not_looked_up_again(col, answer):
    c, module, now = col
    module.opener.lrclib = answer
    play(c, "Never Owned This", artist="Radio Band", album="Their Album")
    settle(module, now)
    assert len(module.opener.logged) == 1 and "Seconds" not in module.opener.logged[0]
    module.tick()
    assert len(module.opener.searches()) == 1


def test_a_song_is_looked_up_once_even_while_coda_is_down(col):
    c, module, now = col
    module.tick()
    module.opener.fail_posts = OSError("no route")
    module.opener.lrclib = [{"albumName": "Their Album", "duration": 215}]
    play(c, "Never Owned This", artist="Radio Band", album="Their Album")
    settle(module, now)
    module.tick()
    module.opener.fail_posts = None
    module.tick()
    assert module.opener.logged[0]["Seconds"] == 215 and len(module.opener.searches()) == 1


def test_the_lookup_can_be_turned_off(make_builtin_app):
    c, module, now = collection_app(make_builtin_app, dict(SETTINGS, look_up_lengths=False))
    module.opener.lrclib = [{"albumName": "Their Album", "duration": 215}]
    play(c, "Never Owned This", artist="Radio Band", album="Their Album")
    settle(module, now)
    assert "Seconds" not in module.opener.logged[0] and module.opener.searches() == []


def test_the_length_column_can_be_renamed(make_builtin_app):
    c, module, now = collection_app(make_builtin_app, dict(SETTINGS, length_column="Length"))
    play(c, "Opening Number", album="First Album")
    settle(module, now)
    assert module.opener.logged[0]["Length"] == 190 and "Seconds" not in module.opener.logged[0]


def test_a_songs_table_without_the_length_column_still_gets_its_rows(col):
    c, module, now = col
    module.opener.no_column = "Seconds"
    log_songs(c, module, now, "Opening Number", "Second Song", album="First Album")
    assert [song["Title"] for song in module.opener.logged] == ["Opening Number", "Second Song"]
    assert all("Seconds" not in song for song in module.opener.logged) and state(c)["error"] is None
    refused = [r for r in module.opener.requests if r.get_method() == "POST"]
    assert len(refused) == 3                                 # asked with the length once, then not again
    module.opener.no_column = None
    now[0] += module.REFRESH_SECONDS
    module.tick()                                            # the collection is read again: the column is tried again
    now[0] += 3600
    log_songs(c, module, now, "Flip Side", album="First Album")
    assert module.opener.logged[-1]["Seconds"] == 300


def test_songs_stored_before_lengths_existed_are_still_sent(make_builtin_app, tmp_path):
    import sqlite3
    folder = tmp_path / "d" / "collection"
    folder.mkdir(parents=True)
    with sqlite3.connect(folder / "plays.sqlite3") as conn:      # the table as it was before lengths
        conn.execute("""CREATE TABLE songs (
            id INTEGER PRIMARY KEY, played_at REAL NOT NULL, title TEXT NOT NULL, artist TEXT NOT NULL, album TEXT,
            record_id TEXT, link TEXT, position TEXT, sitting TEXT, new_play INTEGER NOT NULL DEFAULT 0,
            resolved INTEGER NOT NULL DEFAULT 0, sent INTEGER NOT NULL DEFAULT 0)""")
        conn.execute("INSERT INTO songs (played_at, title, artist, album) VALUES (1799999000, 'Second Song', 'The Examples', NULL)")
    config = f"widgets:\n  - {{id: now-playing, col: 1, row: 1}}\n  - {{id: collection, col: 2, row: 1, settings: {json.dumps(SETTINGS)}}}\n"
    make_builtin_app(config, data_dir=tmp_path / "d")
    module = sys.modules["foreground_widget_collection"]
    module.opener = Coda()
    module.clock = lambda: 1_800_000_000.0
    module.tick()
    assert [(song["Title"], song["Seconds"]) for song in module.opener.logged] == [("Second Song", 242)]


def test_a_bad_length_posted_with_the_track_is_ignored(col):
    c, module, now = col
    module.opener.lrclib = []
    play(c, "The Closer", album="First Album", duration="4 minutes")
    settle(module, now)
    assert "Seconds" not in module.opener.logged[0]


# ---- what counts as a play ----

def log_songs(c, module, now, *titles, gap=200, **kwargs):
    for title in titles:
        play(c, title, **kwargs)
        settle(module, now, gap)


def test_the_second_song_from_a_record_counts_the_play(col):
    c, module, now = col
    log_songs(c, module, now, "Opening Number", "Second Song", "Flip Side", album="First Album")
    assert [song["New Play"] for song in module.opener.logged] == [False, True, False]


def test_both_sides_in_one_sitting_are_one_play_and_tomorrow_is_another(col):
    c, module, now = col
    log_songs(c, module, now, "Opening Number", "Second Song", album="First Album")
    now[0] += 40 * 60                                         # flip the record, make tea
    log_songs(c, module, now, "Flip Side", "The Closer", album="First Album")
    assert sum(song["New Play"] for song in module.opener.logged) == 1
    now[0] += 20 * 3600
    log_songs(c, module, now, "Opening Number", "Second Song", album="First Album")
    assert sum(song["New Play"] for song in module.opener.logged) == 2


def test_one_stray_song_from_a_record_is_not_a_play(col):
    c, module, now = col
    log_songs(c, module, now, "Second Song")
    log_songs(c, module, now, "Their Song", artist="Someone Else")
    assert [song["New Play"] for song in module.opener.logged] == [False, False]


def test_the_same_song_twice_is_still_one_song(make_builtin_app):
    c, module, now = collection_app(make_builtin_app)
    log_songs(c, module, now, "Second Song", "Opening Number", gap=700, album="First Album")
    module.opener.logged.clear()
    now[0] += 20 * 3600
    log_songs(c, module, now, "Second Song", "Second Song", gap=700)
    assert [song["New Play"] for song in module.opener.logged] == [False, False]


def test_songs_for_play_can_be_one_and_a_one_track_record_needs_only_one(make_builtin_app):
    c, module, now = collection_app(make_builtin_app, dict(SETTINGS, songs_for_play=1))
    log_songs(c, module, now, "Second Song")
    assert module.opener.logged[0]["New Play"] is True
    c, module, now = collection_app(make_builtin_app)
    module.opener.rows = [row("i-7", "One Long Piece", "The Examples", "A: Whole Side ()\n", "1007")]
    log_songs(c, module, now, "Whole Side")
    assert module.opener.logged[0]["New Play"] is True


def test_session_hours_sets_how_long_a_sitting_lasts(make_builtin_app):
    c, module, now = collection_app(make_builtin_app, dict(SETTINGS, session_hours=1))
    log_songs(c, module, now, "Opening Number", "Second Song", album="First Album")
    now[0] += 90 * 60
    log_songs(c, module, now, "Flip Side", "The Closer")
    assert sum(song["New Play"] for song in module.opener.logged) == 2


def test_plays_are_not_counted_twice_after_a_restart(make_builtin_app, tmp_path):
    config = f"widgets:\n  - {{id: now-playing, col: 1, row: 1}}\n  - {{id: collection, col: 2, row: 1, settings: {json.dumps(SETTINGS)}}}\n"

    def start(at):
        c = make_builtin_app(config, data_dir=tmp_path / "d").test_client()
        module = sys.modules["foreground_widget_collection"]
        module.opener = Coda()
        module.spawn = lambda work: work()
        now = [at]
        module.clock = lambda: now[0]
        return c, module, now

    c, module, now = start(1_800_000_000.0)
    log_songs(c, module, now, "Opening Number", "Second Song", album="First Album")
    c, module, now = start(now[0] + 60)
    log_songs(c, module, now, "Flip Side", "The Closer")
    assert [song["New Play"] for song in module.opener.logged] == [False, False]


# ---- Coda out of reach ----

def test_songs_wait_and_are_sent_in_order_when_coda_comes_back(col):
    c, module, now = col
    module.tick()                                            # the collection is loaded while Coda is up
    module.opener.fail_posts = OSError("no route")
    log_songs(c, module, now, "Opening Number", "Second Song", album="First Album")
    assert module.opener.logged == [] and state(c)["waiting"] == 2 and "no route" in state(c)["error"]
    module.opener.fail_posts = None
    module.tick()
    assert [song["Title"] for song in module.opener.logged] == ["Opening Number", "Second Song"]
    assert state(c)["waiting"] == 0 and state(c)["error"] is None
    module.tick()
    assert len(module.opener.logged) == 2                    # sent once


def test_a_refused_token_is_reported_and_the_token_never_reaches_the_page(col):
    c, module, now = col
    module.opener.fail = urllib.error.HTTPError("https://coda.io", 401, "Unauthorized", {}, io.BytesIO(b'{"message": "Unauthorized"}'))
    module.tick()
    result = state(c)
    assert result["configured"] is True and "401" in result["error"] and "t0ken" not in json.dumps(result)


def test_songs_heard_before_the_collection_could_be_read_are_matched_once_it_can(col):
    c, module, now = col
    module.opener.fail = OSError("no route")
    play(c, "Second Song", album="First Album")
    settle(module, now)
    module.opener.fail = None
    now[0] += 120
    module.tick()
    assert module.opener.logged[0]["Discogs ID"] == "1001"


def test_without_a_token_or_doc_nothing_is_fetched_or_logged(make_builtin_app):
    c, module, now = collection_app(make_builtin_app, {"doc": DOC})
    play(c, "Second Song")
    settle(module, now)
    assert module.opener.requests == []
    assert state(c) == {"configured": False, "error": None, "records": 0, "plays": 0, "waiting": 0, "current": None, "most_played": [], "recent": []}


# ---- what the page is told ----

def test_the_collection_is_summed_up_for_the_page(col):
    c, module, now = col
    module.tick()
    result = state(c)
    assert result["configured"] is True and result["error"] is None and result["records"] == 5 and result["plays"] == 14
    assert [(r["album"], r["plays"]) for r in result["most_played"]] == [("Other People", 9), ("First Album", 4), ("Movie Soundtrack", 1)]
    assert [(r["album"], r["last_played"]) for r in result["recent"]] == [
        ("Other People", "2026-12-01"), ("First Album", "2026-11-20"), ("Movie Soundtrack", "2026-10-01")]
    assert result["most_played"][0] == {"album": "Other People", "artist": "Someone Else", "plays": 9, "last_played": "2026-12-01",
                                        "cover": "https://codahosted.io/docs/x/blobs/cover.jpg"}
    assert result["current"] is None


def test_records_played_the_same_day_are_listed_by_the_time_they_were_played_newest_first(col):
    c, module, now = col
    # Coda's Last Played is the latest Played At, a date and time; the table's own order is not play order.
    times = {"i-1": "2026-12-07T17:37:42.000-06:00", "i-2": "2026-12-07T21:03:30.000-06:00",
             "i-3": "2026-12-07T20:12:06.000-06:00", "i-4": "2026-12-07T20:49:53.000-06:00"}
    for record in module.opener.rows:
        if record["id"] in times:
            record["values"]["Last Played"] = times[record["id"]]
    module.tick()
    result = state(c)
    assert [r["album"] for r in result["recent"]] == ["Live At The Hall", "Other People", "Movie Soundtrack", "First Album"]
    assert {r["last_played"] for r in result["recent"]} == {"2026-12-07"}


def test_the_list_keeps_only_the_newest_records(make_builtin_app):
    c, module, now = collection_app(make_builtin_app, dict(SETTINGS, show=2))
    module.opener.rows[0]["values"]["Last Played"] = "2026-12-07T09:00:00.000-06:00"
    module.opener.rows[1]["values"]["Last Played"] = "2026-12-07T08:00:00.000-06:00"
    module.opener.rows[2]["values"]["Last Played"] = "2026-12-07T22:00:00.000-06:00"
    module.opener.rows[3]["values"]["Last Played"] = "2026-12-07T21:00:00.000-06:00"
    module.tick()
    assert [r["album"] for r in state(c)["recent"]] == ["Movie Soundtrack", "Other People"]


def test_a_record_played_here_goes_to_the_top_before_coda_is_read_again(col):
    c, module, now = col
    module.opener.rows[2]["values"]["Last Played"] = module.stamp(now[0] - 60)   # Movie Soundtrack, a minute ago
    module.tick()
    log_songs(c, module, now, "Their Song", "Opening Number", artist="Someone Else", album="Other People")
    now[0] += 601
    assert [r["album"] for r in state(c)["recent"]][:2] == ["Other People", "Movie Soundtrack"]


def test_with_dates_alone_the_songs_logged_here_decide_the_order_within_a_day(col):
    c, module, now = col
    module.tick()
    log_songs(c, module, now, "Borrowed Tune", "Somebody Else's Hit", artist="Various", album="Movie Soundtrack")
    log_songs(c, module, now, "Their Song", "Opening Number", artist="Someone Else", album="Other People")
    today = module.day(now[0])
    module.opener.rows[2]["values"]["Last Played"] = today       # a Last Played column that keeps the date only
    module.opener.rows[3]["values"]["Last Played"] = today
    now[0] += 3600
    module.tick()
    assert [r["album"] for r in state(c)["recent"]][:2] == ["Other People", "Movie Soundtrack"]


def test_the_record_on_the_turntable_is_shown_as_soon_as_a_song_matches(col):
    c, module, now = col
    module.tick()
    play(c, "Second Song", album="First Album")
    current = state(c)["current"]
    assert current == {"album": "First Album", "artist": "The Examples", "cover": "https://codahosted.io/docs/x/blobs/cover.jpg",
                       "plays": 4, "last_played": "2026-11-20", "title": "Second Song", "position": "A2",
                       "side": {"track": 2, "tracks": 2}, "counted": False}


def test_a_counted_play_shows_at_once_without_waiting_for_coda(col):
    c, module, now = col
    module.tick()
    log_songs(c, module, now, "Opening Number", "Second Song", album="First Album")
    result = state(c)
    assert result["current"]["plays"] == 5 and result["current"]["counted"] is True
    assert result["current"]["last_played"] == "2026-11-20"           # when it was played before this sitting
    assert result["plays"] == 15 and result["recent"][0]["album"] == "First Album"
    assert result["recent"][0]["last_played"] == module.day(now[0])


def test_the_record_stops_being_current_after_ten_quiet_minutes(col):
    c, module, now = col
    module.tick()
    play(c, "Second Song", album="First Album")
    now[0] += 601
    assert state(c)["current"] is None


def test_the_collection_is_read_again_every_ten_minutes_and_coda_then_has_the_last_word(col):
    c, module, now = col
    module.tick()
    log_songs(c, module, now, "Opening Number", "Second Song", gap=100, album="First Album")
    assert len(module.opener.gets()) == 1
    module.opener.rows[0]["values"]["Plays"] = 5
    module.opener.rows[0]["values"]["Last Played"] = "2026-12-02T00:00:00.000-06:00"
    now[0] += 600
    module.tick()
    assert len(module.opener.gets()) == 2
    assert [r["plays"] for r in state(c)["most_played"] if r["album"] == "First Album"] == [5]


def test_a_large_collection_is_read_page_by_page(col):
    c, module, now = col
    module.opener.page_size = 2
    module.tick()
    assert state(c)["records"] == 5 and len(module.opener.gets()) == 3


def test_covers_that_are_not_https_links_are_left_out_and_cover_objects_are_read(col):
    c, module, now = col
    module.opener.rows[3]["values"]["Cover"] = "javascript:alert(1)"
    module.opener.rows[0]["values"]["Cover"] = [{"@type": "ImageObject", "url": "https://codahosted.io/a.png", "name": "a.png"}]
    module.tick()
    covers = {r["album"]: r["cover"] for r in state(c)["most_played"]}
    assert covers["Other People"] is None and covers["First Album"] == "https://codahosted.io/a.png"


def test_frontends_are_told_when_something_changes(col):
    c, module, now = col
    module.tick()
    sub = c.application.extensions["foreground"].bus.subscribe()
    play(c, "Second Song", album="First Album")
    messages = [sub.get(0.1) for _ in range(4)]
    assert any(m and m.topic == "collection" and m.event == "changed" for m in messages)


# ---- the Discogs Collection Sync Pack's own column names ----

def pack_row(**values):
    return {"id": "i-7", "name": "Pack Album", "values": values}


def test_a_table_synced_by_the_discogs_pack_is_read_without_alias_columns(col):
    module = sys.modules["foreground_widget_collection"]
    record = module.record_from(pack_row(**{
        "Release": "Pack Album", "Title": "Pack Album", "Artist": "The Examples", "Tracklist": TRACKS_A,
        "Cover Image": "https://i.discogs.com/abc/cover.jpeg", "Release Id": 2468}), "Discogs ID")
    assert record["album"] == "Pack Album"
    assert record["key"] == "2468"
    assert module.parse_tracks(TRACKS_A) == record["tracks"]
    assert record["cover"] == "https://i.discogs.com/abc/cover.jpeg"


@pytest.mark.parametrize("name", ["ReleaseId", "release id", "Release ID", "releaseId"])
def test_pack_column_names_are_found_however_coda_spells_them(col, name):
    module = sys.modules["foreground_widget_collection"]
    assert module.record_from(pack_row(**{name: 2468, "tracklist": TRACKS_A}), "Discogs ID")["key"] == "2468"


def test_the_widgets_own_column_names_win_over_the_packs(col):
    module = sys.modules["foreground_widget_collection"]
    record = module.record_from(pack_row(**{
        "Album": "My Name For It", "Title": "Pack Album", "Track List": TRACKS_LIVE, "Tracklist": TRACKS_A,
        "Cover": "https://example.com/mine.jpg", "Cover Image": "https://i.discogs.com/abc/cover.jpeg",
        "Discogs ID": "1001", "Release Id": 2468}), "Discogs ID")
    assert (record["album"], record["key"], record["cover"]) == ("My Name For It", "1001", "https://example.com/mine.jpg")
    assert record["tracks"] == module.parse_tracks(TRACKS_LIVE)


def test_an_empty_column_of_the_widgets_own_falls_back_to_the_packs(col):
    module = sys.modules["foreground_widget_collection"]
    record = module.record_from(pack_row(**{"Track List": "", "Tracklist": TRACKS_A, "Discogs ID": "", "Release Id": 2468}), "Discogs ID")
    assert record["key"] == "2468" and len(record["tracks"]) == 4


def test_a_key_column_of_the_users_own_choosing_is_not_replaced_by_the_packs(col):
    module = sys.modules["foreground_widget_collection"]
    assert module.record_from(pack_row(**{"Shelf Mark": "", "Release Id": 2468}), "Shelf Mark")["key"] == ""
