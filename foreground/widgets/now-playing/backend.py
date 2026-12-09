"""Now-playing backend: stores recognized tracks and tells frontends what is playing.

Events, posted to /api/events/now-playing by a capture device:
  audio  {"matched": bool, "position": seconds}  for every sample that contains sound; position is optional
  track  {"title", "artist", "album", "art_url"}  when the recognized track changes; an optional "duration"
         (seconds) is not used here but read by the collection widget
  audio  may also name the song the sample matched ("title", "artist"); its position is then that song's
  quiet  {"for": seconds}    the sound has stayed under the capture device's silence threshold that long
  sound  {"after": seconds}  the sound is back after that much quiet
Going fullscreen and back is handled by the manifest's trigger, not here.

Guessing the next song (the `guess_next` setting): when a record is playing, the Record Collection widget
knows the record and its track list (GET /next). A gap (quiet that comes back within GAP_LONGEST seconds)
near the end of the song on show moves the screen to the next song on the side, timed from the moment the
sound came back; a song that runs past its listed end with no gap moves on too. The recognizer then has the
last word: one match naming the guess confirms it, two matches in a row naming something else take it back.
A guess is shown like any song but only stored in the history once a `track` event names it.

With the `lyrics` setting on, a new track's lyrics are looked up at LRCLIB (https://lrclib.net), a free
database that needs no key. The lookup runs on its own thread so it never holds up an event. `position`
says how far into the track playback is; with it, the page can follow timed lyrics line by line.
"""
import json
import re
import sqlite3
import threading
import time
import unicodedata
import urllib.parse
import urllib.request

from flask import jsonify

# Module level so tests can replace them.
clock = time.time
opener = urllib.request.urlopen
tick = None  # set by setup()


def spawn(work) -> None:
    """Run work off the event's thread."""
    threading.Thread(target=work, daemon=True).start()


LRCLIB_SEARCH = "https://lrclib.net/api/search"
USER_AGENT = "Foreground (https://github.com/allaboutduncan/foreground)"
TIMEOUT_SECONDS = 8
MAX_LINES = 400
MAX_LINE = 300
MAX_POSITION = 6 * 3600
POSITION_GOOD_FOR = 90     # seconds a position is trusted without a newer one
RETRY_AFTER = 60           # seconds before a failed lookup is tried again
KEPT_LYRICS = 50           # tracks whose lyrics stay in memory

GAP_LONGEST = 30           # quiet longer than this is the needle up or the side over, not the gap between songs
NEAR_END = 30              # a gap this close to a song's listed end (or in its last fifth) ends it
GAP_ONLY_AFTER = 90        # a song with no known length is ended by a gap only after this long
SONG_LONGEST = 20 * 60     # a song on show longer than this is not still playing
RUN_ON = 5                 # with no gap, a song this far past its listed end has run into the next
HEARD_WITHIN = 90          # guesses are only made while the capture device has reported sound this recently
AGAINST_NEEDED = 2         # matches in a row naming another song that take a guess back
SIDE_GOOD_FOR = 120        # seconds the Record Collection's answer about a song is kept
GUESS_RETIME = 30          # a guess with no newer position is timed again from its gap this often
TICK_SECONDS = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS plays (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    artist TEXT NOT NULL,
    album TEXT,
    art_url TEXT,
    played_at REAL NOT NULL
)
"""
MAX_TEXT = 500


def _text(value):
    """A trimmed non-empty string, or None."""
    if not isinstance(value, str):
        return None
    value = value.strip()[:MAX_TEXT]
    return value or None


_STAMP = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")


def _plain(text: object) -> str:
    """A name reduced to what must match: no case, accents, bracketed or " - " tails, or punctuation."""
    text = unicodedata.normalize("NFKD", text if isinstance(text, str) else "").encode("ascii", "ignore").decode().casefold()
    text = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", text)
    text = re.sub(r"\s+-\s+.*$", "", text)
    return " ".join(re.findall(r"[a-z0-9]+", text))


def same_song(one: tuple, other: tuple) -> bool:
    """Whether two (title, artist) name the same song: the same title, and one artist's words within the other's."""
    if _plain(one[0]) != _plain(other[0]) or not _plain(one[0]):
        return False
    a, b = set(_plain(one[1]).split()), set(_plain(other[1]).split())
    return bool(a) and bool(b) and (a <= b or b <= a)


def gap_ends_song(played: float, length: float | None) -> bool:
    """Whether quiet that began `played` seconds into a song is the gap after it, not a pause inside it."""
    if played > SONG_LONGEST:
        return False
    if length:
        return length - max(NEAR_END, 0.2 * length) <= played <= length + NEAR_END
    return played >= GAP_ONLY_AFTER


def _seconds(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


def parse_lrc(text: object) -> list:
    """Timed lines from LRC text, earliest first: [{"t": seconds, "text": str}]. Tags and untimed lines are dropped."""
    lines = []
    for raw in text.splitlines() if isinstance(text, str) else []:
        stamps, rest = [], raw.strip()
        while True:
            match = _STAMP.match(rest)
            if not match:
                break
            minutes, seconds, fraction = match.groups()
            stamps.append(int(minutes) * 60 + int(seconds) + (int(fraction) / 10 ** len(fraction) if fraction else 0.0))
            rest = rest[match.end():].lstrip()
        for stamp in stamps:
            lines.append({"t": float(stamp), "text": rest.strip()[:MAX_LINE]})
    lines.sort(key=lambda line: line["t"])
    return lines[:MAX_LINES]


def choose(results: object, album: str | None) -> dict | None:
    """The best of LRCLIB's answers: timed lyrics first, then the same album, then the order given."""
    wanted = (album or "").strip().casefold()
    best, best_rank = None, None
    for place, result in enumerate(results if isinstance(results, list) else []):
        if not isinstance(result, dict):
            continue
        synced, plain = _text_block(result.get("syncedLyrics")), _text_block(result.get("plainLyrics"))
        if not synced and not plain:
            continue
        same_album = bool(wanted) and isinstance(result.get("albumName"), str) and result["albumName"].strip().casefold() == wanted
        rank = (not synced, not same_album, place)
        if best_rank is None or rank < best_rank:
            best, best_rank = result, rank
    return best


def _text_block(value) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def lyrics_from(result: dict | None) -> dict:
    """What the page needs from one LRCLIB answer."""
    nothing = {"status": "none", "lines": [], "duration": None}
    if not result:
        return nothing
    duration = result.get("duration")
    duration = float(duration) if isinstance(duration, (int, float)) and not isinstance(duration, bool) and duration > 0 else None
    timed = parse_lrc(result.get("syncedLyrics"))
    if timed:
        return {"status": "synced", "lines": timed, "duration": duration}
    plain = _text_block(result.get("plainLyrics"))
    if plain:
        lines = [{"text": line.strip()[:MAX_LINE]} for line in plain.strip().splitlines()][:MAX_LINES]
        return {"status": "plain", "lines": lines, "duration": duration}
    return nothing


def setup(ctx):
    db_path = ctx.data_dir / "history.db"
    lock = threading.Lock()
    state = {
        "misses": 0,
        "position": None,      # {"key", "seconds", "at"}: where the song on show was, and when that was learned
        "guess": None,         # the song guessed to be playing: {title, artist, album, art_url, started_at, length, confirmed, made_at}
        "against": 0,          # matches in a row naming a song other than the guess
        "hearing": None,       # True sound, False quiet, None: the capture device does not report quiet
        "heard_at": None,      # the last audio event
        "side": {},            # plain key -> {"answer", "at"}: the Record Collection's answer about that song
    }
    kept = {}        # (title, artist) -> lyrics, or {"status": "loading"}, or {"status": "none", "failed_at": t}

    def connect():
        # A new connection per call: handlers run on different threads.
        connection = sqlite3.connect(db_path)
        connection.row_factory = sqlite3.Row
        return connection

    with connect() as connection:
        connection.execute(SCHEMA)

    def history(limit: int) -> list:
        with connect() as connection:
            rows = connection.execute(
                "SELECT title, artist, album, art_url, played_at FROM plays ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def snapshot() -> dict:
        settings = ctx.settings()
        size = max(1, int(settings.get("history_size") or 20))
        plays = history(size)
        guess = state["guess"]
        if guess:            # shown like any song, but not stored until the recognizer names it
            plays = [{"title": guess["title"], "artist": guess["artist"], "album": guess["album"],
                      "art_url": guess["art_url"], "played_at": guess["started_at"]}] + plays[:size - 1]
        threshold = max(1, int(settings.get("unconfirmed_after") or 3))
        return {
            "track": plays[0] if plays else None,
            "confirmed": state["misses"] < threshold,
            "history": plays,
        }

    def on_show() -> dict | None:
        """The song on show with when it started and its length as far as known. Call with the lock held."""
        guess = state["guess"]
        if guess:
            return dict(guess, key=(guess["title"], guess["artist"]))
        last = history(1)
        if not last:
            return None
        song = dict(last[0], key=(last[0]["title"], last[0]["artist"]), length=None)
        placed = state["position"]
        song["started_at"] = placed["at"] - placed["seconds"] if placed and placed["key"] == song["key"] else song["played_at"]
        return song

    def guessing() -> bool:
        return ctx.settings().get("guess_next", True) is not False

    def side_of(song: dict) -> dict | None:
        """The Record Collection's answer about a song: its record, length and the next song on the side.
        Asked outside the lock (it runs that widget's route), and kept a while."""
        plain = (_plain(song["title"]), _plain(song["artist"]))
        with lock:
            kept_answer = state["side"].get(plain)
        if kept_answer and clock() - kept_answer["at"] < SIDE_GOOD_FOR:
            return kept_answer["answer"]
        query = urllib.parse.urlencode({"title": song["title"], "artist": song["artist"], "album": song.get("album") or ""})
        answer = ctx.read("collection", f"next?{query}")
        answer = answer if isinstance(answer, dict) and answer.get("found") is True else None
        with lock:
            state["side"] = {k: v for k, v in state["side"].items() if clock() - v["at"] < SIDE_GOOD_FOR}
            state["side"][plain] = {"answer": answer, "at": clock()}
        return answer

    def length_of(song: dict, answer: dict | None) -> float | None:
        """A song's length: a guess's own, the record's track list, else LRCLIB's."""
        found = song.get("length") or _seconds((answer or {}).get("length"))
        if found:
            return found
        with lock:
            return _seconds((kept.get(song["key"]) or {}).get("duration")) or None

    def advance(song: dict, answer: dict, started_at: float) -> bool:
        """Show the next song on the side, playing since started_at. False when the song on show has changed meanwhile."""
        upcoming = answer.get("next") if isinstance(answer, dict) else None
        if not isinstance(upcoming, dict) or not _text(upcoming.get("title")):
            return False
        guess = {"title": _text(upcoming["title"]), "artist": song["artist"], "album": song.get("album") or _text(answer.get("album")),
                 "art_url": song.get("art_url"), "started_at": started_at, "length": _seconds(upcoming.get("length")) or None,
                 "confirmed": False, "made_at": clock()}
        with lock:
            now_showing = on_show()
            if not now_showing or now_showing["key"] != song["key"]:
                return False
            state["guess"], state["against"] = guess, 0
            state["position"] = {"key": (guess["title"], guess["artist"]), "seconds": max(0.0, clock() - started_at), "at": clock()}
        ctx.log.info("guessed the next song on the side: %s", guess["title"])
        if lyrics_on():
            want_lyrics((guess["title"], guess["artist"]), guess["album"])
        ctx.emit("now", snapshot())
        return True

    def listening() -> bool:
        """Whether the capture device is following a record now: it reports quiet, and sound was heard lately."""
        return state["hearing"] is not None and state["heard_at"] is not None and clock() - state["heard_at"] <= HEARD_WITHIN

    def after_gap(quiet_since: float) -> None:
        """The sound came back after a gap that began at quiet_since: the next song, if the gap ended the one on show."""
        with lock:
            song = on_show() if guessing() and listening() else None
        if not song:
            return
        answer = side_of(song)
        if answer and gap_ends_song(quiet_since - song["started_at"], length_of(song, answer)):
            advance(song, answer, clock())

    def run_on() -> None:
        """Once a second: keep a guess timed, look the next song up ahead of time, and move on when a song runs
        past its end with no gap."""
        refreshed = None
        with lock:
            guess, placed = state["guess"], state["position"]
            key = (guess["title"], guess["artist"]) if guess else None
            if guess and (not placed or placed["key"] != key or clock() - placed["at"] > GUESS_RETIME):
                # a guess the recognizer cannot place is timed from its gap, so lyrics keep following it
                state["position"] = {"key": key, "seconds": max(0.0, clock() - guess["started_at"]), "at": clock()}
                refreshed = {"title": key[0], "artist": key[1], "seconds": state["position"]["seconds"]}
            song = on_show() if guessing() and listening() else None
            hearing = state["hearing"]
        if refreshed:
            ctx.emit("position", refreshed)
        if not song or clock() - song["started_at"] > SONG_LONGEST:
            return
        answer = side_of(song)
        upcoming = (answer or {}).get("next")
        if not isinstance(upcoming, dict):
            return
        if lyrics_on() and _text(upcoming.get("title")):     # ready by the time the song starts
            want_lyrics((_text(upcoming["title"]), song["artist"]), song.get("album"))
        length = length_of(song, answer)
        if hearing is True and length and length + RUN_ON <= clock() - song["started_at"] <= length + RUN_ON + GAP_LONGEST:
            advance(song, answer, song["started_at"] + length)

    def lyrics_on() -> bool:
        return ctx.settings().get("lyrics") is True

    def fetch(key: tuple, album: str | None) -> None:
        """Look the track up at LRCLIB and keep the answer. Runs off the event's thread."""
        query = urllib.parse.urlencode({"track_name": key[0], "artist_name": key[1]})
        request = urllib.request.Request(f"{LRCLIB_SEARCH}?{query}", headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        try:
            with opener(request, timeout=TIMEOUT_SECONDS) as response:
                found = lyrics_from(choose(json.loads(response.read().decode("utf-8")), album))
        except Exception as exc:  # unreachable, refused, nonsense: no lyrics this time
            ctx.log.warning("lyrics lookup failed for %s by %s: %s", key[0], key[1], exc)
            found = {"status": "none", "lines": [], "duration": None, "failed_at": clock()}
        with lock:
            kept.pop(key, None)        # put back at the end, so the oldest is the one dropped
            kept[key] = found
            while len(kept) > KEPT_LYRICS:
                kept.pop(next(iter(kept)))
        ctx.emit("lyrics", {"title": key[0], "artist": key[1], "status": found["status"]})

    def want_lyrics(key: tuple, album: str | None) -> None:
        """Start a lookup unless one was made, is under way, or failed a moment ago."""
        with lock:
            have = kept.get(key)
            failed_at = have.get("failed_at") if have else None
            if have and (failed_at is None or clock() - failed_at < RETRY_AFTER):
                return
            kept[key] = {"status": "loading", "lines": [], "duration": None}
        spawn(lambda: fetch(key, album))

    def on_track(data: dict) -> None:
        title, artist = _text(data.get("title")), _text(data.get("artist"))
        if not title or not artist:
            ctx.log.warning("ignored a track event without a title or artist")
            return
        with lock:
            guess = state["guess"]
            named = guess if guess and same_song((title, artist), (guess["title"], guess["artist"])) else None
            state["guess"], state["against"] = None, 0
            last = history(1)
            if not last or (last[0]["title"], last[0]["artist"]) != (title, artist) or named:
                with connect() as connection:
                    connection.execute(
                        "INSERT INTO plays (title, artist, album, art_url, played_at) VALUES (?, ?, ?, ?, ?)",
                        (title, artist, _text(data.get("album")), _text(data.get("art_url")),
                         named["started_at"] if named else time.time()),     # a guess named now began at its gap
                    )
            state["misses"] = 0
            placed = state["position"]
            if placed and named and placed["key"] == (named["title"], named["artist"]):
                state["position"] = dict(placed, key=(title, artist))
            elif placed and placed["key"] != (title, artist):
                state["position"] = None
        if lyrics_on():
            want_lyrics((title, artist), _text(data.get("album")))
        ctx.emit("now", snapshot())

    def on_audio(data: dict) -> None:
        placed = None
        with lock:
            state["heard_at"] = clock()
            before = snapshot()
            if data.get("matched") is False:
                state["misses"] += 1
            else:
                state["misses"] = 0
            title, artist = _text(data.get("title")), _text(data.get("artist"))
            heard = (title, artist) if data.get("matched") is True and title and artist else None
            guess = state["guess"]
            if guess and heard:
                if same_song(heard, (guess["title"], guess["artist"])):
                    guess["confirmed"], state["against"] = True, 0
                else:
                    state["against"] += 1
                    if state["against"] >= AGAINST_NEEDED:      # the recognizer disagrees: back to what it last named
                        ctx.log.info("took back the guess %s: the recognizer hears %s", guess["title"], title)
                        state["guess"], state["against"] = None, 0
            position = data.get("position")
            song = on_show()
            if (data.get("matched") is True and song and not isinstance(position, bool) and isinstance(position, (int, float))
                    and 0 <= position <= MAX_POSITION and (heard is None or same_song(heard, song["key"]))):
                state["position"] = {"key": song["key"], "seconds": float(position), "at": clock()}
                placed = {"title": song["key"][0], "artist": song["key"][1], "seconds": float(position)}
            after = snapshot()
        if after != before:
            ctx.emit("now", after)
        if placed and heard:       # a named match: the page takes its position from here, for the song on show only
            ctx.emit("position", placed)

    def on_quiet(data: dict) -> None:
        with lock:
            state["hearing"] = False

    def on_sound(data: dict) -> None:
        after = _seconds(data.get("after"))
        with lock:
            state["hearing"] = True
        if after is not None and 0 < after <= GAP_LONGEST:
            after_gap(clock() - after)

    ctx.on_event("track", on_track)
    ctx.on_event("audio", on_audio)
    ctx.on_event("quiet", on_quiet)
    ctx.on_event("sound", on_sound)

    global tick
    tick = run_on
    ctx.every(TICK_SECONDS, run_on)

    @ctx.blueprint.get("/now")
    def now():
        return jsonify(snapshot())

    @ctx.blueprint.get("/lyrics")
    def lyrics():
        """The current track's lyrics and how far into it playback is, as of this moment."""
        answer = {"enabled": lyrics_on(), "status": "off", "lines": [], "duration": None, "position": None, "track": None,
                  "guess": None}
        if not answer["enabled"]:
            return jsonify(answer)
        answer["status"] = "none"
        with lock:
            song = on_show()
            guess = state["guess"]
            if guess:
                answer["guess"] = {"confirmed": guess["confirmed"], "age": round(clock() - guess["made_at"], 1)}
        if not song:
            return jsonify(answer)
        key = song["key"]
        want_lyrics(key, song.get("album"))       # after a restart, or when the setting was just turned on
        with lock:
            have = kept.get(key) or {}
            placed = state["position"]
            if placed and placed["key"] == key and clock() - placed["at"] < POSITION_GOOD_FOR:
                answer["position"] = round(placed["seconds"] + (clock() - placed["at"]), 2)
        answer.update(status=have.get("status", "none"), lines=have.get("lines", []), duration=have.get("duration"),
                      track={"title": key[0], "artist": key[1]})
        return jsonify(answer)
