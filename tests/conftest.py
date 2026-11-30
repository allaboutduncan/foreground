from pathlib import Path

import pytest

FIXTURE_WIDGETS = Path(__file__).parent / "fixtures" / "widgets"


@pytest.fixture
def tmp_widget(tmp_path):
    """Create a widget folder with the given widget.yaml and an empty index.html."""

    def make(name: str, yaml_text: str) -> Path:
        folder = tmp_path / "w" / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "widget.yaml").write_text(yaml_text)
        (folder / "index.html").write_text("")
        return folder

    return make


@pytest.fixture
def manifests(tmp_widget):
    """Manifests for clock, weather, iframe (required url) and now-playing."""
    from foreground.manifest import load_manifest

    specs = {
        "clock": "id: clock\nname: Clock\n",
        "weather": "id: weather\nname: Weather\n",
        "iframe": "id: iframe\nname: Iframe\nsettings:\n  url: {type: str, required: true}\n  refresh: {type: int, default: 0}\n",
        "now-playing": "id: now-playing\nname: Now Playing\npriority: 50\nsettings:\n  history_size: {type: int, default: 20}\n",
    }
    return {name: load_manifest(tmp_widget(name, text)) for name, text in specs.items()}


@pytest.fixture
def write_config(tmp_path):
    def write(text: str) -> Path:
        path = tmp_path / "foreground.yaml"
        path.write_text(text)
        return path

    return write
