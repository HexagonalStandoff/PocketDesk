"""DPI-aware Windows mouse and keyboard controller using SendInput."""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

from .capture import ensure_dpi_aware

user32 = ctypes.WinDLL("user32", use_last_error=True)

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x01000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


_EXTENDED_VKS = {
    0x21,  # VK_PRIOR (PageUp)
    0x22,  # VK_NEXT (PageDown)
    0x23,  # VK_END
    0x24,  # VK_HOME
    0x25,  # VK_LEFT
    0x26,  # VK_UP
    0x27,  # VK_RIGHT
    0x28,  # VK_DOWN
    0x2D,  # VK_INSERT
    0x2E,  # VK_DELETE
    0x5B,  # VK_LWIN
    0x5C,  # VK_RWIN
    0xA3,  # VK_RCONTROL
    0xA5,  # VK_RMENU
}

VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "control": 0x11,
    "ctrl": 0x11,
    "alt": 0x12,
    "pause": 0x13,
    "capslock": 0x14,
    "escape": 0x1B,
    "esc": 0x1B,
    "space": 0x20,
    " ": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "arrowleft": 0x25,
    "left": 0x25,
    "arrowup": 0x26,
    "up": 0x26,
    "arrowright": 0x27,
    "right": 0x27,
    "arrowdown": 0x28,
    "down": 0x28,
    "printscreen": 0x2C,
    "insert": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "meta": 0x5B,
    "win": 0x5B,
    "lwin": 0x5B,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f7": 0x76,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
    "f11": 0x7A,
    "f12": 0x7B,
    "volumemute": 0xAD,
    "volumedown": 0xAE,
    "volumeup": 0xAF,
    "mediaplaypause": 0xB3,
}


def _send_inputs(inputs: list[INPUT]) -> None:
    if not inputs:
        return
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _vk_input(vk: int, key_up: bool = False) -> INPUT:
    flags = KEYEVENTF_KEYUP if key_up else 0
    if vk in _EXTENDED_VKS:
        flags |= KEYEVENTF_EXTENDEDKEY
    scan = user32.MapVirtualKeyW(vk, 0) & 0xFF
    return INPUT(
        type=INPUT_KEYBOARD,
        union=_INPUT_UNION(ki=KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags)),
    )


def _unicode_inputs(text: str) -> list[INPUT]:
    events: list[INPUT] = []
    utf16 = text.encode("utf-16-le")
    for i in range(0, len(utf16), 2):
        code_unit = int.from_bytes(utf16[i : i + 2], "little")
        if code_unit == 0x000A:  # newline -> Enter
            events.append(_vk_input(0x0D, False))
            events.append(_vk_input(0x0D, True))
        elif code_unit == 0x0009:  # tab
            events.append(_vk_input(0x09, False))
            events.append(_vk_input(0x09, True))
        else:
            events.append(
                INPUT(
                    type=INPUT_KEYBOARD,
                    union=_INPUT_UNION(
                        ki=KEYBDINPUT(wVk=0, wScan=code_unit, dwFlags=KEYEVENTF_UNICODE)
                    ),
                )
            )
            events.append(
                INPUT(
                    type=INPUT_KEYBOARD,
                    union=_INPUT_UNION(
                        ki=KEYBDINPUT(
                            wVk=0,
                            wScan=code_unit,
                            dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP,
                        )
                    ),
                )
            )
    return events


class WindowsInputController:
    """Thread-safe Windows mouse and keyboard input injector."""

    def __init__(self) -> None:
        ensure_dpi_aware()
        self._lock = threading.Lock()
        self._rem_x = 0.0
        self._rem_y = 0.0

    def move_absolute(
        self, norm_x: float, norm_y: float, monitor_rect: dict[str, int]
    ) -> None:
        nx = max(0.0, min(1.0, float(norm_x)))
        ny = max(0.0, min(1.0, float(norm_y)))

        px = monitor_rect["left"] + nx * max(1, monitor_rect["width"] - 1)
        py = monitor_rect["top"] + ny * max(1, monitor_rect["height"] - 1)

        vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        vw = max(2, user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
        vh = max(2, user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))

        abs_x = int(round((px - vx) * 65535.0 / (vw - 1)))
        abs_y = int(round((py - vy) * 65535.0 / (vh - 1)))

        ev = INPUT(
            type=INPUT_MOUSE,
            union=_INPUT_UNION(
                mi=MOUSEINPUT(
                    dx=max(0, min(65535, abs_x)),
                    dy=max(0, min(65535, abs_y)),
                    dwFlags=MOUSEEVENTF_MOVE
                    | MOUSEEVENTF_ABSOLUTE
                    | MOUSEEVENTF_VIRTUALDESK,
                )
            ),
        )
        with self._lock:
            _send_inputs([ev])

    def move_relative(self, dx: float, dy: float) -> None:
        with self._lock:
            total_x = dx + self._rem_x
            total_y = dy + self._rem_y
            ix = int(total_x)
            iy = int(total_y)
            self._rem_x = total_x - ix
            self._rem_y = total_y - iy
            if ix == 0 and iy == 0:
                return
            ev = INPUT(
                type=INPUT_MOUSE,
                union=_INPUT_UNION(mi=MOUSEINPUT(dx=ix, dy=iy, dwFlags=MOUSEEVENTF_MOVE)),
            )
            _send_inputs([ev])

    def mouse_button(self, button: str, action: str) -> None:
        btn = (button or "left").lower()
        act = (action or "click").lower()
        down_flag, up_flag = {
            "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
            "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
            "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
        }.get(btn, (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP))

        events: list[INPUT] = []
        if act == "down":
            events.append(
                INPUT(type=INPUT_MOUSE, union=_INPUT_UNION(mi=MOUSEINPUT(dwFlags=down_flag)))
            )
        elif act == "up":
            events.append(
                INPUT(type=INPUT_MOUSE, union=_INPUT_UNION(mi=MOUSEINPUT(dwFlags=up_flag)))
            )
        elif act == "dblclick":
            for _ in range(2):
                events.append(
                    INPUT(
                        type=INPUT_MOUSE,
                        union=_INPUT_UNION(mi=MOUSEINPUT(dwFlags=down_flag)),
                    )
                )
                events.append(
                    INPUT(
                        type=INPUT_MOUSE,
                        union=_INPUT_UNION(mi=MOUSEINPUT(dwFlags=up_flag)),
                    )
                )
        else:  # click
            events.append(
                INPUT(type=INPUT_MOUSE, union=_INPUT_UNION(mi=MOUSEINPUT(dwFlags=down_flag)))
            )
            events.append(
                INPUT(type=INPUT_MOUSE, union=_INPUT_UNION(mi=MOUSEINPUT(dwFlags=up_flag)))
            )

        with self._lock:
            _send_inputs(events)

    def scroll(self, dx: float = 0.0, dy: float = 0.0) -> None:
        events: list[INPUT] = []
        # Windows positive WHEEL_DELTA (120) scrolls up; browser positive deltaY scrolls down
        vy = int(round(-dy * 120))
        vx = int(round(dx * 120))
        if vy != 0:
            events.append(
                INPUT(
                    type=INPUT_MOUSE,
                    union=_INPUT_UNION(
                        mi=MOUSEINPUT(
                            mouseData=ctypes.c_uint32(vy).value,
                            dwFlags=MOUSEEVENTF_WHEEL,
                        )
                    ),
                )
            )
        if vx != 0:
            events.append(
                INPUT(
                    type=INPUT_MOUSE,
                    union=_INPUT_UNION(
                        mi=MOUSEINPUT(
                            mouseData=ctypes.c_uint32(vx).value,
                            dwFlags=MOUSEEVENTF_HWHEEL,
                        )
                    ),
                )
            )
        if events:
            with self._lock:
                _send_inputs(events)

    def type_text(self, text: str, modifiers: list[str] | None = None) -> None:
        if not text:
            return
        mods = [m.lower() for m in (modifiers or []) if m]
        # If modifiers like ctrl/alt/win are active with a single char, send VK shortcut
        if mods and len(text) == 1:
            self.press_key(text, modifiers=mods, action="tap")
            return
        events = _unicode_inputs(text)
        with self._lock:
            _send_inputs(events)

    def press_key(
        self,
        key: str,
        modifiers: list[str] | None = None,
        action: str = "tap",
    ) -> None:
        if not key:
            return
        norm_key = key.strip()
        lower = norm_key.lower()
        vk = VK_MAP.get(lower)

        shift_needed = False
        if vk is None and len(norm_key) == 1:
            res = user32.VkKeyScanW(ord(norm_key))
            if res != -1:
                vk = res & 0xFF
                shift_needed = bool((res >> 8) & 1)

        if vk is None:
            # Fallback to Unicode typing for non-VK characters
            if action == "tap":
                self.type_text(key)
            return

        mod_vks: list[int] = []
        for m in modifiers or []:
            mvk = VK_MAP.get(m.lower())
            if mvk and mvk not in mod_vks:
                mod_vks.append(mvk)
        if shift_needed and 0x10 not in mod_vks and not modifiers:
            mod_vks.append(0x10)

        events: list[INPUT] = []
        act = action.lower()
        if act == "down":
            events.append(_vk_input(vk, False))
        elif act == "up":
            events.append(_vk_input(vk, True))
        else:
            for mvk in mod_vks:
                events.append(_vk_input(mvk, False))
            events.append(_vk_input(vk, False))
            events.append(_vk_input(vk, True))
            for mvk in reversed(mod_vks):
                events.append(_vk_input(mvk, True))

        with self._lock:
            _send_inputs(events)
