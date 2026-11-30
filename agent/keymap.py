"""KeyboardEvent.code (navigateur) -> nom de touche X11 (xdotool)."""
import re

SPECIAL = {
    "Space": "space", "Enter": "Return", "NumpadEnter": "KP_Enter", "Escape": "Escape",
    "Backspace": "BackSpace", "Tab": "Tab", "CapsLock": "Caps_Lock",
    "ShiftLeft": "Shift_L", "ShiftRight": "Shift_R", "ControlLeft": "Control_L",
    "ControlRight": "Control_R", "AltLeft": "Alt_L", "AltRight": "Alt_R",
    "MetaLeft": "Super_L", "MetaRight": "Super_R",
    "ArrowUp": "Up", "ArrowDown": "Down", "ArrowLeft": "Left", "ArrowRight": "Right",
    "Home": "Home", "End": "End", "PageUp": "Prior", "PageDown": "Next",
    "Insert": "Insert", "Delete": "Delete",
    "Minus": "minus", "Equal": "equal", "BracketLeft": "bracketleft", "BracketRight": "bracketright",
    "Semicolon": "semicolon", "Quote": "apostrophe", "Backquote": "grave", "Backslash": "backslash",
    "Comma": "comma", "Period": "period", "Slash": "slash",
}


def to_xkey(code: str) -> str | None:
    if code in SPECIAL:
        return SPECIAL[code]
    if m := re.fullmatch(r"Key([A-Z])", code):
        return m.group(1).lower()
    if m := re.fullmatch(r"Digit([0-9])", code):
        return m.group(1)
    if m := re.fullmatch(r"F([0-9]{1,2})", code):
        return code
    if m := re.fullmatch(r"Numpad([0-9])", code):
        return f"KP_{m.group(1)}"
    return None
