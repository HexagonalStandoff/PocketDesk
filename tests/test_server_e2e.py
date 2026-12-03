"""End-to-end integration tests for PocketDesk HTTPS+WSS and Host Dashboard servers."""

from __future__ import annotations

import asyncio
import json
import socket
import ssl
import struct
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from pocketdesk.config import Config
from pocketdesk.server import PocketDeskServer


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class ServerE2ETests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.remote_port = _free_port()
        self.host_port = _free_port()
        cfg = Config(
            remote_host="127.0.0.1",
            remote_port=self.remote_port,
            host_ui_host="127.0.0.1",
            host_ui_port=self.host_port,
            data_dir=Path(self._tmp.name),
            open_browser=False,
        )
        self.server = PocketDeskServer(cfg)
        await self.server.start()

        self.client_ssl = ssl.create_default_context()
        self.client_ssl.check_hostname = False
        self.client_ssl.verify_mode = ssl.CERT_NONE

    async def asyncTearDown(self) -> None:
        await self.server.stop()
        self._tmp.cleanup()

    def _https_get(self, path: str) -> tuple[int, dict[str, str], bytes]:
        url = f"https://127.0.0.1:{self.remote_port}{path}"
        req = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(req, context=self.client_ssl, timeout=5) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, dict(err.headers), err.read()

    async def test_http_routes_and_security_isolation(self) -> None:
        status, headers, body = await asyncio.to_thread(self._https_get, "/")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertIn(b"PocketDesk", body)

        status_health, _, body_health = await asyncio.to_thread(self._https_get, "/health")
        self.assertEqual(status_health, 200)
        self.assertTrue(json.loads(body_health)["ok"])

        # Host UI files must NOT be served on the phone port
        status_host, _, _ = await asyncio.to_thread(self._https_get, "/host.html")
        self.assertEqual(status_host, 404)

        # Cross-site WebSocket origin on loopback host WS must be rejected (403)
        with self.assertRaises(InvalidStatus) as ctx:
            async with connect(
                f"ws://127.0.0.1:{self.host_port}/ws",
                origin="https://evil.example.com",
            ):
                pass
        self.assertEqual(ctx.exception.response.status_code, 403)

    async def test_pair_stream_reauth_and_host_revocation(self) -> None:
        phone_ws_url = f"wss://127.0.0.1:{self.remote_port}/ws"
        host_ws_url = f"ws://127.0.0.1:{self.host_port}/ws"

        async with connect(host_ws_url) as host_ws:
            host_state = json.loads(await asyncio.wait_for(host_ws.recv(), timeout=3))
            self.assertEqual(host_state["type"], "host_state")
            pin = host_state["pin"]

            # 1. Phone connects, fails with wrong PIN, then pairs with valid PIN
            async with connect(phone_ws_url, ssl=self.client_ssl) as phone_ws:
                msg0 = json.loads(await asyncio.wait_for(phone_ws.recv(), timeout=3))
                self.assertEqual(msg0["type"], "auth_required")

                wrong_pin = "000000" if pin != "000000" else "999999"
                await phone_ws.send(
                    json.dumps({"type": "pair", "pin": wrong_pin, "device_name": "Pixel"})
                )
                err_msg = json.loads(await asyncio.wait_for(phone_ws.recv(), timeout=3))
                self.assertEqual(err_msg["type"], "pair_error")

                await phone_ws.send(
                    json.dumps({"type": "pair", "pin": pin, "device_name": "Pixel 9"})
                )
                paired = json.loads(await asyncio.wait_for(phone_ws.recv(), timeout=3))
                self.assertEqual(paired["type"], "paired")
                device_id = paired["device_id"]
                device_token = paired["device_token"]
                self.assertGreaterEqual(len(paired["monitors"]), 1)
                self.assertGreaterEqual(len(paired.get("endpoints", [])), 1)
                self.assertIn("tailscale", host_state)
                self.assertIn("tunnel", host_state)

                # Receive first binary JPEG frame
                frame_bytes = None
                for _ in range(5):
                    pkt = await asyncio.wait_for(phone_ws.recv(), timeout=3)
                    if isinstance(pkt, bytes):
                        frame_bytes = pkt
                        break
                self.assertIsNotNone(frame_bytes)
                assert frame_bytes is not None
                magic, ver, _, seq, _, _, w, h = struct.unpack("!BBHIffHH", frame_bytes[:20])
                self.assertEqual(magic, 0x50)
                self.assertEqual(ver, 1)
                self.assertEqual(seq, 1)
                self.assertGreater(w, 0)
                self.assertGreater(h, 0)
                # JPEG SOI marker 0xFF 0xD8
                self.assertEqual(frame_bytes[20:22], b"\xff\xd8")

            # 2. Reconnect using saved token, then revoke from Host Dashboard
            async with connect(phone_ws_url, ssl=self.client_ssl) as phone_ws2:
                _ = await asyncio.wait_for(phone_ws2.recv(), timeout=3)
                await phone_ws2.send(
                    json.dumps(
                        {
                            "type": "auth",
                            "device_id": device_id,
                            "device_token": device_token,
                        }
                    )
                )
                authed = json.loads(await asyncio.wait_for(phone_ws2.recv(), timeout=3))
                self.assertEqual(authed["type"], "authed")

                # Host toggles view-only mode and phone receives updated state
                await host_ws.send(json.dumps({"action": "set_view_only", "enabled": True}))
                saw_view_only = False
                for _ in range(10):
                    pkt = await asyncio.wait_for(phone_ws2.recv(), timeout=3)
                    if isinstance(pkt, str):
                        data = json.loads(pkt)
                        if data.get("type") == "state" and data.get("view_only") is True:
                            saw_view_only = True
                            break
                self.assertTrue(saw_view_only)

                # Host revokes the device -> active phone WS must close
                await host_ws.send(
                    json.dumps({"action": "revoke_device", "device_id": device_id})
                )
                with self.assertRaises(Exception):
                    while True:
                        await asyncio.wait_for(phone_ws2.recv(), timeout=3)

            # 3. Revoked token can no longer authenticate
            async with connect(phone_ws_url, ssl=self.client_ssl) as phone_ws3:
                _ = await asyncio.wait_for(phone_ws3.recv(), timeout=3)
                await phone_ws3.send(
                    json.dumps(
                        {
                            "type": "auth",
                            "device_id": device_id,
                            "device_token": device_token,
                        }
                    )
                )
                denied = json.loads(await asyncio.wait_for(phone_ws3.recv(), timeout=3))
                self.assertEqual(denied["type"], "auth_error")


if __name__ == "__main__":
    unittest.main()
