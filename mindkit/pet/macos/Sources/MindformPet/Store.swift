// What the app keeps: the settings in the user defaults (org.intercordial.mindform.pet.swift), and in
// ~/Library/Application Support/Mindform Pet (Swift)/ the conversation record (here) and what PetCore's `Cache` keeps:
// the last skin, the letters, `said`, the digest of both.
//
// The key is a secret: nothing prints it, or the address that contains it.

import Foundation
import PetCore

final class Settings {
    private let d = UserDefaults.standard

    var url: String {
        get { d.string(forKey: "url") ?? "" }
        set { d.set(newValue, forKey: "url") }
    }
    var key: String {
        get { d.string(forKey: "key") ?? "" }
        set { d.set(newValue, forKey: "key") }
    }
    /// The name of this place; empty: the Mac's name.
    var place: String {
        get { d.string(forKey: "place") ?? "" }
        set { d.set(newValue, forKey: "place") }
    }
    /// The size of an image pixel on the screen; 0: the skin's.
    var scale: Int {
        get { d.integer(forKey: "scale") }
        set { d.set(newValue, forKey: "scale") }
    }
    /// Clicks go through where nothing is drawn.
    var clickThrough: Bool {
        get { d.object(forKey: "clickThrough") as? Bool ?? true }
        set { d.set(newValue, forKey: "clickThrough") }
    }
    /// 允许看桌面: the Mindform may ask for one picture of the screen. Off until the owner turns it on.
    var allowScreen: Bool {
        get { d.bool(forKey: "allowScreen") }
        set { d.set(newValue, forKey: "allowScreen") }
    }
    /// 允许看摄像头: the Mindform may ask for one picture from the camera. Off until the owner turns it on.
    var allowCamera: Bool {
        get { d.bool(forKey: "allowCamera") }
        set { d.set(newValue, forKey: "allowCamera") }
    }
    /// This address and key have connected at least once.
    var worked: Bool {
        get { d.bool(forKey: "worked") }
        set { d.set(newValue, forKey: "worked") }
    }
    /// Whether the Mindform was at another place when last heard: the app starts so.
    var away: Bool {
        get { d.bool(forKey: "away") }
        set { d.set(newValue, forKey: "away") }
    }
    /// Where the pet stood: the bottom left of its picture, in AppKit's coordinates.
    var spot: CGPoint? {
        get {
            guard let a = d.array(forKey: "spot") as? [Double], a.count == 2 else { return nil }
            return CGPoint(x: a[0], y: a[1])
        }
        set { d.set(newValue.map { [Double($0.x), Double($0.y)] }, forKey: "spot") }
    }

    /// The edge of the screen the pet is tucked in at (left, right, top), or nil; `spot` is where it is out there.
    var peek: Edge? {
        get { d.string(forKey: "peek").flatMap(Edge.init(rawValue:)) }
        set { d.set(newValue?.rawValue, forKey: "peek") }
    }

    var endpoint: URL? { Address.endpoint(url: url, key: key) }
}

enum Files {
    static let folder: URL = {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let folder = base.appendingPathComponent("Mindform Pet (Swift)", isDirectory: true)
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

    init() {
        let stored = Files.read("history.json") as? [[String: Any]] ?? []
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
        Files.write("history.json", items.map { item -> [String: Any] in
            var d: [String: Any] = ["who": item.who, "text": item.text, "time": item.time.timeIntervalSince1970]
            if let name = item.name { d["name"] = name }
            if let letter = item.letter { d["letter"] = letter }
            return d
        })
    }
}
