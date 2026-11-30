"""Thin wrapper over APScheduler: interval jobs and cron jobs that never die on an error."""
from __future__ import annotations

import logging
from typing import Callable

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

log = logging.getLogger("foreground.scheduler")


def _guard(fn: Callable[[], None]) -> Callable[[], None]:
    def run() -> None:
        try:
            fn()
        except Exception:  # a failing job must not stop the scheduler or other jobs
            log.exception("scheduled job failed")

    return run


class Scheduler:
    def __init__(self) -> None:
        self._scheduler = BackgroundScheduler(daemon=True)

    def every(self, seconds: float, fn: Callable[[], None]) -> None:
        self._scheduler.add_job(_guard(fn), "interval", seconds=seconds, max_instances=1, coalesce=True)

    def cron(self, expr: str, fn: Callable[[], None]) -> None:
        """Register a 5-field cron expression. Raises ValueError if it is malformed."""
        trigger = CronTrigger.from_crontab(expr)
        self._scheduler.add_job(_guard(fn), trigger, max_instances=1, coalesce=True)

    def start(self) -> None:
        if not self._scheduler.running:
            self._scheduler.start()

    def shutdown(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)
