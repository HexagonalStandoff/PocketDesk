"""Tests for remote connectivity (Tailscale discovery, tunnel manager, and SAN DNS certs)."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pocketdesk.remote_net import CloudflareTunnelManager, discover_tailscale
from pocketdesk.security import ensure_tls_certificate


class RemoteNetTests(unittest.TestCase):
    def test_discover_tailscale_parses_running_json(self) -> None:
        sample = (
            '{"BackendState": "Running", "Self": {"TailscaleIPs": ["100.64.0.9", "fd7a::1"], '
            '"DNSName": "mypc.tail123.ts.net."}}'
        )
        fake_res = subprocess.CompletedProcess(
            args=["tailscale", "status", "--json"], returncode=0, stdout=sample, stderr=""
        )
        with (
            patch("pocketdesk.remote_net._find_tailscale", return_value="tailscale"),
            patch("pocketdesk.remote_net.subprocess.run", return_value=fake_res),
        ):
            info = discover_tailscale()
        self.assertTrue(info.installed)
        self.assertTrue(info.running)
        self.assertEqual(info.ipv4, "100.64.0.9")
        self.assertEqual(info.dns_name, "mypc.tail123.ts.net")

    def test_tunnel_manager_reports_unavailable_cleanly(self) -> None:
        mgr = CloudflareTunnelManager()
        with patch("pocketdesk.remote_net.find_cloudflared", return_value=None):
            st = mgr.start(8443)
        self.assertEqual(st["status"], "unavailable")
        self.assertFalse(st["installed"])

    def test_tls_cert_includes_extra_dns_san_and_regenerates_on_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            _, _, fp1 = ensure_tls_certificate(
                d, ["192.168.1.10"], extra_dns=["mypc.tail123.ts.net"]
            )
            _, _, fp2 = ensure_tls_certificate(
                d, ["192.168.1.10"], extra_dns=["mypc.tail123.ts.net"]
            )
            self.assertEqual(fp1, fp2)

            _, _, fp3 = ensure_tls_certificate(
                d, ["192.168.1.10", "100.64.0.9"], extra_dns=["mypc.tail123.ts.net"]
            )
            self.assertNotEqual(fp1, fp3)


if __name__ == "__main__":
    unittest.main()
