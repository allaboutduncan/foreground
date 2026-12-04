"""Parse and validate one widget's widget.yaml."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

ID_PATTERN = re.compile(r"^[a-z0-9-]+$")
SETTING_TYPES = {"str", "int", "float", "bool", "list"}


class ManifestError(Exception):
    """A widget folder cannot be loaded. The message names the folder and field."""


@dataclass(frozen=True)
class Trigger:
    kind: str  # "event" | "schedule"
    event: str | None
    cron: str | None
    hold: int | None


@dataclass(frozen=True)
class SettingSpec:
    type: str  # "str" | "int" | "float" | "bool" | "list"
    default: object
    required: bool
    label: str = ""               # shown on the settings page instead of the key
    help: str = ""                # one line of guidance under the field
    choices: tuple = ()           # when set, the value must be one of these
    secret: bool = False          # never sent to the widget's page; typed as a password
    format: str = ""              # a hint for the settings page: "timezone" or ""


@dataclass(frozen=True)
class SetupLink:
    """A page of the widget's own, linked from each of its placements on the settings page."""
    label: str
    path: str  # relative to /api/widgets/<id>/


@dataclass(frozen=True)
class ControlPanel:
    """A page of the widget's own, shown under each of its rows on the control page."""
    label: str
    page: str  # a file in the widget's folder


CONTROL_PAGE = re.compile(r"^[A-Za-z0-9_-]+\.html$")
SETUP_PATH = re.compile(r"^[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*$")


@dataclass(frozen=True)
class Manifest:
    id: str
    name: str
    version: str
    author: str
    priority: int
    triggers: tuple[Trigger, ...]
    release_after: int | None
    settings: dict[str, SettingSpec]
    path: Path
    has_backend: bool
    multiple: bool = False  # the settings page offers "Add another" for this widget
    setup: SetupLink | None = None  # a page of its own, linked from the settings page
    control: ControlPanel | None = None  # a page of its own, shown on the control page


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def load_manifest(folder: Path) -> Manifest:
    folder = Path(folder)
    where = f"widget '{folder.name}'"

    def fail(field: str, reason: str) -> ManifestError:
        return ManifestError(f"{where}: {field}: {reason}")

    manifest_file = folder / "widget.yaml"
    if not manifest_file.is_file():
        raise fail("widget.yaml", "file is missing")
    try:
        raw = yaml.safe_load(manifest_file.read_text(encoding="utf-8"))
    except Exception as exc:  # PyYAML raises more than YAMLError (e.g. ValueError for an impossible date)
        raise fail("widget.yaml", f"cannot be read: {exc}") from exc
    if not isinstance(raw, dict):
        raise fail("widget.yaml", "must be a mapping of fields")
    if not (folder / "index.html").is_file():
        raise fail("index.html", "file is missing")

    widget_id = raw.get("id")
    if not isinstance(widget_id, str) or not ID_PATTERN.match(widget_id):
        raise fail("id", "is required and may only contain a-z, 0-9 and '-'")
    if widget_id != folder.name:
        raise fail("id", f"'{widget_id}' must equal the folder name")

    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        raise fail("name", "is required")

    priority = raw.get("priority", 0)
    if not _is_int(priority):
        raise fail("priority", "must be a whole number")

    release_after = raw.get("release_after")
    if release_after is not None and (not _is_int(release_after) or release_after <= 0):
        raise fail("release_after", "must be a positive number of seconds")

    triggers: list[Trigger] = []
    raw_triggers = raw.get("triggers") or []
    if not isinstance(raw_triggers, list):
        raise fail("triggers", "must be a list")
    for index, item in enumerate(raw_triggers):
        field = f"triggers[{index}]"
        if not isinstance(item, dict):
            raise fail(field, "must be a mapping")
        if "event" in item:
            if not isinstance(item["event"], str) or not item["event"]:
                raise fail(field, "event must be a name")
            if release_after is None:
                raise fail("release_after", "is required when an event trigger is present")
            triggers.append(Trigger("event", item["event"], None, None))
        elif "schedule" in item:
            cron = item["schedule"]
            if not isinstance(cron, str) or len(cron.split()) != 5:
                raise fail(field, "schedule must be a 5-field cron expression")
            hold = item.get("hold")
            if not _is_int(hold) or hold <= 0:
                raise fail(field, "hold (seconds) is required with schedule")
            triggers.append(Trigger("schedule", None, cron, hold))
        else:
            raise fail(field, "must have 'event' or 'schedule'")

    settings: dict[str, SettingSpec] = {}
    raw_settings = raw.get("settings") or {}
    if not isinstance(raw_settings, dict):
        raise fail("settings", "must be a mapping")
    for key, spec in raw_settings.items():
        field = f"settings.{key}"
        if not isinstance(spec, dict):
            raise fail(field, "must be a mapping with a type")
        kind = spec.get("type", "str")
        if kind not in SETTING_TYPES:
            raise fail(field, f"type must be one of {sorted(SETTING_TYPES)}")
        choices = spec.get("choices") or []
        if not isinstance(choices, list):
            raise fail(field, "choices must be a list")
        hint = str(spec.get("format") or "")
        if hint.startswith("options:") and (kind != "list" or not SETUP_PATH.fullmatch(hint[len("options:"):])):
            raise fail(field, "format options:<path> needs a list setting and a path of letters, digits, '-', '_' and '/'")
        settings[str(key)] = SettingSpec(
            kind,
            spec.get("default"),
            bool(spec.get("required", False)),
            label=str(spec.get("label") or ""),
            help=str(spec.get("help") or ""),
            choices=tuple(choices),
            secret=bool(spec.get("secret", False)),
            format=str(spec.get("format") or ""),
        )

    setup = None
    raw_setup = raw.get("setup")
    if raw_setup is not None:
        if not isinstance(raw_setup, dict):
            raise fail("setup", "must be a mapping with a label and a path")
        label, path = raw_setup.get("label"), raw_setup.get("path")
        if not isinstance(label, str) or not label.strip():
            raise fail("setup", "label must be text")
        if not isinstance(path, str) or not SETUP_PATH.match(path):
            raise fail("setup", "path must be a relative path of letters, digits, '-', '_' and '/'")
        setup = SetupLink(label.strip(), path)

    control = None
    raw_control = raw.get("control")
    if raw_control is not None:
        if not isinstance(raw_control, dict):
            raise fail("control", "must be a mapping with a label and a page")
        label, page = raw_control.get("label"), raw_control.get("page")
        if not isinstance(label, str) or not label.strip():
            raise fail("control", "label must be text")
        if not isinstance(page, str) or not CONTROL_PAGE.match(page) or page == "index.html":
            raise fail("control", "page must be the name of an .html file in the widget's folder, other than index.html")
        if not (folder / page).is_file():
            raise fail("control", f"page {page} is not in the widget's folder")
        control = ControlPanel(label.strip(), page)

    return Manifest(
        id=widget_id,
        name=name,
        version=str(raw.get("version", "0.0.0")),
        author=str(raw.get("author", "")),
        priority=priority,
        triggers=tuple(triggers),
        release_after=release_after,
        settings=settings,
        path=folder,
        has_backend=(folder / "backend.py").is_file(),
        multiple=bool(raw.get("multiple", False)),
        setup=setup,
        control=control,
    )
