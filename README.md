# PocketDesk

Securely pair your phone to your Windows PC over Wi-Fi and use it as a remote **monitor**, **trackpad/mouse**, and **keyboard** — with a minimal, intuitive interface and zero phone app installation required.

## Quick Start

1. Make sure your phone and PC are on the **same Wi-Fi network**.
2. Start PocketDesk:
   ```powershell
   python run.py
   ```
   (Or double-click `start.bat`, or double-click `start_tray.bat` / run `pythonw run.py --tray` to run silently minimized to the Windows system tray.)
   - You can also toggle **Start with Windows (Tray)** in the Host Control Panel or tray right-click menu so PocketDesk is always running whenever you log in.
3. Your PC browser opens the **Host Control Panel** at `http://127.0.0.1:8444` (and a QR code also prints in the terminal).
4. Scan the QR code with your phone's camera (or open `https://<your-pc-ip>:8443` and enter the 6-digit code).
5. On the first visit, accept the local self-signed HTTPS certificate prompt in your phone's browser.

## Phone Modes

- **Pad**: Live monitor above + ergonomic trackpad below (drag to move, tap to left-click, double-tap-and-drag to drag windows, two-finger tap to right-click, two-finger drag to scroll).
- **Touch**: Tap directly anywhere on the monitor to click, double-tap to double-click, long-press to right-click, drag to select/move, pinch to zoom/pan.
- **View**: Clean distraction-free monitor mode (tap the top-right chevron to hide the top bar).
- **Keyboard**: Toggle the keyboard icon for text input plus sticky `Ctrl`, `Alt`, `Shift`, `Win`, `Esc`, `Tab`, and arrow keys.

## Security Model

- **TLS Transport (`HTTPS` + `WSS`)**: Generates an ECDSA P-256 certificate with `SubjectAlternativeName` entries for `localhost` and your PC's LAN IPs on a single port (`8443`).
- **One-Time 6-Digit PIN**: Expires after 120 seconds and rotates immediately after pairing. Locks out for 60 seconds after 5 failed attempts.
- **Hashed Device Tokens**: Paired phones receive a 256-bit token; only its SHA-256 hash is stored in `data/paired_devices.json`.
- **Loopback-Only Host Controls**: The Host Control Panel binds exclusively to `127.0.0.1:8444` with WebSocket `Origin` validation, allowing instant **View-Only Mode** or **Device Revocation** from your PC.

## Use From Anywhere Across the World

PocketDesk supports two global-access paths, and saves all reachable endpoints during your **one-time pairing**:

1. **Tailscale Private Mesh VPN (Recommended — works right away if Tailscale is running)**:
   - Install Tailscale on your PC and iPhone/Android.
   - PocketDesk automatically detects your Tailscale IP (`100.x.y.z`) and MagicDNS hostname (`*.ts.net`), includes them in its TLS certificate SANs, and displays a **Tailscale** QR tab in the Host Control Panel.
2. **Cloudflare Quick Tunnel (Zero-VPN HTTPS access from any browser)**:
   - Install `cloudflared` (`winget install Cloudflare.cloudflared`), then either click **Enable** under **Public Quick Tunnel** in the Host Control Panel or launch with:
     ```powershell
     python run.py --tunnel
     ```
   - Or point `POCKETDESK_PUBLIC_URL=https://desk.yourdomain.com` to your own permanent named tunnel / reverse proxy.

## Native iOS App (`.ipa`)

The complete SwiftUI iOS client lives in `ios/PocketDesk/` with iOS Keychain one-time pairing, pinned TLS SHA-256 verification, QR scanner, and automatic LAN → Tailscale → Tunnel failover. See `ios/PocketDesk/README.md` for building `PocketDesk.ipa` via GitHub Actions (`macos-15`) or Xcode.

## Windows Firewall Note

If your phone cannot reach `https://<your-pc-ip>:8443`, allow Python or TCP port `8443` on your Private Wi-Fi profile in Windows Defender Firewall:

```powershell
New-NetFirewallRule -DisplayName "PocketDesk HTTPS" -Direction Inbound -Protocol TCP -LocalPort 8443 -Action Allow -Profile Private
```

## Running Tests

```powershell
python -m unittest discover -s tests -v
```
