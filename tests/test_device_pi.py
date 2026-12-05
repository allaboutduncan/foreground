"""The Raspberry Pi panel: CPU temperature, and a fan switched by a GPIO pin at temperatures set on the settings page."""
import errno

import pytest
import yaml

from foreground import pi
from foreground.pi import Fan, FanConfig


class FakeLine:
    """Stands in for a GPIO line held as an output."""

    def __init__(self, log, pin, value):
        self.log, self.pin, self.value, self.closed = log, pin, value, False
        log.append(("open", pin, value))

    def set(self, value):
        self.value = value
        self.log.append(("set", self.pin, value))

    def close(self):
        self.closed = True
        self.log.append(("close", self.pin))


@pytest.fixture
def board(tmp_path, monkeypatch):
    """A thermal zone file and fake GPIO lines. board.heat(52.3) sets the temperature."""
    path = tmp_path / "temp"
    path.write_text("48000\n")
    log = []
    monkeypatch.setattr(pi, "thermal_path", path)
    monkeypatch.setattr(pi, "open_line", lambda pin, value: FakeLine(log, pin, value))

    class Board:
        def heat(self, degrees):
            path.write_text(f"{int(degrees * 1000)}\n")

    board = Board()
    board.log = log
    board.path = path
    return board


FAN = "fan: {pin: 14, on_at: 65, off_at: 55}\n"


# -- reading the temperature ---------------------------------------------------------


def test_the_temperature_is_read_in_degrees(board):
    board.heat(52.345)
    assert pi.read_temperature() == 52.3


def test_no_temperature_off_a_pi(board):
    board.path.unlink()
    assert pi.read_temperature() is None


# -- the fan section of foreground.yaml ---------------------------------------------------


def test_no_section_means_no_fan_to_switch():
    assert pi.parse(None, []) == FanConfig(None)


def test_a_section_with_defaults_uses_gpio_14():
    assert pi.parse({}, []) == FanConfig(14, 65, 55)


def test_in_fahrenheit_the_defaults_and_limits_are_fahrenheit():
    assert pi.parse({}, [], "F") == FanConfig(14, 149, 131, "F")
    assert pi.parse({"on_at": 150, "off_at": 130}, [], "F") == FanConfig(14, 150, 130, "F")
    problems = []
    assert pi.parse({"on_at": 65, "off_at": 55}, problems, "F").pin is None   # 55 °F is below 86 °F (30 °C)
    assert "86" in problems[0] and "176" in problems[0]


@pytest.mark.parametrize("raw, unit", [(None, "C"), ("F", "F"), ("f", "F"), ("c", "C")])
def test_the_temperature_unit(raw, unit):
    assert pi.parse_unit(raw, []) == unit


def test_a_bad_temperature_unit_falls_back_to_celsius():
    problems = []
    assert pi.parse_unit("kelvin", problems) == "C" and problems[0].startswith("temperature_unit:")


def test_fahrenheit_thresholds_switch_the_fan_at_the_same_heat(board):
    fan = Fan(FanConfig(14, 149, 131, "F"))   # 65 °C and 55 °C
    board.heat(64)
    fan.tick()
    assert fan.snapshot()["running"] is False
    board.heat(65.1)
    fan.tick()
    snapshot = fan.snapshot()
    assert snapshot["running"] is True and snapshot["unit"] == "F"
    assert snapshot["temperature"] == 149.2 and snapshot["safety"] == 176 and snapshot["on_at"] == 149


@pytest.mark.parametrize("raw", [
    {"pin": 40}, {"pin": "14"}, {"pin": True}, {"on_at": 50, "off_at": 55}, {"on_at": 60, "off_at": 60},
    {"on_at": 90}, {"off_at": 20}, {"on_at": 65.5}, "yes",
])
def test_a_bad_section_is_reported_and_dropped(raw):
    problems = []
    assert pi.parse(raw, problems) == FanConfig(None)
    assert problems and problems[0].startswith("fan:")


# -- the fan's rules ---------------------------------------------------------------


def test_auto_switches_on_at_the_upper_and_off_at_the_lower_temperature(board):
    fan = Fan(FanConfig(14, 65, 55))
    fan.tick()
    assert board.log == [("open", 14, False)]
    board.heat(60)
    fan.tick()
    assert fan.snapshot()["running"] is False   # between the two: stays off
    board.heat(65)
    fan.tick()
    assert fan.snapshot()["running"] is True
    board.heat(58)
    fan.tick()
    assert fan.snapshot()["running"] is True    # between the two: stays on
    board.heat(55)
    fan.tick()
    assert fan.snapshot()["running"] is False
    assert board.log == [("open", 14, False), ("set", 14, True), ("set", 14, False)]


def test_on_and_off_by_hand_hold_whatever_the_temperature(board):
    fan = Fan(FanConfig(14, 65, 55))
    fan.set_mode("on")
    assert fan.snapshot()["running"] is True and fan.snapshot()["mode"] == "on"
    board.heat(70)
    fan.set_mode("off")
    assert fan.snapshot()["running"] is False
    fan.set_mode("auto")
    assert fan.snapshot()["running"] is True


def test_the_fan_runs_when_too_hot_even_if_switched_off(board):
    fan = Fan(FanConfig(14, 65, 55))
    fan.set_mode("off")
    board.heat(80)
    fan.tick()
    assert fan.snapshot()["running"] is True and fan.snapshot()["mode"] == "off"


def test_auto_runs_the_fan_when_the_temperature_cannot_be_read(board):
    board.path.unlink()
    fan = Fan(FanConfig(14, 65, 55))
    fan.tick()
    assert fan.snapshot()["running"] is True and fan.snapshot()["temperature"] is None


def test_an_unknown_mode_is_refused(board):
    with pytest.raises(ValueError):
        Fan(FanConfig(14)).set_mode("loud")


def test_without_a_pin_nothing_is_switched(board):
    fan = Fan(FanConfig(None))
    fan.tick()
    assert board.log == []
    assert fan.snapshot()["controlled"] is False and fan.snapshot()["temperature"] == 48.0
    assert fan.present() is True


def test_nothing_to_show_off_a_pi_without_a_fan(board):
    board.path.unlink()
    fan = Fan(FanConfig(None))
    fan.tick()
    assert fan.present() is False


def test_a_new_pin_lets_go_of_the_old_one(board):
    fan = Fan(FanConfig(14))
    fan.tick()
    fan.set_config(FanConfig(18))
    assert board.log == [("open", 14, False), ("close", 14), ("open", 18, False)]
    fan.set_config(FanConfig(None))
    assert board.log[-1] == ("close", 18)


def test_new_temperatures_apply_at_once(board):
    board.heat(60)
    fan = Fan(FanConfig(14, 65, 55))
    fan.tick()
    fan.set_config(FanConfig(14, 58, 50))
    assert fan.snapshot()["running"] is True


def test_a_pin_that_cannot_be_driven_says_why_and_is_tried_again(board, monkeypatch):
    def busy(pin, value):
        raise OSError(errno.EBUSY, "Device or resource busy")

    monkeypatch.setattr(pi, "open_line", busy)
    fan = Fan(FanConfig(14))
    fan.tick()
    assert fan.snapshot()["running"] is None and "dtoverlay=gpio-fan" in fan.snapshot()["error"]
    monkeypatch.setattr(pi, "open_line", lambda pin, value: FakeLine(board.log, pin, value))
    fan.tick()
    assert fan.snapshot()["running"] is False and fan.snapshot()["error"] is None


def test_a_missing_gpio_device_says_how_to_pass_it_in():
    assert "README" in pi.explain(FileNotFoundError(2, "No such file"))


def test_changes_are_published(board):
    seen = []
    fan = Fan(FanConfig(14, 65, 55), on_change=seen.append)
    fan.tick()
    fan.tick()
    assert len(seen) == 1
    board.heat(66)
    fan.tick()
    assert seen[-1]["running"] is True and seen[-1]["temperature"] == 66.0


def test_the_gpio_request_has_the_kernels_layout():
    assert pi._REQUEST.size == 364
    assert pi._GET_LINEHANDLE == (3 << 30) | (364 << 16) | (0xB4 << 8) | 0x03
    assert pi._SET_LINE_VALUES == (3 << 30) | (64 << 16) | (0xB4 << 8) | 0x09


# -- the app: state, routes and settings ------------------------------------------------


def test_the_pi_is_listed_as_a_device_when_it_has_a_temperature(make_app, board):
    assert make_app().test_client().get("/api/state").get_json()["devices"] == ["pi"]


def test_no_pi_device_off_a_pi(make_app, board):
    board.path.unlink()
    assert make_app().test_client().get("/api/state").get_json()["devices"] == []


def test_state_route(make_app, board):
    answer = make_app(config_text=FAN).test_client().get("/api/devices/pi/state").get_json()
    assert answer["temperature"] == 48.0 and answer["controlled"] is True and answer["pin"] == 14
    assert answer["mode"] == "auto" and answer["running"] is False and answer["on_at"] == 65 and answer["off_at"] == 55


def test_mode_route(make_app, board):
    client = make_app(config_text=FAN).test_client()
    answer = client.post("/api/devices/pi/mode", json={"mode": "on"}).get_json()
    assert answer["mode"] == "on" and answer["running"] is True
    assert client.post("/api/devices/pi/mode", json={"mode": "max"}).status_code == 400


def test_mode_route_without_a_fan(make_app, board):
    assert make_app().test_client().post("/api/devices/pi/mode", json={"mode": "on"}).status_code == 404


def test_the_settings_page_gets_the_fan_section(make_app, board):
    view = make_app().test_client().get("/api/settings").get_json()
    assert view["fan"] == {"enabled": False, "pin": 14, "on_at": 65, "off_at": 55, "unit": "C", "temperature": 48.0, "safety": 80}


def _save(client, fan):
    view = client.get("/api/settings").get_json()
    body = {"widgets": [{k: e[k] for k in ("widget_id", "mode", "col", "row", "width", "height", "priority", "settings")} for e in view["entries"]],
            "fan": fan}
    return client.put("/api/settings", json=body)


def test_saving_the_fan_writes_the_section_and_applies_it(make_app, board, config_dir):
    app = make_app()
    client = app.test_client()
    response = _save(client, {"enabled": True, "pin": 14, "on_at": 47, "off_at": 40})
    assert response.status_code == 200, response.get_json()
    assert yaml.safe_load((config_dir / "foreground.yaml").read_text())["fan"] == {"pin": 14, "on_at": 47, "off_at": 40}
    assert client.get("/api/devices/pi/state").get_json()["running"] is True   # 48 °C is above 47


def test_saving_the_fan_off_drops_the_section(make_app, board, config_dir):
    client = make_app(config_text=FAN).test_client()
    assert _save(client, {"enabled": False, "pin": 14, "on_at": 65, "off_at": 55}).status_code == 200
    assert "fan" not in yaml.safe_load((config_dir / "foreground.yaml").read_text())
    assert client.get("/api/devices/pi/state").get_json()["controlled"] is False


def test_bad_fan_temperatures_are_not_saved(make_app, board):
    response = _save(make_app().test_client(), {"enabled": True, "pin": 14, "on_at": 50, "off_at": 60})
    assert response.status_code == 400
    assert any(p.startswith("fan:") for p in response.get_json()["problems"])


def test_fahrenheit_is_saved_and_shown(make_app, board, config_dir):
    client = make_app().test_client()
    response = _save(client, {"enabled": True, "pin": 14, "on_at": 120, "off_at": 110, "unit": "F"})
    assert response.status_code == 200, response.get_json()
    saved = yaml.safe_load((config_dir / "foreground.yaml").read_text())
    assert saved["temperature_unit"] == "F" and saved["fan"] == {"pin": 14, "on_at": 120, "off_at": 110}
    assert response.get_json()["fan"]["temperature"] == 118.4 and response.get_json()["fan"]["safety"] == 176
    state = client.get("/api/devices/pi/state").get_json()
    assert state["unit"] == "F" and state["temperature"] == 118.4 and state["running"] is False


def test_fahrenheit_without_fan_control_is_kept(make_app, board, config_dir):
    client = make_app().test_client()
    assert _save(client, {"enabled": False, "pin": 14, "on_at": 149, "off_at": 131, "unit": "F"}).status_code == 200
    saved = yaml.safe_load((config_dir / "foreground.yaml").read_text())
    assert saved["temperature_unit"] == "F" and "fan" not in saved
    assert client.get("/api/devices/pi/state").get_json()["temperature"] == 118.4


def test_a_bad_unit_is_not_saved(make_app, board):
    response = _save(make_app().test_client(), {"enabled": False, "unit": "K"})
    assert response.status_code == 400
