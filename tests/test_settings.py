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
    assert set(view) == {"theme", "appearance", "themes", "appearances", "grid", "widgets", "entries", "connections", "problems"}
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
        "widgets:\n  - {id: status, col: 1, row: 1, settings: {address: 10.0.0.5, token: hunter2}}\n"
    ).test_client()
    settings = c.get("/api/instances/status/settings").get_json()["settings"]
    assert "token" not in settings and settings["address"] == "10.0.0.5"
    saved = [e for e in c.get("/api/settings").get_json()["entries"] if e["widget_id"] == "status"][0]
    assert saved["settings"]["token"] == "hunter2"  # the settings page still needs it to save it back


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


# -- status from a status-pi --------------------------------------------------

PI_STATE = {
    "now": "2026-11-30T14:30:00-06:00",
    "home_assistant": {"mic_on": False},
    "events": [
        {"title": "Holiday", "start": "2026-11-30T00:00:00-06:00", "end": "2026-12-01T00:00:00-06:00", "all_day": True},
        {"title": "Design review", "start": "2026-11-30T14:00:00-06:00", "end": "2026-11-30T15:00:00-06:00", "all_day": False},
        {"title": "Later", "start": "2026-11-30T17:00:00-06:00", "end": "2026-11-30T18:00:00-06:00", "all_day": False},
        {"title": "Standup", "start": "2026-11-30T16:00:00-06:00", "end": "2026-11-30T16:15:00-06:00", "all_day": False},
    ],
    "status": {"text": "", "color": "amber", "expires_in": None},
    "timer": {"running": False, "paused": False, "label": "", "duration": 0, "seconds_left": 0},
}


# Home Assistant unreachable: the status-pi cannot vouch for the mic, so the calendar decides.
MIC_UNKNOWN = dict(PI_STATE, home_assistant={"connected": False, "state": None, "mic_on": None})


class PiOpener:
    def __init__(self, payload=PI_STATE):
        self.requests = []
        self.payload = payload
        self.fail = False

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        if self.fail:
            raise OSError("unreachable")
        return io.BytesIO(json.dumps(self.payload).encode())


@pytest.fixture
def status_app(make_builtin_app):
    app = make_builtin_app("widgets:\n  - {id: status, col: 1, row: 1, settings: {address: 10.0.0.5, token: hunter2}}\n")
    module = sys.modules["foreground_widget_status"]
    module.opener = PiOpener()
    return app.test_client(), module


@pytest.mark.parametrize(
    "address,url",
    [
        ("10.0.0.5", "http://10.0.0.5:8080/api/state"),
        (" status-pi.local/ ", "http://status-pi.local:8080/api/state"),
        ("10.0.0.5:9000", "http://10.0.0.5:9000/api/state"),
        ("https://pi.example", "https://pi.example/api/state"),
        ("", None),
    ],
)
def test_state_url(status_app, address, url):
    assert status_app[1].state_url(address) == url


def test_state_url_rejects_other_schemes(status_app):
    with pytest.raises(ValueError):
        status_app[1].state_url("ftp://10.0.0.5")


def test_from_status_pi_maps_meetings_status_and_timer(status_app):
    module = status_app[1]
    facts = module.from_status_pi(PI_STATE, 1000.0)
    assert facts["mic_live"] is False and facts["custom"] is None and facts["timer"] is None
    assert facts["meeting"] == {"title": "Design review", "ends_at": "2026-11-30T15:00:00-06:00"}
    assert facts["next_meeting"] == {"title": "Standup", "starts_at": "2026-11-30T16:00:00-06:00"}

    busy = dict(PI_STATE, home_assistant={"mic_on": True}, events=[],
                status={"text": "Focus", "color": "amber", "expires_in": 60},
                timer={"running": True, "paused": True, "seconds_left": 90})
    facts = module.from_status_pi(busy, 1000.0)
    assert facts["mic_live"] is True and facts["meeting"] is None and facts["next_meeting"] is None
    assert facts["custom"] == {"text": "Focus", "color": "amber", "expires_at": "1970-01-01T00:17:40+00:00"}
    assert facts["timer"] == {"ends_at": "1970-01-01T00:18:10+00:00", "paused": True}


@pytest.mark.parametrize("payload", [None, [], {}, {"events": "x", "now": 5, "status": [], "timer": "x"},
                                     {"now": "2026-11-30T14:30:00", "events": [{"start": "2026-11-30T14:00:00-06:00", "end": "x"}, 7]}])
def test_from_status_pi_survives_anything(status_app, payload):
    facts = status_app[1].from_status_pi(payload, 1000.0)
    assert facts == {"mic_live": None, "meeting": None, "next_meeting": None, "custom": None, "timer": None}


def test_poll_reads_the_status_pi_and_takes_the_screen_for_a_meeting(status_app):
    c, module = status_app
    module.opener = PiOpener(MIC_UNKNOWN)
    module.poll()
    request = module.opener.requests[0]
    assert request.full_url == "http://10.0.0.5:8080/api/state" and request.get_header("X-auth-token") == "hunter2"
    state = c.get("/api/widgets/status/state").get_json()
    assert state["state"] == "meeting" and state["meeting"]["title"] == "Design review"
    assert c.get("/api/state").get_json()["focus"]["holder"] == "status"


def test_failed_poll_changes_nothing(status_app):
    c, module = status_app
    module.opener = PiOpener(MIC_UNKNOWN)
    module.poll()
    module.opener.fail = True
    module.poll()
    assert c.get("/api/widgets/status/state").get_json()["state"] == "meeting"


def test_poll_does_nothing_without_an_address(make_builtin_app):
    make_builtin_app()
    module = sys.modules["foreground_widget_status"]
    module.opener = PiOpener()
    module.poll()
    assert module.opener.requests == []



# The status-pi decides what "busy" means with its own "Busy when the state is" setting and reports
# the outcome as mic_on. Foreground follows that outcome and never reads the entity's state itself.
@pytest.mark.parametrize(
    "home_assistant,holder,state",
    [
        ({"state": "on", "mic_on": True}, "status", "busy"),
        ({"state": "Phillip's AirPods", "mic_on": True}, "status", "busy"),   # busy_match: none_of
        ({"state": "Inactive", "mic_on": False}, None, "free"),
        ({"state": "on", "mic_on": False}, None, "free"),                      # "on" listed under none_of
        ({"state": "unavailable", "mic_on": None}, None, "free"),
    ],
)
def test_screen_follows_the_status_pi_busy_rule(status_app, home_assistant, holder, state):
    c, module = status_app
    module.opener = PiOpener(dict(PI_STATE, events=[], home_assistant=home_assistant))
    module.poll()
    assert c.get("/api/widgets/status/state").get_json()["state"] == state
    assert c.get("/api/state").get_json()["focus"]["holder"] == holder


# With a mic it can read, the status-pi ignores the calendar when deciding busy or free, and so does
# Foreground. PI_STATE has "Design review" under way.
@pytest.mark.parametrize(
    "mic_on,holder,state",
    [
        (True, "status", "busy"),
        (False, None, "free"),        # the meeting ended early, or has not been joined
        (None, "status", "meeting"),  # mic unknown: fall back to the calendar, as the status-pi does
    ],
)
def test_a_known_mic_outranks_the_calendar(status_app, mic_on, holder, state):
    c, module = status_app
    module.opener = PiOpener(dict(PI_STATE, home_assistant={"mic_on": mic_on}))
    module.poll()
    answer = c.get("/api/widgets/status/state").get_json()
    assert answer["state"] == state and answer["meeting"]["title"] == "Design review"
    assert c.get("/api/state").get_json()["focus"]["holder"] == holder


def test_screen_is_released_when_the_mic_goes_off_before_the_meeting_ends(status_app):
    c, module = status_app
    module.opener = PiOpener(dict(PI_STATE, home_assistant={"mic_on": True}))
    module.poll()
    assert c.get("/api/state").get_json()["focus"]["holder"] == "status"
    module.opener = PiOpener(PI_STATE)  # mic off, "Design review" still on the calendar
    module.poll()
    assert c.get("/api/widgets/status/state").get_json()["state"] == "free"
    assert c.get("/api/state").get_json()["focus"]["holder"] is None
