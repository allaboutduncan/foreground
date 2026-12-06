"""Discover widget folders, load their backends and build the instances the pages draw."""
from __future__ import annotations

import dataclasses
import importlib.util
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

from .arbiter import FocusArbiter
from .bus import EventBus
from .config import Config, load_config, resolve_settings
from .context import WidgetContext
from .manifest import Manifest, ManifestError, load_manifest

log = logging.getLogger("foreground.registry")


@dataclass
class Instance:
    instance_id: str
    widget_id: str
    name: str
    placed: bool
    col: int | None
    row: int | None
    width: int | None
    height: int | None
    priority: int
    settings: dict
    status: str  # "ok" | "failed"
    error: str | None


class Registry:
    def __init__(
        self,
        widget_dirs: list[Path],
        config_path: Path,
        data_dir: Path,
        bus: EventBus,
        arbiter: FocusArbiter,
        scheduler,
        env: Mapping[str, str] = os.environ,
    ):
        self.widget_dirs = [Path(d) for d in widget_dirs]
        self.config_path = Path(config_path)
        self.data_dir = Path(data_dir)
        self.bus = bus
        self.arbiter = arbiter
        self.scheduler = scheduler
        self.env = env
        self.manifests: dict[str, Manifest] = {}
        self.instances: dict[str, Instance] = {}
        self.config: Config = Config(4, 3, "dusk", (), ())
        self.blueprints: list = []
        self.app = None  # the Flask app, once create_app() has made it; ctx.read() goes through it
        self._handlers: dict[str, dict[str, list[Callable[[dict], None]]]] = {}
        # (widget listened to, event) -> [(listening widget, handler)]
        self._listeners: dict[tuple[str, str], list[tuple[str, Callable[[dict], None]]]] = {}

    # -- loading -----------------------------------------------------------

    def load(self) -> None:
        folders: dict[str, Path] = {}
        for directory in self.widget_dirs:
            if not directory.is_dir():
                continue
            for folder in sorted(p for p in directory.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))):
                folders[folder.name] = folder  # a later directory replaces an earlier one

        failures: dict[str, str] = {}
        for name, folder in folders.items():
            try:
                self.manifests[name] = load_manifest(folder)
            except Exception as exc:  # ManifestError, or anything unexpected: this widget only
                failures[name] = str(exc) if isinstance(exc, ManifestError) else f"{type(exc).__name__}: {exc}"
                log.error("widget %s failed to load: %s", name, exc)

        self.config = load_config(self.config_path, self.manifests, self.env)
        problems = list(self.config.problems)

        self.instances.update(self._build_instances(self.config))

        for widget_id in list(self.manifests):
            manifest = self.manifests[widget_id]
            ctx = WidgetContext(self, widget_id)
            try:
                if manifest.has_backend:
                    self._load_backend(manifest, ctx)
                self._register_schedules(manifest)
            except Exception as exc:  # one broken widget must not stop the others
                error = f"backend: {type(exc).__name__}: {exc}"
                log.exception("widget %s backend failed to load", widget_id)
                failures[widget_id] = error
                problems.extend(self._drop_widget(widget_id))
                continue
            if manifest.has_backend:
                self.blueprints.append(ctx.blueprint)

        for name, error in failures.items():
            self.instances[name] = Instance(name, name, name, False, None, None, None, None, 0, {}, "failed", error)

        ok_instances = {i.instance_id for i in self.instances.values() if i.status == "ok"}
        self.config = dataclasses.replace(
            self.config,
            placements=tuple(p for p in self.config.placements if p.instance_id in ok_instances),
            problems=tuple(problems),
        )

    def _build_instances(self, config: Config) -> dict[str, Instance]:
        """The ok instances a config asks for, plus a default one for each widget it does not mention."""
        instances: dict[str, Instance] = {}
        for placement in config.placements:
            manifest = self.manifests[placement.widget_id]
            instances[placement.instance_id] = Instance(
                instance_id=placement.instance_id,
                widget_id=placement.widget_id,
                name=manifest.name,
                placed=placement.col is not None,
                col=placement.col,
                row=placement.row,
                width=placement.width,
                height=placement.height,
                priority=manifest.priority if placement.priority is None else placement.priority,
                settings=placement.settings,
                status="ok",
                error=None,
            )
        mentioned = {p.widget_id for p in config.placements} | set(config.disabled)
        for widget_id, manifest in self.manifests.items():
            if widget_id not in mentioned:
                settings, _ = resolve_settings(manifest, {})
                instances[widget_id] = Instance(
                    widget_id, widget_id, manifest.name, False, None, None, None, None,
                    manifest.priority, settings, "ok", None,
                )
        return instances

    def reload_config(self) -> None:
        """Read foreground.yaml again and swap in its layout and settings. Backends keep running."""
        config = load_config(self.config_path, self.manifests, self.env)
        instances = self._build_instances(config)
        for instance in self.instances.values():
            if instance.status == "failed":
                instances[instance.instance_id] = instance
        gone = set(self.instances) - set(instances)
        self.instances = instances
        self.config = config
        for instance_id in gone:
            self.arbiter.release(instance_id)
        if self.arbiter.snapshot()["pinned"] in gone:
            self.arbiter.dismiss()

    def _drop_widget(self, widget_id: str) -> list[str]:
        """Remove a widget's instances, manifest and handlers. Returns problems for dropped placements."""
        dropped = [i.instance_id for i in self.instances.values() if i.widget_id == widget_id and i.placed]
        for instance_id in [i.instance_id for i in self.instances.values() if i.widget_id == widget_id]:
            del self.instances[instance_id]
            self.arbiter.release(instance_id)
        self.manifests.pop(widget_id, None)
        self._handlers.pop(widget_id, None)
        for key in list(self._listeners):
            self._listeners[key] = [entry for entry in self._listeners[key] if entry[0] != widget_id]
        return [f"{instance_id}: widget failed to load" for instance_id in dropped]

    def mark_failed(self, widget_id: str, error: str) -> None:
        """Mark a loaded widget as failed after the fact (for example, its routes could not be registered)."""
        problems = self._drop_widget(widget_id)
        self.blueprints = [b for b in self.blueprints if b.url_prefix != f"/api/widgets/{widget_id}"]
        self.instances[widget_id] = Instance(widget_id, widget_id, widget_id, False, None, None, None, None, 0, {}, "failed", error)
        ok_instances = {i.instance_id for i in self.instances.values() if i.status == "ok"}
        self.config = dataclasses.replace(
            self.config,
            placements=tuple(p for p in self.config.placements if p.instance_id in ok_instances),
            problems=tuple(list(self.config.problems) + problems),
        )

    def _load_backend(self, manifest: Manifest, ctx: WidgetContext) -> None:
        module_name = f"foreground_widget_{manifest.id.replace('-', '_')}"
        spec = importlib.util.spec_from_file_location(module_name, manifest.path / "backend.py")
        if spec is None or spec.loader is None:
            raise ImportError("backend.py cannot be imported")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
        setup = getattr(module, "setup", None)
        if not callable(setup):
            raise AttributeError("backend.py must define setup(ctx)")
        setup(ctx)

    def _register_schedules(self, manifest: Manifest) -> None:
        for trigger in manifest.triggers:
            if trigger.kind != "schedule":
                continue

            def fire(widget_id: str = manifest.id, hold: int = trigger.hold) -> None:
                self.claim(widget_id, ttl=hold)

            self.scheduler.cron(trigger.cron, fire)

    # -- runtime -----------------------------------------------------------

    def add_handler(self, widget_id: str, event: str, handler: Callable[[dict], None]) -> None:
        self._handlers.setdefault(widget_id, {}).setdefault(event, []).append(handler)

    def add_listener(self, listener_id: str, widget_id: str, event: str, handler: Callable[[dict], None]) -> None:
        self._listeners.setdefault((widget_id, event), []).append((listener_id, handler))

    def primary_instance(self, widget_id: str) -> str:
        for instance in self.instances.values():
            if instance.widget_id == widget_id and instance.status == "ok":
                return instance.instance_id
        return widget_id

    def claim(self, widget_id: str, ttl: float | None = None, instance_id: str | None = None, renew: bool = False) -> None:
        manifest = self.manifests.get(widget_id)
        if manifest is None:
            return
        instance_id = instance_id or self.primary_instance(widget_id)
        instance = self.instances.get(instance_id)
        if instance is None or instance.status != "ok":
            return
        if ttl is None:
            ttl = manifest.release_after
        self.arbiter.claim(instance_id, instance.priority, ttl=ttl, renew=renew)

    def dispatch_event(self, widget_id: str, event: str, data: dict) -> None:
        """Handlers first, then other widgets' listeners, then frontends, then the widget's event triggers."""
        for handler in self._handlers.get(widget_id, {}).get(event, []):
            try:
                handler(data)
            except Exception:
                log.exception("widget %s handler for '%s' failed", widget_id, event)
        for listener_id, handler in list(self._listeners.get((widget_id, event), [])):
            try:
                handler(data)
            except Exception:
                log.exception("widget %s listener for %s '%s' failed", listener_id, widget_id, event)
        self.bus.publish(widget_id, event, data)
        manifest = self.manifests.get(widget_id)
        if manifest and any(t.kind == "event" and t.event == event for t in manifest.triggers):
            self.claim(widget_id)
