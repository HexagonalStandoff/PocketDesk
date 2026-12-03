import SwiftUI

struct ContentView: View {
    @EnvironmentObject private var client: PocketDeskClient

    @State private var hostURL: String = ""
    @State private var pin: String = ""
    @State private var deviceName: String = UIDevice.current.name
    @State private var showScanner = false

    var body: some View {
        Group {
            if client.isPaired {
                RemoteWorkspaceView()
            } else {
                pairingView
            }
        }
        .sheet(isPresented: $showScanner) {
            NavigationStack {
                QRScannerView { scanned in
                    showScanner = false
                    handleScannedQR(scanned)
                }
                .ignoresSafeArea()
                .navigationTitle("Scan PC QR Code")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Cancel") { showScanner = false }
                    }
                }
            }
        }
    }

    private var pairingView: some View {
        ZStack {
            Color(red: 0.043, green: 0.051, blue: 0.063).ignoresSafeArea()

            VStack(spacing: 18) {
                VStack(spacing: 6) {
                    Image(systemName: "display.and.arrow.down")
                        .font(.system(size: 38))
                        .foregroundStyle(Color.accentColor)
                    Text("PocketDesk")
                        .font(.title2.weight(.semibold))
                    Text("Pair once · Works locally & anywhere")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }

                Button {
                    showScanner = true
                } label: {
                    Label("Scan QR Code", systemImage: "qrcode.viewfinder")
                        .font(.headline)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 13)
                        .background(Color.accentColor, in: RoundedRectangle(cornerRadius: 12))
                        .foregroundStyle(.black)
                }

                HStack {
                    Rectangle().fill(Color.white.opacity(0.08)).frame(height: 1)
                    Text("or enter manually").font(.caption).foregroundStyle(.secondary)
                    Rectangle().fill(Color.white.opacity(0.08)).frame(height: 1)
                }

                VStack(alignment: .leading, spacing: 10) {
                    TextField("Host URL (e.g. https://192.168.1.10:8443)", text: $hostURL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                        .padding(12)
                        .background(Color(red: 0.043, green: 0.051, blue: 0.063), in: RoundedRectangle(cornerRadius: 11))
                        .overlay(RoundedRectangle(cornerRadius: 11).stroke(Color.white.opacity(0.08)))

                    TextField("6-digit code", text: $pin)
                        .keyboardType(.numberPad)
                        .multilineTextAlignment(.center)
                        .font(.title3.monospaced().bold())
                        .padding(12)
                        .background(Color(red: 0.043, green: 0.051, blue: 0.063), in: RoundedRectangle(cornerRadius: 11))
                        .overlay(RoundedRectangle(cornerRadius: 11).stroke(Color.white.opacity(0.08)))

                    TextField("Device name", text: $deviceName)
                        .padding(12)
                        .background(Color(red: 0.043, green: 0.051, blue: 0.063), in: RoundedRectangle(cornerRadius: 11))
                        .overlay(RoundedRectangle(cornerRadius: 11).stroke(Color.white.opacity(0.08)))
                }

                if let err = client.errorText {
                    Text(err)
                        .font(.footnote)
                        .foregroundStyle(.red)
                        .multilineTextAlignment(.center)
                }

                Button {
                    client.pair(baseURL: hostURL, pin: pin, deviceName: deviceName)
                } label: {
                    HStack {
                        if client.isConnecting {
                            ProgressView().tint(.white)
                        }
                        Text(client.isConnecting ? "Pairing…" : "Pair & Connect")
                            .font(.headline)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 13)
                    .background(Color.white.opacity(0.12), in: RoundedRectangle(cornerRadius: 12))
                    .foregroundStyle(.white)
                }
                .disabled(client.isConnecting)
            }
            .padding(22)
            .background(Color(red: 0.078, green: 0.094, blue: 0.122), in: RoundedRectangle(cornerRadius: 20))
            .overlay(RoundedRectangle(cornerRadius: 20).stroke(Color.white.opacity(0.08)))
            .padding(20)
            .frame(maxWidth: 420)
        }
    }

    private func handleScannedQR(_ raw: String) {
        guard let comps = URLComponents(string: raw),
              let scheme = comps.scheme,
              let host = comps.host
        else { return }
        let portPart = comps.port.map { ":\($0)" } ?? ""
        hostURL = "\(scheme)://\(host)\(portPart)"
        if let frag = comps.fragment, let range = frag.range(of: "pair=") {
            pin = String(frag[range.upperBound...].prefix(6))
        }
        if pin.count == 6 {
            client.pair(baseURL: hostURL, pin: pin, deviceName: deviceName)
        }
    }
}
