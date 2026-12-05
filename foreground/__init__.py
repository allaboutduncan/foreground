"""Foreground: a grid of widget cards where any widget can take the full screen."""
from __future__ import annotations

import logging
import os
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Mapping

from flask import Flask

__version__ = "0.1.0"

PACKAGE_DIR = Path(__file__).parent
MAX_EVENT_BYTES = 64 * 1024


def create_app(
    config_dir: Path | None = None,
    widget_dirs: list[Path] | None = None,
    data_dir: Path | None = None,
    env: Mapping[str, str] = os.environ,
    start_scheduler: bool = True,
) -> Flask:
    from .arbiter import FocusArbiter
    from .bus import EventBus
    from .registry import Registry
    from .pi import TICK_SECONDS as FAN_TICK_SECONDS, Fan
    from .routes import api, pages, pi, roku, yamaha
    from .scheduler import Scheduler
    from .sleep import SleepState

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("apscheduler").setLevel(logging.WARNING)  # it logs every job run at INFO

    config_dir = Path(config_dir or env.get("FOREGROUND_CONFIG_DIR", "/app/config"))
    data_dir = Path(data_dir or env.get("FOREGROUND_DATA_DIR", "/app/data"))
    if widget_dirs is None:
        widget_dirs = [PACKAGE_DIR / "widgets", Path(env.get("FOREGROUND_WIDGETS_DIR", "/app/widgets"))]

    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_EVENT_BYTES

    bus = EventBus()
    arbiter = FocusArbiter(on_change=lambda snapshot: bus.publish("core", "focus", snapshot))
    scheduler = Scheduler()
    registry = Registry(
        widget_dirs=widget_dirs,
        config_path=config_dir / "foreground.yaml",
        data_dir=data_dir,
        bus=bus,
        arbiter=arbiter,
        scheduler=scheduler,
        env=env,
    )
    registry.load()
    scheduler.every(1, arbiter.tick)
    # When a sleep time starts, a Show pin left over from before is dropped; claims are left alone.
    sleep = SleepState(
        registry.config.sleep,
        on_change=lambda snapshot: bus.publish("core", "sleep", snapshot),
        on_start=arbiter.unpin,
    )
    scheduler.every(1, sleep.tick)
    # The Raspberry Pi's temperature, and its fan when a pin is set on the settings page.
    fan = Fan(registry.config.fan, on_change=lambda snapshot: bus.publish("core", "fan", snapshot))
    fan.tick()
    scheduler.every(FAN_TICK_SECONDS, fan.tick)

    app.extensions["foreground"] = SimpleNamespace(
        registry=registry,
        bus=bus,
        arbiter=arbiter,
        sleep=sleep,
        fan=fan,
        scheduler=scheduler,
        config_dir=config_dir,
        event_token=env.get("EVENT_TOKEN") or None,
        boot_id=uuid.uuid4().hex,
    )

    app.register_blueprint(api.bp)
    app.register_blueprint(pages.bp)
    app.register_blueprint(yamaha.bp)
    app.register_blueprint(roku.bp)
    app.register_blueprint(pi.bp)
    for blueprint in list(registry.blueprints):
        try:
            app.register_blueprint(blueprint)
        except Exception as exc:  # e.g. two routes with the same function name: fail this widget only
            widget_id = blueprint.url_prefix.rsplit("/", 1)[-1]
            logging.getLogger("foreground").exception("widget %s routes could not be registered", widget_id)
            registry.mark_failed(widget_id, f"backend routes: {type(exc).__name__}: {exc}")

    registry.app = app
    if start_scheduler:
        scheduler.start()
    return app
