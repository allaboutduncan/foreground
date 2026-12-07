from datetime import datetime

import pytest

from foreground import sleep
from foreground.sleep import SleepConfig, SleepTime

ALL = frozenset(range(7))


def at(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M")   # 2026-12-04 is a Friday


def test_no_section_never_sleeps():
    problems = []
    assert sleep.parse(None, problems) == SleepConfig("black", ()) and problems == []


def test_parses_times_days_and_show():
    problems = []
    config = sleep.parse({"show": "starfield", "times": [
        {"start": "22:30", "end": "07:00", "days": ["mon", "fri"]},
        {"start": "7:05", "end": "08:00"},
    ]}, problems)
    assert problems == []
    assert config == SleepConfig("starfield", (SleepTime(1350, 420, frozenset({0, 4})), SleepTime(425, 480, ALL)))


def test_unquoted_yaml_time_is_minutes():   # PyYAML reads 22:30 as 1350
    assert sleep.parse({"times": [{"start": 1350, "end": "07:00"}]}, []).times == (SleepTime(1350, 420, ALL),)


@pytest.mark.parametrize("raw, fragment", [
    ([1], "sleep: must be a mapping"),
    ("night", "sleep: must be a mapping"),
    ({"show": "disco"}, "show 'disco' is not one of black, logo, starfield, visualizer; using black"),
    ({"times": "22:30"}, "sleep: times must be a list"),
    ({"times": [{"start": "25:00", "end": "07:00"}]}, "sleep.times[0]: start and end must be times"),
    ({"times": [{"start": 1500, "end": "07:00"}]}, "sleep.times[0]: start and end must be times"),
    ({"times": [{"start": True, "end": "07:00"}]}, "sleep.times[0]: start and end must be times"),
    ({"times": ["22:30"]}, "sleep.times[0]: start and end must be times"),
    ({"times": [{"start": "22:00", "end": "22:00"}]}, "sleep.times[0]: start and end are the same"),
    ({"times": [{"start": "22:00", "end": "07:00", "days": "mon"}]}, "sleep.times[0]: days must be a list"),
    ({"times": [{"start": "22:00", "end": "07:00", "days": ["Mon"]}]}, "sleep.times[0]: days must be a list"),
])
def test_bad_parts_are_reported_and_dropped(raw, fragment):
    problems = []
    config = sleep.parse(raw, problems)
    assert any(fragment in p for p in problems) and config.times == () and config.show == "black"


def test_a_bad_time_does_not_drop_a_good_one():
    config = sleep.parse({"times": [{"start": "x", "end": "y"}, {"start": "13:00", "end": "14:00"}]}, [])
    assert config.times == (SleepTime(780, 840, ALL),)


def test_to_view_round_trips():
    raw = {"show": "logo", "times": [{"start": "22:30", "end": "07:00", "days": ["mon", "fri"]}]}
    assert sleep.to_view(sleep.parse(raw, [])) == raw
    assert sleep.to_view(sleep.parse({"times": [{"start": 1350, "end": "07:00"}]}, []))["times"][0] == {
        "start": "22:30", "end": "07:00", "days": list(sleep.DAYS)}


NIGHT = SleepTime(1350, 420, frozenset({4}))   # Friday 22:30 to Saturday 07:00


@pytest.mark.parametrize("now, expected", [
    ("2026-12-04 22:29", None),
    ("2026-12-04 22:30", (at("2026-12-04 22:30"), at("2026-12-05 07:00"))),
    ("2026-12-05 06:59", (at("2026-12-04 22:30"), at("2026-12-05 07:00"))),
    ("2026-12-05 07:00", None),
    ("2026-12-05 23:00", None),          # Saturday is not one of its days
    ("2026-12-04 03:00", None),          # Friday morning belongs to Thursday's start
])
def test_running_across_midnight_by_start_day(now, expected):
    assert sleep.running([NIGHT], at(now)) == expected


def test_running_reports_latest_start_and_latest_end():
    times = [SleepTime(1320, 1380, ALL), SleepTime(1350, 420, ALL), SleepTime(780, 840, ALL)]   # 22:00-23:00, 22:30-07:00, 13:00-14:00
    assert sleep.running(times, at("2026-12-04 22:45")) == (at("2026-12-04 22:30"), at("2026-12-05 07:00"))
    assert sleep.running(times, at("2026-12-04 22:15")) == (at("2026-12-04 22:00"), at("2026-12-04 23:00"))


def test_back_to_back_times_run_without_a_gap():
    times = [SleepTime(1320, 1380, ALL), SleepTime(1380, 420, ALL)]   # 22:00-23:00, then 23:00-07:00
    assert sleep.running(times, at("2026-12-04 23:00")) == (at("2026-12-04 23:00"), at("2026-12-05 07:00"))


@pytest.fixture
def now(monkeypatch):
    box = {"t": at("2026-12-04 22:00")}
    monkeypatch.setattr(sleep, "clock", lambda: box["t"])
    return box


NIGHTLY = SleepConfig("logo", (SleepTime(1350, 420, ALL),))            # 22:30 to 07:00


def make(config=NIGHTLY):
    seen, starts = [], []
    return sleep.SleepState(config, on_change=seen.append, on_start=lambda: starts.append(1)), seen, starts


def test_sleeps_at_the_start_and_wakes_at_the_end(now):
    state, seen, starts = make()
    assert state.snapshot() == {"asleep": False, "show": "logo", "until": None} and seen == []
    now["t"] = at("2026-12-04 22:30")
    state.tick()
    assert state.snapshot() == {"asleep": True, "show": "logo", "until": "07:00"}
    assert seen == [state.snapshot()] and starts == [1]
    state.tick()
    assert len(seen) == 1 and starts == [1]            # nothing new: nothing published
    now["t"] = at("2026-12-05 07:00")
    state.tick()
    assert state.snapshot()["asleep"] is False and len(seen) == 2


def test_wake_lasts_until_another_sleep_time_starts(now):
    config = SleepConfig("black", (SleepTime(1320, 1380, ALL), SleepTime(1350, 420, ALL)))   # 22:00-23:00 and 22:30-07:00
    state, seen, starts = make(config)
    now["t"] = at("2026-12-04 22:10")
    state.tick()
    state.wake()
    assert state.snapshot()["asleep"] is False
    now["t"] = at("2026-12-04 22:29")
    state.tick()
    assert state.snapshot()["asleep"] is False
    now["t"] = at("2026-12-04 22:30")
    state.tick()
    assert state.snapshot() == {"asleep": True, "show": "black", "until": "07:00"}


def test_wake_while_awake_does_not_stop_the_next_sleep(now):   # Review Focus 5
    state, seen, starts = make()
    state.wake()
    now["t"] = at("2026-12-04 22:31")
    state.tick()
    assert state.snapshot()["asleep"] is True


def test_starting_inside_a_sleep_time_is_asleep_but_is_not_a_start(now):
    now["t"] = at("2026-12-04 23:00")
    state, seen, starts = make()
    assert state.snapshot()["asleep"] is True
    state.tick()
    assert starts == []


def test_a_new_config_applies_at_once_and_is_not_a_start(now):
    state, seen, starts = make(SleepConfig())
    state.set_config(SleepConfig("starfield", (SleepTime(1200, 1380, ALL),)))   # 20:00-23:00, already running at 22:00
    assert state.snapshot() == {"asleep": True, "show": "starfield", "until": "23:00"}
    assert seen[-1] == state.snapshot()
    state.tick()
    assert starts == []


def test_on_start_fires_even_when_woken_or_already_asleep(now):
    config = SleepConfig("black", (SleepTime(1325, 420, ALL), SleepTime(1350, 420, ALL)))   # 22:05 and 22:30, both to 07:00
    state, seen, starts = make(config)
    now["t"] = at("2026-12-04 22:05")
    state.tick()
    assert starts == [1]
    state.wake()
    now["t"] = at("2026-12-04 22:35")
    state.tick()
    assert starts == [1, 1] and state.snapshot()["asleep"] is True


def test_notices_arrive_in_the_order_they_were_decided(now):
    # A tick decides "asleep" and, while its notice is being delivered, a Wake on another thread
    # decides "awake". The notices must not overtake each other: the last one is the state now.
    import threading

    received, others = [], []

    def on_change(snapshot):
        if not others:
            other = threading.Thread(target=state.wake)
            others.append(other)
            other.start()
            other.join(0.3)   # the Wake may run now, or wait for this notice: either way it cannot hang
        received.append(snapshot)

    state = sleep.SleepState(NIGHTLY, on_change=on_change)
    now["t"] = at("2026-12-04 22:30")
    state.tick()
    others[0].join(5)
    assert not others[0].is_alive()
    assert [s["asleep"] for s in received] == [True, False]
    assert received[-1] == state.snapshot()


def test_until_after_a_wake_is_the_end_of_what_started_since(now):
    config = SleepConfig("black", (SleepTime(1320, 420, ALL), SleepTime(1350, 1380, ALL)))   # 22:00-07:00 and 22:30-23:00
    state, seen, starts = make(config)
    now["t"] = at("2026-12-04 22:10")
    state.tick()
    state.wake()
    now["t"] = at("2026-12-04 22:30")
    state.tick()
    assert state.snapshot() == {"asleep": True, "show": "black", "until": "23:00"}
    now["t"] = at("2026-12-04 23:00")
    state.tick()
    assert state.snapshot()["asleep"] is False


def test_a_start_just_before_a_wake_still_counts_as_a_start(now):
    from datetime import datetime

    now["t"] = datetime(2026, 12, 4, 22, 29, 59)
    state, seen, starts = make()
    now["t"] = datetime(2026, 12, 4, 22, 30, 0, 200000)
    state.wake()
    now["t"] = datetime(2026, 12, 4, 22, 30, 1)
    state.tick()
    assert starts == [1]
