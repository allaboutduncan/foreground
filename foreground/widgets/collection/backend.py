"""Record collection widget backend: match what plays to a collection kept in Coda, and log plays there.

It listens to the `track` events posted to the now-playing widget. Each song that stands long enough to
be believed is matched to a record through the collection's track lists and added as a row to a songs
table in Coda. Coda works out each record's play count and last-played date from those rows with
formulas, so this backend only ever reads the records table and inserts into the songs table.

Each row carries the song's length in seconds, so Coda can total the time listened: from the record's
track list, else a length posted with the track, else LRCLIB (https://lrclib.net), else none.

A "play" is one sitting with a record: the row for the song that completes it carries New Play = true.
Rows that cannot be sent wait in a local database and are sent, in order, when Coda can be reached.
"""
import json
import re
import sqlite3
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

from flask import jsonify, request

# Module level so tests can replace them.
clock = time.time
opener = urllib.request.urlopen
tick = None  # set by setup()


def spawn(work) -> None:
    """Run work off the event's thread."""
    threading.Thread(target=work, daemon=True).start()


API = "https://coda.io/apis/v1"
LRCLIB_SEARCH = "https://lrclib.net/api/search"
USER_AGENT = "Foreground (https://github.com/allaboutduncan/foreground)"
MAX_LENGTH = 3 * 3600      # seconds; a longer "song" is a mistake
SOURCE_WIDGET = "now-playing"
TIMEOUT_SECONDS = 10
TICK_SECONDS = 5
PAGE_ROWS = 500
MAX_PAGES = 20
SETTLE_SECONDS = 40        # a song must stand this long before it is believed and logged
SAME_SONG_SECONDS = 600    # the same song announced again within this is the same play of it
CURRENT_FOR_SECONDS = 600  # a record stays "playing" on the card this long after its last song
CARRY_ON_SECONDS = 1800    # a record heard this recently is the likely home of the next song
REFRESH_SECONDS = 600      # how often the collection is read again
RETRY_SECONDS = 60         # how soon a failed read is tried again
TRUST_LOCAL_SECONDS = 900  # how long a play counted here outranks an older figure from Coda
STARTED_WITHIN = 300       # seconds; a start Now Playing gives that is older than this is not this song's
COMPILATIONS = {"various", "various artists", "unknown artist", "soundtrack"}


# ---- small pieces ----

def doc_id(text: object) -> str | None:
    """A Coda doc id, from the id itself or from the doc's address."""
    text = text.strip() if isinstance(text, str) else ""
    if not text:
        return None
    if "/" in text:
        found = re.search(r"/d/(?:[^/?#]*?)_d([A-Za-z0-9_-]{6,})(?=[/?#]|$)", text)
        return found.group(1) if found else None
    return text if re.fullmatch(r"[A-Za-z0-9_-]{6,}", text) else None


def parse_timed(text: object) -> list:
    """(position, title, seconds or None) for each line of a track list like "A1: Title (3:10)". Headings are skipped."""
    tracks = []
    for line in text.splitlines() if isinstance(text, str) else []:
        line = line.strip()
        if not line or line.startswith(":"):
            continue
        found = re.match(r"^([A-Za-z]{0,2}\d{0,3})\s*:\s*(.*)$", line)
        position, title = (found.group(1), found.group(2)) if found else ("", line)
        tail = re.search(r"\s*\(\s*([\d:]*)\s*\)\s*$", title)
        seconds = None
        if tail:
            title, seconds = title[:tail.start()], _clock_length(tail.group(1))
        title = title.strip()
        if title:
            tracks.append((position, title, seconds))
    return tracks


def parse_tracks(text: object) -> list:
    """(position, title) for each line of a track list like "A1: Title (3:10)". Headings are skipped."""
    return [(position, title) for position, title, _ in parse_timed(text)]


def _clock_length(text: str) -> int | None:
    """Seconds from "3:10" or "1:02:03", or None."""
    parts = text.split(":")
    if not 2 <= len(parts) <= 3 or not all(part.isdigit() for part in parts) or any(int(part) > 59 for part in parts[1:]):
        return None
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + int(part)
    return seconds if 0 < seconds <= MAX_LENGTH else None


def seconds_of(value: object) -> int | None:
    """A length given as a number of seconds, rounded, or None when it is not a believable one."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return None
    seconds = round(value)
    return seconds if 0 < seconds <= MAX_LENGTH else None


def lrclib_length(results: object, album: str | None) -> int | None:
    """The length LRCLIB gives for a song: from an answer on the same album if there is one, else the first that has one."""
    found = [(item.get("albumName"), seconds_of(item.get("duration"))) for item in (results if isinstance(results, list) else [])
             if isinstance(item, dict)]
    found = [(name, seconds) for name, seconds in found if seconds]
    same = [seconds for name, seconds in found if album and norm(name) == norm(album)]
    return (same or [seconds for _, seconds in found] or [None])[0]


def side_of(tracks: list, position: object) -> dict | None:
    """Where a position sits on its side, as {"track": 1-based, "tracks": how many on that side}, or None.

    A side is the letters of a position ("A" in "A2"); positions of numbers alone are one side. The page
    draws a groove band per track and lights the one playing.
    """
    if not isinstance(position, str) or not position:
        return None
    letters = lambda pos: re.match(r"[A-Za-z]*", pos).group(0).upper()
    side = [pos for pos, _ in tracks if pos and letters(pos) == letters(position)]
    wanted = position.upper()
    for index, pos in enumerate(side):
        if pos.upper() == wanted:
            return {"track": index + 1, "tracks": len(side)}
    return None


def next_on_side(record: dict, position: object) -> dict | None:
    """The song after `position` on the same side of a record, as {"title", "position", "length"}, or None.

    None at the end of a side: a new side waits for the recognizer, since nobody knows which record goes on next.
    """
    if not isinstance(position, str) or not position:
        return None
    letters = lambda pos: re.match(r"[A-Za-z]*", pos).group(0).upper()
    side = [(pos, title, seconds) for (pos, title), seconds in zip(record["tracks"], record["lengths"])
            if pos and letters(pos) == letters(position)]
    for index, (pos, _, _) in enumerate(side):
        if pos.upper() == position.upper():
            if index + 1 < len(side):
                pos, title, seconds = side[index + 1]
                return {"title": title, "position": pos, "length": seconds}
            return None
    return None


def norm(text: object) -> str:
    """A name reduced to what must match: no case, accents, brackets, "remastered" tails or punctuation."""
    if not isinstance(text, str):
        return ""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").casefold()
    plain = re.sub(r"['`]", "", plain)
    cut = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", " ", plain)
    cut = re.sub(r"\s+-\s+.*\b(remaster(ed)?|version|mix|edit|mono|stereo|live|single|deluxe|bonus|demo)\b.*$", " ", cut)
    cut = re.sub(r"\b(feat|ft|featuring)\b\.?.*$", " ", cut)

    def words(value: str) -> str:
        value = re.sub(r"[^a-z0-9]+", " ", value.replace("&", " and ")).strip()
        return re.sub(r"^the ", "", value)

    return words(cut) or words(plain)


def stamp(at: float) -> str:
    """A moment as Coda reads it, in this machine's time zone."""
    return datetime.fromtimestamp(at).astimezone().isoformat(timespec="seconds")


def day(at: float) -> str:
    return datetime.fromtimestamp(at).date().isoformat()


def moment(text: object) -> float | None:
    """A date, or a date and time, as Coda writes it ("2026-12-07T20:49:53.000-06:00"), as seconds since the epoch.

    A date alone, or a time without a zone, is read in this machine's time zone.
    """
    text = _text(text)
    if not re.match(r"\d{4}-\d{2}-\d{2}", text):
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (parsed if parsed.tzinfo else parsed.astimezone()).timestamp()


def _text(value) -> str:
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, (int, float)):
        return str(int(value)) if float(value).is_integer() else str(value)
    if isinstance(value, dict):
        value = value.get("name") or value.get("url") or ""
    if isinstance(value, list):
        value = ", ".join(_text(item) for item in value)
    value = str(value).strip()
    if value.startswith("```") and value.endswith("```") and len(value) >= 6:
        value = value[3:-3].strip()   # Coda fences text it thinks is code
    return value


def _cover(value) -> str | None:
    for item in value if isinstance(value, list) else [value]:
        url = item.get("url") if isinstance(item, dict) else item
        if isinstance(url, str) and url.strip().startswith("https://"):
            return url.strip()
    return None


# What the Discogs Collection Sync Pack calls the columns this widget reads. A column of the widget's own
# name comes first; the Pack's is used when that one is missing or empty.
PACK_NAMES = {"Album": ("Title",), "Track List": ("Tracklist",), "Cover": ("Cover Image",), "Discogs ID": ("Release Id",)}


def _plain(name) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def _column(values: dict, name: str, usable=lambda value: bool(_text(value))):
    """The value of a column, or of the Pack's column for the same thing, whichever is filled in first."""
    if usable(values.get(name)):
        return values[name]
    wanted = [_plain(other) for other in PACK_NAMES.get(name, ())]
    for other in wanted:
        for column, value in values.items():
            if _plain(column) == other and usable(value):
                return value
    return values.get(name)


def record_from(item: dict, key_column: str) -> dict | None:
    """One row of the records table as this widget uses it."""
    values = item.get("values") if isinstance(item, dict) else None
    if not isinstance(values, dict) or not isinstance(item.get("id"), str):
        return None
    album = _text(_column(values, "Album")) or _text(item.get("name"))
    if not album:
        return None
    plays = values.get("Plays")
    last = _text(values.get("Last Played"))[:10]
    dated = re.fullmatch(r"\d{4}-\d{2}-\d{2}", last) is not None
    tracks = _column(values, "Track List")
    timed = parse_timed(tracks if isinstance(tracks, str) else _text(tracks))
    return {
        "id": item["id"],
        "key": _text(_column(values, key_column)),
        "album": album,
        "artist": re.sub(r"\s*\(\d+\)$", "", _text(values.get("Artist"))),   # Discogs numbers namesakes: "Name (4)"
        "tracks": [(position, title) for position, title, _ in timed],
        "lengths": [seconds for _, _, seconds in timed],     # in the order of "tracks"
        "plays": int(plays) if isinstance(plays, (int, float)) and not isinstance(plays, bool) and plays > 0 else 0,
        "last_played": last if dated else None,
        "last_at": moment(values.get("Last Played")) if dated else None,   # the time too, which orders a day's records
        "cover": _cover(_column(values, "Cover", usable=lambda value: _cover(value) is not None)),
    }


# ---- matching a song to a record ----

def _same_artist(one: str, other: str) -> bool:
    a, b = set(norm(one).split()), set(norm(other).split())
    return bool(a) and bool(b) and (a <= b or b <= a)


def _same_album(one: str, other: str) -> bool:
    a, b = norm(one), norm(other)
    return bool(a) and bool(b) and (a == b or a.startswith(b + " ") or b.startswith(a + " "))


def match(song: dict, records: list, current: str | None = None):
    """The record a song is on and its position there, as (record, position), or None.

    A record by the song's artist beats a compilation. When the song is on several records, the one
    already playing wins, then the album the song was said to be from; otherwise it is left unmatched.
    """
    title = norm(song.get("title"))
    if not title:
        return None
    own, shared = [], []
    for record in records:
        position = next((pos for pos, name in record["tracks"] if norm(name) == title), None)
        if position is None:
            continue
        if _same_artist(record["artist"], song.get("artist") or ""):
            own.append((record, position))
        elif norm(record["artist"]) in COMPILATIONS:
            shared.append((record, position))
    for found in (own, shared):
        if not found:
            continue
        if len(found) == 1:
            return found[0]
        for chosen in ([f for f in found if current and current in (f[0]["key"], f[0]["id"])],
                       [f for f in found if _same_album(f[0]["album"], song.get("album") or "")]):
            if chosen:
                return chosen[0]
        if len({norm(f[0]["album"]) for f in found}) == 1:
            return found[0]      # two copies of the same album
        return None
    return None


# ---- the widget ----

def setup(ctx):
    global tick

    db_path = ctx.data_dir / "plays.sqlite3"
    lock = threading.Lock()         # the database and everything in `state`
    working = threading.Lock()      # one round of network work at a time
    state = {
        "records": None, "loaded_at": None, "tried_at": None, "source": None,
        "error": None,              # why the collection could not be read
        "send_error": None,         # why the last song could not be sent
        "pending": None,            # the song on show, not yet believed: {title, artist, album, at}
        "active": None,             # the song the card shows as playing: {title, artist, album, at}
        "local": {},                # record id -> {"plays", "last_played", "at"}: counted here, maybe not yet in Coda
        "prior": {},                # record id -> last played before the current sitting
        "shown": None,
        "no_length_column": False,  # the songs table refused the length column; tried again when the collection is next read
    }

    def connect():
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        return conn

    with connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS songs (
            id INTEGER PRIMARY KEY, played_at REAL NOT NULL, title TEXT NOT NULL, artist TEXT NOT NULL, album TEXT,
            record_id TEXT, link TEXT, position TEXT, sitting TEXT, new_play INTEGER NOT NULL DEFAULT 0,
            resolved INTEGER NOT NULL DEFAULT 0, sent INTEGER NOT NULL DEFAULT 0)""")
        have = {row[1] for row in conn.execute("PRAGMA table_info(songs)")}
        if "length" not in have:        # added later: seconds, and whether LRCLIB was asked for them
            conn.execute("ALTER TABLE songs ADD COLUMN length INTEGER")
            conn.execute("ALTER TABLE songs ADD COLUMN length_asked INTEGER NOT NULL DEFAULT 0")

    def number(settings: dict, name: str, default: int, low: int, high: int) -> int:
        try:
            return min(high, max(low, int(settings.get(name, default))))
        except (TypeError, ValueError):
            return default

    def source(settings: dict):
        """(token, doc id, records table, songs table, key column), or None when not set up."""
        token, doc = _text(settings.get("api_token")), doc_id(settings.get("doc"))
        if not token or not doc:
            return None
        return (token, doc, _text(settings.get("records_table")) or "Records",
                _text(settings.get("songs_table")) or "Songs Played", _text(settings.get("key_column")) or "Discogs ID")

    def ask(token: str, url: str, body: dict | None = None) -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
        try:
            with opener(request, timeout=TIMEOUT_SECONDS) as response:
                text = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            said = ""
            try:
                said = _text(json.loads(exc.read(2000).decode("utf-8")).get("message"))
            except Exception:
                pass
            raise RuntimeError(f"Coda answered {exc.code}" + (f": {said}" if said else "")) from None
        answer = json.loads(text) if text.strip() else {}
        if not isinstance(answer, dict):
            raise RuntimeError("Coda's answer made no sense")
        return answer

    def look_up_length(row) -> int | None:
        """The song's length from LRCLIB, or None. Runs outside the lock."""
        query = urllib.parse.urlencode({"track_name": row["title"], "artist_name": row["artist"]})
        request = urllib.request.Request(f"{LRCLIB_SEARCH}?{query}", headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        try:
            with opener(request, timeout=TIMEOUT_SECONDS) as response:
                return lrclib_length(json.loads(response.read().decode("utf-8")), row["album"])
        except Exception as exc:  # unreachable, refused, nonsense: the song goes without a length
            ctx.log.info("could not look up the length of %s by %s: %s", row["title"], row["artist"], exc)
            return None

    def table_url(src, table: str) -> str:
        return f"{API}/docs/{urllib.parse.quote(src[1], safe='')}/tables/{urllib.parse.quote(table, safe='')}/rows"

    def read_records(src) -> list:
        records, token = [], None
        for _ in range(MAX_PAGES):
            query = {"useColumnNames": "true", "valueFormat": "simpleWithArrays", "limit": PAGE_ROWS}
            if token:
                query["pageToken"] = token
            answer = ask(src[0], f"{table_url(src, src[2])}?{urllib.parse.urlencode(query)}")
            items = answer.get("items")
            if not isinstance(items, list):
                raise RuntimeError("Coda's answer had no rows")
            records.extend(record for record in (record_from(item, src[4]) for item in items) if record)
            token = answer.get("nextPageToken")
            if not isinstance(token, str) or not token:
                break
        return records

    # ---- under `lock` ----

    def figures(record: dict) -> tuple:
        """A record's plays, last-played date and last-played moment, counting what was counted here but may not be in Coda yet."""
        local = state["local"].get(record["id"])
        if not local or clock() - local["at"] > TRUST_LOCAL_SECONDS:
            return record["plays"], record["last_played"], record["last_at"]
        return (max(record["plays"], local["plays"]), max(filter(None, [record["last_played"], local["last_played"]]), default=None),
                max(filter(None, [record["last_at"], local["last_at"]]), default=None))

    def store(song: dict) -> None:
        with connect() as conn:
            conn.execute("INSERT INTO songs (played_at, title, artist, album, length) VALUES (?, ?, ?, ?, ?)",
                         (song["at"], song["title"], song["artist"], song["album"], song.get("length")))

    def last_stored():
        with connect() as conn:
            return conn.execute("SELECT * FROM songs ORDER BY id DESC LIMIT 1").fetchone()

    def recent_record(before_id: int, at: float) -> str | None:
        """The record the song before this one was on, if that was recent enough to still be playing."""
        with connect() as conn:
            row = conn.execute("SELECT record_id, played_at FROM songs WHERE id < ? AND resolved = 1 ORDER BY id DESC LIMIT 1", (before_id,)).fetchone()
        return row["record_id"] if row and row["record_id"] and at - row["played_at"] <= CARRY_ON_SECONDS else None

    def resolve(settings: dict) -> None:
        """Give every stored song its record, its sitting and whether it completes a play."""
        window = number(settings, "session_hours", 3, 1, 48) * 3600
        needed = number(settings, "songs_for_play", 2, 1, 10)
        with connect() as conn:
            waiting = conn.execute("SELECT * FROM songs WHERE resolved = 0 ORDER BY id").fetchall()
        for row in waiting:
            found = match(dict(row), state["records"], recent_record(row["id"], row["played_at"]))
            record_id = link = position = sitting = None
            new_play = False
            length = row["length"]
            if found:
                record, position = found
                record_id, link = record["id"], record["key"]
                title = norm(row["title"])
                length = next((seconds for (_, name), seconds in zip(record["tracks"], record["lengths"])
                               if norm(name) == title and seconds), None) or length     # the record's own length first
                with connect() as conn:
                    before = conn.execute("SELECT played_at, sitting FROM songs WHERE record_id = ? AND id < ? ORDER BY id DESC LIMIT 1",
                                          (record_id, row["id"])).fetchone()
                    if before and row["played_at"] - before["played_at"] <= window:
                        sitting = before["sitting"]
                    else:
                        sitting = str(row["id"])
                        state["prior"][record_id] = figures(record)[1]
                    heard = conn.execute("SELECT title, new_play FROM songs WHERE sitting = ? AND id < ?", (sitting, row["id"])).fetchall()
                titles = {norm(r["title"]) for r in heard} | {norm(row["title"])}
                counted = any(r["new_play"] for r in heard)
                new_play = not counted and len(titles) >= min(needed, max(1, len(record["tracks"])))
                plays = figures(record)[0]
                state["local"][record_id] = {"plays": plays + (1 if new_play else 0), "last_played": day(row["played_at"]),
                                             "last_at": row["played_at"], "at": clock()}
            with connect() as conn:
                conn.execute("UPDATE songs SET record_id = ?, link = ?, position = ?, sitting = ?, new_play = ?, length = ?, resolved = 1 WHERE id = ?",
                             (record_id, link, position, sitting, int(new_play), length, row["id"]))

    def believe_pending(force: bool = False) -> None:
        pending = state["pending"]
        if pending and (force or clock() - pending["at"] >= SETTLE_SECONDS):
            store(pending)
            state["pending"] = None

    def view() -> dict:
        settings = ctx.settings()
        src = source(settings)
        empty = {"configured": src is not None, "error": (state["error"] or state["send_error"]) if src else None, "records": 0, "plays": 0,
                 "waiting": 0, "current": None, "most_played": [], "recent": []}
        if src is None:
            return empty
        with connect() as conn:
            empty["waiting"] = conn.execute("SELECT COUNT(*) FROM songs WHERE sent = 0").fetchone()[0] + (1 if state["pending"] else 0)
        records = state["records"]
        if not records:
            return empty
        show = number(settings, "show", 5, 1, 20)
        with connect() as conn:     # when each record was last heard here, to order a day's records when Coda gives dates alone
            heard = dict(conn.execute("SELECT record_id, MAX(played_at) FROM songs WHERE record_id IS NOT NULL GROUP BY record_id").fetchall())
        rows = []
        for record in records:
            plays, last, last_at = figures(record)
            here = heard.get(record["id"])
            if here is not None and last is not None and day(here) == last:
                last_at = max(filter(None, [last_at, here]))
            rows.append({"album": record["album"], "artist": record["artist"], "plays": plays, "last_played": last,
                         "cover": record["cover"], "_id": record["id"], "_last_at": last_at or 0})
        public = lambda row: {k: v for k, v in row.items() if not k.startswith("_")}
        answer = dict(empty, records=len(rows), plays=sum(row["plays"] for row in rows))
        answer["most_played"] = [public(r) for r in sorted((r for r in rows if r["plays"]), key=lambda r: (-r["plays"], r["album"]))[:show]]
        answer["recent"] = [public(r) for r in sorted((r for r in rows if r["last_played"]), key=lambda r: (r["last_played"], r["_last_at"]), reverse=True)[:show]]
        active = state["active"]
        if active and clock() - active["at"] < CURRENT_FOR_SECONDS:
            last = last_stored()
            carry = last["record_id"] if last and last["resolved"] and last["record_id"] and active["at"] - last["played_at"] <= CARRY_ON_SECONDS else None
            found = match(active, records, carry)
            if found:
                record, position = found
                row = next(r for r in rows if r["_id"] == record["id"])
                window = number(settings, "session_hours", 3, 1, 48) * 3600
                with connect() as conn:
                    counted = conn.execute(
                        "SELECT 1 FROM songs WHERE record_id = ? AND new_play = 1 AND played_at >= ? LIMIT 1",
                        (record["id"], active["at"] - window)).fetchone() is not None
                answer["current"] = {
                    "album": record["album"], "artist": record["artist"], "cover": record["cover"], "plays": row["plays"],
                    "last_played": state["prior"].get(record["id"], row["last_played"]) if record["id"] in state["prior"] else row["last_played"],
                    "title": active["title"], "position": position, "side": side_of(record["tracks"], position), "counted": counted,
                }
        return answer

    # ---- events ----

    def started(key: tuple) -> float | None:
        """When Now Playing says this song began, if it guessed the song at the gap before it and the recognizer
        has now agreed: Played At is then the song's real start, not the moment it was recognized."""
        now = ctx.read(SOURCE_WIDGET, "now")
        track = now.get("track") if isinstance(now, dict) else None
        if not isinstance(track, dict) or (norm(track.get("title")), norm(track.get("artist"))) != key:
            return None
        at = track.get("played_at")
        if isinstance(at, bool) or not isinstance(at, (int, float)) or not 0 <= clock() - at <= STARTED_WITHIN:
            return None
        return float(at)

    def on_track(data: dict) -> None:
        title, artist = _text(data.get("title")) if isinstance(data.get("title"), str) else "", \
            _text(data.get("artist")) if isinstance(data.get("artist"), str) else ""
        if not title or not artist:
            return
        album = _text(data.get("album")) if isinstance(data.get("album"), str) else ""
        key = (norm(title), norm(artist))
        song = {"title": title, "artist": artist, "album": album or None, "at": started(key) or clock(),
                "length": seconds_of(data.get("duration"))}
        with lock:
            if source(ctx.settings()) is None:
                return
            state["active"] = song
            pending = state["pending"]
            if pending and (norm(pending["title"]), norm(pending["artist"])) == key:
                pending["length"] = pending["length"] or song["length"]
                pending = "same"
            elif pending:
                believe_pending() if clock() - pending["at"] >= SETTLE_SECONDS else state.update(pending=None)   # a guess replaced in seconds was wrong
            if pending != "same":
                last = last_stored()
                again = last and (norm(last["title"]), norm(last["artist"])) == key and song["at"] - last["played_at"] < SAME_SONG_SECONDS
                state["pending"] = None if again else song
        spawn(work)

    # ---- network work ----

    def work() -> None:
        """Read the collection when due, believe the song on show once it has stood, send what is waiting."""
        with working:
            settings = ctx.settings()
            src = source(settings)
            if src is None:
                return
            with lock:
                if state["source"] != src:      # another doc or token: forget the old collection
                    state.update(records=None, loaded_at=None, tried_at=None, source=src, error=None, send_error=None, local={}, prior={})
                now = clock()
                due = (state["tried_at"] is None
                       or (state["loaded_at"] is not None and state["error"] is None and now - state["loaded_at"] >= REFRESH_SECONDS)
                       or (state["error"] is not None and now - state["tried_at"] >= RETRY_SECONDS))
            if due:
                try:
                    records = read_records(src)
                    with lock:
                        state.update(records=records, loaded_at=clock(), tried_at=clock(), error=None, no_length_column=False)
                except Exception as exc:  # unreachable, refused, nonsense
                    error = str(exc) if isinstance(exc, RuntimeError) else f"{type(exc).__name__}: {exc}"
                    with lock:
                        if error != state["error"]:
                            ctx.log.warning("could not read the collection from Coda: %s", error)
                        state.update(tried_at=clock(), error=error)
            with lock:
                believe_pending()
                if state["records"] is not None:
                    resolve(settings)
                with connect() as conn:
                    unsent = conn.execute("SELECT * FROM songs WHERE resolved = 1 AND sent = 0 ORDER BY id").fetchall()
                no_column = state["no_length_column"]
            length_column = _text(settings.get("length_column")) or "Seconds"
            look_up = settings.get("look_up_lengths", True) is not False

            def send(cells: dict) -> None:
                ask(src[0], table_url(src, src[3]), {"rows": [{"cells": [{"column": k, "value": v} for k, v in cells.items()]}]})

            failed = None
            for row in unsent:
                length = row["length"]
                if length is None and look_up and not no_column and not row["length_asked"]:
                    length = look_up_length(row)
                    with lock, connect() as conn:
                        conn.execute("UPDATE songs SET length = ?, length_asked = 1 WHERE id = ?", (length, row["id"]))
                cells = {"Played At": stamp(row["played_at"]), "Title": row["title"], "Artist": row["artist"], "Album": row["album"] or "",
                         src[4]: row["link"] or "", "Position": row["position"] or "", "New Play": bool(row["new_play"])}
                if length and not no_column:
                    cells[length_column] = length
                try:
                    try:
                        send(cells)
                    except RuntimeError as exc:
                        if length_column not in cells or not str(exc).startswith("Coda answered 400"):
                            raise
                        del cells[length_column]        # most likely the songs table has no such column yet
                        send(cells)
                        no_column = True
                        with lock:
                            state["no_length_column"] = True
                        ctx.log.warning("Coda refused the %r column in %s (%s); songs are logged without their length until it is added",
                                        length_column, src[3], exc)
                except Exception as exc:
                    failed = str(exc) if isinstance(exc, RuntimeError) else f"{type(exc).__name__}: {exc}"
                    break
                with lock, connect() as conn:
                    conn.execute("UPDATE songs SET sent = 1 WHERE id = ?", (row["id"],))
            with lock:
                if failed and failed != state["send_error"]:
                    ctx.log.warning("could not log a song to Coda (it will be sent later): %s", failed)
                state["send_error"] = failed
                current = view()
                changed = current != state["shown"]
                state["shown"] = current
        if changed:
            ctx.emit("changed", {})

    tick = work
    ctx.listen(SOURCE_WIDGET, "track", on_track)
    ctx.every(TICK_SECONDS, work)

    @ctx.blueprint.get("/state")
    def get_state():
        with lock:
            return jsonify(view())

    @ctx.blueprint.get("/next")
    def get_next():
        """Where a song sits on its record, and the song after it on the same side, for Now Playing's guess.

        ?title=&artist=&album= name the song. Answers {"found": false} when it matches no record.
        """
        song = {key: request.args.get(key, "")[:500] for key in ("title", "artist", "album")}
        with lock:
            records = state["records"] or []
            last = last_stored() if records else None
            carry = last["record_id"] if last and last["resolved"] and last["record_id"] and clock() - last["played_at"] <= CARRY_ON_SECONDS else None
            found = match(song, records, carry) if song["title"] else None
        if not found:
            return jsonify({"found": False})
        record, position = found
        title = norm(song["title"])
        length = next((seconds for (_, name), seconds in zip(record["tracks"], record["lengths"]) if norm(name) == title), None)
        return jsonify({"found": True, "album": record["album"], "artist": record["artist"], "position": position,
                        "length": length, "next": next_on_side(record, position)})
