// What a face keeps between launches and while it cannot connect (docs/Mobile.md, 断了以后 and 离线时有什么): the
// skin (by its hash), the letters and which were opened here, what the Mindform said at this place (`said`), the last
// `presence`, and what waits to be sent (the outbox). Files of JSON in one folder; the Mac app's folder already holds
// `skin.json`, `letters.json` and `opened.json` in the same form, so they carry over.
//
// `digest.json` says what the kept skin and letters are, as the module's `digest` names them: `{"skin": "<hash>",
// "letters": "<hash>"}`. The skin's is its own `hash`; the letters' is opaque to a face, so it is the one of the last
// `digest` heard before letters came (see `keep(_:digest:)`).

import Foundation

// ------------------------------------------------------------------------------------------------------ said

/// A line the Mindform said: `{"text", "time"}` (Unix seconds), in `said` and in `GET /glance`.
public struct Said: Equatable {
    public let text: String
    public let time: Double

    public init(text: String, time: Double) {
        self.text = text
        self.time = time
    }

    public init?(_ any: Any) {
        guard let d = any as? [String: Any], let text = d["text"] as? String, let time = (d["time"] as? NSNumber)?.doubleValue else { return nil }
        self.init(text: text, time: time)
    }

    /// `{"said": [...]}` (the signal) or the list itself, the oldest first; nil when it is neither. Lines that are not
    /// well-formed are left out.
    public static func list(_ data: Any?) -> [Said]? {
        let items = (data as? [String: Any])?["said"] ?? data
        guard let items = items as? [Any] else { return nil }
        return items.compactMap(Said.init).sorted { $0.time < $1.time }
    }

    public var json: [String: Any] { ["text": text, "time": time] }
}

// --------------------------------------------------------------------------------------------------- outbox

/// What waits to be sent. `auto` items go out by themselves once there is a connection (`flush`); the others wait for
/// the owner to send them again (a line typed while it could not be sent: hours later it would be taken for a line
/// of now, so it is not sent by itself).
public final class Outbox {
    public struct Item {
        public let id: String
        public let output: String
        public let type: String
        public let data: Any
        public let time: Double
        public let auto: Bool

        var json: [String: Any] { ["id": id, "output": output, "type": type, "data": data, "time": time, "auto": auto] }

        init?(_ any: Any) {
            guard let d = any as? [String: Any], let id = d["id"] as? String, let output = d["output"] as? String,
                  let type = d["type"] as? String, let data = d["data"], let time = (d["time"] as? NSNumber)?.doubleValue else { return nil }
            self.init(id: id, output: output, type: type, data: data, time: time, auto: d["auto"] as? Bool ?? false)
        }

        init(id: String, output: String, type: String, data: Any, time: Double, auto: Bool) {
            (self.id, self.output, self.type, self.data, self.time, self.auto) = (id, output, type, data, time, auto)
        }
    }

    public private(set) var items: [Item]
    let save: ([Any]) -> Void

    init(items: [Item], save: @escaping ([Any]) -> Void) {
        self.items = items
        self.save = save
    }

    /// The items waiting for the owner to send them again.
    public var unsent: [Item] { items.filter { !$0.auto } }

    @discardableResult
    public func add(_ output: String, _ type: String, _ data: Any, auto: Bool) -> Item {
        let item = Item(id: UUID().uuidString, output: output, type: type, data: data, time: Date().timeIntervalSince1970, auto: auto)
        items.append(item)
        save(items.map(\.json))
        return item
    }

    public func remove(_ id: String) {
        items.removeAll { $0.id == id }
        save(items.map(\.json))
    }

    /// Send the `auto` items in order, each one `send` takes (true) leaving the outbox; stop at the first it does not.
    public func flush(_ send: (Item) -> Bool) {
        for item in items where item.auto {
            guard send(item) else { break }
            items.removeAll { $0.id == item.id }
        }
        save(items.map(\.json))
    }
}

// ---------------------------------------------------------------------------------------------------- cache

public final class Cache {
    public let folder: URL
    /// How many lines of `said` are kept.
    public static let saidKept = 50
    /// A line heard live and one in `said` are the same when their texts are and their times this close (seconds):
    /// the face's clock and the module's, and the way between them.
    public static let saidSlack = 120.0

    public private(set) var said: [Said]
    public let outbox: Outbox
    private var digest: [String: Any]
    private var saidUntil: Double

    public init(folder: URL) {
        self.folder = folder
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        digest = Cache.load(folder, "digest.json") as? [String: Any] ?? [:]
        let kept = Cache.load(folder, "said.json") as? [String: Any]
        said = Said.list(kept?["said"]) ?? []
        saidUntil = (kept?["until"] as? NSNumber)?.doubleValue ?? 0
        outbox = Outbox(items: (Cache.load(folder, "outbox.json") as? [Any] ?? []).compactMap(Outbox.Item.init),
                        save: { Cache.store(folder, "outbox.json", $0) })
    }

    static func load(_ folder: URL, _ name: String) -> Any? {
        guard let data = try? Data(contentsOf: folder.appendingPathComponent(name)) else { return nil }
        return try? JSONSerialization.jsonObject(with: data)
    }

    static func store(_ folder: URL, _ name: String, _ value: Any) {
        guard let data = try? JSONSerialization.data(withJSONObject: value) else { return }
        try? data.write(to: folder.appendingPathComponent(name), options: .atomic)
    }

    func read(_ name: String) -> Any? { Cache.load(folder, name) }
    func write(_ name: String, _ value: Any) { Cache.store(folder, name, value) }

    // -- digest

    /// Which of the skin and the letters a `digest` (`{"skin", "letters"}`) says differ from what is kept here (and
    /// from `skinHash`, the skin being drawn, when given). A digest without one of them says it differs: fetch it.
    public func differs(_ digest: Any, skinHash: String? = nil) -> (skin: Bool, letters: Bool) {
        let d = digest as? [String: Any] ?? [:]
        let skin = d["skin"] as? String
        let letters = d["letters"] as? String
        let have = skinHash.flatMap { $0.isEmpty ? nil : $0 } ?? self.skinHash
        return (skin == nil || skin != have, letters == nil || letters != lettersDigest)
    }

    // -- skin

    /// The hash of the skin kept.
    public var skinHash: String? { digest["skin"] as? String }

    /// The skin kept, as the `skin` signal was: `{"hash", "manifest", "files"}`.
    public var skin: Any? { read("skin.json") }

    public func keepSkin(_ payload: Any) {
        write("skin.json", payload)
        digest["skin"] = (payload as? [String: Any])?["hash"] as? String
        write("digest.json", digest)
    }

    // -- letters

    /// The `digest` of the letters kept: they are as the module had them then.
    public var lettersDigest: String? { digest["letters"] as? String }

    /// The letters kept, and which were opened here.
    public func letters() -> Letters {
        let items = (read("letters.json") as? [Any] ?? []).compactMap(Letter.init)
        return Letters(items: items, opened: Set(read("opened.json") as? [String] ?? []))
    }

    /// Keep the letters as they came, with the `letters` of the last `digest` heard (nil: none heard). When the
    /// letters came before the digest that names them, the next connection fetches them once more: never fewer.
    public func keep(_ letters: Letters, digest lettersDigest: String?) {
        write("letters.json", letters.items.map(\.json))
        keepOpened(letters)
        digest["letters"] = lettersDigest
        write("digest.json", digest)
    }

    public func keepOpened(_ letters: Letters) {
        write("opened.json", Array(letters.opened).sorted())
    }

    // -- said

    /// A `said` came: the lines in it this face has not shown, the oldest first. `heard` are the lines it showed as
    /// they were said (`say`), with the time it heard them; each matches one line of `said`.
    public func receive(said lines: [Said], heard: [Said]) -> [Said] {
        var heard = heard
        var missed: [Said] = []
        for line in lines where line.time > saidUntil {
            if let i = heard.firstIndex(where: { $0.text == line.text && abs($0.time - line.time) <= Cache.saidSlack }) {
                heard.remove(at: i)
            } else {
                missed.append(line)
            }
        }
        saidUntil = max(saidUntil, lines.map(\.time).max() ?? 0)
        var all = said
        for line in lines where !all.contains(line) { all.append(line) }
        said = Array(all.sorted { $0.time < $1.time }.suffix(Cache.saidKept))
        write("said.json", ["until": saidUntil, "said": said.map(\.json)] as [String: Any])
        return missed
    }

    // -- presence

    /// The last `presence` and when it came: drawn at once on launch, as the last that was known.
    public var presence: (data: [String: Any], at: Double)? {
        guard let d = read("presence.json") as? [String: Any], let data = d["presence"] as? [String: Any],
              let at = (d["at"] as? NSNumber)?.doubleValue else { return nil }
        return (data, at)
    }

    public func keepPresence(_ data: [String: Any], at: Date = Date()) {
        write("presence.json", ["presence": data, "at": at.timeIntervalSince1970] as [String: Any])
    }
}
