"""Tests for PocketDesk system tray icon rendering and Windows startup registry helpers."""

from __future__ import annotations

import sys
import unittest

from pocketdesk.tray import (
    create_tray_icon_image,
    get_autostart_command,
    is_autostart_enabled,
    set_autostart_enabled,
)


class TrayTests(unittest.TestCase):
    def test_tray_icon_image_and_autostart_command(self) -> None:
        img = create_tray_icon_image(64)
        self.assertEqual(img.size, (64, 64))
        self.assertEqual(img.mode, "RGBA")

        cmd = get_autostart_command()
        self.assertIn("run.py", cmd)
        self.assertIn("--tray", cmd)

    @unittest.skipUnless(sys.platform == "win32", "Windows registry test")
    def test_windows_autostart_registry_roundtrip_isolated_key(self) -> None:
        import winreg

        test_key = r"Software\PocketDeskTestRun"
        try:
            self.assertFalse(is_autostart_enabled(test_key))
            self.assertTrue(set_autostart_enabled(True, test_key))
            self.assertTrue(is_autostart_enabled(test_key))
            self.assertFalse(set_autostart_enabled(False, test_key))
            self.assertFalse(is_autostart_enabled(test_key))
        finally:
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, test_key)
            except OSError:
                pass


if __name__ == "__main__":
    unittest.main()
