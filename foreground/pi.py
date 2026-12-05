"""The Raspberry Pi Foreground runs on: its CPU temperature, and a fan switched by a GPIO pin.

The temperature is read from the kernel's thermal zone, which a container can read without help.
The fan is a switchable one (a third wire, such as the official Pi 4 Case Fan's blue wire on GPIO 14):
Foreground drives that pin through the GPIO character device, /dev/gpiochip0, which the container
needs passed in (README, "Raspberry Pi temperature and fan").

Auto turns the fan on at "on_at" and off again at "off_at", lower, so it does not flick on and off
around one temperature. On and Off are set by hand on the control page and last until changed or
until Foreground restarts. Whatever is chosen, the fan runs at SAFETY_C and above, and in Auto when
the temperature cannot be read.
"""
from __future__ import annotations

import fcntl
import os
import struct
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

# Module level so tests can replace them.
thermal_path = Path("/sys/class/thermal/thermal_zone0/temp")
chip_path = "/dev/gpiochip0"

MODES = ("auto", "on", "off")
UNITS = ("C", "F")        # how temperatures are shown and entered: the "temperature_unit:" key
DEFAULT_PIN = 14          # pin 8 on the header: where the official Pi 4 Case Fan's control wire goes
DEFAULT_ON_AT = 65
DEFAULT_OFF_AT = 55
SAFETY_C = 80             # the Pi 4 starts slowing itself down here: the fan runs, whatever was chosen
TICK_SECONDS = 5
MAX_PIN = 27              # GPIO 0 to 27 are on the 40-pin header


def in_unit(celsius: float, unit: str) -> float:
    return celsius * 9 / 5 + 32 if unit == "F" else celsius


def to_celsius(value: float, unit: str) -> float:
    return (value - 32) * 5 / 9 if unit == "F" else value


@dataclass(frozen=True)
class FanConfig:
    pin: int | None = None    # None: Foreground does not switch a fan
    on_at: int = DEFAULT_ON_AT     # in `unit`, as typed
    off_at: int = DEFAULT_OFF_AT
    unit: str = "C"

    @property
    def on_c(self) -> float:
        return to_celsius(self.on_at, self.unit)

    @property
    def off_c(self) -> float:
        return to_celsius(self.off_at, self.unit)


def _whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def parse_unit(raw: object, problems: list[str]) -> str:
    """The "temperature_unit:" key: C or F (either case). Never raises."""
    if raw is None:
        return "C"
    if isinstance(raw, str) and raw.strip().upper() in UNITS:
        return raw.strip().upper()
    problems.append(f"temperature_unit: '{raw}' is not C or F; using C")
    return "C"


def _defaults(unit: str) -> tuple[int, int]:
    return round(in_unit(DEFAULT_ON_AT, unit)), round(in_unit(DEFAULT_OFF_AT, unit))


def parse(raw: object, problems: list[str], unit: str = "C") -> FanConfig:
    """The "fan:" section of foreground.yaml, its temperatures in `unit`. Never raises: a bad section is reported and dropped."""
    on_default, off_default = _defaults(unit)
    nothing = FanConfig(None, on_default, off_default, unit)
    if raw is None:
        return nothing
    if not isinstance(raw, dict):
        problems.append("fan: must be a mapping")
        return nothing
    pin, on_at, off_at = raw.get("pin", DEFAULT_PIN), raw.get("on_at", on_default), raw.get("off_at", off_default)
    if not _whole(pin) or not 0 <= pin <= MAX_PIN:
        problems.append(f"fan: pin must be a GPIO number from 0 to {MAX_PIN}")
        return nothing
    low, high = round(in_unit(30, unit)), round(in_unit(SAFETY_C, unit))
    if not (_whole(on_at) and _whole(off_at)) or not low <= off_at < on_at <= high:
        problems.append(f"fan: off_at must be below on_at, both whole degrees {unit} from {low} to {high}")
        return nothing
    return FanConfig(pin, on_at, off_at, unit)


def to_view(config: FanConfig) -> dict:
    """The section as the settings page edits it, and as it is saved."""
    return {"enabled": config.pin is not None, "pin": config.pin if config.pin is not None else DEFAULT_PIN,
            "on_at": config.on_at, "off_at": config.off_at, "unit": config.unit}


def read_temperature() -> float | None:
    """The CPU temperature in °C, or None where there is none to read (not a Pi, or not mounted)."""
    try:
        return round(int(thermal_path.read_text().strip()) / 1000, 1)   # the kernel writes millidegrees
    except (OSError, ValueError):
        return None


# -- one GPIO output through the character device (Linux's GPIO uAPI v1; no package needed) --

_GET_LINEHANDLE = 0xC16CB403      # _IOWR(0xB4, 0x03, struct gpiohandle_request), 364 bytes
_SET_LINE_VALUES = 0xC040B409     # _IOWR(0xB4, 0x09, struct gpiohandle_data), 64 bytes
_REQUEST_OUTPUT = 1 << 1
_REQUEST = struct.Struct("<64I I 64B 32s I i")


class GpioLine:
    """One pin, held as an output for as long as this object lives."""

    def __init__(self, pin: int, value: bool):
        chip = os.open(chip_path, os.O_RDONLY | os.O_CLOEXEC)
        try:
            offsets = [pin] + [0] * 63
            values = [1 if value else 0] + [0] * 63
            request = bytearray(_REQUEST.pack(*offsets, _REQUEST_OUTPUT, *values, b"foreground-fan", 1, 0))
            fcntl.ioctl(chip, _GET_LINEHANDLE, request, True)
            self.fd = _REQUEST.unpack(request)[-1]
        finally:
            os.close(chip)

    def set(self, value: bool) -> None:
        fcntl.ioctl(self.fd, _SET_LINE_VALUES, bytearray([1 if value else 0] + [0] * 63), True)

    def close(self) -> None:
        try:
            os.close(self.fd)
        except OSError:
            pass


# Module level so tests can replace it: (pin, first value) -> an object with set(bool) and close().
open_line: Callable[[int, bool], object] = GpioLine


def explain(exc: Exception) -> str:
    """A failure to drive the pin, in words for the control page."""
    if isinstance(exc, FileNotFoundError):
        return (f"Foreground cannot see {chip_path}. Pass it to the container (README, "
                "Raspberry Pi temperature and fan).")
    if isinstance(exc, PermissionError):
        return f"Foreground may not use {chip_path}. Run the container as root or give it the gpio group."
    if isinstance(exc, OSError) and exc.errno == 16:   # EBUSY
        return ("Something else holds that pin, such as the Pi's own fan setting (dtoverlay=gpio-fan in "
                "config.txt). Remove it, or let the Pi run the fan.")
    return str(exc) or type(exc).__name__


class Fan:
    """Reads the temperature every few seconds and switches the fan. Thread-safe."""

    def __init__(self, config: FanConfig, on_change: Callable[[dict], None] | None = None):
        self._lock = threading.Lock()
        self._config = config
        self._on_change = on_change
        self._mode = "auto"
        self._line = None
        self._running: bool | None = None   # what the pin was last set to
        self._temperature: float | None = None
        self._error: str | None = None

    # -- what the app calls --

    def set_config(self, config: FanConfig) -> None:
        with self._lock:
            if config.pin != self._config.pin:
                self._release()
            self._config = config
        self.tick()

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
        with self._lock:
            self._mode = mode
        self.tick()

    def present(self) -> bool:
        """Whether the control page has anything to show: a temperature, or a fan to switch."""
        with self._lock:
            return self._temperature is not None or self._config.pin is not None

    def tick(self) -> None:
        temperature = read_temperature()
        with self._lock:
            before = self._snapshot()
            self._temperature = temperature
            if self._config.pin is not None:
                self._drive(self._wanted(temperature))
            after = self._snapshot()
        if after != before and self._on_change:
            self._on_change(after)

    def snapshot(self) -> dict:
        with self._lock:
            return self._snapshot()

    # -- inside the lock --

    def _wanted(self, temperature: float | None) -> bool:
        if temperature is not None and temperature >= SAFETY_C:
            return True
        if self._mode != "auto":
            return self._mode == "on"
        if temperature is None:
            return True     # cannot tell how hot it is: cool it
        if temperature >= self._config.on_c:
            return True
        if temperature <= self._config.off_c:
            return False
        return bool(self._running)   # between the two: keep doing what it does

    def _drive(self, on: bool) -> None:
        try:
            if self._line is None:
                self._line = open_line(self._config.pin, on)
            elif on != self._running:
                self._line.set(on)
        except Exception as exc:  # no device, no permission, pin taken
            self._release()
            self._error = explain(exc)
            return
        self._running, self._error = on, None

    def _release(self) -> None:
        if self._line is not None:
            try:
                self._line.close()
            except Exception:
                pass
        self._line, self._running = None, None

    def _snapshot(self) -> dict:
        """Temperatures in the chosen unit, as the pages show them."""
        config = self._config
        return {
            "temperature": None if self._temperature is None else round(in_unit(self._temperature, config.unit), 1),
            "unit": config.unit,
            "controlled": config.pin is not None,
            "pin": config.pin,
            "on_at": config.on_at,
            "off_at": config.off_at,
            "safety": round(in_unit(SAFETY_C, config.unit)),
            "mode": self._mode,
            "running": self._running,   # None when not controlled, or the pin could not be driven
            "error": self._error,
        }
