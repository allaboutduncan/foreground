"""Visualizer backend: decides when the MilkDrop visualizer takes the screen.

Both are off until switched on in the settings (every built-in runs, placed or not). Then it
claims the screen while either is playing:
  spotify      through the Spotify widget's /state (playing and not paused), when `spotify` is on
  now-playing  for 90 seconds after a `track` or `audio` event (heard with ctx.listen), when `records`
               is "always", or "no-lyrics" and Now Playing has no lyrics for the track

The page draws; this file only decides, claims and tells the page what plays (`changed`, then /state).
record-pi's live sound arrives as `levels` events, which go straight on to the page; here they only mark
`live` in /state.
"""
import threading
import time

from flask import jsonify

# Module level so tests can replace them.
clock = time.time


def spawn(work) -> None:
    """Run work off the event's thread."""
    threading.Thread(target=work, daemon=True).start()


TICK_SECONDS = 2
HEARD_FOR = 90          # seconds a now-playing event counts as a record playing
LIVE_FOR = 3            # seconds after the last `levels` event that the live sound counts as coming
CLAIM_SECONDS = 10      # each tick renews the claim; it lapses this long after the music stops
RECORDS = ("off", "no-lyrics", "always")
WAITING = "loading"     # Now Playing is still looking the lyrics up: let it keep the screen meanwhile
HAS_LYRICS = ("synced", "plain")
GUESS_HOLD = 10         # seconds a song Now Playing only guessed keeps the record's last decision, so a wrong guess
                        # taken back does not flip the screen twice


def _text(value) -> str | None:
    if not isinstance(value, str):
        return None
    return value.strip()[:300] or None


def record_wanted(mode: str, lyrics: dict | None) -> tuple[bool, str]:
    """Whether a playing record should be visualized, and why, from the `records` setting and /lyrics."""
    if mode == "off":
        return False, "records are off"
    if mode == "always":
        return True, "always for records"
    lyrics = lyrics if isinstance(lyrics, dict) else {}
    if lyrics.get("enabled") is not True:
        return True, "lyrics are off"
    status = lyrics.get("status")
    if status in HAS_LYRICS:
        return False, "lyrics are shown"
    if status == WAITING:
        return False, "looking for lyrics"
    return True, "no lyrics found"


def setup(ctx):
    lock = threading.Lock()
    heard = {"at": None}
    live = {"at": None}
    seen = {}            # source -> ((title, artist), since)
    shown = {"view": None, "claimed": False}
    last_record = {"decision": None}    # (wanted, why) for the record, from the last tick

    def settings() -> dict:
        return ctx.settings() or {}

    def records_mode(current: dict) -> str:
        mode = current.get("records")
        return mode if mode in RECORDS else "off"

    def candidates(current: dict, now: float) -> tuple[list, str | None]:
        """What plays and wants the visualizer: [{"source", "title", "artist", "image"}], and why a record does not."""
        found, held_back = [], None
        if current.get("spotify") is True:
            answer = ctx.read("spotify", "state")
            track = answer.get("track") if isinstance(answer, dict) and answer.get("playing") is True else None
            if isinstance(track, dict) and track.get("paused") is not True:
                found.append({"source": "spotify", "title": _text(track.get("title")), "artist": _text(track.get("artist")),
                              "image": track.get("image")})
        if heard["at"] is not None and now - heard["at"] <= HEARD_FOR and records_mode(current) != "off":
            mode = records_mode(current)
            lyrics = ctx.read("now-playing", "lyrics") if mode == "no-lyrics" else None
            guess = lyrics.get("guess") if isinstance(lyrics, dict) else None
            unsure = (isinstance(guess, dict) and guess.get("confirmed") is not True
                      and isinstance(guess.get("age"), (int, float)) and guess["age"] < GUESS_HOLD)
            if unsure and last_record["decision"] is not None:
                wanted, why = last_record["decision"]
            else:
                wanted, why = record_wanted(mode, lyrics)
                last_record["decision"] = (wanted, why)
            if wanted:
                answer = ctx.read("now-playing", "now")
                track = answer.get("track") if isinstance(answer, dict) else None
                track = track if isinstance(track, dict) else {}
                found.append({"source": "now-playing", "title": _text(track.get("title")), "artist": _text(track.get("artist")),
                              "image": track.get("art_url")})
            else:
                held_back = why
        elif heard["at"] is not None and now - heard["at"] <= HEARD_FOR:
            held_back = "records are off"
        return found, held_back

    def decide() -> dict:
        """The view: {"playing", "source", "title", "artist", "image", "held_back"}. The latest source to start leads."""
        now = clock()
        found, held_back = candidates(settings(), now)
        with lock:
            for entry in found:
                key = (entry["title"], entry["artist"])
                before = seen.get(entry["source"])
                entry["since"] = before[1] if before and before[0] == key else now
                seen[entry["source"]] = (key, entry["since"])
            for name in list(seen):
                if name not in {entry["source"] for entry in found}:
                    seen.pop(name)
        lead = max(found, key=lambda entry: entry["since"]) if found else None
        image = lead.get("image") if lead else None
        return {
            "playing": lead is not None,
            "source": lead["source"] if lead else None,
            "title": lead["title"] if lead else None,
            "artist": lead["artist"] if lead else None,
            "image": image if isinstance(image, str) and image.startswith(("https://", "http://")) else None,
            "held_back": held_back,
        }

    def tick() -> None:
        try:
            view = decide()
        except Exception:
            ctx.log.exception("visualizer: could not tell what is playing")
            return
        with lock:
            changed = view != shown["view"]
            shown["view"] = view
            was_claimed = shown["claimed"]
            shown["claimed"] = view["playing"]
        if view["playing"]:
            ctx.claim(ttl=CLAIM_SECONDS)
        elif was_claimed:
            ctx.release()
        if changed:
            ctx.emit("changed", {})

    def heard_now_playing(data: dict) -> None:
        heard["at"] = clock()
        if records_mode(settings()) != "off":
            spawn(tick)

    def on_levels(data: dict) -> None:
        live["at"] = clock()     # the frames themselves go on to the page untouched

    ctx.on_event("levels", on_levels)
    ctx.listen("now-playing", "track", heard_now_playing)
    ctx.listen("now-playing", "audio", heard_now_playing)
    ctx.every(TICK_SECONDS, tick)
    globals().update(tick_now=tick)

    @ctx.blueprint.get("/state")
    def state():
        with lock:
            view = shown["view"]
        answer = dict(view if view is not None else decide())
        answer["live"] = live["at"] is not None and clock() - live["at"] <= LIVE_FOR
        return jsonify(answer)
