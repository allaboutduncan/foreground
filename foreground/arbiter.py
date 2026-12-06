"""Decides which widget instance holds the screen. Pure logic, no Flask."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable


@dataclass
class _Claim:
    instance_id: str
    priority: int
    claimed_at: float
    order: int
    expires_at: float | None
    suppressed: bool = False


class FocusArbiter:
    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        on_change: Callable[[dict], None] | None = None,
    ):
        self._clock = clock
        self._on_change = on_change
        self._lock = threading.RLock()
        self._claims: dict[str, _Claim] = {}
        self._pinned: str | None = None
        self._order = 0

    # -- mutations ---------------------------------------------------------

    def claim(self, instance_id: str, priority: int, ttl: float | None = None, renew: bool = False) -> None:
        """Ask for the screen. On an active claim this refreshes priority and expiry.

        With renew, a claim that was dismissed counts as a new one: the dismiss is lifted and it is
        the most recent claim again (a second ring of the doorbell after the first was dismissed).
        """

        def apply() -> None:
            now = self._clock()
            expires_at = None if ttl is None else now + ttl
            existing = self._claims.get(instance_id)
            if existing is not None:
                existing.priority = priority
                existing.expires_at = expires_at
                if renew and existing.suppressed:
                    self._order += 1
                    existing.suppressed, existing.claimed_at, existing.order = False, now, self._order
                return
            self._order += 1
            self._claims[instance_id] = _Claim(instance_id, priority, now, self._order, expires_at)

        self._mutate(apply)

    def release(self, instance_id: str) -> None:
        self._mutate(lambda: self._claims.pop(instance_id, None))

    def pin(self, instance_id: str) -> None:
        def apply() -> None:
            self._pinned = instance_id

        self._mutate(apply)

    def unpin(self) -> None:
        """Clear the pin only. Unlike dismiss(), no claim is removed or suppressed."""

        def apply() -> None:
            self._pinned = None

        self._mutate(apply)

    def dismiss(self) -> None:
        """With a pin, remove the pin only. Otherwise suppress the holder's claim."""

        def apply() -> None:
            if self._pinned is not None:
                self._pinned = None
                return
            holder = self._holder_unlocked()
            if holder is not None:
                self._claims[holder].suppressed = True

        self._mutate(apply)

    def tick(self) -> None:
        """Drop claims past their time limit."""

        def apply() -> None:
            now = self._clock()
            for instance_id in [c.instance_id for c in self._claims.values() if c.expires_at is not None and c.expires_at <= now]:
                del self._claims[instance_id]

        self._mutate(apply)

    # -- queries -----------------------------------------------------------

    def holder(self) -> str | None:
        with self._lock:
            return self._holder_unlocked()

    def snapshot(self) -> dict:
        with self._lock:
            return self._snapshot_unlocked()

    # -- internals ---------------------------------------------------------

    def _holder_unlocked(self) -> str | None:
        if self._pinned is not None:
            return self._pinned
        active = [c for c in self._claims.values() if not c.suppressed]
        if not active:
            return None
        return max(active, key=lambda c: (c.priority, c.claimed_at, c.order)).instance_id

    def _snapshot_unlocked(self) -> dict:
        claims = sorted(self._claims.values(), key=lambda c: c.order)
        return {
            "holder": self._holder_unlocked(),
            "pinned": self._pinned,
            "claims": [
                {"instance_id": c.instance_id, "priority": c.priority, "suppressed": c.suppressed}
                for c in claims
            ],
        }

    def _mutate(self, apply: Callable[[], object]) -> None:
        with self._lock:
            before = self._holder_unlocked()
            apply()
            changed = self._holder_unlocked() != before
            if changed and self._on_change:
                # Called while still holding the lock, so notices cannot overtake each other.
                # The callback must not block; publishing to the event bus never does.
                self._on_change(self._snapshot_unlocked())
