"""The cameras widget: Home Assistant camera pictures on a card, and a takeover on a ring or motion."""
import json
import sys
import urllib.error

import pytest

from tests.conftest import Raw

CONNECTION = "connections:\n  home_assistant: {url: ha.local, token: abc}\n"
JPEG = b"\xff\xd8\xff\xe0jpeg"
NOW = 1796070600.0

# What the discovery template renders: every camera, binary sensor and event entity, with its device and area.
FOUND = [
    {"id": "camera.front_door", "name": "Front Door", "class": "", "device": "d1", "area": "porch"},
    {"id": "camera.driveway", "name": "Driveway", "class": "", "device": "d2", "area": "drive"},
    {"id": "binary_sensor.front_door_motion", "name": "Front Door Motion", "class": "motion", "device": "d1", "area": "porch"},
    {"id": "event.front_door_ding", "name": "Front Door Ding", "class": "doorbell", "device": "d1", "area": "porch"},
    {"id": "binary_sensor.driveway_person", "name": "Driveway Person", "class": "occupancy", "device": "d2", "area": "drive"},
    {"id": "binary_sensor.hall_motion", "name": "Hall Motion", "class": "motion", "device": "d3", "area": "hall"},
    {"id": "binary_sensor.kitchen_window", "name": "Kitchen Window", "class": "window", "device": "d4", "area": "kitchen"},
    {"id": "binary_sensor.porch_visitor", "name": "Porch Visitor", "class": "", "device": "d5", "area": "porch"},
]


def config(settings, connection=True):
    return (CONNECTION if connection else "") + f"widgets:\n  - {{id: cameras, col: 1, row: 1, settings: {json.dumps(settings)}}}\n"


def entity(entity_id, state):
    return {"entity_id": entity_id, "state": state, "attributes": {}}


@pytest.fixture
def cams(make_builtin_app, ha):
    """make(settings) -> (app, client, module, ha), Home Assistant answering with FOUND and everything quiet."""

    def make(settings=None, connection=True):
        settings = {"cameras": ["camera.front_door", "camera.driveway"]} if settings is None else settings
        app = make_builtin_app(config(settings, connection))
        module = sys.modules["foreground_widget_cameras"]
        module.clock = lambda: NOW
        ha.answers["/api/template"] = Raw(json.dumps(FOUND).encode())
        for item in FOUND:
            quiet = "off" if item["id"].startswith("binary_sensor.") else "2026-12-01T10:00:00.000+00:00"
            ha.answers["/api/states/" + item["id"]] = entity(item["id"], quiet)
        for camera in ("camera.front_door", "camera.driveway"):
            ha.answers["/api/camera_proxy/" + camera] = Raw(JPEG + camera.encode(), "image/jpeg")
        return app, app.test_client(), module, ha

    return make


def holder(c):
    return c.get("/api/state").get_json()["focus"]["holder"]


def state(c):
    return c.get("/api/widgets/cameras/state?instance=cameras").get_json()


def set_state(ha, entity_id, value):
    ha.answers["/api/states/" + entity_id] = entity(entity_id, value)


def alerts(app):
    sub = app.extensions["foreground"].bus.subscribe()
    return lambda: [m.data for m in (sub.get(0.02) for _ in range(6)) if m and m.topic == "cameras" and m.event == "alert"]


# -- what counts as a ring and as motion ----------------------------------------------

@pytest.mark.parametrize(
    "found,kind",
    [
        ({"id": "event.front_door_ding", "class": "doorbell"}, "ring"),
        ({"id": "event.front_door_motion", "class": "motion"}, "motion"),
        ({"id": "event.button", "class": "button"}, None),
        ({"id": "binary_sensor.front_door_motion", "class": "motion"}, "motion"),
        ({"id": "binary_sensor.person", "class": "occupancy"}, "motion"),
        ({"id": "binary_sensor.porch_visitor", "class": ""}, "ring"),
        ({"id": "binary_sensor.g4_doorbell", "class": "occupancy"}, "ring"),
        ({"id": "binary_sensor.front_doorbell_motion", "class": "motion"}, "motion"),
        ({"id": "binary_sensor.front_ding", "class": None}, "ring"),
        ({"id": "binary_sensor.parking", "class": ""}, None),
        ({"id": "binary_sensor.kitchen_window", "class": "window"}, None),
        ({"id": "camera.front_door", "class": ""}, None),
        ({"id": 5}, None),
    ],
)
def test_kind(cams, found, kind):
    module = cams()[2]
    assert module.kind(found) == kind


# -- the settings page ----------------------------------------------------------------

def test_cameras_are_picked_from_home_assistant(cams):
    manifest = cams()[0].extensions["foreground"].registry.manifests["cameras"]
    assert manifest.settings["cameras"].format == "entity:camera"
    assert manifest.settings["takeover"].choices == ("both", "ring", "motion", "none")
    assert manifest.priority == 70  # under Focus (80), over Now Playing (50)


def test_triggers_offers_rings_and_motion_with_their_camera(cams):
    c = cams()[1]
    answer = c.get("/api/widgets/cameras/triggers").get_json()
    assert answer["ok"] is True and answer["error"] is None
    offered = {e["id"]: e["detail"] for e in answer["entities"]}
    assert offered == {
        "event.front_door_ding": "Doorbell, Front Door",
        "binary_sensor.front_door_motion": "Motion, Front Door",
        "binary_sensor.driveway_person": "Motion, Driveway",
        "binary_sensor.hall_motion": "Motion",
        "binary_sensor.porch_visitor": "Doorbell",
    }
    assert answer["entities"][0]["id"] == "event.front_door_ding"  # rings first


def test_triggers_without_the_connection_says_what_to_do(cams):
    answer = cams(connection=False)[1].get("/api/widgets/cameras/triggers").get_json()
    assert answer["ok"] is False and "Home Assistant" in answer["error"]


def test_discovery_falls_back_to_states_when_templates_are_refused(cams):
    app, c, module, ha = cams()
    ha.answers["/api/template"] = urllib.error.HTTPError("u", 403, "Forbidden", {}, None)
    ha.answers["/api/states"] = [
        {"entity_id": "camera.front_door", "state": "idle", "attributes": {"friendly_name": "Front Door"}},
        {"entity_id": "event.front_door_ding", "state": "x", "attributes": {"device_class": "doorbell", "friendly_name": "Ding"}},
        {"entity_id": "light.porch", "state": "on", "attributes": {}},
    ]
    offered = c.get("/api/widgets/cameras/triggers").get_json()["entities"]
    assert offered == [{"id": "event.front_door_ding", "name": "Ding", "detail": "Doorbell"}]


# -- the card -------------------------------------------------------------------------

def test_state_names_the_cameras(cams):
    s = state(cams()[1])
    assert s["configured"] is True and s["missing"] is None
    assert s["cameras"] == [{"id": "camera.front_door", "name": "Front Door"}, {"id": "camera.driveway", "name": "Driveway"}]
    assert s["takeover"] == "both" and s["refresh_seconds"] == 3 and s["takeover_seconds"] == 30 and s["alert"] is None


def test_state_says_what_is_missing(cams):
    assert state(cams(connection=False)[1])["missing"] == "connection"


def test_state_without_cameras_says_so(cams):
    assert state(cams({})[1])["missing"] == "cameras"


def test_state_of_an_unknown_placement_is_404(cams):
    assert cams()[1].get("/api/widgets/cameras/state?instance=nope").status_code == 404


def test_snapshot_comes_through_foreground_with_the_token(cams):
    app, c, module, ha = cams()
    r = c.get("/api/widgets/cameras/snapshot?instance=cameras&camera=camera.front_door")
    assert r.status_code == 200 and r.data == JPEG + b"camera.front_door"
    assert r.mimetype == "image/jpeg" and "no-store" in r.headers["Cache-Control"]
    asked = [q for q in ha.requests if "camera_proxy" in q.full_url]
    assert asked[0].full_url == "http://ha.local:8123/api/camera_proxy/camera.front_door"
    assert asked[0].get_header("Authorization") == "Bearer abc"
    assert b"abc" not in r.data and "abc" not in str(r.headers)


def test_snapshot_only_serves_the_placements_own_cameras(cams):
    c = cams({"cameras": ["camera.front_door"]})[1]
    assert c.get("/api/widgets/cameras/snapshot?instance=cameras&camera=camera.driveway").status_code == 404
    assert c.get("/api/widgets/cameras/snapshot?instance=nope&camera=camera.front_door").status_code == 404


def test_snapshot_without_the_connection_is_503(cams):
    c = cams(connection=False)[1]
    assert c.get("/api/widgets/cameras/snapshot?instance=cameras&camera=camera.front_door").status_code == 503


def test_snapshot_that_home_assistant_cannot_give_is_502(cams):
    app, c, module, ha = cams()
    ha.answers["/api/camera_proxy/camera.front_door"] = urllib.error.URLError("down")
    r = c.get("/api/widgets/cameras/snapshot?instance=cameras&camera=camera.front_door")
    assert r.status_code == 502 and b"abc" not in r.data


def test_snapshots_are_shared_for_a_second(cams):
    app, c, module, ha = cams()
    url = "/api/widgets/cameras/snapshot?instance=cameras&camera=camera.front_door"
    c.get(url)
    c.get(url)
    assert len([q for q in ha.requests if "camera_proxy" in q.full_url]) == 1
    module.clock = lambda: NOW + 1.5
    c.get(url)
    assert len([q for q in ha.requests if "camera_proxy" in q.full_url]) == 2


# -- takeovers ------------------------------------------------------------------------

def test_the_first_poll_only_learns_what_is_on(cams):
    app, c, module, ha = cams()
    set_state(ha, "binary_sensor.front_door_motion", "on")
    module.poll()
    assert holder(c) is None and state(c)["alert"] is None


def test_motion_takes_the_screen_for_the_set_time_and_names_its_camera(cams):
    app, c, module, ha = cams({"cameras": ["camera.front_door", "camera.driveway"], "takeover_seconds": 20})
    now = [0.0]
    app.extensions["foreground"].arbiter._clock = lambda: now[0]
    told = alerts(app)
    module.poll()
    set_state(ha, "binary_sensor.driveway_person", "on")
    module.poll()
    assert holder(c) == "cameras"
    assert told() == [{"instance": "cameras", "kind": "motion", "camera": "camera.driveway", "takeover": True}]
    assert state(c)["alert"] == {"kind": "motion", "camera": "camera.driveway", "age": 0.0}
    now[0] = 21.0
    assert holder(c) is None


def test_a_ring_on_an_event_entity_takes_the_screen(cams):
    app, c, module, ha = cams()
    module.poll()
    set_state(ha, "event.front_door_ding", "2026-12-06T03:00:00.000+00:00")
    module.poll()
    assert holder(c) == "cameras" and state(c)["alert"]["kind"] == "ring"
    assert state(c)["alert"]["camera"] == "camera.front_door"


def test_an_event_entity_that_comes_back_with_the_same_time_is_not_a_ring(cams):
    app, c, module, ha = cams()
    module.poll()
    set_state(ha, "event.front_door_ding", "unavailable")
    module.poll()
    set_state(ha, "event.front_door_ding", "2026-12-01T10:00:00.000+00:00")
    module.poll()
    assert holder(c) is None


def test_the_first_ring_after_home_assistant_restarts_counts(cams):
    app, c, module, ha = cams()
    set_state(ha, "event.front_door_ding", "unknown")
    module.poll()
    set_state(ha, "event.front_door_ding", "2026-12-06T03:00:00.000+00:00")
    module.poll()
    assert holder(c) == "cameras"


@pytest.mark.parametrize(
    "takeover,entity_id,value,takes",
    [
        ("ring", "binary_sensor.front_door_motion", "on", False),
        ("ring", "event.front_door_ding", "2026-12-06T03:00:00+00:00", True),
        ("motion", "event.front_door_ding", "2026-12-06T03:00:00+00:00", False),
        ("motion", "binary_sensor.front_door_motion", "on", True),
        ("none", "binary_sensor.front_door_motion", "on", False),
        ("both", "binary_sensor.front_door_motion", "on", True),
    ],
)
def test_the_takeover_setting_picks_what_takes_the_screen(cams, takeover, entity_id, value, takes):
    app, c, module, ha = cams({"cameras": ["camera.front_door"], "takeover": takeover})
    told = alerts(app)
    module.poll()
    set_state(ha, entity_id, value)
    module.poll()
    assert (holder(c) == "cameras") is takes
    assert [a["takeover"] for a in told()] == [takes]  # the card still marks the camera


def test_without_chosen_triggers_only_sensors_on_a_cameras_device_are_watched(cams):
    app, c, module, ha = cams({"cameras": ["camera.front_door"]})
    module.poll()
    watched = {q.full_url.rsplit("/", 1)[1] for q in ha.requests if "/api/states/" in q.full_url}
    assert watched == {"binary_sensor.front_door_motion", "event.front_door_ding"}


def test_chosen_triggers_are_matched_to_a_camera_by_device_then_area_then_the_first(cams):
    settings = {"cameras": ["camera.driveway", "camera.front_door"],
                "triggers": ["binary_sensor.porch_visitor", "binary_sensor.hall_motion", "binary_sensor.driveway_person"]}
    app, c, module, ha = cams(settings)
    told = alerts(app)
    module.poll()
    for entity_id in settings["triggers"]:
        set_state(ha, entity_id, "on")
    module.poll()
    got = {(a["kind"], a["camera"]) for a in told()}
    assert got == {("ring", "camera.front_door"), ("motion", "camera.driveway")}
    watched = {q.full_url.rsplit("/", 1)[1] for q in ha.requests if "/api/states/" in q.full_url}
    assert "binary_sensor.front_door_motion" not in watched  # chosen triggers replace the automatic ones


def test_a_ring_lifts_a_dismissed_motion_takeover(cams):
    app, c, module, ha = cams()
    module.poll()
    set_state(ha, "binary_sensor.front_door_motion", "on")
    module.poll()
    c.post("/api/control/dismiss")
    assert holder(c) is None
    set_state(ha, "binary_sensor.front_door_motion", "off")
    module.poll()
    set_state(ha, "binary_sensor.front_door_motion", "on")
    module.poll()
    assert holder(c) is None  # more motion stays dismissed
    set_state(ha, "event.front_door_ding", "2026-12-06T03:00:00+00:00")
    module.poll()
    assert holder(c) == "cameras"


def test_focus_outranks_a_ring(make_builtin_app, ha):
    text = CONNECTION + (
        "widgets:\n  - {id: cameras, col: 1, row: 1, settings: {cameras: [camera.front_door]}}\n"
        "  - {id: status, col: 2, row: 1}\n"
    )
    app = make_builtin_app(text)
    c, module = app.test_client(), sys.modules["foreground_widget_cameras"]
    ha.answers["/api/template"] = Raw(json.dumps(FOUND).encode())
    set_state(ha, "binary_sensor.front_door_motion", "off")
    set_state(ha, "event.front_door_ding", "2026-12-01T10:00:00+00:00")
    module.poll()
    c.post("/api/events/status", json={"event": "status", "data": {"mic_live": True}}, headers={"Authorization": "Bearer secret"})
    set_state(ha, "event.front_door_ding", "2026-12-06T03:00:00+00:00")
    module.poll()
    assert holder(c) == "status"
    c.post("/api/events/status", json={"event": "status", "data": {"mic_live": False}}, headers={"Authorization": "Bearer secret"})
    assert holder(c) == "cameras"


def test_a_poll_that_fails_changes_nothing(cams):
    app, c, module, ha = cams()
    module.poll()
    ha.answers["/api/states/binary_sensor.front_door_motion"] = urllib.error.URLError("down")
    module.poll()
    set_state(ha, "binary_sensor.front_door_motion", "on")
    module.poll()
    assert holder(c) == "cameras"  # off was remembered through the failure


def test_nothing_is_asked_without_the_connection_or_cameras(cams):
    for settings, connection in (({"cameras": ["camera.front_door"]}, False), ({}, True)):
        app, c, module, ha = cams(settings, connection)
        ha.requests.clear()
        module.poll()
        assert ha.requests == []


def test_the_alert_is_forgotten_once_the_takeover_time_is_over(cams):
    app, c, module, ha = cams({"cameras": ["camera.front_door"], "takeover_seconds": 30})
    module.poll()
    set_state(ha, "binary_sensor.front_door_motion", "on")
    module.poll()
    module.clock = lambda: NOW + 12
    assert state(c)["alert"]["age"] == 12.0
    module.clock = lambda: NOW + 31
    assert state(c)["alert"] is None


def test_cameras_are_documented():
    from pathlib import Path

    root = Path(__file__).parent.parent
    readme = (root / "README.md").read_text()
    assert "### Cameras" in readme and "Thirteen built-in widgets" in readme
    row = readme.split("| `cameras` |")[1].split("\n")[0]
    for setting in ("cameras", "takeover", "triggers", "takeover_seconds", "refresh_seconds", "fit"):
        assert f"`{setting}`" in row
    theming = (root / "docs" / "theming.md").read_text()
    for hook in (".cam-grid", ".cam-feed", ".cam-image", ".cam-lost", ".cam-label", ".cam-name", ".cam-badge", ".cam-empty",
                 "data-camera", "data-cam-state", "data-cam-alert", "data-cam-focused", "data-cam-focus"):
        assert hook in theming, hook
    widgets = (root / "docs" / "widgets.md").read_text()
    assert "renew=True" in widgets and "| `render(template)` |" in widgets and "| `image(entity_id)` |" in widgets
