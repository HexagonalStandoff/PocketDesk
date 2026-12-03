"""CLI entry point for PocketDesk."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import webbrowser

from .config import Config
from .qrcode_gen import qr_to_terminal
from .server import PocketDeskServer
from .tray import PocketDeskTray


def _print_banner(server: PocketDeskServer) -> None:
    pairing = server.security.get_pairing_info()
    endpoints = server.get_endpoints()
    pair_url = server.pairing_url(include_pin=True)
    host_url = server.host_ui_url()

    print("\n" + "=" * 58)
    print("  PocketDesk — Secure Remote Monitor, Keyboard & Mouse")
    print("=" * 58)
    print(f"  Host Dashboard (this PC):  {host_url}")
    for ep in endpoints:
        print(f"  {ep['label']}: {ep['url']}")
    print(f"  Pairing PIN (120s TTL):    {pairing['pin']}")
    print(f"  TLS SHA-256 Fingerprint:   {server.fingerprint[:23]}...")
    print("-" * 58)
    print("  Scan QR with your phone camera to connect:")
    print()
    try:
        print(qr_to_terminal(pair_url))
    except UnicodeEncodeError:
        print(f"  Open: {pair_url}")
    print()
    print("  Pair once: saved credentials & remote endpoints persist.")
    print("  Press Ctrl+C to stop PocketDesk.")
    print("=" * 58 + "\n")


async def _run(enable_tunnel: bool = False, tray_mode: bool = False) -> None:
    if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    config = Config()
    if enable_tunnel:
        config.enable_tunnel = True
    if tray_mode:
        config.open_browser = False

    server = PocketDeskServer(config)
    try:
        await server.start()
    except OSError as exc:
        # If another PocketDesk instance is already running, open its Host Dashboard cleanly
        if getattr(exc, "winerror", None) == 10048 or exc.errno in (98, 10048):
            try:
                webbrowser.open(server.host_ui_url())
            except Exception:
                pass
            return
        raise

    tray: PocketDeskTray | None = None
    if tray_mode:
        tray = PocketDeskTray(server, asyncio.get_running_loop())
        tray.start()
    elif sys.stdout is not None:
        _print_banner(server)

    if config.open_browser:
        try:
            webbrowser.open(server.host_ui_url())
        except Exception:
            pass

    try:
        assert server._stop_event is not None
        await server._stop_event.wait()
    except (asyncio.CancelledError, KeyboardInterrupt):
        pass
    finally:
        if tray is not None:
            tray.stop()
        await server.stop()


def main() -> None:
    parser = argparse.ArgumentParser(description="PocketDesk Host Server")
    parser.add_argument(
        "--tunnel",
        action="store_true",
        help="Start a Cloudflare Quick Tunnel for zero-VPN access from anywhere",
    )
    parser.add_argument(
        "--tray",
        action="store_true",
        help="Start minimized to the Windows system tray without opening a browser tab",
    )
    args, _ = parser.parse_known_args()
    use_tray = args.tray or os.environ.get("POCKETDESK_TRAY", "0") == "1"
    try:
        asyncio.run(_run(enable_tunnel=args.tunnel, tray_mode=use_tray))
    except KeyboardInterrupt:
        if sys.stdout is not None:
            print("\nPocketDesk stopped.")


if __name__ == "__main__":
    main()
