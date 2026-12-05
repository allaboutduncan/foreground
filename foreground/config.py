"""Parse and validate foreground.yaml. Never raises: problems are collected."""
from __future__ import annotations

import dataclasses
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

import yaml

from . import connections as connection_kinds
from . import pi as pi_fan
from . import sleep as sleep_times
from .manifest import Manifest

# A theme is a complete look: palette for dark and light, fonts, card frames and widget styling.
THEMES = ("dusk", "instrument", "marquee")
DEFAULT_THEME = "dusk"
THEME_INFO = {
    "dusk": ("Dusk", "Soft, deeply rounded cards on a blue-grey ground with one warm accent. Calm, for a living room."),
    "instrument": ("Instrument", "Hairline panels with labelled header strips and monospaced numerals. Reads like equipment."),
    "marquee": ("Marquee", "Square blocks, tight gaps and big condensed capitals. Loud, readable from across a room."),
}
# A few of each theme's own (dark) colours, for the small preview on the settings page.
THEME_SWATCHES = {
    "dusk": {"surface": "#1B1E29", "border": "#323749", "accent": "#F2B36B", "radius": "10px"},
    "instrument": {"surface": "#111314", "border": "#5A6468", "accent": "#C6F24E", "radius": "2px"},
    "marquee": {"surface": "#000000", "border": "#5A5A5A", "accent": "#FF5A1F", "radius": "0px"},
}
# The appearance picks the palette within the theme.
APPEARANCES = ("dark", "light", "auto")
DEFAULT_APPEARANCE = "dark"
APPEARANCE_INFO = {
    "dark": ("Dark", "Always the dark palette."),
    "light": ("Light", "Always the light palette."),
    "auto": ("Auto", "Follows the light or dark preference of the browser showing the page."),
}
DEFAULT_COLUMNS = 4
DEFAULT_ROWS = 3


@dataclass(frozen=True)
class Placement:
    instance_id: str
    widget_id: str
    col: int | None       # None for all four: full screen only, never a card on the grid
    row: int | None
    width: int | None
    height: int | None
    priority: int | None
    settings: dict


@dataclass(frozen=True)
class Config:
    columns: int
    rows: int
    theme: str
    placements: tuple[Placement, ...]
    problems: tuple[str, ...]
    # Every usable entry of the file in order, including switched-off ones, for the settings page.
    # Each is {widget_id, instance_id, mode, col, row, width, height, priority, settings};
    # mode is "grid", "fullscreen" or "off".
    entries: tuple[dict, ...] = ()
    # Widgets whose every entry is switched off: they get no instance at all.
    disabled: frozenset = frozenset()
    # "dark", "light" or "auto": which palette of the theme to use.
    appearance: str = DEFAULT_APPEARANCE
    # Each usable entry under "connections:", by name: {"home_assistant": {"url", "token"}}.
    connections: dict = dataclasses.field(default_factory=dict)
    # The "sleep:" section: what the screen shows while asleep, and when.
    sleep: sleep_times.SleepConfig = sleep_times.SleepConfig()
    # The "fan:" section: which GPIO pin switches the Raspberry Pi's fan, and at what temperatures,
    # in the unit of "temperature_unit:" (C or F), which is also how pages show temperatures.
    fan: pi_fan.FanConfig = pi_fan.FanConfig()


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _type_ok(kind: str, value: object) -> bool:
    if kind == "str":
        return isinstance(value, str)
    if kind == "int":
        return _is_int(value)
    if kind == "float":
        return _is_int(value) or isinstance(value, float)
    if kind == "bool":
        return isinstance(value, bool)
    if kind == "list":
        return isinstance(value, list)
    return False


def resolve_settings(manifest: Manifest, overrides: dict) -> tuple[dict, list[str]]:
    """Merge manifest defaults with overrides. Returns (settings, problems)."""
    problems: list[str] = []
    merged: dict = {}
    overrides = overrides if isinstance(overrides, dict) else {}
    for key, spec in manifest.settings.items():
        value = overrides.get(key, spec.default)
        if value is None:
            if spec.required:
                problems.append(f"setting '{key}' is required")
            merged[key] = None
            continue
        if not _type_ok(spec.type, value):
            problems.append(f"setting '{key}' must be of type {spec.type}")
            continue
        if spec.choices and value not in spec.choices:
            problems.append(f"setting '{key}' must be one of {', '.join(str(c) for c in spec.choices)}")
            continue
        merged[key] = value
    for key, value in overrides.items():
        if key not in manifest.settings:
            merged[key] = value
    return merged, problems


def _resolve_theme(raw: dict, env: Mapping[str, str], problems: list[str]) -> tuple[str, str]:
    """(theme, appearance). The file wins, then the environment, then the defaults.

    Before themes existed, "theme" held dark, light or auto. Those values are still read,
    from the file and from FOREGROUND_THEME, as the appearance.
    """
    theme: str | None = None
    appearance: str | None = None
    names, modes = ", ".join(THEMES), ", ".join(APPEARANCES)

    raw_theme = raw.get("theme")
    if raw_theme is not None:
        if isinstance(raw_theme, str) and raw_theme in THEMES:
            theme = raw_theme
        elif isinstance(raw_theme, str) and raw_theme in APPEARANCES:
            appearance = raw_theme  # the old spelling
        else:
            problems.append(f"theme: '{raw_theme}' is not one of {names}; using {DEFAULT_THEME}")
            theme = DEFAULT_THEME

    raw_appearance = raw.get("appearance")
    if raw_appearance is not None:
        if isinstance(raw_appearance, str) and raw_appearance in APPEARANCES:
            appearance = raw_appearance
        else:
            problems.append(f"appearance: '{raw_appearance}' is not one of {modes}; using {DEFAULT_APPEARANCE}")
            appearance = DEFAULT_APPEARANCE

    env_theme = env.get("FOREGROUND_THEME")
    if env_theme:
        if env_theme in THEMES:
            theme = theme or env_theme
        elif env_theme in APPEARANCES:
            appearance = appearance or env_theme  # the old spelling
        elif theme is None:
            problems.append(f"theme: FOREGROUND_THEME '{env_theme}' is not one of {names}; using {DEFAULT_THEME}")

    env_appearance = env.get("FOREGROUND_APPEARANCE")
    if env_appearance and appearance is None:
        if env_appearance in APPEARANCES:
            appearance = env_appearance
        else:
            problems.append(
                f"appearance: FOREGROUND_APPEARANCE '{env_appearance}' is not one of {modes}; using {DEFAULT_APPEARANCE}"
            )

    return theme or DEFAULT_THEME, appearance or DEFAULT_APPEARANCE


def load_config(path: Path, manifests: dict[str, Manifest], env: Mapping[str, str] = os.environ) -> Config:
    problems: list[str] = []
    raw: object = None
    path = Path(path)
    if path.is_file():
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except Exception as exc:  # PyYAML raises more than YAMLError (e.g. ValueError for an impossible date)
            problems.append(f"{path.name}: cannot be read: {(str(exc) or type(exc).__name__).splitlines()[0]}")
            raw = None
    config = parse_config(raw, manifests, env, path.name)
    return dataclasses.replace(config, problems=tuple(problems) + config.problems)


def read_raw(path: Path) -> dict:
    """The file as a mapping, or {} when it is missing or unusable."""
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {}
    return raw if isinstance(raw, dict) else {}


SAVED_HEADER = "# Written by the Foreground settings page (http://<server>:8080/settings).\n"


def write_raw(path: Path, raw: dict) -> None:
    """Replace the file. A hand-written file is kept once as foreground.yaml.bak, comments and all."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        try:
            old = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            old = None
        if old is not None and not old.startswith(SAVED_HEADER):
            path.with_name(path.name + ".bak").write_text(old, encoding="utf-8", newline="\n")
    text = SAVED_HEADER + "# You can still edit it by hand; restart Foreground afterwards.\n\n"
    text += yaml.safe_dump(raw, sort_keys=False, allow_unicode=True, default_flow_style=False)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def parse_config(
    raw: object, manifests: dict[str, Manifest], env: Mapping[str, str] = os.environ, name: str = "foreground.yaml"
) -> Config:
    """Validate the parsed file. Never raises: problems are collected."""
    problems: list[str] = []
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        problems.append(f"{name}: must be a mapping of settings")
        raw = {}

    theme, appearance = _resolve_theme(raw, env, problems)
    connections = connection_kinds.parse(raw.get("connections"), problems)
    sleep = sleep_times.parse(raw.get("sleep"), problems)
    fan = pi_fan.parse(raw.get("fan"), problems, pi_fan.parse_unit(raw.get("temperature_unit"), problems))

    grid = raw.get("grid") if isinstance(raw.get("grid"), dict) else {}
    columns, rows = grid.get("columns", DEFAULT_COLUMNS), grid.get("rows", DEFAULT_ROWS)
    if not (_is_int(columns) and _is_int(rows) and columns >= 1 and rows >= 1):
        problems.append(f"grid: columns and rows must be positive whole numbers; using {DEFAULT_COLUMNS}x{DEFAULT_ROWS}")
        columns, rows = DEFAULT_COLUMNS, DEFAULT_ROWS

    entries = raw.get("widgets") or []
    if not isinstance(entries, list):
        problems.append("widgets: must be a list")
        entries = []

    placements: list[Placement] = []
    views: list[dict] = []
    off_widgets: set[str] = set()
    occupied: dict[tuple[int, int], str] = {}
    seen: dict[str, int] = {}

    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            problems.append(f"widgets[{index}]: must be a mapping with an id")
            continue
        widget_id = entry["id"]
        off = entry.get("enabled") is False
        if off:
            instance_id = widget_id  # only used to name it in a problem
        else:
            seen[widget_id] = seen.get(widget_id, 0) + 1
            instance_id = widget_id if seen[widget_id] == 1 else f"{widget_id}-{seen[widget_id]}"

        manifest = manifests.get(widget_id)
        if manifest is None:
            problems.append(f"{instance_id}: unknown widget '{widget_id}'")
            continue

        col, row = entry.get("col"), entry.get("row")
        width, height = entry.get("width", 1), entry.get("height", 1)

        if off:
            # Kept in the file so its settings and position survive being switched off.
            settings, _ = resolve_settings(manifest, entry.get("settings") or {})
            priority = entry.get("priority")
            views.append({
                "widget_id": widget_id, "instance_id": None, "mode": "off",
                "col": col if _is_int(col) else None, "row": row if _is_int(row) else None,
                "width": width if _is_int(width) else 1, "height": height if _is_int(height) else 1,
                "priority": priority if _is_int(priority) else None, "settings": settings,
            })
            off_widgets.add(widget_id)
            continue

        on_grid = not (col is None and row is None)  # neither given: full screen only
        if on_grid:
            if not all(_is_int(v) for v in (col, row, width, height)) or width < 1 or height < 1:
                problems.append(f"{instance_id}: col, row, width and height must be whole numbers")
                continue
            if col < 1 or row < 1 or col + width - 1 > columns or row + height - 1 > rows:
                problems.append(f"{instance_id}: outside the {columns}x{rows} grid")
                continue
        else:
            width = height = None

        priority = entry.get("priority")
        if priority is not None and not _is_int(priority):
            problems.append(f"{instance_id}: priority must be a whole number")
            continue

        settings, setting_problems = resolve_settings(manifest, entry.get("settings") or {})
        if setting_problems:
            problems.extend(f"{instance_id}: {p}" for p in setting_problems)
            continue

        cells = [(c, r) for c in range(col, col + width) for r in range(row, row + height)] if on_grid else []
        clash = next((cell for cell in cells if cell in occupied), None)
        if clash is not None:
            problems.append(f"{instance_id}: overlaps {occupied[clash]} at col {clash[0]}, row {clash[1]}")
            continue
        for cell in cells:
            occupied[cell] = instance_id

        placements.append(Placement(instance_id, widget_id, col, row, width, height, priority, settings))
        views.append({
            "widget_id": widget_id, "instance_id": instance_id, "mode": "grid" if on_grid else "fullscreen",
            "col": col, "row": row, "width": width, "height": height, "priority": priority, "settings": settings,
        })

    disabled = frozenset(off_widgets - {p.widget_id for p in placements})
    return Config(columns, rows, theme, tuple(placements), tuple(problems), tuple(views), disabled, appearance, connections, sleep, fan)
