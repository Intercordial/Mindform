// What the app keeps, for each guest (each connection, a Mindform on this desktop): her settings in the user
// defaults (org.intercordial.mindform.pet.swift), each key prefixed `guest.<id>.`, and in
// ~/Library/Application Support/Mindform Pet (Swift)/guests/<id>/ her conversation record (here) and what PetCore's
// `Cache` keeps: the last skin, the letters, `said`, the digest of both. `guests` lists the guests, in order.
//
// An app from before there were guests kept one connection's settings without a prefix and its files in the folder
// itself: on the first launch they become the first guest's (`Guests.list`), and nothing looks different.
//
// The key is a secret: nothing prints it, or the address that contains it.

import Foundation
import PetCore

/// The guests, by id, in the order they came; and the settings of one connection from before, made the first guest's.
enum Guests {
    static let listKey = "guests"
    /// The settings of the app before there were guests: they become the first guest's.
    static let oldKeys = ["url", "key", "place", "scale", "clickThrough", "allowScreen", "allowCamera", "worked", "away", "spot", "peek"]

    static func newId() -> String {
        String(UUID().uuidString.replacingOccurrences(of: "-", with: "").prefix(8)).lowercased()
    }

    /// The guests' ids. The first time (no list yet), the one connection there was (or none: a first launch) becomes
    /// the first guest: its settings and files move to hers.
    static func list() -> [String] {
        let d = UserDefaults.standard
        if let ids = d.stringArray(forKey: listKey) { return ids }
        let id = newId()
        for name in oldKeys {
            guard let value = d.object(forKey: name) else { continue }
            d.set(value, forKey: Settings.prefix(id) + name)
            d.removeObject(forKey: name)
        }
        Files.adopt(into: id)
        save([id])
        NSLog("pet: the settings and files there were are the first guest's now (%@)", id)
        return [id]
    }

    static func save(_ ids: [String]) {
        UserDefaults.standard.set(ids, forKey: listKey)
    }

    /// A guest has gone (请她离开): her settings and her folder go with her.
    static func forget(_ id: String) {
        let d = UserDefaults.standard
        let prefix = Settings.prefix(id)
        for key in d.dictionaryRepresentation().keys where key.hasPrefix(prefix) { d.removeObject(forKey: key) }
        try? FileManager.default.removeItem(at: Files.folder(id))
    }
}

final class Settings {
    private let d = UserDefaults.standard
    let id: String
    private let p: String

    static func prefix(_ id: String) -> String { "guest.\(id)." }

    init(id: String) {
        self.id = id
        p = Settings.prefix(id)
    }

    var url: String {
        get { d.string(forKey: p + "url") ?? "" }
        set { d.set(newValue, forKey: p + "url") }
    }
    var key: String {
        get { d.string(forKey: p + "key") ?? "" }
        set { d.set(newValue, forKey: p + "key") }
    }
    /// The name of this place; empty: the Mac's name.
    var place: String {
        get { d.string(forKey: p + "place") ?? "" }
        set { d.set(newValue, forKey: p + "place") }
    }
    /// The size of an image pixel on the screen; 0: the skin's.
    var scale: Int {
        get { d.integer(forKey: p + "scale") }
        set { d.set(newValue, forKey: p + "scale") }
    }
    /// Clicks go through where nothing is drawn.
    var clickThrough: Bool {
        get { d.object(forKey: p + "clickThrough") as? Bool ?? true }
        set { d.set(newValue, forKey: p + "clickThrough") }
    }
    /// 允许看桌面: the Mindform may ask for one picture of the screen. Off until the owner turns it on.
    var allowScreen: Bool {
        get { d.bool(forKey: p + "allowScreen") }
        set { d.set(newValue, forKey: p + "allowScreen") }
    }
    /// 允许看摄像头: the Mindform may ask for one picture from the camera. Off until the owner turns it on.
    var allowCamera: Bool {
        get { d.bool(forKey: p + "allowCamera") }
        set { d.set(newValue, forKey: p + "allowCamera") }
    }
    /// This address and key have connected at least once.
    var worked: Bool {
        get { d.bool(forKey: p + "worked") }
        set { d.set(newValue, forKey: p + "worked") }
    }
    /// Whether the Mindform was at another place when last heard: the app starts so.
    var away: Bool {
        get { d.bool(forKey: p + "away") }
        set { d.set(newValue, forKey: p + "away") }
    }
    /// Where the pet stood: the bottom left of its picture, in AppKit's coordinates.
    var spot: CGPoint? {
        get {
            guard let a = d.array(forKey: p + "spot") as? [Double], a.count == 2 else { return nil }
            return CGPoint(x: a[0], y: a[1])
        }
        set { d.set(newValue.map { [Double($0.x), Double($0.y)] }, forKey: p + "spot") }
    }

    /// The edge of the screen the pet is tucked in at (left, right, top), or nil; `spot` is where it is out there.
    var peek: Edge? {
        get { d.string(forKey: p + "peek").flatMap(Edge.init(rawValue:)) }
        set { d.set(newValue?.rawValue, forKey: p + "peek") }
    }

    var endpoint: URL? { Address.endpoint(url: url, key: key) }
}

enum Files {
    static let base: URL = {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let folder = base.appendingPathComponent("Mindform Pet (Swift)", isDirectory: true)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        return folder
    }()

    /// A guest's folder: guests/<id>/.
    static func folder(_ id: String) -> URL {
        let folder = base.appendingPathComponent("guests", isDirectory: true).appendingPathComponent(id, isDirectory: true)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        return folder
    }

    /// The files the app kept before there were guests (in the folder itself) move to the first guest's.
    static func adopt(into id: String) {
        let fm = FileManager.default
        let into = folder(id)
        for url in (try? fm.contentsOfDirectory(at: base, includingPropertiesForKeys: [.isRegularFileKey])) ?? [] {
            guard (try? url.resourceValues(forKeys: [.isRegularFileKey]))?.isRegularFile == true else { continue }
            let to = into.appendingPathComponent(url.lastPathComponent)
            try? fm.removeItem(at: to)
            do { try fm.moveItem(at: url, to: to) } catch { NSLog("pet: %@ not moved to the first guest: %@", url.lastPathComponent, "\(error)") }
        }
    }

    static func read(_ folder: URL, _ name: String) -> Any? {
        guard let data = try? Data(contentsOf: folder.appendingPathComponent(name)) else { return nil }
        return try? JSONSerialization.jsonObject(with: data)
    }

    static func write(_ folder: URL, _ name: String, _ value: Any) {
        guard let data = try? JSONSerialization.data(withJSONObject: value) else { return }
        try? data.write(to: folder.appendingPathComponent(name), options: .atomic)
    }
}

/// The conversation record: what the Mindform said in the bubble and what the owner typed, the newest 200.
final class History {
    struct Item {
        let who: String // "pet" or "me"
        let text: String
        let time: Date
        let name: String?
        let letter: String?
    }

    private(set) var items: [Item] = []
    var onChange: (() -> Void)?
    private let folder: URL

    init(folder: URL) {
        self.folder = folder
        let stored = Files.read(folder, "history.json") as? [[String: Any]] ?? []
        items = stored.compactMap { d in
            guard let who = d["who"] as? String, let text = d["text"] as? String, let time = d["time"] as? Double else { return nil }
            return Item(who: who, text: text, time: Date(timeIntervalSince1970: time), name: d["name"] as? String, letter: d["letter"] as? String)
        }
    }

    /// Add a line at its time: after every line that is not later (one said while this face was not listening, from
    /// `said`, goes where it belongs).
    func add(_ who: String, _ text: String, name: String? = nil, letter: String? = nil, time: Date = Date()) {
        let at = items.lastIndex { $0.time <= time }.map { $0 + 1 } ?? 0
        items.insert(Item(who: who, text: String(text.prefix(8000)), time: time, name: name, letter: letter), at: at)
        items = Array(items.suffix(200))
        save()
        onChange?()
    }

    func clear() {
        items = []
        save()
        onChange?()
    }

    private func save() {
        Files.write(folder, "history.json", items.map { item -> [String: Any] in
            var d: [String: Any] = ["who": item.who, "text": item.text, "time": item.time.timeIntervalSince1970]
            if let name = item.name { d["name"] = name }
            if let letter = item.letter { d["letter"] = letter }
            return d
        })
    }
}
