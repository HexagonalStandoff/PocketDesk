import SwiftUI

@main
struct PocketDeskApp: App {
    @StateObject private var client = PocketDeskClient()

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(client)
                .preferredColorScheme(.dark)
        }
    }
}
