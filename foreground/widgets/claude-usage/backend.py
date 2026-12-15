"""Claude usage backend: keeps the plan's usage limits that Claude Code's status line reports.

Claude Code runs its status line command with a JSON description of the session on stdin. For Pro and
Max subscribers that JSON carries `rate_limits.five_hour` and `rate_limits.seven_day`, each
`{used_percentage, resets_at}` (0 to 100, Unix seconds). `foreground-usage.sh`, set as the status line
on the user's own computer, posts that JSON here as a `statusline` event. Nothing here signs in to
Anthropic, and no Claude credential reaches Foreground.

The status line also names the user's folders and the session's cost. Only the fields below are kept,
and the event's data is cut down to them in place, so the display pages never receive the rest.

Several sessions, on one computer or several, can report. A window is the same window when its reset
times agree within SAME_WINDOW; usage only grows within a window, so the highest percent wins. A later
reset time is a new window and replaces the old one; an earlier one (an idle session that heard
Anthropic long ago) is ignored. The session shown is the one that reported last.
"""
import json
import math
import threading
import time
from pathlib import Path

from flask import abort, jsonify, request, send_from_directory

# Module level so tests can replace it.
clock = time.time

WINDOWS = ("five_hour", "seven_day")
SAME_WINDOW = 120  # seconds: reset times this close name the same window
FILE = "usage.json"


def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value


def _text(value, limit=200) -> str | None:
    if not isinstance(value, str):
        return None
    return value.strip()[:limit] or None


def _section(data, key) -> dict:
    value = data.get(key) if isinstance(data, dict) else None
    return value if isinstance(value, dict) else {}


def parse_window(value) -> dict | None:
    """One rate limit window, or None when it is missing or makes no sense."""
    if not isinstance(value, dict):
        return None
    percent, resets_at = _number(value.get("used_percentage")), _number(value.get("resets_at"))
    if percent is None or resets_at is None or resets_at <= 0:
        return None
    return {"percent": max(0, min(100, percent)), "resets_at": resets_at}


def parse_session(data: dict) -> dict | None:
    session_id = _text(data.get("session_id"), 100)
    if session_id is None:
        return None
    context, cost, cache = _section(data, "context_window"), _section(data, "cost"), _section(data, "prompt_cache")
    tokens_in, tokens_out = _number(context.get("total_input_tokens")), _number(context.get("total_output_tokens"))
    tokens = None if tokens_in is None and tokens_out is None else int((tokens_in or 0) + (tokens_out or 0))
    context_percent = _number(context.get("used_percentage"))
    hit = _number(cache.get("hit_ratio"))
    api_ms, duration_ms = _number(cost.get("total_api_duration_ms")), _number(cost.get("total_duration_ms"))
    return {
        "id": session_id,
        "name": _text(data.get("session_name")),
        "model": _text(_section(data, "model").get("display_name"), 80),
        "context_tokens": tokens,
        "context_percent": context_percent if context_percent is not None and 0 <= context_percent <= 100 else None,
        "cache_hit": hit if hit is not None and 0 <= hit <= 1 else None,
        "api_ms": int(api_ms) if api_ms is not None and api_ms >= 0 else None,
        "duration_ms": int(duration_ms) if duration_ms is not None and duration_ms >= 0 else None,
    }


def parse(data: dict) -> dict:
    """The fields this widget keeps from a status line payload."""
    limits = _section(data, "rate_limits")
    return {"windows": {name: parse_window(limits.get(name)) for name in WINDOWS}, "session": parse_session(data)}


def merge_window(old: dict | None, new: dict | None, now: float) -> dict | None:
    if new is None:
        return old
    new = dict(new, seen_at=now)
    if old is None or old["resets_at"] <= now:
        return new
    if abs(new["resets_at"] - old["resets_at"]) <= SAME_WINDOW:
        return new if new["percent"] >= old["percent"] else old
    return new if new["resets_at"] > old["resets_at"] else old


def setup(ctx):
    lock = threading.Lock()
    path = Path(ctx.data_dir) / FILE
    state = {"windows": {name: None for name in WINDOWS}, "session": None, "reported_at": None}
    try:
        saved = json.loads(path.read_text())
        for name in WINDOWS:
            window = saved.get("windows", {}).get(name)
            if isinstance(window, dict) and parse_window({"used_percentage": window.get("percent"), "resets_at": window.get("resets_at")}):
                state["windows"][name] = window
        if isinstance(saved.get("session"), dict):
            state["session"] = saved["session"]
        state["reported_at"] = _number(saved.get("reported_at"))
    except (OSError, ValueError, AttributeError):
        pass

    def save():
        try:
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(state))
            temporary.replace(path)
        except OSError as exc:
            ctx.log.warning("could not save usage: %s", exc)

    def on_statusline(data):
        kept = parse(data)
        # Cut the event down to what is kept, so the page and the stream never get folders or cost.
        data.clear()
        data.update(kept)
        if kept["session"] is None and not any(kept["windows"].values()):
            return
        now = clock()
        with lock:
            for name in WINDOWS:
                state["windows"][name] = merge_window(state["windows"][name], kept["windows"][name], now)
            if kept["session"] is not None:
                state["session"] = dict(kept["session"], seen_at=now)
            state["reported_at"] = now
            save()
        ctx.emit("changed", {})

    ctx.on_event("statusline", on_statusline)

    @ctx.blueprint.get("/state")
    def get_state():
        instance = request.args.get("instance")
        if instance is not None and not ctx.has_instance(instance):
            abort(404)
        now = clock()
        with lock:
            windows = {name: None if w is None else dict(w, reset=w["resets_at"] <= now)
                       for name, w in state["windows"].items()}
            return jsonify({"windows": windows, "session": state["session"], "reported_at": state["reported_at"], "now": now})

    @ctx.blueprint.get("/setup")
    def setup_page():
        return send_from_directory(Path(__file__).parent, "setup.html", mimetype="text/html", max_age=0)

    @ctx.blueprint.get("/foreground-usage.sh")
    def reporter():
        return send_from_directory(Path(__file__).parent, "foreground-usage.sh", mimetype="text/plain", max_age=0)
