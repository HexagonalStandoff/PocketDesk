"""Unit tests for PocketDesk pairing security, token hashing, lockout, and TLS cert generation."""

from __future__ import annotations

import json
import ssl
import tempfile
import unittest
from pathlib import Path

from pocketdesk.security import SecurityManager, build_ssl_context, ensure_tls_certificate


class SecurityTests(unittest.TestCase):
    def test_pin_pairing_single_use_and_hashed_storage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            sec = SecurityManager(data_dir, pin_ttl_seconds=120, max_pin_attempts=3)
            pin = sec.get_pairing_info()["pin"]
            self.assertEqual(len(pin), 6)
            self.assertTrue(pin.isdigit())

            ok, res = sec.pair_with_pin(pin, "Test iPhone", "192.168.1.50")
            self.assertTrue(ok)
            dev_id = res["device_id"]
            token = res["device_token"]

            # PIN must rotate after a successful pairing (single-use)
            self.assertNotEqual(sec.get_pairing_info()["pin"], pin)

            # Raw token must NOT appear on disk
            stored_text = (data_dir / "paired_devices.json").read_text(encoding="utf-8")
            self.assertNotIn(token, stored_text)
            stored = json.loads(stored_text)
            self.assertEqual(len(stored["devices"]), 1)

            # Valid token verifies; wrong token fails
            self.assertIsNotNone(sec.verify_device(dev_id, token, "192.168.1.50"))
            self.assertIsNone(sec.verify_device(dev_id, token + "x", "192.168.1.50"))

            # Reloading from disk preserves device authentication
            sec2 = SecurityManager(data_dir)
            self.assertIsNotNone(sec2.verify_device(dev_id, token))

            # Revocation invalidates token immediately
            self.assertTrue(sec2.revoke_device(dev_id))
            self.assertIsNone(sec2.verify_device(dev_id, token))

    def test_bruteforce_lockout_and_host_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sec = SecurityManager(Path(tmp), max_pin_attempts=3, lockout_seconds=60)
            real_pin = sec.get_pairing_info()["pin"]
            wrong_pin = "000000" if real_pin != "000000" else "111111"

            for _ in range(2):
                ok, res = sec.pair_with_pin(wrong_pin, "Phone")
                self.assertFalse(ok)
                self.assertIn("attempts left", res["error"])

            # 3rd failure triggers lockout
            ok, res = sec.pair_with_pin(wrong_pin, "Phone")
            self.assertFalse(ok)
            self.assertGreater(res.get("locked_for", 0), 0)

            # Even the real PIN is blocked during lockout
            ok, res = sec.pair_with_pin(real_pin, "Phone")
            self.assertFalse(ok)
            self.assertGreater(res.get("locked_for", 0), 0)

            # Explicit host rotation clears lockout
            rotated = sec.rotate_pin()
            self.assertEqual(rotated["locked_for"], 0)
            ok, _ = sec.pair_with_pin(rotated["pin"], "Phone")
            self.assertTrue(ok)

    def test_tls_san_cert_generation_and_reuse(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            cert, key, fp = ensure_tls_certificate(data_dir, ["192.168.1.42"])
            self.assertTrue(cert.is_file())
            self.assertTrue(key.is_file())
            self.assertEqual(len(fp.split(":")), 32)

            ctx = build_ssl_context(cert, key)
            self.assertIsInstance(ctx, ssl.SSLContext)

            # Second call with same IPs reuses the exact same cert
            mtime_before = cert.stat().st_mtime_ns
            _, _, fp2 = ensure_tls_certificate(data_dir, ["192.168.1.42"])
            self.assertEqual(fp, fp2)
            self.assertEqual(cert.stat().st_mtime_ns, mtime_before)


if __name__ == "__main__":
    unittest.main()
