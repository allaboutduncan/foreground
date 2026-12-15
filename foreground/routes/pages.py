"""HTML pages, widget files and the user's stylesheet."""
from __future__ import annotations

from pathlib import Path

from flask import Blueprint, Response, abort, current_app, render_template, send_from_directory

bp = Blueprint("pages", __name__)


def _fg():
    return current_app.extensions["foreground"]


def _widget_folder(widget_id: str):
    manifest = _fg().registry.manifests.get(widget_id)
    if manifest is None:
        abort(404)
    return manifest.path


def _page(template: str):
    """Render a page with the chosen theme applied before any script runs."""
    config = _fg().registry.config
    response = Response(
        render_template(
            template,
            theme=config.theme,
            appearance=config.appearance,
            # "auto" is settled by the browser; start dark so a dim room never flashes white.
            palette="light" if config.appearance == "light" else "dark",
        ),
        mimetype="text/html",
    )
    response.headers["Cache-Control"] = "no-cache"
    return response


@bp.get("/")
def display():
    return _page("display.html")


@bp.get("/control")
def control():
    return _page("control.html")


@bp.get("/settings")
def settings():
    return _page("settings.html")


@bp.get("/favicon.ico")
def favicon():
    """Browsers ask for /favicon.ico on pages that name no icon, such as a widget opened on its own."""
    return send_from_directory(Path(current_app.static_folder) / "brand", "favicon.ico", mimetype="image/vnd.microsoft.icon")


@bp.get("/widgets/<widget_id>/")
def widget_index(widget_id: str):
    return send_from_directory(_widget_folder(widget_id), "index.html")


@bp.get("/widgets/<widget_id>/control")
def widget_control(widget_id: str):
    """The widget's panel for the control page, if its manifest names one."""
    manifest = _fg().registry.manifests.get(widget_id)
    if manifest is None or manifest.control is None:
        abort(404)
    return send_from_directory(manifest.path, manifest.control.page)


@bp.get("/widgets/<widget_id>/static/<path:filename>")
def widget_static(widget_id: str, filename: str):
    return send_from_directory(_widget_folder(widget_id) / "static", filename)


@bp.get("/custom.css")
def custom_css():
    path = _fg().config_dir / "custom.css"
    text = ""
    if path.is_file():
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            text = ""
    response = Response(text, mimetype="text/css")
    response.headers["Cache-Control"] = "no-cache"
    return response
