"""Parse and validate foreground.yaml. Never raises: problems are collected."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

import yaml

from .manifest import Manifest

THEMES = ("dark", "light", "auto")
DEFAULT_THEME = "dark"
DEFAULT_COLUMNS = 4
DEFAULT_ROWS = 3


@dataclass(frozen=True)
class Placement:
    instance_id: str
    widget_id: str
    col: int
    row: int
    width: int
    height: int
    priority: int | None
    settings: dict


@dataclass(frozen=True)
class Config:
    columns: int
    rows: int
    theme: str
    placements: tuple[Placement, ...]
    problems: tuple[str, ...]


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
        merged[key] = value
    for key, value in overrides.items():
        if key not in manifest.settings:
            merged[key] = value
    return merged, problems


def _resolve_theme(raw_theme: object, env: Mapping[str, str], problems: list[str]) -> str:
    if raw_theme is not None:
        if raw_theme in THEMES:
            return str(raw_theme)
        problems.append(f"theme: '{raw_theme}' is not one of {', '.join(THEMES)}; using {DEFAULT_THEME}")
        return DEFAULT_THEME
    env_theme = env.get("FOREGROUND_THEME")
    if env_theme:
        if env_theme in THEMES:
            return env_theme
        problems.append(f"theme: FOREGROUND_THEME '{env_theme}' is not one of {', '.join(THEMES)}; using {DEFAULT_THEME}")
    return DEFAULT_THEME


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
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        problems.append(f"{path.name}: must be a mapping of settings")
        raw = {}

    theme = _resolve_theme(raw.get("theme"), env, problems)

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
    occupied: dict[tuple[int, int], str] = {}
    seen: dict[str, int] = {}

    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            problems.append(f"widgets[{index}]: must be a mapping with an id")
            continue
        widget_id = entry["id"]
        seen[widget_id] = seen.get(widget_id, 0) + 1
        instance_id = widget_id if seen[widget_id] == 1 else f"{widget_id}-{seen[widget_id]}"

        manifest = manifests.get(widget_id)
        if manifest is None:
            problems.append(f"{instance_id}: unknown widget '{widget_id}'")
            continue

        col, row = entry.get("col"), entry.get("row")
        width, height = entry.get("width", 1), entry.get("height", 1)
        if not all(_is_int(v) for v in (col, row, width, height)) or width < 1 or height < 1:
            problems.append(f"{instance_id}: col, row, width and height must be whole numbers")
            continue
        if col < 1 or row < 1 or col + width - 1 > columns or row + height - 1 > rows:
            problems.append(f"{instance_id}: outside the {columns}x{rows} grid")
            continue

        priority = entry.get("priority")
        if priority is not None and not _is_int(priority):
            problems.append(f"{instance_id}: priority must be a whole number")
            continue

        settings, setting_problems = resolve_settings(manifest, entry.get("settings") or {})
        if setting_problems:
            problems.extend(f"{instance_id}: {p}" for p in setting_problems)
            continue

        cells = [(c, r) for c in range(col, col + width) for r in range(row, row + height)]
        clash = next((cell for cell in cells if cell in occupied), None)
        if clash is not None:
            problems.append(f"{instance_id}: overlaps {occupied[clash]} at col {clash[0]}, row {clash[1]}")
            continue
        for cell in cells:
            occupied[cell] = instance_id

        placements.append(Placement(instance_id, widget_id, col, row, width, height, priority, settings))

    return Config(columns, rows, theme, tuple(placements), tuple(problems))
