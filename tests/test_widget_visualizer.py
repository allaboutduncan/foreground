"""The Visualizer widget: takes the screen for MilkDrop while Spotify or a record plays."""
import json
import re
import sys
import time
from pathlib import Path

import pytest

import foreground
from foreground.context import WidgetContext
from foreground.manifest import load_manifest

AUTH = {"Authorization": "Bearer secret"}
ROOT = "/api/widgets/visualizer"
PACKAGE = Path(foreground.__file__).parent
WIDGET = PACKAGE / "widgets" / "visualizer"
SPOTIFY_TRACK = {"title": "Pelota", "artist": "Khruangbin", "image": "https://i.scdn.co/image/cover", "paused": False}


def config(**settings):
    placements = [
        {"id": "now-playing", "col": 1, "row": 1},
        {"id": "visualizer", "col": 2, "row": 1, "settings": settings},
    ]
    return "widgets:\n" + "".join(f"  - {json.dumps(p)}\n" for p in placements)


@pytest.fixture
def make_viz(make_builtin_app, monkeypatch):
    def make(on_spotify=None, lyrics=None, **settings):
        """An app with Now Playing and the Visualizer. spotify and lyrics stand in for those widgets' answers."""
        answers = {"spotify": on_spotify, "lyrics": lyrics}
        original = WidgetContext.read

        def read(self, widget_id, path, instance_id=None):
            if widget_id == "spotify":
                return answers["spotify"]
            if widget_id == "now-playing" and path.strip("/") == "lyrics" and answers["lyrics"] is not None:
                return answers["lyrics"]
            return original(self, widget_id, path, instance_id)

        monkeypatch.setattr(WidgetContext, "read", read)
        app = make_builtin_app(config_text=config(**{"spotify": True, "records": "no-lyrics", **settings}))
        module = sys.modules["foreground_widget_visualizer"]
        now = {"t": time.time()}
        module.clock = lambda: now["t"]
        module.spawn = lambda work: work()
        rig = type("Rig", (), {})()
        rig.app, rig.client, rig.module, rig.now, rig.answers = app, app.test_client(), module, now, answers
        rig.tick = module.tick_now
        rig.state = lambda: rig.client.get(f"{ROOT}/state").get_json()
        rig.holder = lambda: rig.client.get("/api/state").get_json()["focus"]["holder"]
        rig.emitted = []
        bus = app.extensions["foreground"].bus
        original_publish = bus.publish

        def publish(topic, event, data=None, *args, **kwargs):
            if topic == "visualizer":
                rig.emitted.append(event)
            return original_publish(topic, event, data, *args, **kwargs)

        monkeypatch.setattr(bus, "publish", publish)
        return rig

    return make


def play_record(rig, title="So What"):
    rig.client.post("/api/events/now-playing", json={"event": "track", "data": {"title": title, "artist": "Miles Davis",
                    "art_url": "https://covers.example/kind-of-blue.jpg"}}, headers=AUTH)
    rig.client.post("/api/events/now-playing", json={"event": "audio", "data": {"matched": True}}, headers=AUTH)


# -- manifest -------------------------------------------------------------------------------------

def test_manifest_settings():
    m = load_manifest(WIDGET)
    assert m.priority == 55 and m.triggers == () and m.control is None
    assert m.settings["spotify"].type == "bool" and m.settings["spotify"].default is False
    assert m.settings["records"].choices == ("off", "no-lyrics", "always") and m.settings["records"].default == "off"
    assert m.settings["mood"].choices == ("lively", "calm") and m.settings["quality"].choices == ("low", "medium", "high")
    assert m.settings["preset_seconds"].default == 40 and m.settings["caption"].default is True
    assert m.settings["engine"].choices == ("butterchurn", "pulsr") and m.settings["engine"].default == "butterchurn"
    assert m.settings["preset"].default == "cycle" and m.settings["pulsr_look"].default == "cycle"


def test_preset_choices_match_the_bundles():
    m = load_manifest(WIDGET)
    presets = (PACKAGE / "static" / "milkdrop" / "presets.js").read_text()
    packed = json.loads(presets.split("window.fgMilkdropPresets = ", 1)[1].rstrip().rstrip(";"))
    assert m.settings["preset"].choices == ("cycle", *packed["lively"], *packed["calm"])
    looks = re.search(r"var LOOKS = \[(.*?)\]", (PULSR / "pulsr.js").read_text(encoding="utf-8"), re.S).group(1)
    assert m.settings["pulsr_look"].choices == ("cycle", *re.findall(r'"([a-z0-9]+)"', looks))


def test_sits_above_now_playing_and_below_cameras_and_focus():
    priority = {name: load_manifest(PACKAGE / "widgets" / name).priority for name in ("now-playing", "visualizer", "cameras", "status")}
    assert priority["now-playing"] < priority["visualizer"] < priority["cameras"] < priority["status"]


# -- Spotify --------------------------------------------------------------------------------------

def test_spotify_playing_takes_the_screen_and_a_pause_gives_it_back(make_viz):
    rig = make_viz(on_spotify={"playing": True, "track": dict(SPOTIFY_TRACK)})
    rig.tick()
    assert rig.holder() == "visualizer"
    state = rig.state()
    assert state["playing"] and state["source"] == "spotify"
    assert (state["title"], state["artist"], state["image"]) == ("Pelota", "Khruangbin", "https://i.scdn.co/image/cover")
    assert "changed" in rig.emitted

    rig.answers["spotify"] = {"playing": True, "track": dict(SPOTIFY_TRACK, paused=True)}
    rig.tick()
    assert rig.holder() is None and rig.state()["playing"] is False


def test_spotify_can_be_left_out(make_viz):
    rig = make_viz(on_spotify={"playing": True, "track": dict(SPOTIFY_TRACK)}, spotify=False)
    rig.tick()
    assert rig.holder() is None and rig.state()["playing"] is False


def test_does_nothing_until_switched_on(make_builtin_app, monkeypatch):
    monkeypatch.setattr(WidgetContext, "read", lambda self, w, p, instance_id=None: {"playing": True, "track": dict(SPOTIFY_TRACK)} if w == "spotify" else None)
    app = make_builtin_app(config_text="widgets:\n  - {id: now-playing, col: 1, row: 1}\n")   # the visualizer is not even placed
    client = app.test_client()
    client.post("/api/events/now-playing", json={"event": "audio", "data": {"matched": True}}, headers=AUTH)
    sys.modules["foreground_widget_visualizer"].tick_now()
    assert client.get("/api/state").get_json()["focus"]["holder"] == "now-playing"
    assert client.get(f"{ROOT}/state").get_json()["playing"] is False


def test_no_spotify_widget_is_nothing_playing(make_viz):
    rig = make_viz(on_spotify=None)
    rig.tick()
    assert rig.state()["playing"] is False and rig.holder() is None


def test_a_cover_that_is_not_http_is_dropped(make_viz):
    rig = make_viz(on_spotify={"playing": True, "track": dict(SPOTIFY_TRACK, image="javascript:alert(1)")})
    rig.tick()
    assert rig.state()["image"] is None


# -- records --------------------------------------------------------------------------------------

def test_a_record_with_lyrics_off_is_visualized_over_now_playing(make_viz):
    rig = make_viz()                      # Now Playing's lyrics setting is off by default
    play_record(rig)
    assert rig.holder() == "visualizer"
    state = rig.state()
    assert state["source"] == "now-playing" and state["title"] == "So What" and state["image"] == "https://covers.example/kind-of-blue.jpg"


@pytest.mark.parametrize("status, shown", [("synced", False), ("plain", False), ("loading", False), ("none", True)])
def test_no_lyrics_mode_leaves_the_screen_to_lyrics(make_viz, status, shown):
    rig = make_viz(lyrics={"enabled": True, "status": status, "lines": [], "track": {"title": "So What", "artist": "Miles Davis"}})
    play_record(rig)
    assert rig.state()["playing"] is shown
    assert rig.holder() == ("visualizer" if shown else "now-playing")
    if not shown:
        assert rig.state()["held_back"] in ("lyrics are shown", "looking for lyrics")


def test_lyrics_found_later_hand_the_screen_back(make_viz):
    rig = make_viz(lyrics={"enabled": True, "status": "none", "lines": []})
    play_record(rig)
    assert rig.holder() == "visualizer"
    rig.answers["lyrics"] = {"enabled": True, "status": "synced", "lines": [{"t": 0, "text": "la"}]}
    rig.tick()
    assert rig.holder() == "now-playing"


def test_a_guessed_song_keeps_the_last_decision_until_confirmed_or_10_seconds_old(make_viz):
    rig = make_viz(lyrics={"enabled": True, "status": "none", "lines": []})
    play_record(rig)
    assert rig.holder() == "visualizer"
    # Now Playing guessed the next song at the gap and has its lyrics: unconfirmed and new, so nothing changes yet
    rig.answers["lyrics"] = {"enabled": True, "status": "synced", "lines": [{"t": 0, "text": "la"}],
                             "guess": {"confirmed": False, "age": 2.0}}
    rig.tick()
    assert rig.holder() == "visualizer"
    rig.answers["lyrics"]["guess"] = {"confirmed": False, "age": 10.0}
    rig.tick()
    assert rig.holder() == "now-playing"
    rig.answers["lyrics"] = {"enabled": True, "status": "none", "lines": [], "guess": {"confirmed": True, "age": 1.0}}
    rig.tick()
    assert rig.holder() == "visualizer"


def test_always_shows_in_place_of_lyrics(make_viz):
    rig = make_viz(records="always", lyrics={"enabled": True, "status": "synced", "lines": [{"t": 0, "text": "la"}]})
    play_record(rig)
    assert rig.holder() == "visualizer" and rig.state()["source"] == "now-playing"


def test_records_off_never_shows_for_a_record(make_viz):
    rig = make_viz(records="off")
    play_record(rig)
    assert rig.holder() == "now-playing" and rig.state()["held_back"] == "records are off"


def test_a_record_stops_counting_90_seconds_after_the_last_event(make_viz):
    rig = make_viz()
    play_record(rig)
    rig.now["t"] += 89
    rig.tick()
    assert rig.state()["playing"] is True
    rig.now["t"] += 2
    rig.tick()
    assert rig.state()["playing"] is False


def test_the_source_that_started_last_leads(make_viz):
    rig = make_viz(on_spotify={"playing": True, "track": dict(SPOTIFY_TRACK)})
    rig.tick()
    rig.now["t"] += 5
    play_record(rig)
    assert rig.state()["source"] == "now-playing"
    rig.now["t"] += 5
    rig.answers["spotify"] = {"playing": True, "track": dict(SPOTIFY_TRACK, title="Another")}
    rig.tick()
    assert rig.state()["source"] == "spotify"


def test_a_dismissed_visualizer_stays_dismissed_while_the_music_plays(make_viz):
    rig = make_viz(on_spotify={"playing": True, "track": dict(SPOTIFY_TRACK)})
    rig.tick()
    rig.client.post("/api/control/dismiss")
    rig.tick()
    assert rig.holder() is None


def test_record_wanted_reasons():
    import importlib.util

    spec = importlib.util.spec_from_file_location("viz_backend_under_test", WIDGET / "backend.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.record_wanted("off", None) == (False, "records are off")
    assert module.record_wanted("always", {"enabled": True, "status": "synced"}) == (True, "always for records")
    assert module.record_wanted("no-lyrics", None) == (True, "lyrics are off")
    assert module.record_wanted("no-lyrics", {"enabled": False, "status": "off"}) == (True, "lyrics are off")
    assert module.record_wanted("no-lyrics", {"enabled": True, "status": "none"}) == (True, "no lyrics found")
    assert module.record_wanted("no-lyrics", {"enabled": True, "status": "loading"}) == (False, "looking for lyrics")


# -- page, engine, docs -----------------------------------------------------------------------------

def test_the_engine_and_presets_are_bundled_with_their_licence():
    milk = PACKAGE / "static" / "milkdrop"
    assert (milk / "butterchurn.min.js").stat().st_size > 100_000
    presets = (milk / "presets.js").read_text()
    assert presets.startswith("/* MilkDrop presets") and "window.fgMilkdropPresets" in presets
    packed = json.loads(presets.split("window.fgMilkdropPresets = ", 1)[1].rstrip().rstrip(";"))
    assert set(packed) == {"lively", "calm"} and len(packed["lively"]) >= 6 and len(packed["calm"]) >= 5
    licence = (milk / "LICENSE.md").read_text()
    assert "MIT License" in licence and "Jordan Berg" in licence and "butterchurn" in licence
    page = (WIDGET / "index.html").read_text()
    for src in ("/static/milkdrop/butterchurn.min.js", "/static/milkdrop/presets.js", "/static/milkdrop/milkdrop.js"):
        assert f'<script src="{src}"></script>' in page
    assert "http://" not in (milk / "milkdrop.js").read_text() and "https://" not in (milk / "milkdrop.js").read_text()


def test_the_page_writes_text_only():
    page = (WIDGET / "index.html").read_text()
    assert "innerHTML" not in page and "textContent" in page


def test_is_themed_and_documented():
    for theme in ("dusk", "instrument", "marquee"):
        assert 'html[data-widget="visualizer"] .viz-source' in (PACKAGE / "static" / "themes" / f"{theme}.css").read_text()
    theming = (PACKAGE.parent / "docs" / "theming.md").read_text()
    for hook in (".viz-caption", ".viz-title", ".viz-artist", ".viz-source", ".viz-art", ".viz-idle", "data-viz",
                 "data-viz-engine", ".viz-pulsr", "--fg-viz-text", "--fg-viz-scrim", ".fg-sleep-milk", "visualizer"):
        assert hook in theming, hook
    readme = (PACKAGE.parent / "README.md").read_text()
    assert "| `visualizer` |" in readme and "?sleep=visualizer" in readme and "Butterchurn" in readme
    assert "`pulsr_look`" in readme and "https://github.com/1337raspberry/pulsrweb" in readme
    claude = (PACKAGE.parent / "CLAUDE.md").read_text()
    assert re.search(r"visualizer 55", claude)


# -- the live sound from record-pi ------------------------------------------------------------------

LEVELS = {"rate": 20, "frames": [{"l": "AAECAw==", "r": "AAECAw==", "hi": 0.2}]}


def test_levels_go_on_to_the_page_and_mark_the_sound_live(make_viz):
    rig = make_viz()
    assert rig.state()["live"] is False
    response = rig.client.post("/api/events/visualizer", json={"event": "levels", "data": LEVELS}, headers=AUTH)
    assert response.status_code == 202
    assert "levels" in rig.emitted               # published for the display to forward, untouched
    assert rig.state()["live"] is True
    rig.now["t"] += 4
    assert rig.state()["live"] is False


def test_levels_alone_do_not_take_the_screen(make_viz):
    rig = make_viz()
    rig.client.post("/api/events/visualizer", json={"event": "levels", "data": LEVELS}, headers=AUTH)
    rig.tick()
    assert rig.holder() is None and rig.state()["playing"] is False


def test_the_page_feeds_levels_to_the_player_and_checks_what_it_is_sent():
    page = (WIDGET / "index.html").read_text()
    assert 'Foreground.on("levels"' in page and "data-viz-live" in page
    engine = (PACKAGE / "static" / "milkdrop" / "milkdrop.js").read_text()
    assert "feed: function (batch)" in engine and "LIVE_POINTS = 128" in engine and "window.atob" in engine


# -- pulsr ------------------------------------------------------------------------------------------

PULSR = PACKAGE / "static" / "pulsr"
PULSR_COMMIT = "5b3203cf07efc57cce7c3d125de1f8657601728d"


def test_pulsr_is_bundled_with_its_licences(make_builtin_app):
    assert (PULSR / "app" / "wallpaper.html").is_file()
    scripts = list((PULSR / "app" / "assets").glob("wallpaper-*.js"))
    assert len(scripts) == 1
    assert (PULSR / "app" / "THIRD_PARTY_LICENSES.txt").is_file()
    licence = (PULSR / "LICENSE.md").read_text(encoding="utf-8")
    assert "MIT License" in licence and "1337raspberry" in licence and PULSR_COMMIT in licence
    answer = make_builtin_app().test_client().get(f"/static/pulsr/app/assets/{scripts[0].name}")
    assert answer.status_code == 200
    assert answer.mimetype in ("text/javascript", "application/javascript")   # a module script of any other type is refused
