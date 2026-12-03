// The conversation record, as the Mac app keeps it: what she said here (live, or caught up from `said`), the
// letters that came, and what the owner typed; the newest 200, in history.json.

import Foundation
import Observation

@Observable
final class History {
    struct Item: Identifiable {
        let id = UUID()
        let who: String // "pet" or "me"
        let text: String
        let time: Date
        let name: String?
        let letter: String?
    }

    private(set) var items: [Item] = []

    init() {
        let stored = Files.read("history.json") as? [[String: Any]] ?? []
        items = stored.compactMap { d in
            guard let who = d["who"] as? String, let text = d["text"] as? String, let time = d["time"] as? Double else { return nil }
            return Item(who: who, text: text, time: Date(timeIntervalSince1970: time), name: d["name"] as? String, letter: d["letter"] as? String)
        }
    }

    /// Add a line at its time: after every line that is not later (one caught up from `said` goes where it belongs).
    func add(_ who: String, _ text: String, name: String? = nil, letter: String? = nil, time: Date = Date()) {
        let at = items.lastIndex { $0.time <= time }.map { $0 + 1 } ?? 0
        items.insert(Item(who: who, text: String(text.prefix(8000)), time: time, name: name, letter: letter), at: at)
        items = Array(items.suffix(200))
        save()
    }

    func clear() {
        items = []
        save()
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
