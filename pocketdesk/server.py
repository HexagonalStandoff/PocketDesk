"""Dual server for PocketDesk: HTTPS+WSS for phones and loopback-only Host Dashboard."""

from __future__ import annotations

import asyncio
import json
import mimetypes
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from websockets.asyncio.server import ServerConnection, serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from .capture import CapturedFrame, ScreenCapturer
from .config import Config, get_lan_ips
from .input_win import WindowsInputController
from .qrcode_gen import qr_to_svg
from .remote_net import CloudflareTunnelManager, TailscaleInfo, discover_tailscale
from .security import SecurityManager, build_ssl_context, ensure_tls_certificate
from .tray import is_autostart_enabled, set_autostart_enabled

STATIC_DIR = Path(__file__).resolve().parent / "static"

PRESETS: dict[str, tuple[int, int, float]] = {
    # preset_name: (max_width, jpeg_quality, target_fps)
    "smooth": (1280, 58, 30.0),
    "balanced": (1600, 72, 28.0),
    "sharp": (2560, 84, 22.0),
}

# 20-byte binary frame header: magic(0x50), version(1), flags, seq, cx, cy, w, h
_FRAME_HEADER = struct.Struct("!BBHIffHH")


@dataclass
class PhoneSession:
    ws: ServerConnection
    device_id: str
    device_name: str
    client_ip: str
    connected_at: float = field(default_factory=time.time)
    monitor_id: int = 1
    preset: str = "balanced"
    last_seq_sent: int = 0
    last_seq_acked: int = 0
    last_digest: str = ""
    last_cursor: tuple[float, float] = (-1.0, -1.0)
    force_keyframe: bool = True


def _security_headers(content_type: str, no_store: bool = False) -> Headers:
    h = Headers(
        [
            ("Content-Type", content_type),
            ("X-Content-Type-Options", "nosniff"),
            ("X-Frame-Options", "DENY"),
            ("Referrer-Policy", "no-referrer"),
        ]
    )
    if no_store:
        h["Cache-Control"] = "no-store"
    else:
        h["Cache-Control"] = "no-cache"
    return h


def _serve_static(rel_path: str, allowed_files: set[str]) -> Response:
    clean = rel_path.lstrip("/")
    if clean not in allowed_files:
        return Response(
            404,
            "Not Found",
            _security_headers("text/plain; charset=utf-8", no_store=True),
            b"Not Found",
        )
    file_path = (STATIC_DIR / clean).resolve()
    if not file_path.is_file() or file_path.parent != STATIC_DIR.resolve():
        return Response(
            404,
            "Not Found",
            _security_headers("text/plain; charset=utf-8", no_store=True),
            b"Not Found",
        )
    mime, _ = mimetypes.guess_type(str(file_path))
    if file_path.suffix == ".svg":
        mime = "image/svg+xml"
    elif file_path.suffix == ".json":
        mime = "application/manifest+json; charset=utf-8"
    elif mime and mime.startswith("text/"):
        mime = f"{mime}; charset=utf-8"
    elif file_path.suffix == ".js":
        mime = "application/javascript; charset=utf-8"
    body = file_path.read_bytes()
    return Response(200, "OK", _security_headers(mime or "application/octet-stream"), body)


class PocketDeskServer:
    """Coordinates HTTPS+WSS remote sessions and the localhost-only Host UI."""

    def __init__(self, config: Config | None = None) -> None:
        self.config = config or Config()
        self.config.ensure_dirs()

        self.lan_ips = get_lan_ips()
        self.tailscale: TailscaleInfo = discover_tailscale()
        self.tunnel = CloudflareTunnelManager()

        extra_dns = [self.tailscale.dns_name] if self.tailscale.dns_name else []
        all_ips = list(self.lan_ips)
        if self.tailscale.ipv4 and self.tailscale.ipv4 not in all_ips:
            all_ips.append(self.tailscale.ipv4)

        cert_path, key_path, fingerprint = ensure_tls_certificate(
            self.config.data_dir, all_ips, extra_dns=extra_dns
        )
        self.cert_path = cert_path
        self.key_path = key_path
        self.fingerprint = fingerprint
        self.ssl_context = build_ssl_context(cert_path, key_path)

        self.security = SecurityManager(
            data_dir=self.config.data_dir,
            pin_ttl_seconds=self.config.pin_ttl_seconds,
            max_pin_attempts=self.config.max_pin_attempts,
            lockout_seconds=self.config.lockout_seconds,
        )
        self.capturer = ScreenCapturer()
        self.input = WindowsInputController()
        self._input_pool = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="pocketdesk-input"
        )
        self._capture_pool = ThreadPoolExecutor(
            max_workers=2, thread_name_prefix="pocketdesk-capture"
        )

        self.view_only: bool = False
        self._sessions: dict[ServerConnection, PhoneSession] = {}
        self._host_clients: set[ServerConnection] = set()
        self._remote_server: Any = None
        self._host_server: Any = None
        self._stop_event: asyncio.Event | None = None

    @property
    def primary_ip(self) -> str:
        for ip in self.lan_ips:
            if not ip.startswith("100."):
                return ip
        return self.lan_ips[0] if self.lan_ips else "127.0.0.1"

    def get_endpoints(self) -> list[dict[str, str]]:
        """Return ordered connection endpoints (LAN first, then Tailscale, then public tunnel)."""
        endpoints: list[dict[str, str]] = []
        seen: set[str] = set()

        def _add(kind: str, label: str, url: str) -> None:
            if url and url not in seen:
                seen.add(url)
                endpoints.append({"kind": kind, "label": label, "url": url})

        # 1. Local Wi-Fi / LAN
        for ip in self.lan_ips:
            if not ip.startswith("100."):
                _add("lan", f"Local Wi-Fi ({ip})", f"https://{ip}:{self.config.remote_port}")
                break

        # 2. Tailscale Private Mesh VPN (works anywhere in the world)
        # The raw 100.x IP goes first: it is what the Tailscale QR encodes, and it needs no
        # MagicDNS lookup and is exempt from iOS App Transport Security host checks.
        if self.tailscale.running:
            if self.tailscale.ipv4:
                _add(
                    "tailscale",
                    f"Tailscale IP ({self.tailscale.ipv4})",
                    f"https://{self.tailscale.ipv4}:{self.config.remote_port}",
                )
            if self.tailscale.dns_name:
                _add(
                    "tailscale",
                    "Tailscale MagicDNS (Anywhere)",
                    f"https://{self.tailscale.dns_name}:{self.config.remote_port}",
                )

        # 3. Configured static public URL or active Cloudflare Tunnel
        if self.config.public_url:
            _add("tunnel", "Public URL (Anywhere)", self.config.public_url)
        tunnel_state = self.tunnel.get_state()
        if tunnel_state.get("status") == "running" and tunnel_state.get("url"):
            _add("tunnel", "Cloudflare Tunnel (Anywhere)", str(tunnel_state["url"]))

        if not endpoints:
            _add("lan", "Localhost", f"https://127.0.0.1:{self.config.remote_port}")
        return endpoints

    def pairing_url(self, include_pin: bool = True, prefer_kind: str = "auto") -> str:
        endpoints = self.get_endpoints()
        base = endpoints[0]["url"]
        if prefer_kind != "auto":
            for ep in endpoints:
                if ep["kind"] == prefer_kind:
                    base = ep["url"]
                    break
        if include_pin:
            pin = self.security.get_pairing_info()["pin"]
            return f"{base}/#pair={pin}"
        return base

    def host_ui_url(self) -> str:
        return f"http://{self.config.host_ui_host}:{self.config.host_ui_port}"

    def _build_host_snapshot(self) -> dict[str, Any]:
        pairing = self.security.get_pairing_info()
        endpoints = self.get_endpoints()
        base_urls = [ep["url"] for ep in endpoints]
        qr_by_kind: dict[str, str] = {}
        url_by_kind: dict[str, str] = {}
        for ep in endpoints:
            kind = ep["kind"]
            if kind not in qr_by_kind:
                pair_u = f"{ep['url']}/#pair={pairing['pin']}"
                url_by_kind[kind] = ep["url"]
                qr_by_kind[kind] = qr_to_svg(pair_u)

        pair_url = f"{endpoints[0]['url']}/#pair={pairing['pin']}"
        active_by_id: dict[str, dict[str, Any]] = {}
        for sess in self._sessions.values():
            active_by_id[sess.device_id] = {
                "device_id": sess.device_id,
                "device_name": sess.device_name,
                "client_ip": sess.client_ip,
                "connected_at": sess.connected_at,
                "monitor_id": sess.monitor_id,
                "preset": sess.preset,
            }
        devices = self.security.list_devices()
        for dev in devices:
            dev["online"] = dev["device_id"] in active_by_id
            dev["session"] = active_by_id.get(dev["device_id"])

        return {
            "type": "host_state",
            "pin": pairing["pin"],
            "expires_in": pairing["expires_in"],
            "locked_for": pairing["locked_for"],
            "urls": base_urls,
            "endpoints": endpoints,
            "url_by_kind": url_by_kind,
            "qr_by_kind": qr_by_kind,
            "pair_url": pair_url,
            "qr_svg": qr_to_svg(pair_url),
            "tailscale": {
                "installed": self.tailscale.installed,
                "running": self.tailscale.running,
                "ipv4": self.tailscale.ipv4,
                "dns_name": self.tailscale.dns_name,
            },
            "tunnel": self.tunnel.get_state(),
            "fingerprint": self.fingerprint,
            "view_only": self.view_only,
            "autostart": is_autostart_enabled(),
            "monitors": self.capturer.list_monitors(),
            "devices": devices,
            "active_count": len(self._sessions),
        }

    async def _broadcast_host_state(self) -> None:
        if not self._host_clients:
            return
        payload = json.dumps(self._build_host_snapshot())
        dead: list[ServerConnection] = []
        for client in list(self._host_clients):
            try:
                await client.send(payload)
            except Exception:
                dead.append(client)
        for client in dead:
            self._host_clients.discard(client)

    async def _broadcast_phone_state(self) -> None:
        monitors = self.capturer.list_monitors()
        endpoints = self.get_endpoints()
        for sess in list(self._sessions.values()):
            try:
                await sess.ws.send(
                    json.dumps(
                        {
                            "type": "state",
                            "monitors": monitors,
                            "monitor_id": sess.monitor_id,
                            "view_only": self.view_only,
                            "endpoints": endpoints,
                        }
                    )
                )
            except Exception:
                pass

    # ---------------- Phone HTTPS + WSS handlers ----------------

    def _process_phone_http(
        self, connection: ServerConnection, request: Request
    ) -> Response | None:
        parsed = urlparse(request.path)
        path = parsed.path

        if path == "/ws":
            # Allow WebSocket upgrade to proceed
            return None

        if path == "/health":
            body = json.dumps({"ok": True, "service": "pocketdesk"}).encode("utf-8")
            return Response(
                200,
                "OK",
                _security_headers("application/json; charset=utf-8", no_store=True),
                body,
            )

        if path == "/":
            path = "/phone.html"

        allowed = {"phone.html", "phone.css", "phone.js", "manifest.json", "icon.svg"}
        return _serve_static(path, allowed)

    async def _stream_loop(self, sess: PhoneSession) -> None:
        loop = asyncio.get_running_loop()
        seq = 0
        last_idle_ping = time.monotonic()

        while True:
            max_w, quality, fps = PRESETS.get(sess.preset, PRESETS["balanced"])
            interval = 1.0 / fps
            t0 = time.monotonic()

            # Flow control: wait briefly if client has >= 2 unacked frames in flight
            if sess.last_seq_sent - sess.last_seq_acked >= 2:
                await asyncio.sleep(0.015)
                if sess.last_seq_sent - sess.last_seq_acked >= 4:
                    continue

            frame: CapturedFrame = await loop.run_in_executor(
                self._capture_pool,
                self.capturer.capture,
                sess.monitor_id,
                max_w,
                quality,
            )

            cursor_moved = (
                abs(frame.cursor_x - sess.last_cursor[0]) > 0.0005
                or abs(frame.cursor_y - sess.last_cursor[1]) > 0.0005
            )
            image_changed = frame.digest != sess.last_digest

            if sess.force_keyframe or image_changed:
                seq += 1
                flags = 1 if frame.protected else 0
                header = _FRAME_HEADER.pack(
                    0x50,
                    1,
                    flags,
                    seq,
                    frame.cursor_x,
                    frame.cursor_y,
                    frame.width,
                    frame.height,
                )
                await sess.ws.send(header + frame.jpeg_bytes)
                sess.last_seq_sent = seq
                sess.last_digest = frame.digest
                sess.last_cursor = (frame.cursor_x, frame.cursor_y)
                sess.force_keyframe = False
                last_idle_ping = time.monotonic()
            elif cursor_moved:
                sess.last_cursor = (frame.cursor_x, frame.cursor_y)
                await sess.ws.send(
                    json.dumps(
                        {
                            "type": "cursor",
                            "cx": round(frame.cursor_x, 5),
                            "cy": round(frame.cursor_y, 5),
                        }
                    )
                )
                last_idle_ping = time.monotonic()
            elif time.monotonic() - last_idle_ping > 4.0:
                await sess.ws.send(json.dumps({"type": "keepalive"}))
                last_idle_ping = time.monotonic()

            elapsed = time.monotonic() - t0
            sleep_for = interval - elapsed
            if sleep_for > 0.002:
                await asyncio.sleep(sleep_for)

    async def _handle_input_msg(self, sess: PhoneSession, msg: dict[str, Any]) -> None:
        if self.view_only:
            return
        mtype = msg.get("type")
        loop = asyncio.get_running_loop()

        if mtype == "mouse_abs":
            mon_rect = self.capturer.get_monitor_rect(sess.monitor_id)
            nx = float(msg.get("x", 0.0))
            ny = float(msg.get("y", 0.0))
            action = str(msg.get("action", "move"))
            button = str(msg.get("button", "left"))

            def _do_abs() -> None:
                self.input.move_absolute(nx, ny, mon_rect)
                if action == "rclick":
                    self.input.mouse_button("right", "click")
                elif action in ("click", "dblclick", "down", "up"):
                    self.input.mouse_button(button, action)

            await loop.run_in_executor(self._input_pool, _do_abs)

        elif mtype == "mouse_rel":
            dx = max(-400.0, min(400.0, float(msg.get("dx", 0.0))))
            dy = max(-400.0, min(400.0, float(msg.get("dy", 0.0))))
            await loop.run_in_executor(self._input_pool, self.input.move_relative, dx, dy)

        elif mtype == "mouse_btn":
            button = str(msg.get("button", "left"))
            action = str(msg.get("action", "click"))
            await loop.run_in_executor(
                self._input_pool, self.input.mouse_button, button, action
            )

        elif mtype == "scroll":
            dx = max(-20.0, min(20.0, float(msg.get("dx", 0.0))))
            dy = max(-20.0, min(20.0, float(msg.get("dy", 0.0))))
            await loop.run_in_executor(self._input_pool, self.input.scroll, dx, dy)

        elif mtype == "key_text":
            text = str(msg.get("text", ""))[:256]
            mods = msg.get("modifiers") or []
            if isinstance(mods, list):
                await loop.run_in_executor(
                    self._input_pool,
                    self.input.type_text,
                    text,
                    [str(m) for m in mods[:4]],
                )

        elif mtype == "key":
            key = str(msg.get("key", ""))[:32]
            action = str(msg.get("action", "tap"))
            mods = msg.get("modifiers") or []
            if isinstance(mods, list):
                await loop.run_in_executor(
                    self._input_pool,
                    self.input.press_key,
                    key,
                    [str(m) for m in mods[:4]],
                    action,
                )

    async def _phone_ws_handler(self, ws: ServerConnection) -> None:
        client_ip = ws.remote_address[0] if ws.remote_address else ""
        sess: PhoneSession | None = None
        stream_task: asyncio.Task[None] | None = None

        try:
            await ws.send(json.dumps({"type": "auth_required"}))

            async for raw in ws:
                if not isinstance(raw, str):
                    continue
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue

                mtype = msg.get("type")

                if mtype == "ping":
                    await ws.send(json.dumps({"type": "pong", "ts": msg.get("ts")}))
                    continue

                if sess is None:
                    if mtype == "pair":
                        pin = str(msg.get("pin", ""))
                        dev_name = str(msg.get("device_name", "Phone"))
                        ok, res = self.security.pair_with_pin(pin, dev_name, client_ip)
                        if not ok:
                            await ws.send(json.dumps({"type": "pair_error", **res}))
                            await self._broadcast_host_state()
                            continue

                        monitors = self.capturer.list_monitors()
                        default_mon = monitors[0]["id"] if monitors else 1
                        sess = PhoneSession(
                            ws=ws,
                            device_id=res["device_id"],
                            device_name=res["device_name"],
                            client_ip=client_ip,
                            monitor_id=default_mon,
                        )
                        self._sessions[ws] = sess
                        await ws.send(
                            json.dumps(
                                {
                                    "type": "paired",
                                    **res,
                                    "monitors": monitors,
                                    "monitor_id": default_mon,
                                    "view_only": self.view_only,
                                    "fingerprint": self.fingerprint,
                                    "endpoints": self.get_endpoints(),
                                }
                            )
                        )
                        stream_task = asyncio.create_task(self._stream_loop(sess))
                        await self._broadcast_host_state()
                        continue

                    if mtype == "auth":
                        dev_id = str(msg.get("device_id", ""))
                        token = str(msg.get("device_token", ""))
                        dev = self.security.verify_device(dev_id, token, client_ip)
                        if dev is None:
                            await ws.send(
                                json.dumps(
                                    {
                                        "type": "auth_error",
                                        "error": "Session expired or revoked. Please pair again.",
                                    }
                                )
                            )
                            continue

                        monitors = self.capturer.list_monitors()
                        default_mon = monitors[0]["id"] if monitors else 1
                        sess = PhoneSession(
                            ws=ws,
                            device_id=dev.device_id,
                            device_name=dev.name,
                            client_ip=client_ip,
                            monitor_id=default_mon,
                        )
                        self._sessions[ws] = sess
                        await ws.send(
                            json.dumps(
                                {
                                    "type": "authed",
                                    "device_id": dev.device_id,
                                    "device_name": dev.name,
                                    "monitors": monitors,
                                    "monitor_id": default_mon,
                                    "view_only": self.view_only,
                                    "fingerprint": self.fingerprint,
                                    "endpoints": self.get_endpoints(),
                                }
                            )
                        )
                        stream_task = asyncio.create_task(self._stream_loop(sess))
                        await self._broadcast_host_state()
                        continue

                    await ws.send(json.dumps({"type": "auth_required"}))
                    continue

                # Authenticated session commands
                if mtype == "frame_ack":
                    seq = int(msg.get("seq", 0))
                    if seq > sess.last_seq_acked:
                        sess.last_seq_acked = seq
                elif mtype == "stream_config":
                    if "monitor_id" in msg:
                        sess.monitor_id = int(msg["monitor_id"])
                        sess.force_keyframe = True
                    if msg.get("preset") in PRESETS:
                        sess.preset = str(msg["preset"])
                        sess.force_keyframe = True
                    await self._broadcast_host_state()
                elif mtype == "request_keyframe":
                    sess.force_keyframe = True
                elif mtype == "unpair":
                    self.security.revoke_device(sess.device_id)
                    await ws.close(4001, "Unpaired")
                    break
                else:
                    await self._handle_input_msg(sess, msg)

        except ConnectionClosed:
            pass
        finally:
            if stream_task is not None:
                stream_task.cancel()
                try:
                    await stream_task
                except BaseException:
                    pass
            if ws in self._sessions:
                del self._sessions[ws]
                await self._broadcast_host_state()

    # ---------------- Loopback-only Host Dashboard handlers ----------------

    def _is_loopback_origin(self, origin: str | None) -> bool:
        if not origin:
            return True
        parsed = urlparse(origin)
        return parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost")

    def _process_host_http(
        self, connection: ServerConnection, request: Request
    ) -> Response | None:
        remote_ip = connection.remote_address[0] if connection.remote_address else ""
        if remote_ip not in ("127.0.0.1", "::1"):
            return Response(
                403,
                "Forbidden",
                _security_headers("text/plain; charset=utf-8", no_store=True),
                b"Loopback access only",
            )

        parsed = urlparse(request.path)
        path = parsed.path

        if path == "/ws":
            origin = request.headers.get("Origin")
            if not self._is_loopback_origin(origin):
                return Response(
                    403,
                    "Forbidden",
                    _security_headers("text/plain; charset=utf-8", no_store=True),
                    b"Invalid Origin",
                )
            return None

        if path == "/":
            path = "/host.html"

        allowed = {"host.html", "host.css", "host.js", "icon.svg"}
        return _serve_static(path, allowed)

    async def _disconnect_device(self, device_id: str, reason: str = "Revoked") -> None:
        targets = [
            ws for ws, s in self._sessions.items() if s.device_id == device_id
        ]
        for ws in targets:
            try:
                await ws.close(4003, reason)
            except Exception:
                pass

    async def _host_ws_handler(self, ws: ServerConnection) -> None:
        self._host_clients.add(ws)
        try:
            await ws.send(json.dumps(self._build_host_snapshot()))

            async def _ticker() -> None:
                while True:
                    await asyncio.sleep(1.0)
                    await ws.send(json.dumps(self._build_host_snapshot()))

            tick_task = asyncio.create_task(_ticker())
            try:
                async for raw in ws:
                    if not isinstance(raw, str):
                        continue
                    try:
                        msg = json.loads(raw)
                    except ValueError:
                        continue
                    if not isinstance(msg, dict):
                        continue

                    action = msg.get("action")
                    if action == "rotate_pin":
                        self.security.rotate_pin()
                    elif action == "revoke_device":
                        dev_id = str(msg.get("device_id", ""))
                        self.security.revoke_device(dev_id)
                        await self._disconnect_device(dev_id, "Revoked by host")
                    elif action == "revoke_all":
                        self.security.revoke_all()
                        for ws_conn in list(self._sessions.keys()):
                            try:
                                await ws_conn.close(4003, "All devices revoked")
                            except Exception:
                                pass
                    elif action == "set_view_only":
                        self.view_only = bool(msg.get("enabled", False))
                        await self._broadcast_phone_state()
                    elif action == "set_autostart":
                        set_autostart_enabled(bool(msg.get("enabled", False)))
                    elif action == "start_tunnel":
                        await asyncio.to_thread(self.tunnel.start, self.config.remote_port)
                        await self._broadcast_phone_state()
                    elif action == "stop_tunnel":
                        await asyncio.to_thread(self.tunnel.stop)
                        await self._broadcast_phone_state()

                    await self._broadcast_host_state()
            finally:
                tick_task.cancel()
                try:
                    await tick_task
                except BaseException:
                    pass
        except ConnectionClosed:
            pass
        finally:
            self._host_clients.discard(ws)

    # ---------------- Lifecycle ----------------

    async def start(self) -> None:
        self._stop_event = asyncio.Event()
        if self.config.enable_tunnel:
            await asyncio.to_thread(self.tunnel.start, self.config.remote_port)
        self._remote_server = await serve(
            self._phone_ws_handler,
            self.config.remote_host,
            self.config.remote_port,
            ssl=self.ssl_context,
            process_request=self._process_phone_http,
            max_size=2 * 1024 * 1024,
            ping_interval=15,
            ping_timeout=15,
        )
        self._host_server = await serve(
            self._host_ws_handler,
            self.config.host_ui_host,
            self.config.host_ui_port,
            process_request=self._process_host_http,
            max_size=256 * 1024,
        )

    async def run_forever(self) -> None:
        await self.start()
        assert self._stop_event is not None
        await self._stop_event.wait()

    async def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        for ws_conn in list(self._sessions.keys()):
            try:
                await ws_conn.close(1001, "Server shutting down")
            except Exception:
                pass
        for hc in list(self._host_clients):
            try:
                await hc.close(1001, "Server shutting down")
            except Exception:
                pass
        if self._remote_server is not None:
            self._remote_server.close()
            await self._remote_server.wait_closed()
        if self._host_server is not None:
            self._host_server.close()
            await self._host_server.wait_closed()
        self.tunnel.stop()
        self._input_pool.shutdown(wait=False)
        self._capture_pool.shutdown(wait=False)
