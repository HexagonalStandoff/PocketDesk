# PocketDesk iOS App

Native SwiftUI iOS client for PocketDesk with:

- **One-time pairing** stored in the iOS Keychain (`KeychainStore.swift`), persisting your `device_token`, pinned host TLS SHA-256 fingerprint, and all reachable endpoints (Local Wi-Fi, Tailscale, Public Tunnel).
- **Automatic failover** from local LAN to Tailscale / Tunnel when you leave home.
- **QR Code scanner** + manual URL/PIN pairing.
- **Pad, Touch, and View modes** + native iOS keyboard with sticky `Ctrl`, `Alt`, `Shift`, and `Win` keys.

## Why `.ipa` cannot be compiled on Windows

Compiling and packaging an iOS `.ipa` requires Apple's macOS Xcode toolchain (`xcodebuild` + iOS SDK). Because this host runs Windows, the SwiftUI project is ready here and can be built into `PocketDesk.ipa` in either of two ways:

### Option A: GitHub Actions (No Mac required)

1. Push this repository to GitHub.
2. Open **Actions -> Build iOS PocketDesk IPA -> Run workflow** (uses `.github/workflows/build-ios-ipa.yml` on `macos-15`).
3. Download the `PocketDesk-iOS-IPA` artifact (`PocketDesk.ipa`).
4. Install `PocketDesk.ipa` on your iPhone using **AltStore**, **SideStore**, or **Sideloadly** (which signs it with your Apple ID).

### Option B: Build locally on a Mac

```bash
brew install xcodegen
cd ios/PocketDesk
xcodegen generate
open PocketDesk.xcodeproj
```

Select your iPhone and your Apple Team under **Signing & Capabilities**, then run **Product -> Archive** (or Run directly onto your iPhone).
