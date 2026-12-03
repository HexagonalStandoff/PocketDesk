"""Windows system tray integration and login auto-start helper for PocketDesk."""

from __future__ import annotations

import asyncio
import sys
import webbrowser
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image, ImageDraw

if TYPE_CHECKING:
    from .server import PocketDeskServer

_RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE_NAME = "PocketDesk"


def get_autostart_command() -> str:
    """Build the silent pythonw command line used for Windows login startup."""
    run_py = Path(__file__).resolve().parent.parent / "run.py"
    py_exe = Path(sys.executable)
    pythonw = py_exe.with_name("pythonw.exe")
    exe = pythonw if pythonw.is_file() else py_exe
    return f'"{exe}" "{run_py}" --tray'


def is_autostart_enabled(reg_path: str = _RUN_REG_PATH) -> bool:
    """Return True if PocketDesk is registered to start on Windows login."""
    if sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, _RUN_VALUE_NAME)
            return bool(str(val).strip())
    except FileNotFoundError:
        return False
    except OSError:
        return False


def set_autostart_enabled(enabled: bool, reg_path: str = _RUN_REG_PATH) -> bool:
    """Enable or disable starting PocketDesk minimized to tray on Windows login."""
    if sys.platform != "win32":
        return False
    import winreg

    if enabled:
        cmd = get_autostart_command()
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(key, _RUN_VALUE_NAME, 0, winreg.REG_SZ, cmd)
        return True

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.DeleteValue(key, _RUN_VALUE_NAME)
    except FileNotFoundError:
        pass
    return False


def create_tray_icon_image(size: int = 64) -> Image.Image:
    """Render a crisp PocketDesk tray icon matching the app branding."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Dark rounded container
    draw.rounded_rectangle(
        (2, 2, size - 3, size - 3),
        radius=max(6, size // 4),
        fill=(20, 24, 31, 255),
        outline=(52, 62, 78, 255),
        width=2,
    )
    # Monitor outline (blue)
    draw.rounded_rectangle(
        (10, 14, 44, 38),
        radius=4,
        outline=(96, 165, 250, 255),
        width=3,
    )
    draw.line((21, 44, 33, 44), fill=(96, 165, 250, 255), width=3)
    # Phone overlay (green)
    draw.rounded_rectangle(
        (37, 24, 54, 52),
        radius=4,
        fill=(11, 13, 16, 255),
        outline=(52, 211, 153, 255),
        width=3,
    )
    draw.ellipse((44, 45, 47, 48), fill=(52, 211, 153, 255))
    return img


class PocketDeskTray:
    """Manages a detached pystray system tray icon bound to PocketDeskServer."""

    def __init__(self, server: PocketDeskServer, loop: asyncio.AbstractEventLoop) -> None:
        self.server = server
        self.loop = loop
        self._icon: Any = None

    def start(self) -> None:
        import pystray

        def _open_host(_icon: Any, _item: Any) -> None:
            webbrowser.open(self.server.host_ui_url())

        def _toggle_view_only(icon: Any, _item: Any) -> None:
            async def _apply() -> None:
                self.server.view_only = not self.server.view_only
                await self.server._broadcast_phone_state()
                await self.server._broadcast_host_state()

            asyncio.run_coroutine_threadsafe(_apply(), self.loop)
            icon.update_menu()

        def _toggle_autostart(icon: Any, _item: Any) -> None:
            set_autostart_enabled(not is_autostart_enabled())
            async def _refresh() -> None:
                await self.server._broadcast_host_state()

            asyncio.run_coroutine_threadsafe(_refresh(), self.loop)
            icon.update_menu()

        def _quit(icon: Any, _item: Any) -> None:
            icon.stop()
            self.loop.call_soon_threadsafe(
                lambda: asyncio.create_task(self.server.stop())
            )

        menu = pystray.Menu(
            pystray.MenuItem(
                f"PocketDesk ({self.server.primary_ip})",
                None,
                enabled=False,
            ),
            pystray.MenuItem(
                "Open Control Panel / QR",
                _open_host,
                default=True,
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "View-Only Mode",
                _toggle_view_only,
                checked=lambda _item: self.server.view_only,
            ),
            pystray.MenuItem(
                "Start with Windows (Tray)",
                _toggle_autostart,
                checked=lambda _item: is_autostart_enabled(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit PocketDesk", _quit),
        )

        self._icon = pystray.Icon(
            "PocketDesk",
            create_tray_icon_image(),
            "PocketDesk — Remote Monitor, Keyboard & Mouse",
            menu,
        )
        self._icon.run_detached()

    def stop(self) -> None:
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:
                pass
            self._icon = None
