import Foundation
import Security

struct PairedEndpoint: Codable, Equatable, Identifiable {
    var id: String { url }
    let kind: String
    let label: String
    let url: String
}

struct PairedHostProfile: Codable, Equatable {
    let deviceId: String
    let deviceToken: String
    let deviceName: String
    var certFingerprint: String
    var endpoints: [PairedEndpoint]
}

enum KeychainStore {
    private static let service = "com.pocketdesk.ios.pairing"
    private static let account = "paired_host_v1"

    static func save(_ profile: PairedHostProfile) {
        guard let data = try? JSONEncoder().encode(profile) else { return }
        delete()
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        ]
        SecItemAdd(query as CFDictionary, nil)
    }

    static func load() -> PairedHostProfile? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var result: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        guard status == errSecSuccess, let data = result as? Data else { return nil }
        return try? JSONDecoder().decode(PairedHostProfile.self, from: data)
    }

    static func delete() {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(query as CFDictionary)
    }
}
