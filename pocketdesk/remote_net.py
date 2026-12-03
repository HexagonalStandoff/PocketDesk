"""Remote / global connectivity helpers: Tailscale discovery and Cloudflare Tunnel management."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class TailscaleInfo:
    installed: bool = False
    running: bool = False
    ipv4: str = ""
    dns_name: str = ""


def _find_tailscale() -> str | None:
    exe = shutil.which("tailscale")
    if exe:
        return exe
    for candidate in (
        r"C:\Program Files\Tailscale\tailscale.exe",
        r"C:\Program Files (x86)\Tailscale\tailscale.exe",
    ):
        if Path(candidate).is_file():
            return candidate
    return None


def discover_tailscale() -> TailscaleInfo:
    """Inspect local Tailscale status without modifying any system configuration."""
    exe = _find_tailscale()
    if not exe:
        return TailscaleInfo(installed=False)
    try:
        res = subprocess.run(
            [exe, "status", "--json"],
            capture_output=True,
            text=True,
            timeout=1.8,
            check=False,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return TailscaleInfo(installed=True, running=False)
        data = json.loads(res.stdout)
        running = data.get("BackendState") == "Running"
        self_node = data.get("Self") or {}
        ipv4 = ""
        for ip in self_node.get("TailscaleIPs") or []:
            if "." in ip and not ip.startswith("127."):
                ipv4 = ip
                break
        dns_name = str(self_node.get("DNSName") or "").rstrip(".")
        return TailscaleInfo(
            installed=True,
            running=running,
            ipv4=ipv4,
            dns_name=dns_name,
        )
    except Exception:
        return TailscaleInfo(installed=True, running=False)


def find_cloudflared() -> str | None:
    exe = shutil.which("cloudflared")
    if exe:
        return exe
    local_app = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        r"C:\Program Files\cloudflared\cloudflared.exe",
        r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
    ]
    if local_app:
        candidates.append(str(Path(local_app) / "Microsoft" / "WinGet" / "Links" / "cloudflared.exe"))
    for c in candidates:
        if Path(c).is_file():
            return c
    return None


_TRYCLOUDFLARE_RE = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")


class CloudflareTunnelManager:
    """Manages an optional cloudflared Quick Tunnel for zero-VPN global HTTPS/WSS access."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[str] | None = None
        self._url: str = ""
        self._status: str = "stopped"  # stopped | starting | running | error | unavailable
        self._error: str = ""
        self._reader_thread: threading.Thread | None = None

    @property
    def is_installed(self) -> bool:
        return find_cloudflared() is not None

    def get_state(self) -> dict[str, object]:
        with self._lock:
            return {
                "installed": self.is_installed,
                "status": self._status,
                "url": self._url,
                "error": self._error,
            }

    def start(self, local_port: int) -> dict[str, object]:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return self.get_state()

            exe = find_cloudflared()
            if not exe:
                self._status = "unavailable"
                self._error = "cloudflared is not installed. Run: winget install Cloudflare.cloudflared"
                return self.get_state()

            self._url = ""
            self._error = ""
            self._status = "starting"

            cmd = [
                exe,
                "tunnel",
                "--no-autoupdate",
                "--url",
                f"https://127.0.0.1:{local_port}",
                "--no-tls-verify",
            ]
            try:
                self._proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
            except OSError as exc:
                self._status = "error"
                self._error = str(exc)
                return self.get_state()

            proc = self._proc

            def _watch_stderr() -> None:
                assert proc.stderr is not None
                for line in proc.stderr:
                    m = _TRYCLOUDFLARE_RE.search(line)
                    if m:
                        with self._lock:
                            self._url = m.group(0)
                            self._status = "running"
                            self._error = ""
                rc = proc.wait()
                with self._lock:
                    if self._proc is proc:
                        if self._status != "stopped":
                            self._status = "error" if rc != 0 else "stopped"
                            if rc != 0 and not self._error:
                                self._error = f"cloudflared exited with code {rc}"
                        self._proc = None

            self._reader_thread = threading.Thread(
                target=_watch_stderr, daemon=True, name="pocketdesk-cloudflared"
            )
            self._reader_thread.start()

        # Wait briefly so synchronous callers may see the URL right away
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            st = self.get_state()
            if st["status"] in ("running", "error", "unavailable"):
                break
            time.sleep(0.15)
        return self.get_state()

    def stop(self) -> dict[str, object]:
        with self._lock:
            self._status = "stopped"
            self._url = ""
            self._error = ""
            proc = self._proc
            self._proc = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        return self.get_state()
