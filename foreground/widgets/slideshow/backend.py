"""Slideshow backend: lists and serves image files from data/slideshow/images."""
from pathlib import Path

from flask import abort, jsonify, request, send_from_directory

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}


def list_images(root: Path, folder: str) -> list[str]:
    """Image files directly inside root/folder, sorted, as paths relative to root.

    Returns [] when the folder is missing or resolves outside root.
    """
    root = Path(root).resolve()
    target = (root / (folder or "")).resolve()
    if target != root and root not in target.parents:
        return []
    if not target.is_dir():
        return []
    names = [
        p for p in target.iterdir()
        if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS and not p.name.startswith(".")
    ]
    return sorted(p.relative_to(root).as_posix() for p in names)


def setup(ctx):
    def images_root() -> Path:
        return ctx.data_dir / "images"

    @ctx.blueprint.get("/images")
    def images():
        instance_id = request.args.get("instance") or ctx.instances()[0]
        if not ctx.has_instance(instance_id):
            abort(404)
        folder = ctx.settings(instance_id).get("folder") or ""
        return jsonify({"images": list_images(images_root(), folder)})

    @ctx.blueprint.get("/image/<path:name>")
    def image(name: str):
        if Path(name).suffix.lower() not in IMAGE_EXTENSIONS:
            abort(404)
        return send_from_directory(images_root(), name)  # refuses paths that leave the folder
