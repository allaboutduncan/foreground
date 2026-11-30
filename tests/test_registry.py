import time

import pytest

from foreground.bus import Message
from foreground.scheduler import Scheduler


def test_good_widget_loads_ok(reg):
    assert reg.instances["good-backend"].status == "ok"


def test_bad_manifest_fails_alone(reg):
    assert reg.instances["bad-manifest"].status == "failed"
    assert reg.instances["good-backend"].status == "ok"


def test_backend_raising_in_setup_fails_alone(reg):
    i = reg.instances["bad-backend"]
    assert i.status == "failed" and "RuntimeError" in i.error
    assert reg.instances["good-backend"].status == "ok"


def test_failed_backend_contributes_no_blueprint(reg):
    assert [b.url_prefix for b in reg.blueprints] == ["/api/widgets/good-backend"]


def test_later_widget_dir_overrides_earlier(make_registry, tmp_widget):
    reg = make_registry(extra_dir_with=tmp_widget("good-backend", "id: good-backend\nname: Mine\n"))
    assert reg.instances["good-backend"].name == "Mine"


def test_unplaced_widget_has_default_instance(reg):
    i = reg.instances["good-backend"]
    assert (i.placed, i.instance_id, reg.primary_instance("good-backend")) == (False, "good-backend", "good-backend")


def test_placed_widget_instances_carry_position_and_settings(make_registry, write_config):
    text = "widgets:\n  - {id: good-backend, col: 2, row: 3, settings: {greeting: hi}}\n  - {id: good-backend, col: 1, row: 1}\n"
    reg = make_registry(config=write_config(text))
    first, second = reg.instances["good-backend"], reg.instances["good-backend-2"]
    assert (first.placed, first.col, first.row, first.settings) == (True, 2, 3, {"greeting": "hi"})
    assert second.settings == {"greeting": "hello"}
    assert reg.primary_instance("good-backend") == "good-backend"


def test_dispatch_runs_handler_then_publishes_then_claims(reg, bus, arbiter):
    sub = bus.subscribe()
    reg.dispatch_event("good-backend", "ping", {"n": 1})
    assert sub.get(0.1) == Message("good-backend", "ping", {"n": 1})
    assert (reg.data_dir / "good-backend" / "seen.txt").read_text() == "1"  # handler ran
    assert arbiter.holder() == "good-backend"  # trigger claimed
    assert arbiter.snapshot()["claims"][0]["priority"] == 5


def test_handler_exception_does_not_stop_publish(reg, bus):
    sub = bus.subscribe()
    reg.dispatch_event("good-backend", "boom", {})
    assert sub.get(0.1).event == "boom"


def test_event_without_a_trigger_does_not_claim(reg, arbiter):
    reg.dispatch_event("good-backend", "other", {})
    assert arbiter.holder() is None


def test_schedule_trigger_registers_cron_and_claims_with_hold(reg, fake_scheduler, arbiter):
    expr, fn = fake_scheduler.crons[0]
    assert expr == "0 9 * * *"
    fn()
    assert arbiter.holder() == "scheduled"


def test_config_priority_overrides_manifest(make_registry, write_config):
    reg = make_registry(config=write_config("widgets:\n  - {id: good-backend, col: 1, row: 1, priority: 7}\n"))
    assert reg.instances["good-backend"].priority == 7


def test_placing_a_failed_widget_is_reported(make_registry, write_config):
    reg = make_registry(config=write_config("widgets:\n  - {id: bad-backend, col: 1, row: 1}\n"))
    assert reg.instances["bad-backend"].status == "failed" and reg.instances["bad-backend"].placed is False
    assert any("bad-backend" in p for p in reg.config.problems)


def test_scheduler_runs_every_and_survives_a_failing_job():
    calls = []
    s = Scheduler()
    s.every(0.05, lambda: 1 / 0)
    s.every(0.05, lambda: calls.append(1))
    s.start()
    try:
        time.sleep(0.4)
    finally:
        s.shutdown()
    assert len(calls) >= 2


def test_scheduler_rejects_a_bad_cron_expression():
    with pytest.raises(ValueError):
        Scheduler().cron("not a cron", lambda: None)
