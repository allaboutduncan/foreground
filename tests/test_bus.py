import threading
import time

from foreground.bus import EventBus, Message


def test_every_subscriber_receives_each_message():
    bus = EventBus()
    a, b = bus.subscribe(), bus.subscribe()
    bus.publish("clock", "tick", {"n": 1})
    assert a.get(0.1) == b.get(0.1) == Message("clock", "tick", {"n": 1})


def test_get_returns_none_on_timeout():
    assert EventBus().subscribe().get(0.01) is None


def test_stalled_subscriber_never_blocks_and_keeps_only_newest():
    bus = EventBus(max_queue=100)
    sub = bus.subscribe()
    started = time.monotonic()
    for n in range(150):
        bus.publish("t", "e", {"n": n})
    assert time.monotonic() - started < 1.0
    assert sub.get(0.1).data == {"n": 50}  # oldest 50 were dropped


def test_close_removes_subscriber():
    bus = EventBus()
    sub = bus.subscribe()
    sub.close()
    assert bus.subscriber_count == 0
    bus.publish("t", "e", {})  # no error with nobody listening


def test_get_wakes_when_a_message_arrives_from_another_thread():
    bus = EventBus()
    sub = bus.subscribe()
    threading.Timer(0.05, lambda: bus.publish("t", "e", {"late": True})).start()
    assert sub.get(2.0).data == {"late": True}
