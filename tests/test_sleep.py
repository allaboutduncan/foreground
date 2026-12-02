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
    ({"show": "disco"}, "show 'disco' is not one of black, logo, starfield; using black"),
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
