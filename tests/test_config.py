import pytest

from foreground.config import load_config, resolve_settings

TWO_IFRAMES = """
widgets:
  - {id: iframe, col: 1, row: 1, settings: {url: "http://a"}}
  - {id: iframe, col: 2, row: 1, settings: {url: "http://b"}}
"""
CLOCK_AND_WEATHER_SAME_CELL = """
widgets:
  - {id: clock, col: 1, row: 1}
  - {id: weather, col: 1, row: 1}
"""
COL_5_AND_UNKNOWN = """
widgets:
  - {id: clock, col: 5, row: 1}
  - {id: nope, col: 1, row: 1}
"""
IFRAME_WITHOUT_URL = """
widgets:
  - {id: iframe, col: 1, row: 1}
"""
NOW_PLAYING_NO_SETTINGS = """
widgets:
  - {id: now-playing, col: 1, row: 2, width: 2, priority: 60}
"""


def test_missing_file_gives_empty_default_grid(tmp_path, manifests):
    c = load_config(tmp_path / "nope.yaml", manifests, env={})
    assert (c.columns, c.rows, c.theme, c.placements, c.problems) == (4, 3, "dark", (), ())


def test_empty_file_gives_empty_default_grid(write_config, manifests):
    assert load_config(write_config(""), manifests, env={}).placements == ()


def test_unreadable_yaml_is_reported_not_raised(write_config, manifests):
    c = load_config(write_config("widgets: [unclosed"), manifests, env={})
    assert c.placements == () and "foreground.yaml" in c.problems[0]


def test_repeat_widgets_get_suffixed_instance_ids(write_config, manifests):
    c = load_config(write_config(TWO_IFRAMES), manifests, env={})
    assert [p.instance_id for p in c.placements] == ["iframe", "iframe-2"]
    assert c.placements[1].settings["url"] == "http://b"


def test_overlap_is_skipped_and_reported(write_config, manifests):
    c = load_config(write_config(CLOCK_AND_WEATHER_SAME_CELL), manifests, env={})
    assert [p.instance_id for p in c.placements] == ["clock"]
    assert c.problems == ("weather: overlaps clock at col 1, row 1",)


def test_out_of_bounds_and_unknown_widget_are_reported(write_config, manifests):
    c = load_config(write_config(COL_5_AND_UNKNOWN), manifests, env={})
    assert c.placements == () and len(c.problems) == 2


def test_span_past_the_edge_is_out_of_bounds(write_config, manifests):
    c = load_config(write_config("widgets:\n  - {id: clock, col: 4, row: 1, width: 2}\n"), manifests, env={})
    assert c.placements == () and len(c.problems) == 1


def test_missing_required_setting_is_reported(write_config, manifests):
    c = load_config(write_config(IFRAME_WITHOUT_URL), manifests, env={})
    assert c.placements == () and "url" in c.problems[0]


def test_wrong_setting_type_is_reported(write_config, manifests):
    text = 'widgets:\n  - {id: iframe, col: 1, row: 1, settings: {url: "http://a", refresh: soon}}\n'
    c = load_config(write_config(text), manifests, env={})
    assert c.placements == () and "refresh" in c.problems[0]


def test_settings_merge_manifest_defaults_and_placement_fields(write_config, manifests):
    c = load_config(write_config(NOW_PLAYING_NO_SETTINGS), manifests, env={})
    p = c.placements[0]
    assert p.settings == {"history_size": 20}
    assert (p.col, p.row, p.width, p.height, p.priority) == (1, 2, 2, 1, 60)


def test_priority_defaults_to_none(write_config, manifests):
    c = load_config(write_config("widgets:\n  - {id: clock, col: 1, row: 1}\n"), manifests, env={})
    assert c.placements[0].priority is None


def test_custom_grid_size(write_config, manifests):
    c = load_config(write_config("grid: {columns: 6, rows: 2}\nwidgets:\n  - {id: clock, col: 6, row: 2}\n"), manifests, env={})
    assert (c.columns, c.rows, len(c.placements)) == (6, 2, 1)


@pytest.mark.parametrize(
    "file_theme,env,expected",
    [
        ("light", {"FOREGROUND_THEME": "dark"}, "light"),  # file wins
        (None, {"FOREGROUND_THEME": "light"}, "light"),  # then env
        (None, {}, "dark"),  # then default
        ("auto", {}, "auto"),
    ],
)
def test_theme_precedence(write_config, manifests, file_theme, env, expected):
    text = f"theme: {file_theme}\n" if file_theme else "widgets: []\n"
    assert load_config(write_config(text), manifests, env=env).theme == expected


def test_invalid_theme_falls_back_to_dark_and_is_reported(write_config, manifests):
    c = load_config(write_config("theme: purple\n"), manifests, env={})
    assert c.theme == "dark" and "theme" in c.problems[0]


def test_non_mapping_placement_is_reported_not_raised(write_config, manifests):
    c = load_config(write_config("widgets:\n  - clock\n  - {id: clock, col: one, row: 1}\n"), manifests, env={})
    assert c.placements == () and len(c.problems) == 2


def test_resolve_settings_keeps_overrides_over_defaults(manifests):
    merged, problems = resolve_settings(manifests["now-playing"], {"history_size": 5})
    assert merged == {"history_size": 5} and problems == []


def test_yaml_value_that_makes_the_parser_raise_is_reported_not_raised(write_config, manifests):
    # An impossible date makes PyYAML raise ValueError, which is not a YAMLError.
    c = load_config(write_config("installed: 2024-02-30\nwidgets:\n  - {id: clock, col: 1, row: 1}\n"), manifests, env={})
    assert c.placements == () and "foreground.yaml" in c.problems[0]
