"""The Yamaha receiver: both APIs, the settings page's test and the control page's routes."""
import pytest

from foreground import yamaha
from foreground.yamaha import Yamaha

from .yamaha_fake import MusicCast, Ync

CONFIG = "connections:\n  yamaha: {url: '192.168.1.20'}\n"


@pytest.fixture(autouse=True)
def fresh():
    yamaha.forget()
    yield
    yamaha.forget()


@pytest.fixture
def musiccast(monkeypatch):
    fake = MusicCast()
    monkeypatch.setattr(yamaha, "opener", fake)
    return fake


@pytest.fixture
def ync(monkeypatch):
    fake = Ync()
    monkeypatch.setattr(yamaha, "opener", fake)
    return fake


@pytest.mark.parametrize("identifier, name", [("hdmi1", "HDMI 1"), ("net_radio", "Net Radio"), ("av2", "AV 2"), ("tuner", "Tuner")])
def test_pretty_names_ids_the_receiver_did_not_name(identifier, name):
    assert yamaha.pretty(identifier) == name


# -- MusicCast ------------------------------------------------------------------------------


def test_musiccast_state(musiccast):
    state = Yamaha("192.168.1.20").state()
    assert state["model"] == "RX-V685" and state["api"] == "musiccast"
    assert state["power"] is True and state["mute"] is False
    assert state["input"] == "hdmi1"
    assert state["inputs"] == [{"id": "hdmi1", "name": "Apple TV"}, {"id": "hdmi2", "name": "PS5"},
                               {"id": "net_radio", "name": "Net Radio"}, {"id": "bluetooth", "name": "Bluetooth"}]
    assert state["volume"] == {"min": 0, "max": 161, "step": 1, "value": 60, "text": "-50.5 dB"}
    assert state["program"] == "straight"
    assert {"id": "7ch_stereo", "name": "7ch Stereo"} in state["programs"]
    assert state["tone"] == {"min": -12, "max": 12, "step": 1, "bass": {"value": 0, "text": "0"}, "treble": {"value": 2, "text": "+2"}}
    assert musiccast.requests[0].full_url == "http://192.168.1.20:80/YamahaExtendedControl/v1/system/getDeviceInfo"


def test_musiccast_without_tone_control_or_names(monkeypatch):
    fake = MusicCast(tone=False, names=False)
    monkeypatch.setattr(yamaha, "opener", fake)
    state = Yamaha("192.168.1.20").state()
    assert state["tone"] is None
    assert state["inputs"][0] == {"id": "hdmi1", "name": "HDMI 1"}


def test_musiccast_actions(musiccast):
    receiver = Yamaha("192.168.1.20")
    receiver.act("power", False)
    receiver.act("input", "hdmi2")
    receiver.act("volume", 80)
    receiver.act("mute", True)
    receiver.act("program", "munich")
    receiver.act("bass", -3)
    assert musiccast.calls() == [
        "/main/setPower?power=standby", "/main/setInput?input=hdmi2", "/main/setVolume?volume=80",
        "/main/setMute?enable=true", "/main/setSoundProgram?program=munich", "/main/setToneControl?mode=manual&bass=-3",
    ]
    state = receiver.state()
    assert (state["power"], state["input"], state["volume"]["value"], state["mute"], state["program"]) == (False, "hdmi2", 80, True, "munich")
    assert state["tone"]["bass"]["value"] == -3


def test_features_are_asked_once_and_status_every_time(musiccast):
    receiver = Yamaha("192.168.1.20")
    receiver.state()
    receiver.state()
    paths = [r.full_url.split("/v1", 1)[1] for r in musiccast.requests]
    assert paths.count("/system/getFeatures") == 1
    assert paths.count("/main/getStatus") == 2


def test_features_are_asked_again_after_a_failure(musiccast):
    receiver = Yamaha("192.168.1.20")
    receiver.state()
    musiccast.down = True
    with pytest.raises(Exception):
        receiver.state()
    musiccast.down = False
    receiver.state()
    paths = [r.full_url.split("/v1", 1)[1] for r in musiccast.requests]
    assert paths.count("/system/getFeatures") == 2


@pytest.mark.parametrize("action, value", [
    ("input", "hdmi9"), ("program", "disco"), ("power", "on"), ("mute", 1), ("volume", "loud"), ("volume", True), ("eject", 1),
])
def test_actions_the_receiver_does_not_take_are_refused(musiccast, action, value):
    with pytest.raises(ValueError):
        Yamaha("192.168.1.20").act(action, value)
    assert musiccast.calls() == []


def test_numbers_are_kept_in_range_and_on_a_step(musiccast):
    receiver = Yamaha("192.168.1.20")
    receiver.act("volume", 500)
    receiver.act("treble", -40)
    assert musiccast.calls() == ["/main/setVolume?volume=161", "/main/setToneControl?mode=manual&treble=-12"]


def test_tone_is_refused_without_tone_control(monkeypatch):
    fake = MusicCast(tone=False)
    monkeypatch.setattr(yamaha, "opener", fake)
    with pytest.raises(ValueError):
        Yamaha("192.168.1.20").act("bass", 2)


# -- YNC (older RX-V) -----------------------------------------------------------------------


def test_ync_is_used_when_musiccast_is_not_there(ync):
    state = Yamaha("192.168.1.20").state()
    assert state["model"] == "RX-V475" and state["api"] == "ync"
    assert state["inputs"] == [{"id": "HDMI1", "name": "Apple TV"}, {"id": "AV1", "name": "AV1"}, {"id": "TUNER", "name": "TUNER"}]
    assert state["input"] == "HDMI1" and state["power"] is True and state["mute"] is False
    assert state["volume"] == {"min": -805, "max": 165, "step": 5, "value": -400, "text": "-40.0 dB"}
    assert [p["id"] for p in state["programs"]] == ["Straight", "Hall in Munich", "Chamber", "7ch Stereo"]
    assert state["program"] == "7ch Stereo"
    assert state["tone"]["bass"] == {"value": 0, "text": "0.0 dB"}
    assert state["tone"]["treble"] == {"value": -15, "text": "-1.5 dB"}


def test_ync_actions(ync):
    receiver = Yamaha("192.168.1.20")
    receiver.act("power", False)
    receiver.act("input", "AV1")
    receiver.act("volume", -352)   # onto the half-dB step
    receiver.act("mute", True)
    receiver.act("program", "Chamber")
    receiver.act("treble", 10)
    assert ync.s == {"power": "Standby", "input": "AV1", "volume": -350, "mute": "On", "straight": "Off",
                     "program": "Chamber", "bass": 0, "treble": 10}
    receiver.act("program", "Straight")
    assert Yamaha("192.168.1.20").state()["program"] == "Straight"
    assert ync.s["program"] == "Chamber"   # Straight is a switch of its own, not a program


def test_ync_escapes_what_it_sends(ync):
    ync.s["input"] = "HDMI1"
    receiver = Yamaha("192.168.1.20")
    receiver.state()
    with pytest.raises(ValueError):
        receiver.act("input", "<HDMI1>")


def test_ync_programs_fall_back_to_a_known_list_without_desc_xml(monkeypatch):
    fake = Ync(desc=False, tone=False)
    monkeypatch.setattr(yamaha, "opener", fake)
    state = Yamaha("192.168.1.20").state()
    assert state["programs"][0]["id"] == "Straight" and len(state["programs"]) == 1 + len(yamaha.YNC_PROGRAMS)
    assert state["tone"] is None


def test_something_else_answering_is_named(monkeypatch):
    import io
    import urllib.error

    def not_yamaha(request, timeout=None):
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, io.BytesIO(b""))

    monkeypatch.setattr(yamaha, "opener", not_yamaha)
    with pytest.raises(yamaha.ReceiverError):
        Yamaha("192.168.1.20").ping()


# -- the settings page and the control page ---------------------------------------------------


def test_the_settings_page_test_names_the_model(make_app, ync):
    client = make_app(config_text="").test_client()
    answer = client.post("/api/connections/yamaha/test", json={"url": "192.168.1.20"}).get_json()
    assert answer == {"ok": True, "error": None, "detail": "RX-V475 (YNC)"}


def test_the_settings_page_test_reports_a_dead_address(make_app, musiccast):
    musiccast.down = True
    answer = make_app(config_text="").test_client().post("/api/connections/yamaha/test", json={"url": "192.168.1.20"}).get_json()
    assert answer["ok"] is False and "Could not reach" in answer["error"]


def test_state_lists_the_receiver_once_set_up(make_app):
    assert make_app(config_text="").test_client().get("/api/state").get_json()["devices"] == []
    assert make_app(config_text=CONFIG).test_client().get("/api/state").get_json()["devices"] == ["yamaha"]


def test_the_panel_route_when_not_set_up(make_app):
    answer = make_app(config_text="").test_client().get("/api/devices/yamaha").get_json()
    assert answer["set"] is False
    assert make_app(config_text="").test_client().post("/api/devices/yamaha", json={"action": "mute", "value": True}).status_code == 404


def test_the_panel_route_reads_and_acts(make_app, musiccast):
    client = make_app(config_text=CONFIG).test_client()
    state = client.get("/api/devices/yamaha").get_json()
    assert state["set"] and state["ok"] and state["model"] == "RX-V685"
    after = client.post("/api/devices/yamaha", json={"action": "mute", "value": True}).get_json()
    assert after["mute"] is True
    assert client.post("/api/devices/yamaha", json={"action": "input", "value": "hdmi9"}).status_code == 400
    assert client.post("/api/devices/yamaha", json=["mute"]).status_code == 400


def test_the_panel_route_reports_a_receiver_that_is_off_the_network(make_app, musiccast):
    musiccast.down = True
    answer = make_app(config_text=CONFIG).test_client().get("/api/devices/yamaha").get_json()
    assert answer["set"] is True and answer["ok"] is False and "Could not reach" in answer["error"]


def test_the_address_never_reaches_the_panel(make_app, musiccast):
    body = make_app(config_text=CONFIG).test_client().get("/api/devices/yamaha").get_data(as_text=True)
    assert "192.168.1.20" not in body


# -- input names and the inputs shown --------------------------------------------------------

NAMED = """connections:
  yamaha:
    url: '192.168.1.20'
    names: {AV1: Phono, HDMI1: ''}
    shown: [AV1, TUNER]
"""


def test_names_and_shown_inputs_are_read_from_the_connection(write_config, manifests):
    from foreground.config import load_config
    cfg = load_config(write_config(NAMED), manifests, env={})
    assert cfg.problems == ()
    # An empty name means the receiver's own.
    assert cfg.connections["yamaha"] == {"url": "192.168.1.20", "names": {"AV1": "Phono"}, "shown": ["AV1", "TUNER"]}


def test_a_receiver_without_names_or_shown_inputs_reads_as_before(write_config, manifests):
    from foreground.config import load_config
    assert load_config(write_config(CONFIG), manifests, env={}).connections["yamaha"] == {"url": "192.168.1.20"}


@pytest.mark.parametrize("extra, needle", [
    ("names: [AV1]", "'names' must map input ids to text"),
    ("names: {AV1: 5}", "'names' must map input ids to text"),
    ("names: {AV1: '" + "x" * 41 + "'}", "longer than 40"),
    ("shown: AV1", "'shown' must be a list of input ids"),
    ("shown: [1]", "'shown' must be a list of input ids"),
])
def test_bad_names_or_shown_inputs_are_problems_and_the_receiver_stays(write_config, manifests, extra, needle):
    from foreground.config import load_config
    cfg = load_config(write_config(f"connections:\n  yamaha:\n    url: '192.168.1.20'\n    {extra}\n"), manifests, env={})
    assert any(needle in p for p in cfg.problems), cfg.problems
    assert cfg.connections["yamaha"]["url"] == "192.168.1.20"


def test_arrange_names_and_hides_inputs_but_keeps_the_one_in_use():
    inputs = [{"id": "HDMI1", "name": "Apple TV"}, {"id": "AV1", "name": "AV 1"}, {"id": "TUNER", "name": "TUNER"}]
    assert yamaha.arrange(inputs, "HDMI1", {}, None) == inputs
    assert yamaha.arrange(inputs, "AV1", {"AV1": "Phono"}, ["AV1", "TUNER"]) == [
        {"id": "AV1", "name": "Phono"}, {"id": "TUNER", "name": "TUNER"}]
    # The input in use is listed though hidden, so the select can show it; it is marked so.
    assert yamaha.arrange(inputs, "HDMI1", {"AV1": "Phono"}, ["AV1"]) == [
        {"id": "HDMI1", "name": "Apple TV", "hidden": True}, {"id": "AV1", "name": "Phono"}]
    assert yamaha.arrange(inputs, "TUNER", {}, []) == [{"id": "TUNER", "name": "TUNER", "hidden": True}]


def test_the_panel_shows_the_chosen_inputs_under_their_names(make_app, ync):
    client = make_app(config_text=NAMED).test_client()
    state = client.get("/api/devices/yamaha").get_json()
    assert state["input"] == "HDMI1"
    assert state["inputs"] == [{"id": "HDMI1", "name": "Apple TV", "hidden": True}, {"id": "AV1", "name": "Phono"},
                               {"id": "TUNER", "name": "TUNER"}]
    # The receiver is still sent its own id.
    after = client.post("/api/devices/yamaha", json={"action": "input", "value": "AV1"}).get_json()
    assert ync.s["input"] == "AV1"
    assert after["inputs"] == [{"id": "AV1", "name": "Phono"}, {"id": "TUNER", "name": "TUNER"}]


def test_the_inputs_route_lists_the_receivers_own_names(make_app, ync):
    answer = make_app(config_text=NAMED).test_client().get("/api/devices/yamaha/inputs").get_json()
    assert answer == {"set": True, "ok": True, "error": None, "inputs": [
        {"id": "HDMI1", "name": "Apple TV"}, {"id": "AV1", "name": "AV1"}, {"id": "TUNER", "name": "TUNER"}]}


def test_the_inputs_route_when_not_set_up_or_off_the_network(make_app, musiccast):
    assert make_app(config_text="").test_client().get("/api/devices/yamaha/inputs").get_json()["set"] is False
    musiccast.down = True
    answer = make_app(config_text=CONFIG).test_client().get("/api/devices/yamaha/inputs").get_json()
    assert answer["ok"] is False and answer["inputs"] == [] and "Could not reach" in answer["error"]


def _saved(app):
    import yaml
    return yaml.safe_load(app.extensions["foreground"].registry.config_path.read_text())


def test_the_settings_page_sees_and_saves_names_and_shown_inputs(make_app):
    app = make_app(config_text=CONFIG)
    client = app.test_client()
    view = {c["id"]: c for c in client.get("/api/settings").get_json()["connections"]}
    assert view["yamaha"]["extras"] == {"names": None, "shown": None}
    sent = {"url": "192.168.1.20", "names": {"AV4": "Phono"}, "shown": ["AV4", "HDMI1"]}
    assert client.put("/api/settings", json={"widgets": [], "connections": {"yamaha": sent}}).status_code == 200
    assert _saved(app)["connections"]["yamaha"] == sent
    assert app.extensions["foreground"].registry.config.connections["yamaha"]["names"] == {"AV4": "Phono"}
    view = {c["id"]: c for c in client.get("/api/settings").get_json()["connections"]}
    assert view["yamaha"]["extras"] == {"names": {"AV4": "Phono"}, "shown": ["AV4", "HDMI1"]}
    # Left out of what is sent, they are kept; sent as null, they go (every input shown, the receiver's names).
    client.put("/api/settings", json={"widgets": [], "connections": {"yamaha": {"url": "192.168.1.20"}}})
    assert _saved(app)["connections"]["yamaha"] == sent
    client.put("/api/settings", json={"widgets": [], "connections": {"yamaha": {"url": "192.168.1.20", "names": None, "shown": None}}})
    assert _saved(app)["connections"]["yamaha"] == {"url": "192.168.1.20"}


def test_bad_names_are_not_saved(make_app):
    app = make_app(config_text=CONFIG)
    r = app.test_client().put("/api/settings", json={"widgets": [], "connections": {"yamaha": {"url": "192.168.1.20", "names": {"AV4": 5}}}})
    assert r.status_code == 400 and any("names" in p for p in r.get_json()["problems"])
    assert _saved(app)["connections"]["yamaha"] == {"url": "192.168.1.20"}


def test_other_connections_have_no_extras(make_app):
    view = {c["id"]: c for c in make_app().test_client().get("/api/settings").get_json()["connections"]}
    assert view["home_assistant"]["extras"] == {}
