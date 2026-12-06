"""The object handed to a widget backend's setup(ctx)."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from flask import Blueprint

from . import connections

if TYPE_CHECKING:
    from .registry import Registry


class WidgetContext:
    def __init__(self, registry: "Registry", widget_id: str):
        self._registry = registry
        self.widget_id = widget_id
        self.log = logging.getLogger(f"foreground.widget.{widget_id}")
        self.blueprint = Blueprint(
            f"widget_{widget_id.replace('-', '_')}",
            f"foreground_widget_{widget_id.replace('-', '_')}",
            url_prefix=f"/api/widgets/{widget_id}",
        )

    @property
    def data_dir(self) -> Path:
        """This widget's private folder, created on first access."""
        path = self._registry.data_dir / self.widget_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def instances(self) -> list[str]:
        """Instance ids of this widget."""
        return [i.instance_id for i in self._registry.instances.values() if i.widget_id == self.widget_id]

    def settings(self, instance_id: str | None = None) -> dict:
        """Merged settings for an instance (the primary one by default). {} if unknown."""
        instance_id = instance_id or self._registry.primary_instance(self.widget_id)
        instance = self._registry.instances.get(instance_id)
        if instance is None or instance.widget_id != self.widget_id:
            return {}
        return dict(instance.settings)

    def connection(self, name: str):
        """A client for a connection set up on the settings page ("home_assistant"), or None when it is not set up."""
        return connections.build(name, self._registry.config.connections.get(name))

    def has_instance(self, instance_id: str) -> bool:
        instance = self._registry.instances.get(instance_id)
        return instance is not None and instance.widget_id == self.widget_id

    def on_event(self, event: str, handler: Callable[[dict], None]) -> None:
        """Run handler(data) when this event is posted to the widget through the event API."""
        self._registry.add_handler(self.widget_id, event, handler)

    def listen(self, widget_id: str, event: str, handler: Callable[[dict], None]) -> None:
        """Run handler(data) when this event is posted to another widget, after that widget's own handlers."""
        self._registry.add_listener(self.widget_id, widget_id, event, handler)

    def read(self, widget_id: str, path: str, instance_id: str | None = None):
        """The JSON answer of another widget's GET route, in process, or None for an error status or no such route."""
        app = self._registry.app
        if app is None:
            return None
        query = {"instance": instance_id} if instance_id else None
        try:
            with app.test_client() as client:  # no network and no server thread: the route runs right here
                response = client.get(f"/api/widgets/{widget_id}/{path.lstrip('/')}", query_string=query)
            if response.status_code != 200:
                return None
            return response.get_json(silent=True)
        except Exception:  # a route that raises is that widget's problem, not the reader's
            self.log.debug("reading %s/%s failed", widget_id, path, exc_info=True)
            return None

    def emit(self, event: str, data: dict) -> None:
        """Send an event to this widget's frontends. Runs no handlers and no triggers."""
        self._registry.bus.publish(self.widget_id, event, data)

    def claim(self, ttl: float | None = None, instance_id: str | None = None, renew: bool = False) -> None:
        """Ask for the screen. ttl defaults to the manifest's release_after. renew lifts a Dismiss."""
        self._registry.claim(self.widget_id, ttl=ttl, instance_id=instance_id, renew=renew)

    def release(self, instance_id: str | None = None) -> None:
        instance_id = instance_id or self._registry.primary_instance(self.widget_id)
        self._registry.arbiter.release(instance_id)

    def every(self, seconds: float, fn: Callable[[], None]) -> None:
        """Run fn repeatedly on a background thread."""
        self._registry.scheduler.every(seconds, fn)
