// What the app keeps (docs/Mobile.md, 配对 and 离线时有什么): the addresses, the place and the name in the user
// defaults; the key in the Keychain (this device only, readable after the first unlock so that a background refresh
// and the widgets can read it later; never in iCloud), never in the user defaults. In Application Support/MindformPet/
// the conversation record (History) and what PetCore's `Cache` keeps: the last skin, the letters, `said`, the last
// presence, the lines not delivered.
//
// The key is a secret: nothing prints it, nor a pairing link (it holds the key).

import Foundation
import PetCore
import Security

final class Settings {
    private let d = UserDefaults.standard
    /// The place a phone is at unless the owner names another (docs/Mobile.md: not the device's name).
    static let defaultPlace = "phone"

    /// Where the module is, as faces have it (`ws://100.x.y.z:8716/`, `wss://pet.example.org/aki/`), without the key;
    /// tried in order from `preferred`.
    var addresses: [String] {
        get { d.stringArray(forKey: "addresses") ?? [] }
        set { d.set(newValue, forKey: "addresses") }
    }

    /// The address that worked last: the one tried first.
    var preferred: Int {
        get { min(max(0, d.integer(forKey: "preferred")), max(0, addresses.count - 1)) }
        set { d.set(newValue, forKey: "preferred") }
    }

    var address: String? { addresses.isEmpty ? nil : addresses[preferred] }

    /// The name of this place as the owner set it; empty: `phone`.
    var placeSet: String {
        get { d.string(forKey: "place") ?? "" }
        set { d.set(newValue.trimmingCharacters(in: .whitespaces), forKey: "place") }
    }

    var place: String { Address.isPlace(placeSet) ? placeSet : Settings.defaultPlace }

    /// The Mindform's name from the pairing link, for the screen until the module says it.
    var name: String? {
        get { d.string(forKey: "name") }
        set { d.set(newValue, forKey: "name") }
    }

    /// The face says `"x-carried": true` in its hello: closed, its place is in the pocket rather than gone. Always,
    /// except for testing (`-carried NO` as a launch argument): a test face would otherwise leave its place in the
    /// Mindform's pocket for `pocket_seconds`.
    var carried: Bool { d.object(forKey: "carried") == nil ? true : d.bool(forKey: "carried") }

    /// These addresses and this key have connected at least once.
    var worked: Bool {
        get { d.bool(forKey: "worked") }
        set { d.set(newValue, forKey: "worked") }
    }

    private var keyKept: String?

    var key: String {
        if keyKept == nil { keyKept = Keychain.read() ?? "" }
        return keyKept ?? ""
    }

    var paired: Bool { !addresses.isEmpty && !key.isEmpty }

    /// Keep a pairing: the key into the Keychain. False when the Keychain would not take it.
    func pair(_ p: Pairing) -> Bool {
        guard Keychain.write(p.key) == errSecSuccess else { return false }
        keyKept = p.key
        addresses = p.addresses
        preferred = 0
        worked = false
        if let place = p.place { placeSet = place }
        if let name = p.name { self.name = name }
        return true
    }

    func unpair() {
        Keychain.delete()
        keyKept = ""
        addresses = []
        worked = false
    }
}

// --------------------------------------------------------------------------------------------------- keychain

enum Keychain {
    static let service = "org.intercordial.mindform.pet"
    static let account = "PET_KEY"

    private static var query: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecAttrAccount as String: account]
    }

    static func read() -> String? {
        var q = query
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let data = out as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    @discardableResult
    static func write(_ value: String) -> OSStatus {
        delete()
        var q = query
        q[kSecValueData as String] = Data(value.utf8)
        q[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        let status = SecItemAdd(q as CFDictionary, nil)
        if status != errSecSuccess { NSLog("pet: the Keychain did not take the key (%d)", status) }
        return status
    }

    static func delete() {
        SecItemDelete(query as CFDictionary)
    }
}

// ------------------------------------------------------------------------------------------------------ files

enum Files {
    static let folder: URL = {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let folder = base.appendingPathComponent("MindformPet", isDirectory: true)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        return folder
    }()

    static func read(_ name: String) -> Any? {
        guard let data = try? Data(contentsOf: folder.appendingPathComponent(name)) else { return nil }
        return try? JSONSerialization.jsonObject(with: data)
    }

    static func write(_ name: String, _ value: Any) {
        guard let data = try? JSONSerialization.data(withJSONObject: value) else { return }
        try? data.write(to: folder.appendingPathComponent(name), options: .atomic)
    }
}
