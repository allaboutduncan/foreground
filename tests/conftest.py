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
