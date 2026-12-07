"""Sleep times: parsing of "sleep:", whether one is running, and the screen's sleep state.

Times are the container's local time (TZ). A time's days are the days it starts on; an end that
is not after the start is on the next day.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Iterable

# Module level so tests can replace it: local time in the container's TZ.
clock = datetime.now

SHOWS = ("black", "logo", "starfield", "visualizer")
DEFAULT_SHOW = "black"
SHOW_INFO = {  # id -> (name, description)
    "black": ("Black", "A black screen."),
    "logo": ("Logo", "The Foreground name drifting around the screen."),
    "starfield": ("Starfield", "A slowly drifting field of stars on a night sky."),
    "visualizer": ("Visualizer", "Slow MilkDrop patterns, dimmed, drifting without music."),
}
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")  # index == datetime.weekday()
ALL_DAYS = frozenset(range(len(DAYS)))
MINUTES_A_DAY = 24 * 60

_TIME = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


@dataclass(frozen=True)
class SleepTime:
    start: int  # minutes after midnight, 0..1439
    end: int
    days: frozenset  # weekdays it starts on; always non-empty


@dataclass(frozen=True)
class SleepConfig:
    show: str = DEFAULT_SHOW
    times: tuple = ()


def _minutes(value: object) -> int | None:
    """Minutes after midnight from "H:MM" / "HH:MM", or from a whole number (PyYAML reads 22:30 as 1350)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 <= value < MINUTES_A_DAY else None
    if isinstance(value, str):
        match = _TIME.match(value.strip())
        if match:
            return int(match.group(1)) * 60 + int(match.group(2))
    return None


def _days(value: object) -> frozenset | None:
    if value is None or value == []:
        return ALL_DAYS
    if not isinstance(value, list) or not all(isinstance(d, str) and d in DAYS for d in value):
        return None
    return frozenset(DAYS.index(d) for d in value)


def parse(raw: object, problems: list[str]) -> SleepConfig:
    """The "sleep:" section. Never raises: a bad part is reported and dropped."""
    if raw is None:
        return SleepConfig()
    if not isinstance(raw, dict):
        problems.append("sleep: must be a mapping")
        return SleepConfig()

    show = raw.get("show", DEFAULT_SHOW)
    if not isinstance(show, str) or show not in SHOWS:
        problems.append(f"sleep: show '{show}' is not one of {', '.join(SHOWS)}; using {DEFAULT_SHOW}")
        show = DEFAULT_SHOW

    entries = raw.get("times")
    if entries is None:
        entries = []
    if not isinstance(entries, list):
        problems.append("sleep: times must be a list")
        entries = []

    times: list[SleepTime] = []
    for index, entry in enumerate(entries):
        where = f"sleep.times[{index}]"
        entry = entry if isinstance(entry, dict) else {}
        start, end = _minutes(entry.get("start")), _minutes(entry.get("end"))
        if start is None or end is None:
            problems.append(f'{where}: start and end must be times like "22:30"')
            continue
        if start == end:
            problems.append(f"{where}: start and end are the same")
            continue
        days = _days(entry.get("days"))
        if days is None:
            problems.append(f"{where}: days must be a list of {', '.join(DAYS)}")
            continue
        times.append(SleepTime(start, end, days))
    return SleepConfig(show, tuple(times))


def _clock_text(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def to_view(config: SleepConfig) -> dict:
    """The section as the settings page shows it and as it is written back: quoted HH:MM, every day named."""
    return {
        "show": config.show,
        "times": [
            {"start": _clock_text(t.start), "end": _clock_text(t.end), "days": [d for i, d in enumerate(DAYS) if i in t.days]}
            for t in config.times
        ],
    }


def spans(times: Iterable[SleepTime], now: datetime) -> list[tuple[datetime, datetime]]:
    """(start, end) of each time running at now.

    A time runs when start <= now < end. Each is checked from today's start and yesterday's,
    each only on one of its days.
    """
    found: list[tuple[datetime, datetime]] = []
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for time in times:
        length = (time.end - time.start) % MINUTES_A_DAY
        for days_back in (0, 1):
            day = midnight - timedelta(days=days_back)
            if day.weekday() not in time.days:
                continue
            start = day + timedelta(minutes=time.start)
            end = start + timedelta(minutes=length)
            if start <= now < end:
                found.append((start, end))
    return found


def running(times: Iterable[SleepTime], now: datetime) -> tuple[datetime, datetime] | None:
    """(latest start, latest end) among the times running at now, or None when none is."""
    found = spans(times, now)
    if not found:
        return None
    return max(start for start, _ in found), max(end for _, end in found)


class SleepState:
    """Whether the screen is asleep now: a sleep time is running and it started after the last Wake.

    Wake is kept in memory only, so it lasts until another sleep time starts. on_change gets the
    new snapshot whenever it differs from the last one; on_start is called from tick() when a
    sleep time has started since the previous tick. Both are called while the lock is held, so
    notices cannot overtake each other (as in FocusArbiter); they must not call back into this
    object, and publishing to the bus or unpinning the arbiter does not.
    """

    def __init__(
        self,
        config: SleepConfig,
        on_change: Callable[[dict], None] | None = None,
        on_start: Callable[[], None] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._on_change = on_change
        self._on_start = on_start
        self._config = config
        self._woken_at: datetime | None = None
        self._checked_at = clock()   # the previous tick (or construction): only a tick moves it
        self._snapshot = self._decide(self._checked_at)

    def set_config(self, config: SleepConfig) -> None:
        """Swap the config and re-check at once. A time already running is not a start."""
        with self._lock:
            self._config = config
        self._check(may_start=False)

    def wake(self) -> None:
        with self._lock:
            self._woken_at = clock()
        self._check(may_start=False)

    def tick(self) -> None:
        self._check(may_start=True)

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._snapshot)

    def _decide(self, now: datetime) -> dict:
        # Asleep for the times that started after the last Wake; they alone say when it ends.
        since_wake = [(start, end) for start, end in spans(self._config.times, now)
                      if self._woken_at is None or start > self._woken_at]
        asleep = bool(since_wake)
        until = max(end for _, end in since_wake).strftime("%H:%M") if asleep else None
        return {"asleep": asleep, "show": self._config.show, "until": until}

    def _check(self, may_start: bool) -> None:
        with self._lock:
            now = clock()
            started = False
            if may_start:
                span = running(self._config.times, now)
                started = span is not None and span[0] > self._checked_at
                self._checked_at = now
            snapshot = self._decide(now)
            changed = snapshot != self._snapshot
            self._snapshot = snapshot
            if started and self._on_start:
                self._on_start()
            if changed and self._on_change:
                self._on_change(dict(snapshot))
