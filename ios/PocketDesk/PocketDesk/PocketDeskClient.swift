import CryptoKit
import Foundation
import Security
import UIKit

struct MonitorInfo: Identifiable, Equatable {
    let id: Int
    let name: String
}

enum StreamPreset: String, CaseIterable, Identifiable {
    case smooth = "smooth"
    case balanced = "balanced"
    case sharp = "sharp"

    var id: String { rawValue }
    var title: String {
        switch self {
        case .smooth: return "Smooth"
        case .balanced: return "Balanced"
        case .sharp: return "Sharp"
        }
    }
}

enum ControlMode: String, CaseIterable, Identifiable {
    case touch = "Touch"
    case pad = "Pad"
    case view = "View"

    var id: String { rawValue }
}

private final class PinningSessionDelegate: NSObject, URLSessionDelegate, URLSessionWebSocketDelegate {
    var expectedFingerprint: String?
    var allowInitialSelfSignedTrust: Bool = false
    var lastSeenFingerprint: String = ""
    var onOpen: (() -> Void)?
    var onClose: ((Int, String) -> Void)?
    var onFail: ((Error) -> Void)?

    func urlSession(
        _ session: URLSession,
        didReceive challenge: URLAuthenticationChallenge,
        completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void
    ) {
        guard challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust,
              let trust = challenge.protectionSpace.serverTrust
        else {
            completionHandler(.performDefaultHandling, nil)
            return
        }

        // 1. Standard CA trust (e.g., Cloudflare Tunnel or Let's Encrypt)
        if SecTrustEvaluateWithError(trust, nil) {
            completionHandler(.useCredential, URLCredential(trust: trust))
            return
        }

        // 2. Self-signed LAN / Tailscale cert: extract leaf SHA-256 fingerprint
        guard let chain = SecTrustCopyCertificateChain(trust) as? [SecCertificate],
              let leaf = chain.first
        else {
            completionHandler(.cancelAuthenticationChallenge, nil)
            return
        }

        let der = SecCertificateCopyData(leaf) as Data
        let digest = SHA256.hash(data: der)
        let fp = digest.map { String(format: "%02X", $0) }.joined(separator: ":")
        lastSeenFingerprint = fp

        if let expected = expectedFingerprint, !expected.isEmpty {
            if fp.caseInsensitiveCompare(expected) == .orderedSame {
                completionHandler(.useCredential, URLCredential(trust: trust))
                return
            }
            completionHandler(.cancelAuthenticationChallenge, nil)
            return
        }

        if allowInitialSelfSignedTrust {
            completionHandler(.useCredential, URLCredential(trust: trust))
            return
        }

        completionHandler(.cancelAuthenticationChallenge, nil)
    }

    func urlSession(
        _ session: URLSession,
        webSocketTask: URLSessionWebSocketTask,
        didOpenWithProtocol protocol: String?
    ) {
        onOpen?()
    }

    func urlSession(
        _ session: URLSession,
        webSocketTask: URLSessionWebSocketTask,
        didCloseWith closeCode: URLSessionWebSocketTask.CloseCode,
        reason: Data?
    ) {
        let msg = reason.flatMap { String(data: $0, encoding: .utf8) } ?? ""
        onClose?(closeCode.rawValue, msg)
    }

    // Connection-level failures (DNS, TLS, refused, timed out) never reach didCloseWith;
    // surface them right away instead of silently waiting for the handshake timeout.
    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        if let error {
            onFail?(error)
        }
    }
}

@MainActor
final class PocketDeskClient: ObservableObject {
    @Published var isPaired: Bool = false
    @Published var isConnected: Bool = false
    @Published var isConnecting: Bool = false
    @Published var statusText: String = "Not connected"
    @Published var errorText: String? = nil

    @Published var currentFrame: UIImage? = nil
    @Published var cursorNorm: CGPoint = CGPoint(x: -1, y: -1)
    @Published var monitors: [MonitorInfo] = []
    @Published var selectedMonitorId: Int = 1
    @Published var preset: StreamPreset = .balanced
    @Published var viewOnly: Bool = false
    @Published var latencyMs: Int? = nil
    @Published var activeEndpointLabel: String = ""
    @Published var profile: PairedHostProfile? = nil

    private var session: URLSession?
    private var delegate = PinningSessionDelegate()
    private var wsTask: URLSessionWebSocketTask?
    private var receiveTask: Task<Void, Never>?
    private var pingTask: Task<Void, Never>?
    private var lastPingAt: Date?
    private var pendingPairPin: String?
    private var pendingDeviceName: String = UIDevice.current.name

    init() {
        if let saved = KeychainStore.load() {
            self.profile = saved
            self.isPaired = true
            connectUsingSavedProfile()
        }
    }

    // MARK: - Pairing & Multi-Endpoint Connection

    func pair(baseURL: String, pin: String, deviceName: String) {
        let cleanedURL = baseURL.trimmingCharacters(in: .whitespacesAndNewlines)
            .trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        let cleanedPin = pin.filter(\.isNumber)
        guard !cleanedURL.isEmpty, cleanedPin.count == 6 else {
            errorText = "Enter a valid URL and 6-digit code."
            return
        }

        errorText = nil
        pendingPairPin = cleanedPin
        pendingDeviceName = deviceName.isEmpty ? UIDevice.current.name : deviceName
        statusText = "Pairing…"
        isConnecting = true

        Task {
            await openWebSocket(baseURL: cleanedURL, expectedFingerprint: nil, allowSelfSigned: true)
        }
    }

    func connectUsingSavedProfile() {
        guard let saved = KeychainStore.load() else {
            isPaired = false
            profile = nil
            return
        }
        profile = saved
        isPaired = true
        errorText = nil
        isConnecting = true

        Task {
            await connectWithFailover(profile: saved)
        }
    }

    private func connectWithFailover(profile: PairedHostProfile) async {
        let endpoints = profile.endpoints
        guard !endpoints.isEmpty else {
            isConnecting = false
            statusText = "No endpoints saved"
            return
        }

        for ep in endpoints {
            if Task.isCancelled { return }
            statusText = "Connecting (\(ep.label))…"
            activeEndpointLabel = ep.label
            // LAN answers fast; Tailscale (possibly via a DERP relay) and tunnels need longer.
            let connected = await openWebSocket(
                baseURL: ep.url,
                expectedFingerprint: profile.certFingerprint,
                allowSelfSigned: false,
                timeoutSeconds: ep.kind == "lan" ? 3.0 : 10.0
            )
            if connected {
                return
            }
        }

        isConnecting = false
        isConnected = false
        statusText = "Host unreachable — retrying…"
        try? await Task.sleep(nanoseconds: 2_500_000_000)
        if isPaired && !isConnected && !Task.isCancelled {
            await connectWithFailover(profile: profile)
        }
    }

    @discardableResult
    private func openWebSocket(
        baseURL: String,
        expectedFingerprint: String?,
        allowSelfSigned: Bool,
        timeoutSeconds: Double = 15.0
    ) async -> Bool {
        disconnectSocketOnly()

        guard let wsURL = makeWebSocketURL(from: baseURL) else {
            errorText = "Invalid host URL."
            isConnecting = false
            return false
        }

        let del = PinningSessionDelegate()
        del.expectedFingerprint = expectedFingerprint
        del.allowInitialSelfSignedTrust = allowSelfSigned
        self.delegate = del

        let cfg = URLSessionConfiguration.default
        // For WebSocket tasks this is an idle-read timeout for the whole socket lifetime, so it
        // must stay well above the gap between server messages. The handshake deadline is
        // enforced separately below with `timeoutSeconds`.
        cfg.timeoutIntervalForRequest = 60
        cfg.waitsForConnectivity = false
        let sess = URLSession(configuration: cfg, delegate: del, delegateQueue: nil)
        self.session = sess

        let task = sess.webSocketTask(with: wsURL)
        self.wsTask = task

        var failure: Error?
        let opened: Bool = await withCheckedContinuation { cont in
            var resumed = false
            let lock = NSLock()
            func finish(_ ok: Bool) {
                lock.lock()
                defer { lock.unlock() }
                if !resumed {
                    resumed = true
                    cont.resume(returning: ok)
                }
            }

            del.onOpen = {
                finish(true)
            }
            del.onFail = { error in
                lock.lock()
                failure = error
                lock.unlock()
                finish(false)
            }
            del.onClose = { [weak self] code, reason in
                finish(false)
                Task { @MainActor [weak self] in
                    self?.handleSocketClosed(code: code, reason: reason)
                }
            }

            task.resume()

            Task {
                try? await Task.sleep(nanoseconds: UInt64(timeoutSeconds * 1_000_000_000))
                finish(false)
            }
        }

        guard opened else {
            disconnectSocketOnly()
            if pendingPairPin != nil {
                isConnecting = false
                let detail = failure.map { " (\($0.localizedDescription))" } ?? " (timed out)"
                errorText = "Could not reach \(baseURL)\(detail). Check that Tailscale is connected on this phone, or try Wi-Fi / Tunnel."
            }
            return false
        }

        startReceiveLoop(task: task)
        startPingLoop()

        if let pin = pendingPairPin {
            sendJSON([
                "type": "pair",
                "pin": pin,
                "device_name": pendingDeviceName,
            ])
        } else if let prof = profile {
            sendJSON([
                "type": "auth",
                "device_id": prof.deviceId,
                "device_token": prof.deviceToken,
            ])
        }

        return true
    }

    private func makeWebSocketURL(from baseURL: String) -> URL? {
        var normalized = baseURL.trimmingCharacters(in: .whitespacesAndNewlines)
        if !normalized.contains("://") {
            normalized = "https://" + normalized
        }
        guard var comps = URLComponents(string: normalized) else { return nil }
        comps.scheme = (comps.scheme == "http") ? "ws" : "wss"
        comps.path = "/ws"
        comps.query = nil
        comps.fragment = nil
        return comps.url
    }

    private func startReceiveLoop(task: URLSessionWebSocketTask) {
        receiveTask?.cancel()
        receiveTask = Task { [weak self] in
            while !Task.isCancelled {
                do {
                    let message = try await task.receive()
                    guard let self else { return }
                    switch message {
                    case .string(let text):
                        self.handleJSONString(text)
                    case .data(let data):
                        self.handleBinaryFrame(data)
                    @unknown default:
                        break
                    }
                } catch {
                    self?.handleSocketError(error)
                    break
                }
            }
        }
    }

    private func startPingLoop() {
        pingTask?.cancel()
        pingTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 3_000_000_000)
                guard let self else { return }
                self.lastPingAt = Date()
                self.sendJSON(["type": "ping", "ts": Int(Date().timeIntervalSince1970 * 1000)])
            }
        }
    }

    private func handleJSONString(_ text: String) {
        guard let data = text.data(using: .utf8),
              let dict = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let type = dict["type"] as? String
        else { return }

        switch type {
        case "paired":
            pendingPairPin = nil
            isConnecting = false
            isConnected = true
            isPaired = true
            statusText = "Connected"
            let eps = parseEndpoints(dict["endpoints"])
            let fp = (dict["fingerprint"] as? String) ?? delegate.lastSeenFingerprint
            let prof = PairedHostProfile(
                deviceId: dict["device_id"] as? String ?? "",
                deviceToken: dict["device_token"] as? String ?? "",
                deviceName: dict["device_name"] as? String ?? pendingDeviceName,
                certFingerprint: fp,
                endpoints: eps
            )
            profile = prof
            KeychainStore.save(prof)
            applyState(dict)
            sendStreamConfig()

        case "authed":
            isConnecting = false
            isConnected = true
            statusText = "Connected"
            if var prof = profile {
                let eps = parseEndpoints(dict["endpoints"])
                if !eps.isEmpty {
                    prof.endpoints = eps
                    profile = prof
                    KeychainStore.save(prof)
                }
            }
            applyState(dict)
            sendStreamConfig()

        case "pair_error":
            pendingPairPin = nil
            isConnecting = false
            errorText = (dict["error"] as? String) ?? "Invalid pairing code."
            statusText = "Pairing failed"

        case "auth_error":
            isConnecting = false
            isConnected = false
            isPaired = false
            profile = nil
            KeychainStore.delete()
            errorText = (dict["error"] as? String) ?? "Device revoked. Pair again."
            disconnectSocketOnly()

        case "state":
            applyState(dict)
            if var prof = profile {
                let eps = parseEndpoints(dict["endpoints"])
                if !eps.isEmpty {
                    prof.endpoints = eps
                    profile = prof
                    KeychainStore.save(prof)
                }
            }

        case "cursor":
            if let cx = dict["cx"] as? Double, let cy = dict["cy"] as? Double {
                cursorNorm = CGPoint(x: cx, y: cy)
            }

        case "pong":
            if let sent = lastPingAt {
                latencyMs = max(1, Int(Date().timeIntervalSince(sent) * 1000))
            }

        default:
            break
        }
    }

    private func parseEndpoints(_ raw: Any?) -> [PairedEndpoint] {
        guard let arr = raw as? [[String: Any]] else { return [] }
        return arr.compactMap { item in
            guard let url = item["url"] as? String else { return nil }
            return PairedEndpoint(
                kind: (item["kind"] as? String) ?? "lan",
                label: (item["label"] as? String) ?? url,
                url: url
            )
        }
    }

    private func applyState(_ dict: [String: Any]) {
        viewOnly = (dict["view_only"] as? Bool) ?? false
        if let monId = dict["monitor_id"] as? Int {
            selectedMonitorId = monId
        }
        if let mons = dict["monitors"] as? [[String: Any]] {
            monitors = mons.compactMap { m in
                guard let id = m["id"] as? Int, let name = m["name"] as? String else { return nil }
                return MonitorInfo(id: id, name: name)
            }
        }
    }

    private func handleBinaryFrame(_ data: Data) {
        guard data.count > 20 else { return }
        let bytes = [UInt8](data.prefix(20))
        guard bytes[0] == 0x50, bytes[1] == 1 else { return }

        let seq = (UInt32(bytes[4]) << 24) | (UInt32(bytes[5]) << 16) | (UInt32(bytes[6]) << 8) | UInt32(bytes[7])
        let cxBits = (UInt32(bytes[8]) << 24) | (UInt32(bytes[9]) << 16) | (UInt32(bytes[10]) << 8) | UInt32(bytes[11])
        let cyBits = (UInt32(bytes[12]) << 24) | (UInt32(bytes[13]) << 16) | (UInt32(bytes[14]) << 8) | UInt32(bytes[15])
        let cx = Float(bitPattern: cxBits)
        let cy = Float(bitPattern: cyBits)
        cursorNorm = CGPoint(x: CGFloat(cx), y: CGFloat(cy))

        let jpegData = data.subdata(in: 20..<data.count)
        if let img = UIImage(data: jpegData) {
            currentFrame = img
        }
        sendJSON(["type": "frame_ack", "seq": Int(seq)])
    }

    private func handleSocketClosed(code: Int, reason: String) {
        isConnected = false
        if code == 4001 || code == 4003 {
            isPaired = false
            profile = nil
            KeychainStore.delete()
            errorText = reason.isEmpty ? "Device revoked by host." : reason
            disconnectSocketOnly()
            return
        }
        if isPaired && !isConnecting {
            connectUsingSavedProfile()
        }
    }

    private func handleSocketError(_ error: Error) {
        isConnected = false
        if isPaired && !isConnecting {
            connectUsingSavedProfile()
        }
    }

    func disconnectSocketOnly() {
        receiveTask?.cancel()
        pingTask?.cancel()
        wsTask?.cancel(with: .goingAway, reason: nil)
        wsTask = nil
        session?.invalidateAndCancel()
        session = nil
    }

    func unpair() {
        sendJSON(["type": "unpair"])
        disconnectSocketOnly()
        KeychainStore.delete()
        profile = nil
        isPaired = false
        isConnected = false
        currentFrame = nil
        errorText = nil
    }

    // MARK: - Outbound Controls

    func sendStreamConfig() {
        sendJSON([
            "type": "stream_config",
            "monitor_id": selectedMonitorId,
            "preset": preset.rawValue,
        ])
    }

    func sendMouseAbsolute(nx: Double, ny: Double, action: String, button: String = "left") {
        sendJSON([
            "type": "mouse_abs",
            "x": max(0, min(1, nx)),
            "y": max(0, min(1, ny)),
            "action": action,
            "button": button,
        ])
    }

    func sendMouseRelative(dx: Double, dy: Double) {
        sendJSON(["type": "mouse_rel", "dx": dx, "dy": dy])
    }

    func sendMouseButton(_ button: String, action: String) {
        sendJSON(["type": "mouse_btn", "button": button, "action": action])
    }

    func sendScroll(dx: Double, dy: Double) {
        sendJSON(["type": "scroll", "dx": dx, "dy": dy])
    }

    func sendText(_ text: String, modifiers: [String] = []) {
        sendJSON(["type": "key_text", "text": text, "modifiers": modifiers])
    }

    func sendKey(_ key: String, modifiers: [String] = [], action: String = "tap") {
        sendJSON(["type": "key", "key": key, "modifiers": modifiers, "action": action])
    }

    private func sendJSON(_ obj: [String: Any]) {
        guard let wsTask,
              let data = try? JSONSerialization.data(withJSONObject: obj),
              let text = String(data: data, encoding: .utf8)
        else { return }
        wsTask.send(.string(text)) { _ in }
    }
}
