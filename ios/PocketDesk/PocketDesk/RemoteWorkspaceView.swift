import SwiftUI

struct RemoteWorkspaceView: View {
    @EnvironmentObject private var client: PocketDeskClient

    @State private var mode: ControlMode = .pad
    @State private var hideTopBar = false
    @State private var showKeyboard = false
    @State private var showSettings = false
    @State private var activeMods: Set<String> = []
    @AppStorage("pd_sensitivity") private var sensitivity: Double = 1.4
    @State private var zoomScale: CGFloat = 1.0

    var body: some View {
        ZStack(alignment: .topTrailing) {
            Color(red: 0.043, green: 0.051, blue: 0.063).ignoresSafeArea()

            VStack(spacing: 0) {
                if !hideTopBar {
                    topBar
                }

                monitorStage

                if mode == .pad {
                    trackpadSection
                }

                if showKeyboard {
                    keyboardDrawer
                }
            }

            if hideTopBar {
                Button {
                    hideTopBar = false
                } label: {
                    HStack(spacing: 6) {
                        Circle()
                            .fill(client.isConnected ? Color.green : Color.orange)
                            .frame(width: 7, height: 7)
                        Text("Controls")
                            .font(.caption.weight(.medium))
                    }
                    .padding(.horizontal, 12)
                    .padding(.vertical, 7)
                    .background(.ultraThinMaterial, in: Capsule())
                }
                .padding(.top, 10)
                .padding(.trailing, 12)
            }
        }
        .onAppear {
            UIApplication.shared.isIdleTimerDisabled = true
        }
        .onDisappear {
            UIApplication.shared.isIdleTimerDisabled = false
        }
        .sheet(isPresented: $showSettings) {
            settingsSheet
        }
    }

    private var topBar: some View {
        HStack(spacing: 8) {
            HStack(spacing: 6) {
                Circle()
                    .fill(client.isConnected ? Color.green : Color.orange)
                    .frame(width: 8, height: 8)
                Text(client.latencyMs.map { "\($0) ms" } ?? "-- ms")
                    .font(.caption2.monospacedDigit())
                    .foregroundStyle(.secondary)
                if client.viewOnly {
                    Text("View Only")
                        .font(.caption2.weight(.semibold))
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(Color.yellow.opacity(0.18), in: Capsule())
                        .foregroundStyle(.yellow)
                }
            }

            Spacer()

            Picker("Mode", selection: $mode) {
                ForEach(ControlMode.allCases) { m in
                    Text(m.rawValue).tag(m)
                }
            }
            .pickerStyle(.segmented)
            .frame(maxWidth: 180)

            Spacer()

            HStack(spacing: 6) {
                Button {
                    showKeyboard.toggle()
                } label: {
                    Image(systemName: "keyboard")
                        .frame(width: 30, height: 30)
                        .background(showKeyboard ? Color.accentColor.opacity(0.2) : Color.clear, in: RoundedRectangle(cornerRadius: 8))
                }

                Button {
                    showSettings = true
                } label: {
                    Image(systemName: "ellipsis")
                        .frame(width: 30, height: 30)
                }

                Button {
                    hideTopBar = true
                } label: {
                    Image(systemName: "chevron.up")
                        .frame(width: 28, height: 30)
                }
            }
            .foregroundStyle(.primary)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 7)
        .background(Color(red: 0.078, green: 0.094, blue: 0.122))
    }

    private var monitorStage: some View {
        GeometryReader { geo in
            ZStack {
                Color.black

                if let image = client.currentFrame {
                    let fit = aspectFitRect(imageSize: image.size, in: geo.size)
                    Image(uiImage: image)
                        .resizable()
                        .aspectRatio(contentMode: .fit)
                        .scaleEffect(zoomScale)
                        .frame(width: geo.size.width, height: geo.size.height)
                        .overlay(alignment: .topLeading) {
                            if client.cursorNorm.x >= 0, client.cursorNorm.x <= 1,
                               client.cursorNorm.y >= 0, client.cursorNorm.y <= 1 {
                                Circle()
                                    .fill(Color.accentColor.opacity(0.28))
                                    .overlay(Circle().stroke(Color.white, lineWidth: 1.8))
                                    .frame(width: 12, height: 12)
                                    .position(
                                        x: fit.origin.x + client.cursorNorm.x * fit.width,
                                        y: fit.origin.y + client.cursorNorm.y * fit.height
                                    )
                            }
                        }
                        .contentShape(Rectangle())
                        .gesture(
                            SpatialTapGesture()
                                .onEnded { val in
                                    guard mode == .touch else { return }
                                    let nx = (val.location.x - fit.origin.x) / max(1, fit.width)
                                    let ny = (val.location.y - fit.origin.y) / max(1, fit.height)
                                    client.sendMouseAbsolute(nx: nx, ny: ny, action: "click")
                                }
                        )
                        .simultaneousGesture(
                            MagnificationGesture()
                                .onChanged { val in
                                    zoomScale = max(1.0, min(4.0, val))
                                }
                                .onEnded { _ in
                                    if zoomScale < 1.08 { zoomScale = 1.0 }
                                }
                        )
                } else {
                    VStack(spacing: 8) {
                        ProgressView()
                        Text(client.statusText)
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var trackpadSection: some View {
        VStack(spacing: 8) {
            TrackpadSurfaceView(
                sensitivity: sensitivity,
                onMove: { dx, dy in
                    client.sendMouseRelative(dx: dx, dy: dy)
                },
                onClick: { btn, act in
                    client.sendMouseButton(btn, action: act)
                },
                onScroll: { dx, dy in
                    client.sendScroll(dx: dx, dy: dy)
                }
            )
            .frame(maxWidth: .infinity, maxHeight: .infinity)

            HStack(spacing: 8) {
                Button {
                    client.sendMouseButton("left", action: "click")
                } label: {
                    Text("Left Click")
                        .font(.subheadline.weight(.medium))
                        .frame(maxWidth: .infinity)
                        .frame(height: 42)
                        .background(Color(red: 0.11, green: 0.133, blue: 0.173), in: RoundedRectangle(cornerRadius: 11))
                }

                Button {
                    client.sendMouseButton("right", action: "click")
                } label: {
                    Text("Right Click")
                        .font(.subheadline.weight(.medium))
                        .frame(maxWidth: .infinity)
                        .frame(height: 42)
                        .background(Color(red: 0.11, green: 0.133, blue: 0.173), in: RoundedRectangle(cornerRadius: 11))
                }
            }
            .foregroundStyle(.primary)
        }
        .padding(10)
        .frame(height: 245)
        .background(Color(red: 0.078, green: 0.094, blue: 0.122))
    }

    private var keyboardDrawer: some View {
        VStack(spacing: 8) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(["ctrl", "alt", "shift", "win"], id: \.self) { mod in
                        Button(mod.capitalized) {
                            if activeMods.contains(mod) {
                                if mod == "win" && activeMods.count == 1 {
                                    client.sendKey("win")
                                }
                                activeMods.remove(mod)
                            } else {
                                activeMods.insert(mod)
                            }
                        }
                        .font(.caption.weight(.medium))
                        .padding(.horizontal, 11)
                        .padding(.vertical, 7)
                        .background(
                            activeMods.contains(mod) ? Color.accentColor : Color(red: 0.11, green: 0.133, blue: 0.173),
                            in: RoundedRectangle(cornerRadius: 8)
                        )
                        .foregroundStyle(activeMods.contains(mod) ? .black : .white)
                    }

                    Divider().frame(height: 18)

                    ForEach([
                        ("⊞ Start", "win"),
                        ("Esc", "Escape"),
                        ("Tab", "Tab"),
                        ("←", "ArrowLeft"),
                        ("↓", "ArrowDown"),
                        ("↑", "ArrowUp"),
                        ("→", "ArrowRight"),
                        ("Del", "Delete"),
                        ("Enter", "Enter"),
                    ], id: \.1) { label, keyName in
                        Button(label) {
                            client.sendKey(keyName, modifiers: Array(activeMods))
                            activeMods.removeAll()
                        }
                        .font(.caption.weight(.medium))
                        .padding(.horizontal, 11)
                        .padding(.vertical, 7)
                        .background(Color(red: 0.11, green: 0.133, blue: 0.173), in: RoundedRectangle(cornerRadius: 8))
                        .foregroundStyle(.white)
                    }
                }
                .padding(.horizontal, 10)
            }

            HStack {
                Text("Keyboard active")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Spacer()
                Button("Done") {
                    showKeyboard = false
                    activeMods.removeAll()
                }
                .font(.caption.weight(.semibold))
            }
            .padding(.horizontal, 12)

            HiddenKeyField(
                isFocused: $showKeyboard,
                onText: { txt in
                    client.sendText(txt, modifiers: Array(activeMods))
                    activeMods.removeAll()
                },
                onBackspace: {
                    client.sendKey("Backspace", modifiers: Array(activeMods))
                    activeMods.removeAll()
                },
                onSpecialKey: { key in
                    client.sendKey(key, modifiers: Array(activeMods))
                    activeMods.removeAll()
                }
            )
            .frame(width: 1, height: 1)
            .opacity(0.01)
        }
        .padding(.vertical, 8)
        .background(Color(red: 0.078, green: 0.094, blue: 0.122))
    }

    private var settingsSheet: some View {
        NavigationStack {
            Form {
                if !client.monitors.isEmpty {
                    Section("Monitor") {
                        Picker("Active Display", selection: $client.selectedMonitorId) {
                            ForEach(client.monitors) { m in
                                Text(m.name).tag(m.id)
                            }
                        }
                        .onChange(of: client.selectedMonitorId) { _ in
                            client.sendStreamConfig()
                        }
                    }
                }

                Section("Quality") {
                    Picker("Stream Preset", selection: $client.preset) {
                        ForEach(StreamPreset.allCases) { p in
                            Text(p.title).tag(p)
                        }
                    }
                    .pickerStyle(.segmented)
                    .onChange(of: client.preset) { _ in
                        client.sendStreamConfig()
                    }

                    VStack(alignment: .leading) {
                        HStack {
                            Text("Trackpad Sensitivity")
                            Spacer()
                            Text(String(format: "%.1f×", sensitivity))
                                .foregroundStyle(.secondary)
                        }
                        Slider(value: $sensitivity, in: 0.6...2.8, step: 0.1)
                    }
                }

                if let prof = client.profile {
                    Section("Paired Host (One-Time Pairing)") {
                        if !client.activeEndpointLabel.isEmpty {
                            LabeledContent("Route", value: client.activeEndpointLabel)
                        }
                        ForEach(prof.endpoints) { ep in
                            VStack(alignment: .leading, spacing: 2) {
                                Text(ep.label).font(.caption).foregroundStyle(.secondary)
                                Text(ep.url).font(.caption2.monospaced())
                            }
                        }
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Pinned TLS SHA-256").font(.caption).foregroundStyle(.secondary)
                            Text(prof.certFingerprint).font(.caption2.monospaced())
                        }
                    }
                }

                Section {
                    Button("Unpair This iPhone", role: .destructive) {
                        showSettings = false
                        client.unpair()
                    }
                }
            }
            .navigationTitle("Display & Input")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { showSettings = false }
                }
            }
        }
    }

    private func aspectFitRect(imageSize: CGSize, in container: CGSize) -> CGRect {
        guard imageSize.width > 0, imageSize.height > 0, container.width > 0, container.height > 0 else {
            return CGRect(origin: .zero, size: container)
        }
        let scale = min(container.width / imageSize.width, container.height / imageSize.height)
        let w = imageSize.width * scale
        let h = imageSize.height * scale
        return CGRect(
            x: (container.width - w) / 2,
            y: (container.height - h) / 2,
            width: w,
            height: h
        )
    }
}
