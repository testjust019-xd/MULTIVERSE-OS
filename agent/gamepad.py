"""Manette virtuelle (uinput) alimentee par la Gamepad API du navigateur.

Mapping "standard" du navigateur -> evdev (type Xbox 360), reconnu par SDL/PCSX2/Dolphin/RPCS3.
Necessite l'acces a /dev/uinput (docker run --device /dev/uinput, ou --privileged).
"""
from evdev import AbsInfo, UInput, ecodes as e

# Indices de navigator.getGamepads()[i].buttons (mapping "standard")
BUTTONS = {
    0: e.BTN_SOUTH,   # A
    1: e.BTN_EAST,    # B
    2: e.BTN_WEST,    # X
    3: e.BTN_NORTH,   # Y
    4: e.BTN_TL,      # LB
    5: e.BTN_TR,      # RB
    8: e.BTN_SELECT,  # Back
    9: e.BTN_START,   # Start
    10: e.BTN_THUMBL,
    11: e.BTN_THUMBR,
    16: e.BTN_MODE,   # Home
}
STICK = AbsInfo(value=0, min=-32768, max=32767, fuzz=16, flat=1024, resolution=0)
TRIGGER = AbsInfo(value=0, min=0, max=255, fuzz=0, flat=0, resolution=0)
HAT = AbsInfo(value=0, min=-1, max=1, fuzz=0, flat=0, resolution=0)

CAPS = {
    e.EV_KEY: list(BUTTONS.values()),
    e.EV_ABS: [
        (e.ABS_X, STICK), (e.ABS_Y, STICK), (e.ABS_RX, STICK), (e.ABS_RY, STICK),
        (e.ABS_Z, TRIGGER), (e.ABS_RZ, TRIGGER),
        (e.ABS_HAT0X, HAT), (e.ABS_HAT0Y, HAT),
    ],
}


def _stick(v: float) -> int:
    return int(max(-1.0, min(1.0, v)) * 32767)


class VirtualPad:
    def __init__(self, name: str = "MULTIVERSE Pad"):
        # vendor/product Xbox 360 pour que les moteurs appliquent le bon mapping
        self.ui = UInput(CAPS, name=name, vendor=0x045E, product=0x028E, version=0x110)
        self._last: dict = {}

    def update(self, buttons: list[float], axes: list[float]) -> None:
        changed = False
        for idx, code in BUTTONS.items():
            if idx < len(buttons):
                v = 1 if buttons[idx] > 0.5 else 0
                if self._last.get(code) != v:
                    self.ui.write(e.EV_KEY, code, v)
                    self._last[code] = v
                    changed = True
        # Gachettes analogiques (6 = LT, 7 = RT)
        for idx, code in ((6, e.ABS_Z), (7, e.ABS_RZ)):
            if idx < len(buttons):
                v = int(max(0.0, min(1.0, buttons[idx])) * 255)
                if self._last.get(code) != v:
                    self.ui.write(e.EV_ABS, code, v)
                    self._last[code] = v
                    changed = True
        # Croix directionnelle (12 haut, 13 bas, 14 gauche, 15 droite)
        if len(buttons) > 15:
            hx = (1 if buttons[15] > 0.5 else 0) - (1 if buttons[14] > 0.5 else 0)
            hy = (1 if buttons[13] > 0.5 else 0) - (1 if buttons[12] > 0.5 else 0)
            for code, v in ((e.ABS_HAT0X, hx), (e.ABS_HAT0Y, hy)):
                if self._last.get(code) != v:
                    self.ui.write(e.EV_ABS, code, v)
                    self._last[code] = v
                    changed = True
        # Sticks (0 LX, 1 LY, 2 RX, 3 RY)
        for idx, code in ((0, e.ABS_X), (1, e.ABS_Y), (2, e.ABS_RX), (3, e.ABS_RY)):
            if idx < len(axes):
                v = _stick(axes[idx])
                if self._last.get(code) != v:
                    self.ui.write(e.EV_ABS, code, v)
                    self._last[code] = v
                    changed = True
        if changed:
            self.ui.syn()

    def close(self) -> None:
        try:
            self.ui.close()
        except Exception:
            pass
