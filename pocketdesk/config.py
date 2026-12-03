"""Configuration and local network address discovery for PocketDesk."""

from __future__ import annotations

import os
import socket
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Config:
    """Runtime configuration for PocketDesk host servers."""

    remote_host: str = "0.0.0.0"
    remote_port: int = int(os.environ.get("POCKETDESK_PORT", "8443"))
    host_ui_host: str = "127.0.0.1"
    host_ui_port: int = int(os.environ.get("POCKETDESK_HOST_PORT", "8444"))
    data_dir: Path = field(
        default_factory=lambda: Path(
            os.environ.get(
                "POCKETDESK_DATA_DIR",
                str(Path(__file__).resolve().parent.parent / "data"),
            )
        )
    )
    pin_ttl_seconds: int = 120
    max_pin_attempts: int = 5
    lockout_seconds: int = 60
    open_browser: bool = os.environ.get("POCKETDESK_NO_BROWSER", "0") != "1"
    public_url: str = os.environ.get("POCKETDESK_PUBLIC_URL", "").strip().rstrip("/")
    enable_tunnel: bool = os.environ.get("POCKETDESK_TUNNEL", "0") == "1"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)


def get_lan_ips() -> list[str]:
    """Return non-loopback IPv4 addresses on this machine, primary route first."""
    ips: list[str] = []

    def _add(ip: str) -> None:
        if not ip or ip.startswith("127.") or ip.startswith("169.254.") or ip == "0.0.0.0":
            return
        if ip not in ips:
            ips.append(ip)

    # Primary outbound interface IP (no packets are actually transmitted for UDP connect)
    for target in ("192.0.2.1", "8.8.8.8", "10.255.255.255"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.settimeout(0.2)
                sock.connect((target, 80))
                _add(sock.getsockname()[0])
        except OSError:
            pass

    # All other host IPv4 interfaces
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            _add(info[4][0])
    except OSError:
        pass

    return ips
