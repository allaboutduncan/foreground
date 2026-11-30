import sys

import pytest


@pytest.fixture
def slideshow_mod(builtin_app):
    return sys.modules["foreground_widget_slideshow"]


@pytest.fixture
def slideshow_client(builtin_client):
    return builtin_client


@pytest.fixture
def images_root(builtin_app, tmp_path):
    root = tmp_path / "data" / "slideshow" / "images"
    root.mkdir(parents=True, exist_ok=True)
    return root


def test_lists_only_images_sorted(slideshow_mod, tmp_path):
    for n in ("b.png", "a.jpg", "notes.txt", "c.WEBP", ".hidden.jpg"):
        (tmp_path / n).write_bytes(b"x")
    (tmp_path / "folder.jpg").mkdir()
    assert slideshow_mod.list_images(tmp_path, "") == ["a.jpg", "b.png", "c.WEBP"]


def test_subfolder_paths_are_relative_to_root(slideshow_mod, tmp_path):
    (tmp_path / "covers").mkdir()
    (tmp_path / "covers" / "x.jpg").write_bytes(b"x")
    assert slideshow_mod.list_images(tmp_path, "covers") == ["covers/x.jpg"]


@pytest.mark.parametrize("folder", ["missing", "..", "../..", "/etc", "covers/../.."])
def test_missing_or_escaping_folder_gives_empty_list(slideshow_mod, tmp_path, folder):
    (tmp_path / "root").mkdir()
    (tmp_path / "outside.jpg").write_bytes(b"x")
    assert slideshow_mod.list_images(tmp_path / "root", folder) == []


def test_image_route_serves_images_only(slideshow_client, images_root):
    (images_root / "a.jpg").write_bytes(b"JPG")
    (images_root / "notes.txt").write_text("secret")
    assert slideshow_client.get("/api/widgets/slideshow/image/a.jpg").data == b"JPG"
    assert slideshow_client.get("/api/widgets/slideshow/image/notes.txt").status_code == 404
    assert slideshow_client.get("/api/widgets/slideshow/image/missing.jpg").status_code == 404


@pytest.mark.parametrize("path", ["../history.db", "..%2f..%2fconfig%2fforeground.yaml", "../../config/custom.css", "../secret.jpg"])
def test_image_route_refuses_path_escape(slideshow_client, images_root, path):
    (images_root.parent / "secret.jpg").write_bytes(b"outside the images folder")
    assert slideshow_client.get("/api/widgets/slideshow/image/" + path).status_code == 404


def test_images_route(slideshow_client, images_root):
    (images_root / "a.jpg").write_bytes(b"x")
    assert slideshow_client.get("/api/widgets/slideshow/images?instance=slideshow").get_json() == {"images": ["a.jpg"]}
    assert slideshow_client.get("/api/widgets/slideshow/images?instance=nope").status_code == 404


def test_images_route_with_no_folder_yet_is_empty(slideshow_client):
    assert slideshow_client.get("/api/widgets/slideshow/images?instance=slideshow").get_json() == {"images": []}
