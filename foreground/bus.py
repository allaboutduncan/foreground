"""In-process publish/subscribe. Publishing never blocks; slow readers lose old messages."""
from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class Message:
    topic: str
    event: str
    data: dict


class Subscription:
    def __init__(self, bus: "EventBus", max_queue: int):
        self._bus = bus
        self._queue: deque[Message] = deque(maxlen=max_queue)
        self._condition = threading.Condition()

    def _put(self, message: Message) -> None:
        with self._condition:
            self._queue.append(message)  # a full deque drops its oldest item
            self._condition.notify()

    def get(self, timeout: float) -> Message | None:
        """Return the next message, or None if none arrives within timeout seconds."""
        with self._condition:
            if not self._queue:
                self._condition.wait(timeout)
            return self._queue.popleft() if self._queue else None

    def close(self) -> None:
        self._bus._remove(self)


class EventBus:
    def __init__(self, max_queue: int = 100):
        self._max_queue = max_queue
        self._lock = threading.Lock()
        self._subscriptions: list[Subscription] = []

    def publish(self, topic: str, event: str, data: dict) -> None:
        message = Message(topic, event, data)
        with self._lock:
            targets = list(self._subscriptions)
        for subscription in targets:
            subscription._put(message)

    def subscribe(self) -> Subscription:
        subscription = Subscription(self, self._max_queue)
        with self._lock:
            self._subscriptions.append(subscription)
        return subscription

    def _remove(self, subscription: Subscription) -> None:
        with self._lock:
            if subscription in self._subscriptions:
                self._subscriptions.remove(subscription)

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscriptions)
