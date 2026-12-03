"""Security primitives for PocketDesk: SAN TLS cert generation, PIN pairing, and token store."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def _find_openssl() -> str | None:
    exe = shutil.which("openssl")
    if exe:
        return exe
    for candidate in (
        r"C:\Program Files\Git\usr\bin\openssl.exe",
        r"C:\Program Files (x86)\Git\usr\bin\openssl.exe",
        r"C:\Program Files\OpenSSL-Win64\bin\openssl.exe",
    ):
        if Path(candidate).is_file():
            return candidate
    return None


def _compute_cert_fingerprint(cert_pem: bytes) -> str:
    """Compute SHA-256 fingerprint of a PEM-encoded X.509 certificate."""
    lines = [
        line.strip()
        for line in cert_pem.decode("ascii").splitlines()
        if line.strip() and not line.strip().startswith("-----")
    ]
    import base64

    der = base64.b64decode("".join(lines))
    digest = hashlib.sha256(der).hexdigest().upper()
    return ":".join(digest[i : i + 2] for i in range(0, len(digest), 2))


def ensure_tls_certificate(
    data_dir: Path, lan_ips: list[str], extra_dns: list[str] | None = None
) -> tuple[Path, Path, str]:
    """Ensure a valid TLS cert & key exist covering localhost, LAN/Tailscale IPs, and DNS names.

    Returns (cert_path, key_path, sha256_fingerprint).
    """
    data_dir.mkdir(parents=True, exist_ok=True)
    cert_path = data_dir / "cert.pem"
    key_path = data_dir / "key.pem"
    meta_path = data_dir / "cert_meta.json"

    desired_ips = sorted({"127.0.0.1", *lan_ips})
    desired_dns = sorted({"localhost", *(d.strip().rstrip(".") for d in (extra_dns or []) if d)})
    now = time.time()

    if cert_path.is_file() and key_path.is_file() and meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if (
                meta.get("ips") == desired_ips
                and meta.get("dns", ["localhost"]) == desired_dns
                and meta.get("expires_at", 0) > now + 86400
                and meta.get("fingerprint")
            ):
                return cert_path, key_path, meta["fingerprint"]
        except (OSError, ValueError):
            pass

    openssl = _find_openssl()
    if not openssl:
        raise RuntimeError(
            "OpenSSL executable not found. Install OpenSSL or Git for Windows to generate TLS certificates."
        )

    san_entries = [f"DNS:{d}" for d in desired_dns] + [f"IP:{ip}" for ip in desired_ips]
    cnf_content = "\n".join(
        [
            "[req]",
            "default_bits = 2048",
            "prompt = no",
            "default_md = sha256",
            "x509_extensions = v3_req",
            "distinguished_name = dn",
            "",
            "[dn]",
            "CN = PocketDesk Local Host",
            "O = PocketDesk",
            "",
            "[v3_req]",
            "basicConstraints = CA:FALSE",
            "keyUsage = critical, digitalSignature, keyEncipherment",
            "extendedKeyUsage = serverAuth",
            f"subjectAltName = {', '.join(san_entries)}",
            "",
        ]
    )

    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".cnf", delete=False, encoding="utf-8"
    ) as tmp:
        tmp.write(cnf_content)
        cnf_path = Path(tmp.name)

    try:
        cmd = [
            openssl,
            "req",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-nodes",
            "-days",
            "365",
            "-keyout",
            str(key_path),
            "-out",
            str(cert_path),
            "-config",
            str(cnf_path),
            "-extensions",
            "v3_req",
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise RuntimeError(f"OpenSSL certificate generation failed: {result.stderr}")
    finally:
        cnf_path.unlink(missing_ok=True)

    # Restrict private key file permissions when possible
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass

    fingerprint = _compute_cert_fingerprint(cert_path.read_bytes())
    meta = {
        "ips": desired_ips,
        "dns": desired_dns,
        "created_at": now,
        "expires_at": now + 365 * 86400,
        "fingerprint": fingerprint,
    }
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return cert_path, key_path, fingerprint


def build_ssl_context(cert_path: Path, key_path: Path) -> ssl.SSLContext:
    """Create a hardened TLS server SSLContext."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    return ctx


@dataclass
class PairedDevice:
    device_id: str
    name: str
    token_hash: str
    created_at: float
    last_seen: float
    last_ip: str = ""

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "name": self.name,
            "created_at": self.created_at,
            "last_seen": self.last_seen,
            "last_ip": self.last_ip,
        }


@dataclass
class PairingState:
    pin: str
    expires_at: float
    failed_attempts: int = 0
    locked_until: float = 0.0


class SecurityManager:
    """Manages ephemeral pairing PINs, brute-force lockouts, and paired device tokens."""

    def __init__(
        self,
        data_dir: Path,
        pin_ttl_seconds: int = 120,
        max_pin_attempts: int = 5,
        lockout_seconds: int = 60,
    ) -> None:
        self._data_dir = data_dir
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._devices_file = self._data_dir / "paired_devices.json"
        self._pin_ttl = pin_ttl_seconds
        self._max_attempts = max_pin_attempts
        self._lockout_seconds = lockout_seconds
        self._lock = threading.RLock()
        self._devices: dict[str, PairedDevice] = {}
        self._load_devices()
        self._pairing = self._new_pairing_state()

    @staticmethod
    def _hash_token(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def _new_pairing_state(self) -> PairingState:
        pin = f"{secrets.randbelow(1_000_000):06d}"
        return PairingState(pin=pin, expires_at=time.time() + self._pin_ttl)

    def _load_devices(self) -> None:
        if not self._devices_file.is_file():
            self._devices = {}
            return
        try:
            raw = json.loads(self._devices_file.read_text(encoding="utf-8"))
            loaded: dict[str, PairedDevice] = {}
            for item in raw.get("devices", []):
                dev = PairedDevice(
                    device_id=str(item["device_id"]),
                    name=str(item.get("name", "Phone"))[:64],
                    token_hash=str(item["token_hash"]),
                    created_at=float(item.get("created_at", 0.0)),
                    last_seen=float(item.get("last_seen", 0.0)),
                    last_ip=str(item.get("last_ip", "")),
                )
                loaded[dev.device_id] = dev
            self._devices = loaded
        except (OSError, ValueError, KeyError):
            self._devices = {}

    def _save_devices(self) -> None:
        payload = {
            "devices": [
                {
                    "device_id": d.device_id,
                    "name": d.name,
                    "token_hash": d.token_hash,
                    "created_at": d.created_at,
                    "last_seen": d.last_seen,
                    "last_ip": d.last_ip,
                }
                for d in self._devices.values()
            ]
        }
        tmp_path = self._devices_file.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp_path.replace(self._devices_file)

    def get_pairing_info(self) -> dict[str, Any]:
        """Return current active pairing PIN and remaining TTL (auto-rotates if expired)."""
        with self._lock:
            now = time.time()
            if now >= self._pairing.expires_at:
                # Preserve lockout if still active
                locked_until = self._pairing.locked_until
                self._pairing = self._new_pairing_state()
                if locked_until > now:
                    self._pairing.locked_until = locked_until
            return {
                "pin": self._pairing.pin,
                "expires_in": max(0, int(round(self._pairing.expires_at - now))),
                "locked_for": max(0, int(round(self._pairing.locked_until - now))),
            }

    def rotate_pin(self) -> dict[str, Any]:
        """Force-generate a fresh pairing PIN (clears lockout on explicit host action)."""
        with self._lock:
            self._pairing = self._new_pairing_state()
            return self.get_pairing_info()

    def pair_with_pin(
        self, pin: str, device_name: str, client_ip: str = ""
    ) -> tuple[bool, dict[str, Any]]:
        """Attempt to pair a phone using the 6-digit PIN.

        Returns (success, payload_dict).
        """
        cleaned_pin = "".join(ch for ch in (pin or "") if ch.isdigit())
        cleaned_name = (device_name or "Phone").strip()[:48] or "Phone"

        with self._lock:
            now = time.time()
            if now < self._pairing.locked_until:
                wait = int(round(self._pairing.locked_until - now)) + 1
                return False, {
                    "error": f"Too many invalid attempts. Try again in {wait}s.",
                    "locked_for": wait,
                }

            if now >= self._pairing.expires_at:
                self._pairing = self._new_pairing_state()
                return False, {
                    "error": "Pairing code expired. Enter the new code shown on your PC."
                }

            if len(cleaned_pin) != 6 or not hmac.compare_digest(
                cleaned_pin, self._pairing.pin
            ):
                self._pairing.failed_attempts += 1
                remaining = self._max_attempts - self._pairing.failed_attempts
                if remaining <= 0:
                    locked_until = now + self._lockout_seconds
                    self._pairing = self._new_pairing_state()
                    self._pairing.locked_until = locked_until
                    return False, {
                        "error": f"Too many wrong codes. Pairing locked for {self._lockout_seconds}s.",
                        "locked_for": self._lockout_seconds,
                    }
                return False, {
                    "error": f"Invalid pairing code ({remaining} attempts left)."
                }

            # Success: issue 256-bit token, store only SHA-256 hash, rotate PIN (single-use)
            device_id = secrets.token_hex(8)
            raw_token = secrets.token_urlsafe(32)
            device = PairedDevice(
                device_id=device_id,
                name=cleaned_name,
                token_hash=self._hash_token(raw_token),
                created_at=now,
                last_seen=now,
                last_ip=client_ip,
            )
            self._devices[device_id] = device
            self._save_devices()
            self._pairing = self._new_pairing_state()
            return True, {
                "device_id": device_id,
                "device_token": raw_token,
                "device_name": cleaned_name,
            }

    def verify_device(
        self, device_id: str, device_token: str, client_ip: str = ""
    ) -> PairedDevice | None:
        """Verify a paired device token in constant time and update last_seen."""
        if not device_id or not device_token:
            return None
        with self._lock:
            dev = self._devices.get(device_id)
            if dev is None:
                return None
            candidate_hash = self._hash_token(device_token)
            if not hmac.compare_digest(candidate_hash, dev.token_hash):
                return None
            dev.last_seen = time.time()
            if client_ip:
                dev.last_ip = client_ip
            self._save_devices()
            return dev

    def list_devices(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                d.to_public_dict()
                for d in sorted(
                    self._devices.values(), key=lambda x: x.last_seen, reverse=True
                )
            ]

    def revoke_device(self, device_id: str) -> bool:
        with self._lock:
            if device_id in self._devices:
                del self._devices[device_id]
                self._save_devices()
                return True
            return False

    def revoke_all(self) -> int:
        with self._lock:
            count = len(self._devices)
            self._devices.clear()
            self._save_devices()
            return count
