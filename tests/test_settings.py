"""The settings page's API, and the config and manifest features behind it."""
import io
import json
import sys

import pytest
import yaml

from foreground.config import SAVED_HEADER, load_config
from foreground.manifest import ManifestError, load_manifest

PLACED = """# my notes
widgets:
  - {id: good-backend, col: 1, row: 1}
"""


def entry(widget_id, mode="grid", col=1, row=1, width=1, height=1, settings=None, priority=None):
    return {
        "widget_id": widget_id, "mode": mode, "col": col, "row": row, "width": width, "height": height,
        "priority": priority, "settings": settings or {},
    }


def put(client, widgets, grid=None):
    body = {"widgets": widgets}
    if grid:
        body["grid"] = grid
    return client.put("/api/settings", json=body)


def instances(client):
    return {i["instance_id"]: i for i in client.get("/api/state").get_json()["instances"]}


# -- manifest -----------------------------------------------------------------


def test_manifest_reads_the_fields_the_settings_page_uses(tmp_widget):
    m = load_manifest(tmp_widget("w", (
        "id: w\nname: W\nmultiple: true\nsettings:\n"
        "  units: {type: str, default: a, choices: [a, b], label: Units, help: Pick one.}\n"
        "  token: {type: str, secret: true}\n"
        "  zone: {type: str, format: timezone}\n"
    )))
    assert m.multiple is True
    units = m.settings["units"]
    assert (units.label, units.help, units.choices) == ("Units", "Pick one.", ("a", "b"))
    assert m.settings["token"].secret is True and m.settings["zone"].format == "timezone"


def test_manifest_defaults_for_the_new_fields(tmp_widget):
    m = load_manifest(tmp_widget("w", "id: w\nname: W\nsettings:\n  x: {type: int}\n"))
    x = m.settings["x"]
    assert m.multiple is False and (x.label, x.help, x.choices, x.secret, x.format) == ("", "", (), False, "")


def test_manifest_options_format_names_a_route_of_the_widget(tmp_widget):
    m = load_manifest(tmp_widget("w", "id: w\nname: W\nsettings:\n  pick: {type: list, format: \"options:found/lights\"}\n"))
    assert m.settings["pick"].format == "options:found/lights"


@pytest.mark.parametrize("spec", [
    "{type: str, format: \"options:lights\"}",          # only a list is ticked from options
    "{type: list, format: \"options:\"}",
    "{type: list, format: \"options:../api\"}",
    "{type: list, format: \"options:/lights\"}",
    "{type: list, format: \"options:a?b\"}",
])
def test_manifest_refuses_a_bad_options_format(tmp_widget, spec):
    with pytest.raises(ManifestError):
        load_manifest(tmp_widget("w", f"id: w\nname: W\nsettings:\n  pick: {spec}\n"))


def test_manifest_choices_must_be_a_list(tmp_widget):
    with pytest.raises(ManifestError):
        load_manifest(tmp_widget("w", "id: w\nname: W\nsettings:\n  x: {type: str, choices: nope}\n"))


# -- config -------------------------------------------------------------------


def test_switched_off_entry_keeps_its_settings_and_takes_no_cell(write_config, manifests):
    cfg = load_config(write_config(
        "widgets:\n"
        "  - {id: iframe, enabled: false, col: 1, row: 1, settings: {url: 'http://a'}}\n"
        "  - {id: clock, col: 1, row: 1}\n"
    ), manifests, env={})
    assert cfg.problems == () and [p.instance_id for p in cfg.placements] == ["clock"]
    assert cfg.disabled == frozenset({"iframe"})
    off = cfg.entries[0]
    assert (off["mode"], off["instance_id"], off["col"], off["settings"]["url"]) == ("off", None, 1, "http://a")


def test_switched_off_entry_may_lack_a_required_setting(write_config, manifests):
    cfg = load_config(write_config("widgets:\n  - {id: iframe, enabled: false}\n"), manifests, env={})
    assert cfg.problems == () and cfg.entries[0]["mode"] == "off"


def test_switched_off_copy_does_not_take_an_instance_number(write_config, manifests):
    cfg = load_config(write_config(
        "widgets:\n"
        "  - {id: iframe, enabled: false, settings: {url: 'http://a'}}\n"
        "  - {id: iframe, col: 1, row: 1, settings: {url: 'http://b'}}\n"
    ), manifests, env={})
    assert [p.instance_id for p in cfg.placements] == ["iframe"] and cfg.disabled == frozenset()


def test_entry_without_col_and_row_is_full_screen_only(write_config, manifests):
    cfg = load_config(write_config("widgets:\n  - {id: now-playing, settings: {history_size: 5}}\n"), manifests, env={})
    placement = cfg.placements[0]
    assert cfg.problems == () and (placement.col, placement.row, placement.width, placement.height) == (None,) * 4
    assert placement.settings["history_size"] == 5 and cfg.entries[0]["mode"] == "fullscreen"


def test_entry_with_only_a_column_is_still_a_problem(write_config, manifests):
    cfg = load_config(write_config("widgets:\n  - {id: clock, col: 1}\n"), manifests, env={})
    assert cfg.placements == () and "whole numbers" in cfg.problems[0]


def test_setting_outside_its_choices_is_reported(write_config, tmp_widget):
    manifests = {"w": load_manifest(tmp_widget("w", "id: w\nname: W\nsettings:\n  units: {type: str, default: a, choices: [a, b]}\n"))}
    cfg = load_config(write_config("widgets:\n  - {id: w, col: 1, row: 1, settings: {units: c}}\n"), manifests, env={})
    assert cfg.placements == () and "must be one of a, b" in cfg.problems[0]


# -- registry -----------------------------------------------------------------


def test_switched_off_widget_has_no_instance_and_cannot_claim(make_registry, write_config, arbiter):
    reg = make_registry(config=write_config("widgets:\n  - {id: good-backend, enabled: false}\n"))
    assert "good-backend" not in reg.instances and "scheduled" in reg.instances
    reg.dispatch_event("good-backend", "ping", {})
    assert arbiter.holder() is None


def test_full_screen_only_entry_is_an_unplaced_instance_with_its_settings(make_registry, write_config):
    reg = make_registry(config=write_config("widgets:\n  - {id: good-backend, settings: {greeting: hi}}\n"))
    instance = reg.instances["good-backend"]
    assert instance.placed is False and instance.settings["greeting"] == "hi"


# -- GET /api/settings --------------------------------------------------------


def test_settings_page_is_served(client):
    r = client.get("/settings")
    assert r.status_code == 200 and b"/static/settings.js" in r.data


def test_control_page_links_to_settings(client):
    assert b'href="/settings"' in client.get("/control").data


def test_get_settings_describes_widgets_and_entries(make_app):
    c = make_app(config_text=PLACED).test_client()
    view = c.get("/api/settings").get_json()
    assert set(view) == {"theme", "appearance", "themes", "appearances", "grid", "widgets", "entries", "connections", "sleep", "fan", "problems"}
    assert [w["id"] for w in view["widgets"]] == ["good-backend", "scheduled"]  # failed widgets are left out
    spec = view["widgets"][0]["settings"][0]
    assert spec == {
        "key": "greeting", "type": "str", "default": "hello", "required": False,
        "label": "", "help": "", "choices": [], "secret": False, "format": "",
    }
    assert view["entries"] == [{
        "widget_id": "good-backend", "instance_id": "good-backend", "mode": "grid",
        "col": 1, "row": 1, "width": 1, "height": 1, "priority": None, "settings": {"greeting": "hello"},
    }]


def test_get_settings_offers_a_widgets_setup_page(make_app):
    view = make_app(config_text=PLACED).test_client().get("/api/settings").get_json()
    setups = {w["id"]: w["setup"] for w in view["widgets"]}
    assert setups == {"good-backend": {"label": "Set up", "path": "setup"}, "scheduled": None}


# -- PUT /api/settings --------------------------------------------------------


def test_save_writes_the_file_and_applies_it_without_a_restart(make_app, config_dir):
    c = make_app(config_text=PLACED).test_client()
    r = put(c, [
        entry("good-backend", col=2, row=2, width=2, settings={"greeting": "hi"}),
        entry("scheduled", mode="off"),
    ], grid={"columns": 5, "rows": 4})
    assert r.status_code == 200
    now = instances(c)
    assert (now["good-backend"]["col"], now["good-backend"]["row"], now["good-backend"]["width"]) == (2, 2, 2)
    assert "scheduled" not in now
    assert c.get("/api/state").get_json()["grid"] == {"columns": 5, "rows": 4}
    assert c.get("/api/instances/good-backend/settings").get_json()["settings"] == {"greeting": "hi"}

    text = (config_dir / "foreground.yaml").read_text()
    assert text.startswith(SAVED_HEADER)
    saved = yaml.safe_load(text)
    assert saved["grid"] == {"columns": 5, "rows": 4}
    assert saved["widgets"][0] == {"id": "good-backend", "col": 2, "row": 2, "width": 2, "height": 1, "settings": {"greeting": "hi"}}
    assert saved["widgets"][1] == {"id": "scheduled", "enabled": False, "col": 1, "row": 1, "width": 1, "height": 1}
    assert [e["mode"] for e in r.get_json()["entries"]] == ["grid", "off"]


def test_saved_file_loads_the_same_after_a_restart(make_app):
    c = make_app(config_text=PLACED).test_client()
    put(c, [entry("good-backend", col=3), entry("scheduled", mode="fullscreen")])
    before = instances(c)
    assert instances(make_app().test_client()) == before
    assert before["scheduled"]["placed"] is False


def test_hand_written_file_is_backed_up_once(make_app, config_dir):
    c = make_app(config_text=PLACED).test_client()
    put(c, [entry("good-backend")])
    backup = config_dir / "foreground.yaml.bak"
    assert backup.read_text() == PLACED
    put(c, [entry("good-backend", col=2)])
    assert backup.read_text() == PLACED  # the second save must not replace it with a file the page wrote


def test_theme_in_the_file_survives_a_save(make_app, config_dir):
    c = make_app(config_text="theme: light\n" + PLACED).test_client()
    put(c, [entry("good-backend")])
    saved = yaml.safe_load((config_dir / "foreground.yaml").read_text())
    # "theme: light" is the old spelling of the appearance; a save rewrites it in the new form.
    assert (saved["theme"], saved["appearance"]) == ("dusk", "light")
    state = c.get("/api/state").get_json()
    assert (state["theme"], state["appearance"]) == ("dusk", "light")


@pytest.mark.parametrize(
    "widgets,needle",
    [
        ([entry("good-backend"), entry("scheduled")], "overlaps"),
        ([entry("good-backend", col=9)], "outside"),
        ([entry("good-backend", col=None)], "whole numbers"),
        ([entry("good-backend", settings={"greeting": 5})], "must be of type str"),
        ([entry("nope")], "unknown widget"),
    ],
)
def test_unsound_save_is_refused_and_changes_nothing(make_app, config_dir, widgets, needle):
    c = make_app(config_text=PLACED).test_client()
    r = put(c, widgets)
    assert r.status_code == 400 and any(needle in p for p in r.get_json()["problems"])
    assert (config_dir / "foreground.yaml").read_text() == PLACED
    assert instances(c)["good-backend"]["col"] == 1


@pytest.mark.parametrize(
    "body",
    [None, [], {}, {"widgets": "x"}, {"widgets": [{"widget_id": "good-backend", "mode": "sideways", "settings": {}}]},
     {"widgets": [{"mode": "grid"}]}, {"widgets": [{"widget_id": "good-backend", "mode": "grid", "settings": []}]}],
)
def test_malformed_save_is_a_400(client, body):
    assert client.put("/api/settings", json=body).status_code == 400


def test_save_tells_open_pages_to_reload(make_app):
    app = make_app(config_text=PLACED)
    c = app.test_client()
    fg = app.extensions["foreground"]
    subscription = fg.bus.subscribe()
    boot_before = c.get("/api/state").get_json()["boot_id"]
    put(c, [entry("good-backend", col=2)])
    message = subscription.get(1)
    assert (message.topic, message.event) == ("core", "reload")
    assert c.get("/api/state").get_json()["boot_id"] != boot_before


def test_switching_off_the_widget_on_screen_gives_the_screen_back(make_app):
    c = make_app(config_text=PLACED).test_client()
    c.post("/api/control/show", json={"instance_id": "good-backend"})
    assert c.get("/api/state").get_json()["focus"]["holder"] == "good-backend"
    put(c, [entry("good-backend", mode="off")])
    assert c.get("/api/state").get_json()["focus"]["holder"] is None


def test_widget_backend_still_answers_after_a_save(make_app):
    c = make_app(config_text=PLACED).test_client()
    put(c, [entry("good-backend", col=2)])
    assert c.get("/api/widgets/good-backend/hello").status_code == 200


def test_secret_settings_are_not_sent_to_the_widget_page(make_builtin_app):
    c = make_builtin_app(
        "widgets:\n  - {id: jellyfin, col: 1, row: 1, settings: {address: 10.0.0.5, api_key: hunter2}}\n"
    ).test_client()
    settings = c.get("/api/instances/jellyfin/settings").get_json()["settings"]
    assert "api_key" not in settings and settings["address"] == "10.0.0.5"
    saved = [e for e in c.get("/api/settings").get_json()["entries"] if e["widget_id"] == "jellyfin"][0]
    assert saved["settings"]["api_key"] == "hunter2"  # the settings page still needs it to save it back


def test_a_second_web_page_can_be_added_from_the_settings_page(make_builtin_app):
    c = make_builtin_app("widgets:\n  - {id: iframe, col: 1, row: 1, settings: {url: 'http://a'}}\n").test_client()
    view = c.get("/api/settings").get_json()
    assert [w["multiple"] for w in view["widgets"] if w["id"] == "iframe"] == [True]
    r = put(c, [entry("iframe", settings={"url": "http://a"}), entry("iframe", col=2, settings={"url": "http://b"})])
    assert r.status_code == 200
    assert c.get("/api/instances/iframe-2/settings").get_json()["settings"]["url"] == "http://b"
    assert put(c, [entry("iframe", settings={"url": "http://a"}), entry("iframe", col=2)]).status_code == 400  # no address


# -- weather by ZIP code ------------------------------------------------------

FORECAST = (__import__("pathlib").Path(__file__).parent / "fixtures" / "open_meteo.json").read_bytes()
PLACES = {"results": [
    {"name": "Elsewhere", "latitude": 1.0, "longitude": 2.0, "postcodes": ["60699"]},
    {"name": "Chicago", "latitude": 41.85, "longitude": -87.65, "postcodes": ["60601", "60602"]},
]}


class WebOpener:
    """Answers the geocoder and the forecast service, and records what was asked."""

    def __init__(self, places=PLACES):
        self.urls = []
        self.places = places

    def __call__(self, url, timeout=None):
        self.urls.append(url)
        if "geocoding-api" in url:
            return io.BytesIO(json.dumps(self.places).encode())
        return io.BytesIO(FORECAST)


def weather_app(make_builtin_app, settings):
    app = make_builtin_app(f"widgets:\n  - {{id: weather, col: 1, row: 1, settings: {json.dumps(settings)}}}\n")
    module = sys.modules["foreground_widget_weather"]
    module.opener = WebOpener()
    return app.test_client(), module


def test_weather_finds_the_place_from_a_zip_code_once(make_builtin_app):
    c, module = weather_app(make_builtin_app, {"zip": "60601"})
    module.clock = lambda: 1000.0
    r = c.get("/api/widgets/weather/forecast?instance=weather").get_json()
    assert r["error"] is None and r["data"]["place"] == "Chicago"
    geocode, forecast = module.opener.urls
    assert "name=60601" in geocode and "countryCode=US" in geocode
    assert "latitude=41.85" in forecast and "longitude=-87.65" in forecast
    module.clock = lambda: 1000.0 + 3600
    c.get("/api/widgets/weather/forecast?instance=weather")
    assert len([u for u in module.opener.urls if "geocoding-api" in u]) == 1  # the place is remembered


def test_weather_reports_an_unknown_zip_code(make_builtin_app):
    c, module = weather_app(make_builtin_app, {"zip": "00000"})
    module.opener = WebOpener(places={})
    r = c.get("/api/widgets/weather/forecast?instance=weather").get_json()
    assert r["data"] is None and "no place found" in r["error"]


def test_weather_without_any_location_says_what_to_set(make_builtin_app):
    c, _ = weather_app(make_builtin_app, {})
    r = c.get("/api/widgets/weather/forecast?instance=weather").get_json()
    assert r["data"] is None and "ZIP code" in r["error"]


def test_changing_the_zip_code_on_the_settings_page_drops_the_cached_forecast(make_builtin_app):
    c, module = weather_app(make_builtin_app, {"zip": "60601"})
    c.get("/api/widgets/weather/forecast?instance=weather")
    put(c, [entry("weather", settings={"zip": "60699"})])
    r = c.get("/api/widgets/weather/forecast?instance=weather").get_json()
    assert r["data"]["place"] == "Elsewhere" and "latitude=1.0" in module.opener.urls[-1]


# -- the sleep schedule ---------------------------------------------------------

SLEEPY = "sleep:\n  show: logo\n  times:\n    - {start: '22:30', end: '07:00'}\nwidgets:\n  - {id: good-backend, col: 1, row: 1}\n"
EVERY_DAY = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def save(client, **extra):
    view = client.get("/api/settings").get_json()
    body = {"grid": view["grid"], "widgets": [dict(e) for e in view["entries"]], **extra}
    return client.put("/api/settings", json=body)


def test_settings_view_carries_the_schedule(make_app, sleep_clock):
    sleep_clock.set("2026-12-04 21:14")
    view = make_app(config_text=SLEEPY).test_client().get("/api/settings").get_json()["sleep"]
    assert view["show"] == "logo" and view["server_time"] == "21:14"
    assert view["times"] == [{"start": "22:30", "end": "07:00", "days": EVERY_DAY}]
    assert [s["id"] for s in view["shows"]] == ["black", "logo", "starfield", "visualizer"]
    assert all(s["name"] and s["description"] for s in view["shows"])


def test_saving_a_schedule_writes_it_and_applies_at_once(make_app, config_dir, sleep_clock):
    sleep_clock.set("2026-12-05 23:00")   # a Saturday
    c = make_app(config_text=PLACED).test_client()
    schedule = {"show": "starfield", "times": [{"start": "22:00", "end": "06:00", "days": ["sat", "sun"]}]}
    assert save(c, sleep=schedule).status_code == 200
    assert yaml.safe_load((config_dir / "foreground.yaml").read_text())["sleep"] == schedule
    assert c.get("/api/state").get_json()["sleep"] == {"asleep": True, "show": "starfield", "until": "06:00"}


def test_saving_without_a_schedule_keeps_it_and_quotes_its_times(make_app, config_dir):
    c = make_app(config_text="sleep:\n  times:\n    - {start: 22:30, end: 07:00}\n" + PLACED).test_client()
    before = c.get("/api/settings").get_json()["sleep"]["times"]
    assert save(c).status_code == 200
    text = (config_dir / "foreground.yaml").read_text()
    # PyYAML quotes "22:30", which would read back as a number, and leaves 07:00 bare: it reads back as text.
    assert "'22:30'" in text
    assert {k: v for k, v in yaml.safe_load(text)["sleep"]["times"][0].items() if k != "days"} == {"start": "22:30", "end": "07:00"}
    assert c.get("/api/settings").get_json()["sleep"]["times"] == before == [{"start": "22:30", "end": "07:00", "days": EVERY_DAY}]


def test_saving_without_a_schedule_adds_no_section(make_app, config_dir):
    c = make_app(config_text=PLACED).test_client()
    assert save(c).status_code == 200
    assert "sleep" not in yaml.safe_load((config_dir / "foreground.yaml").read_text())


@pytest.mark.parametrize("schedule, needle", [
    ([], '"sleep" must be a JSON object'),
    ({"show": "disco", "times": []}, None),
    ({"show": "black", "times": [{"start": "22:00", "end": "22:00"}]}, None),
])
def test_a_bad_schedule_is_refused_and_changes_nothing(make_app, config_dir, schedule, needle):
    c = make_app(config_text=SLEEPY).test_client()
    r = save(c, sleep=schedule)
    assert r.status_code == 400
    if needle:
        assert needle in r.get_json()["error"]
    else:
        assert r.get_json()["error"] == "not saved" and any(p.startswith("sleep") for p in r.get_json()["problems"])
    assert (config_dir / "foreground.yaml").read_text() == SLEEPY


def test_removing_every_sleep_time_stops_sleep(make_app, sleep_clock):
    sleep_clock.set("2026-12-04 23:00")
    c = make_app(config_text=SLEEPY).test_client()
    assert c.get("/api/state").get_json()["sleep"]["asleep"] is True
    assert save(c, sleep={"show": "logo", "times": []}).status_code == 200
    assert c.get("/api/state").get_json()["sleep"]["asleep"] is False
