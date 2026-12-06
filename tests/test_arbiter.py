import threading

import pytest

from foreground.arbiter import FocusArbiter


@pytest.fixture
def arb():
    now = [0.0]
    a = FocusArbiter(clock=lambda: now[0])
    a.now = now
    return a


def test_no_claims_means_grid(arb):
    assert arb.holder() is None


def test_higher_priority_takes_over_and_lower_returns(arb):
    arb.claim("now-playing", 50)
    arb.claim("status", 80)
    assert arb.holder() == "status"
    arb.release("status")
    assert arb.holder() == "now-playing"


def test_lower_priority_claim_waits(arb):
    arb.claim("status", 80)
    arb.claim("now-playing", 50)
    assert arb.holder() == "status"


def test_tie_goes_to_most_recent_claim(arb):
    arb.claim("a", 10)
    arb.now[0] = 1
    arb.claim("b", 10)
    assert arb.holder() == "b"


def test_claim_expires_after_ttl(arb):
    arb.claim("now-playing", 50, ttl=300)
    arb.now[0] = 299
    arb.tick()
    assert arb.holder() == "now-playing"
    arb.now[0] = 301
    arb.tick()
    assert arb.holder() is None


def test_refresh_extends_ttl_without_changing_tie_order(arb):
    arb.claim("a", 10, ttl=300)
    arb.now[0] = 1
    arb.claim("b", 10, ttl=300)
    arb.now[0] = 200
    arb.claim("a", 10, ttl=300)  # refresh a
    assert arb.holder() == "b"  # b is still the more recent claim
    arb.now[0] = 400
    arb.tick()
    assert arb.holder() == "a"  # b expired at 301, a lives to 500


def test_dismiss_suppresses_until_claim_ends_and_restarts(arb):
    arb.claim("now-playing", 50, ttl=300)
    arb.dismiss()
    assert arb.holder() is None
    arb.now[0] = 30
    arb.claim("now-playing", 50, ttl=300)  # record still playing
    assert arb.holder() is None
    arb.now[0] = 400
    arb.tick()  # 5 minutes of silence
    arb.claim("now-playing", 50, ttl=300)  # needle drops again
    assert arb.holder() == "now-playing"


def test_dismiss_reveals_next_claim(arb):
    arb.claim("now-playing", 50)
    arb.claim("status", 80)
    arb.dismiss()
    assert arb.holder() == "now-playing"


def test_dismiss_with_nothing_held_is_a_no_op(arb):
    arb.dismiss()
    assert arb.holder() is None


def test_pin_beats_every_priority_and_dismiss_only_unpins(arb):
    arb.claim("status", 80)
    arb.pin("clock")
    assert arb.holder() == "clock"
    arb.dismiss()
    assert arb.holder() == "status"


def test_release_of_unknown_instance_is_a_no_op(arb):
    arb.release("nope")
    assert arb.holder() is None


def test_snapshot_shape(arb):
    arb.claim("now-playing", 50)
    assert arb.snapshot() == {
        "holder": "now-playing",
        "pinned": None,
        "claims": [{"instance_id": "now-playing", "priority": 50, "suppressed": False}],
    }


def test_on_change_fires_only_when_holder_changes():
    seen = []
    a = FocusArbiter(clock=lambda: 0.0, on_change=seen.append)
    a.claim("x", 1)
    a.claim("x", 1)
    a.claim("y", 0)
    a.release("x")
    assert [s["holder"] for s in seen] == ["x", "y"]


def test_on_change_fires_when_a_claim_expires():
    now = [0.0]
    seen = []
    a = FocusArbiter(clock=lambda: now[0], on_change=seen.append)
    a.claim("x", 1, ttl=10)
    now[0] = 11
    a.tick()
    assert [s["holder"] for s in seen] == ["x", None]


def test_concurrent_claims_do_not_corrupt_state(arb):
    def worker(n):
        for i in range(200):
            arb.claim(f"w{n}", n)
            arb.release(f"w{n}")

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert arb.holder() is None and arb.snapshot()["claims"] == []


def test_focus_changes_are_delivered_in_the_order_they_happened():
    import time

    seen = []
    arbiter = None

    def on_change(snapshot):
        if not seen and snapshot["holder"] == "x":
            # While this first notice is still being delivered, another thread changes focus.
            threading.Thread(target=lambda: arbiter.release("x")).start()
            time.sleep(0.1)
        seen.append(snapshot["holder"])

    arbiter = FocusArbiter(on_change=on_change)
    arbiter.claim("x", 1)
    time.sleep(0.3)
    assert seen == ["x", None]


def test_unpin_drops_the_pin_and_leaves_claims_alone():
    changes = []
    arbiter = FocusArbiter(on_change=changes.append)
    arbiter.claim("a", 10)
    arbiter.pin("b")
    arbiter.unpin()
    snapshot = arbiter.snapshot()
    assert snapshot["pinned"] is None and snapshot["holder"] == "a"     # a's claim is not suppressed
    assert changes[-1]["holder"] == "a"


def test_unpin_without_a_pin_changes_nothing():
    arbiter = FocusArbiter()
    arbiter.claim("a", 10)
    arbiter.unpin()
    assert arbiter.holder() == "a"


def test_a_renewed_claim_lifts_a_dismiss_and_counts_as_new(arb):
    arb.claim("cameras", 70, ttl=30)
    arb.dismiss()
    assert arb.holder() is None
    arb.claim("cameras", 70, ttl=30)  # a plain refresh keeps the dismiss
    assert arb.holder() is None
    arb.now[0] = 5
    arb.claim("now-playing", 50)
    arb.claim("cameras", 70, ttl=30, renew=True)
    assert arb.holder() == "cameras"
    arb.dismiss()
    assert arb.holder() == "now-playing"


def test_renewing_a_claim_that_holds_the_screen_tells_nobody(arb):
    told = []
    arb._on_change = told.append
    arb.claim("cameras", 70, ttl=30)
    arb.claim("cameras", 70, ttl=30, renew=True)
    assert len(told) == 1 and arb.holder() == "cameras"
