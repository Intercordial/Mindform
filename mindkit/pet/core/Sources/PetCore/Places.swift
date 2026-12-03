// The address, the key and the place of this face (as `web/settings.js`), and what a face shows where the Mindform
// is not (as `web/presence.js`): passages, the note, calling it here (呼唤).

import Foundation

public enum Address {
    /// The name of a place, as the module and the kernel take it.
    public static func isPlace(_ text: String) -> Bool {
        !text.isEmpty && text.count <= 64 && text.unicodeScalars.allSatisfy { ch in
            CharacterSet.alphanumerics.contains(ch) && ch.isASCII || "._:-".unicodeScalars.contains(ch)
        }
    }

    /// An address as typed, with or without `?key=…`: (url, key?), the key taken out of the address.
    public static func split(_ typed: String) -> (url: String, key: String?) {
        var text = typed.trimmingCharacters(in: .whitespacesAndNewlines)
        if !text.isEmpty && text.range(of: "^[a-zA-Z][a-zA-Z0-9+.-]*://", options: .regularExpression) == nil { text = "ws://" + text }
        guard var parts = URLComponents(string: text) else { return (text, nil) }
        let key = parts.queryItems?.first { $0.name == "key" }?.value
        if key != nil {
            parts.queryItems = parts.queryItems?.filter { $0.name != "key" }
            if parts.queryItems?.isEmpty == true { parts.queryItems = nil }
        }
        if parts.path.isEmpty { parts.path = "/" }
        return (parts.string ?? text, key)
    }

    /// The address to connect to, key included; nil when the settings do not make one.
    public static func endpoint(url: String, key: String) -> URL? {
        guard !url.isEmpty, var parts = URLComponents(string: url), let scheme = parts.scheme?.lowercased() else { return nil }
        switch scheme {
        case "http": parts.scheme = "ws"
        case "https": parts.scheme = "wss"
        case "ws", "wss": parts.scheme = scheme
        default: return nil
        }
        guard parts.host != nil, !(parts.host ?? "").isEmpty else { return nil }
        if parts.path.isEmpty { parts.path = "/" }
        if !key.isEmpty {
            var items = (parts.queryItems ?? []).filter { $0.name != "key" }
            items.append(URLQueryItem(name: "key", value: key))
            parts.queryItems = items
            // URLComponents leaves `+` and `/` alone in a query; the module reads `+` as a space only in form encoding,
            // and takes both: encode what a URL encodes, as the page does
            parts.percentEncodedQuery = items.map { item in
                let value = (item.value ?? "").addingPercentEncoding(withAllowedCharacters: .alphanumerics.union(CharacterSet(charactersIn: "-._~"))) ?? ""
                return "\(item.name)=\(value)"
            }.joined(separator: "&")
        }
        return parts.url
    }

    /// Whether an address is on a tailnet (Tailscale's 100.64.0.0/10, or a MagicDNS name under `.ts.net`): reached
    /// directly, never through a proxy of the system (one in China, Clash and the like, cannot reach it: 502).
    public static func isTailnet(_ address: String) -> Bool {
        guard let host = URLComponents(string: split(address).url)?.host?.lowercased() else { return false }
        if host.hasSuffix(".ts.net") || host.hasSuffix(".ts.net.") { return true }
        let parts = host.split(separator: ".", omittingEmptySubsequences: false).compactMap { UInt8($0) }
        return parts.count == 4 && host.split(separator: ".").count == 4 && parts[0] == 100 && (64...127).contains(parts[1])
    }

    /// A session's configuration that ignores the system's proxies (for a tailnet).
    public static func directConfiguration() -> URLSessionConfiguration {
        let config = URLSessionConfiguration.default
        config.connectionProxyDictionary = [:] // empty: no proxy (nil: the system's)
        return config
    }

    /// A device's name as the name of a place: `Alices-MacBook-Pro.local` -> `alices-macbook-pro`.
    public static func defaultPlace(_ hostname: String?) -> String? {
        var name = (hostname ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        name = name.replacingOccurrences(of: "\\.local\\.?$", with: "", options: [.regularExpression, .caseInsensitive]).lowercased()
        name = name.replacingOccurrences(of: "[^a-z0-9._:-]+", with: "-", options: .regularExpression)
        name = name.replacingOccurrences(of: "^-+|-+$", with: "", options: .regularExpression)
        name = String(name.prefix(64))
        return isPlace(name) ? name : nil
    }

    /// The place this face says it is at: the one set when it is a name, else the device's, else `mac`.
    public static func place(set: String, hostname: String?) -> String {
        let set = set.trimmingCharacters(in: .whitespaces)
        return isPlace(set) ? set : defaultPlace(hostname) ?? "mac"
    }
}

// ------------------------------------------------------------------------------------------------- presence

public enum Presence {
    /// What to play once as the Mindform comes here or goes from here: "arrive", "leave", or nil when nothing changed
    /// or the skin has no such state (then the face fades in or out).
    public static func passage(has: (String) -> Bool, wasAway: Bool, isAway: Bool) -> String? {
        if wasAway == isAway { return nil }
        let name = isAway ? "leave" : "arrive"
        return has(name) ? name : nil
    }

    /// The line pinned by the figure where the Mindform is not.
    public static func awayNote(_ here: String?) -> String {
        if let here, !here.isEmpty { return "在 \(here) 那边" }
        return "不在"
    }
}

/// Calling the Mindform here: idle → calling (until it comes, or `wait`) → unanswered (for `linger`) → idle. While
/// calling, another call sends nothing.
public final class Caller {
    public enum Phase: String { case idle, calling, unanswered }
    public static let labels: [Phase: String] = [.idle: "呼唤", .calling: "呼唤中…", .unanswered: "她没有回应"]

    public private(set) var phase = Phase.idle
    public var label: String { Caller.labels[phase]! }
    let send: () -> Bool
    let onChange: (Phase) -> Void
    let wait: TimeInterval
    let linger: TimeInterval
    private var timer: Timer?

    public init(wait: TimeInterval = 60, linger: TimeInterval = 4, send: @escaping () -> Bool, onChange: @escaping (Phase) -> Void) {
        self.wait = wait
        self.linger = linger
        self.send = send
        self.onChange = onChange
    }

    /// Call. False when nothing was sent.
    @discardableResult
    public func call() -> Bool {
        guard phase == .idle, send() else { return false }
        to(.calling, after: wait) { [weak self] in
            self?.to(.unanswered, after: self?.linger ?? 4) { self?.to(.idle) }
        }
        return true
    }

    /// The Mindform came here: the call is answered.
    public func arrived() {
        if phase != .idle { to(.idle) }
    }

    private func to(_ phase: Phase, after: TimeInterval = 0, then: (() -> Void)? = nil) {
        timer?.invalidate()
        timer = nil
        if let then, after > 0 { timer = Timer.scheduledTimer(withTimeInterval: after, repeats: false) { _ in then() } }
        self.phase = phase
        onChange(phase)
    }
}

// --------------------------------------------------------------------------------------------------- letters

public struct Letter: Equatable {
    public let id: String
    public let title: String
    public let body: String
    public let time: Double
    public let read: Double?
    /// A letter's identity: a letter replaced under the same id is another letter.
    public var key: String { "\(id)@\(time)" }

    public init?(_ any: Any) {
        guard let d = any as? [String: Any], let id = d["id"] as? String, !id.isEmpty, let title = d["title"] as? String,
              let body = d["body"] as? String, let time = (d["time"] as? NSNumber)?.doubleValue else { return nil }
        let read = d["read"]
        if read != nil && !(read is NSNull) && !(read is NSNumber) { return nil }
        self.id = id
        self.title = title
        self.body = body
        self.time = time
        self.read = (read as? NSNumber)?.doubleValue
    }

    public var json: [String: Any] { ["id": id, "title": title, "body": body, "time": time, "read": read.map { $0 as Any } ?? NSNull()] }
}

/// The letters as the module last sent them, and which were opened here before the module knew.
public final class Letters {
    public private(set) var items: [Letter] = [] // the oldest first
    public private(set) var opened: Set<String> = [] // keys of letters opened here whose `read` the module has not confirmed
    public var heard = false

    public init(items: [Letter] = [], opened: Set<String> = []) {
        self.items = items
        self.opened = opened
    }

    /// A `letters` signal: the letters that are new to this face, or nil when it is not letters.
    public func receive(_ data: Any) -> [Letter]? {
        guard let list = (data as? [String: Any])?["letters"] as? [Any] else { return nil }
        let known = Set(items.map(\.key))
        items = list.compactMap(Letter.init)
        heard = true
        let waiting = Set(items.filter { $0.read == nil }.map(\.key))
        opened = opened.intersection(waiting) // confirmed, or gone
        return items.filter { !known.contains($0.key) }
    }

    public func find(_ id: String) -> Letter? { items.first { $0.id == id } }
    public func isRead(_ letter: Letter) -> Bool { letter.read != nil || opened.contains(letter.key) }
    public var unread: [Letter] { items.filter { !isRead($0) } }
    /// The letters opened here that the module does not yet know were read.
    public var pending: [Letter] { items.filter { $0.read == nil && opened.contains($0.key) } }

    public func open(_ letter: Letter) {
        if !isRead(letter) { opened.insert(letter.key) }
    }
}

/// How long words stay in the bubble, in seconds (the face's `readingTime`, the module's `reading_time`).
public func readingTime(_ text: String) -> Double {
    min(40, max(3.5, 1.5 + 0.13 * Double(text.count)))
}
