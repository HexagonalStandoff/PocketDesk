"""DPI-aware multi-monitor screen capture for Windows using mss and Pillow."""

from __future__ import annotations

import ctypes
import hashlib
import io
import threading
from dataclasses import dataclass
from typing import Any

import mss
from mss.exception import ScreenShotError
from PIL import Image, ImageDraw

_DPI_INITIALIZED = False
_DPI_LOCK = threading.Lock()


def ensure_dpi_aware() -> None:
    """Enable Per-Monitor DPI Awareness v2 on Windows so coordinates match pixels 1:1."""
    global _DPI_INITIALIZED
    if _DPI_INITIALIZED:
        return
    with _DPI_LOCK:
        if _DPI_INITIALIZED:
            return
        try:
            user32 = ctypes.windll.user32
            # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
            if hasattr(user32, "SetProcessDpiAwarenessContext"):
                user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
            elif hasattr(user32, "SetProcessDPIAware"):
                user32.SetProcessDPIAware()
        except Exception:
            pass
        _DPI_INITIALIZED = True


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def get_cursor_pos() -> tuple[int, int]:
    """Return current Windows cursor coordinates in virtual screen pixels."""
    ensure_dpi_aware()
    pt = _POINT()
    if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
        return int(pt.x), int(pt.y)
    return 0, 0


@dataclass
class CapturedFrame:
    jpeg_bytes: bytes
    width: int
    height: int
    monitor_id: int
    cursor_x: float  # Normalized [0, 1] within monitor, or -1 if outside
    cursor_y: float
    digest: str
    protected: bool = False


class ScreenCapturer:
    """Thread-safe Windows screen capturer using thread-local mss instances."""

    def __init__(self) -> None:
        ensure_dpi_aware()
        self._tls = threading.local()

    def _sct(self) -> mss.MSS:
        inst = getattr(self._tls, "sct", None)
        if inst is None:
            inst = mss.MSS()
            self._tls.sct = inst
        return inst

    def list_monitors(self) -> list[dict[str, Any]]:
        """Return available monitors in user-friendly order (primary first)."""
        sct = self._sct()
        raw = sct.monitors
        items: list[dict[str, Any]] = []
        # raw[0] is combined virtual desktop; raw[1..] are physical monitors
        for idx in range(1, len(raw)):
            m = raw[idx]
            is_primary = bool(m.get("is_primary", idx == 1))
            tag = " · Primary" if is_primary else ""
            items.append(
                {
                    "id": idx,
                    "name": f"Display {idx} ({m['width']}×{m['height']}){tag}",
                    "left": int(m["left"]),
                    "top": int(m["top"]),
                    "width": int(m["width"]),
                    "height": int(m["height"]),
                    "is_primary": is_primary,
                }
            )
        if len(raw) > 2:
            m0 = raw[0]
            items.append(
                {
                    "id": 0,
                    "name": f"All Displays ({m0['width']}×{m0['height']})",
                    "left": int(m0["left"]),
                    "top": int(m0["top"]),
                    "width": int(m0["width"]),
                    "height": int(m0["height"]),
                    "is_primary": False,
                }
            )
        return items

    def get_monitor_rect(self, monitor_id: int) -> dict[str, int]:
        sct = self._sct()
        raw = sct.monitors
        if 0 <= monitor_id < len(raw):
            m = raw[monitor_id]
        else:
            m = raw[1] if len(raw) > 1 else raw[0]
        return {
            "left": int(m["left"]),
            "top": int(m["top"]),
            "width": int(m["width"]),
            "height": int(m["height"]),
        }

    def capture(
        self,
        monitor_id: int = 1,
        max_width: int = 1600,
        quality: int = 72,
    ) -> CapturedFrame:
        sct = self._sct()
        raw = sct.monitors
        if not (0 <= monitor_id < len(raw)):
            monitor_id = 1 if len(raw) > 1 else 0
        mon = raw[monitor_id]

        try:
            shot = sct.grab(mon)
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            protected = False
        except (ScreenShotError, OSError):
            # Windows UAC prompt, lock screen, or non-interactive session blocks BitBlt
            w = min(max_width if max_width > 0 else 1280, max(640, int(mon["width"])))
            h = max(360, int(round(w * (int(mon["height"]) / max(1, int(mon["width"]))))))
            img = Image.new("RGB", (w, h), (15, 18, 24))
            draw = ImageDraw.Draw(img)
            msg = "Display paused (Windows Lock Screen or UAC prompt)"
            draw.text((w // 2 - len(msg) * 3, h // 2 - 6), msg, fill=(170, 180, 198))
            protected = True

        if not protected and max_width > 0 and img.width > max_width:
            ratio = max_width / float(img.width)
            new_h = max(1, int(round(img.height * ratio)))
            img = img.resize((max_width, new_h), Image.Resampling.BILINEAR)

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=max(25, min(95, quality)))
        jpeg_bytes = buf.getvalue()

        cx, cy = get_cursor_pos()
        m_left = int(mon["left"])
        m_top = int(mon["top"])
        m_w = max(1, int(mon["width"]))
        m_h = max(1, int(mon["height"]))

        if not protected and m_left <= cx < m_left + m_w and m_top <= cy < m_top + m_h:
            norm_x = (cx - m_left) / float(m_w)
            norm_y = (cy - m_top) / float(m_h)
        else:
            norm_x = -1.0
            norm_y = -1.0

        digest = hashlib.blake2b(jpeg_bytes, digest_size=12).hexdigest()
        return CapturedFrame(
            jpeg_bytes=jpeg_bytes,
            width=img.width,
            height=img.height,
            monitor_id=monitor_id,
            cursor_x=norm_x,
            cursor_y=norm_y,
            digest=digest,
            protected=protected,
        )
