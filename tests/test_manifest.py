import pytest

from foreground.manifest import ManifestError, SettingSpec, SetupLink, Trigger, load_manifest

FULL_YAML = """
id: now-playing
name: Now Playing
version: 0.1.0
author: Foreground
priority: 50
release_after: 300
triggers:
  - event: audio
  - schedule: "55 8 * * 1-5"
    hold: 600
settings:
  history_size: {type: int, default: 20}
  url: {type: str, required: true}
"""


def test_loads_full_manifest(tmp_widget):
    m = load_manifest(tmp_widget("now-playing", FULL_YAML))
    assert (m.id, m.name, m.priority, m.release_after) == ("now-playing", "Now Playing", 50, 300)
    assert m.triggers[0] == Trigger("event", "audio", None, None)
    assert m.triggers[1] == Trigger("schedule", None, "55 8 * * 1-5", 600)
    assert m.settings["history_size"] == SettingSpec("int", 20, False)
    assert m.settings["url"].required is True
    assert m.has_backend is False


def test_defaults(tmp_widget):
    m = load_manifest(tmp_widget("clock", "id: clock\nname: Clock\n"))
    assert (m.version, m.author, m.priority, m.triggers, m.release_after) == ("0.0.0", "", 0, (), None)


def test_has_backend_when_backend_py_exists(tmp_widget):
    folder = tmp_widget("clock", "id: clock\nname: Clock\n")
    (folder / "backend.py").write_text("def setup(ctx): pass\n")
    assert load_manifest(folder).has_backend is True


@pytest.mark.parametrize(
    "folder,yaml_text",
    [
        ("clock", "id: other\nname: Clock\n"),  # id differs from folder
        ("clock", "id: clock\n"),  # name missing
        ("clock", "id: clock\nname: [unclosed\n"),  # invalid YAML
        ("clock", "id: clock\nname: C\ntriggers:\n  - event: x\n"),  # event trigger, no release_after
        ("clock", "id: clock\nname: C\ntriggers:\n  - schedule: '* * * * *'\n"),  # schedule, no hold
        ("Bad_Id", "id: Bad_Id\nname: C\n"),  # id pattern
        ("clock", "- just\n- a list\n"),  # not a mapping
        ("clock", "id: clock\nname: C\nsettings:\n  x: {type: blob}\n"),  # unknown setting type
        ("clock", "id: clock\nname: C\npriority: high\n"),  # priority not an int
    ],
)
def test_invalid_manifests_raise(tmp_widget, folder, yaml_text):
    with pytest.raises(ManifestError):
        load_manifest(tmp_widget(folder, yaml_text))


def test_missing_index_html_raises(tmp_path):
    (tmp_path / "clock").mkdir()
    (tmp_path / "clock" / "widget.yaml").write_text("id: clock\nname: Clock\n")
    with pytest.raises(ManifestError):
        load_manifest(tmp_path / "clock")


def test_missing_widget_yaml_raises(tmp_path):
    (tmp_path / "clock").mkdir()
    with pytest.raises(ManifestError):
        load_manifest(tmp_path / "clock")


def test_yaml_value_that_makes_the_parser_raise_is_a_manifest_error(tmp_widget):
    with pytest.raises(ManifestError):
        load_manifest(tmp_widget("clock", "id: clock\nname: Clock\nreleased: 2024-02-30\n"))


def test_setup_names_a_page_of_the_widget(tmp_widget):
    m = load_manifest(tmp_widget("clock", "id: clock\nname: Clock\nsetup: {label: Connect, path: connect}\n"))
    assert m.setup == SetupLink("Connect", "connect")
    assert load_manifest(tmp_widget("iframe", "id: iframe\nname: I\nsetup: {label: Go, path: a/b_c-1}\n")).setup.path == "a/b_c-1"


def test_no_setup_by_default(tmp_widget):
    assert load_manifest(tmp_widget("clock", "id: clock\nname: Clock\n")).setup is None


@pytest.mark.parametrize("setup", [
    "connect", '{label: "", path: connect}', '{label: X, path: ""}', "{label: X, path: /abs}", "{label: X, path: ../x}",
    '{label: X, path: "a?b"}', '{label: X, path: "http://x"}', "{label: X}", "{label: X, path: 7}", "[a, b]",
])
def test_a_setup_that_is_not_a_label_and_a_relative_path_fails_the_manifest(tmp_widget, setup):
    with pytest.raises(ManifestError, match="setup"):
        load_manifest(tmp_widget("clock", f"id: clock\nname: Clock\nsetup: {setup}\n"))


# -- a panel on the control page ------------------------------------------------


def with_panel(tmp_widget, text, page="control.html"):
    folder = tmp_widget("clock", "id: clock\nname: Clock\n" + text)
    if page:
        (folder / page).write_text("")
    return folder


def test_control_names_a_page_in_the_widget_folder(tmp_widget):
    from foreground.manifest import ControlPanel

    m = load_manifest(with_panel(tmp_widget, "control: {label: Set status, page: control.html}\n"))
    assert m.control == ControlPanel("Set status", "control.html")


def test_no_control_by_default(tmp_widget):
    assert load_manifest(tmp_widget("clock", "id: clock\nname: Clock\n")).control is None


@pytest.mark.parametrize("control", [
    "nope", "{label: A}", "{page: control.html}", "{label: '', page: control.html}", "{label: A, page: 5}",
    "{label: A, page: ../secret.html}", "{label: A, page: sub/control.html}", "{label: A, page: control.txt}",
    "{label: A, page: index.html}",
])
def test_a_control_that_is_not_a_label_and_a_page_fails_the_manifest(tmp_widget, control):
    with pytest.raises(ManifestError, match="control"):
        load_manifest(with_panel(tmp_widget, f"control: {control}\n"))


def test_a_control_page_that_is_missing_fails_the_manifest(tmp_widget):
    with pytest.raises(ManifestError, match="control"):
        load_manifest(with_panel(tmp_widget, "control: {label: A, page: control.html}\n", page=None))
