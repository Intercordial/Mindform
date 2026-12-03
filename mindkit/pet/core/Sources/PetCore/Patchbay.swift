// A Patchbay v1 node that makes one connection and keeps it (spec: Intercordial/Patchbay, spec/Patchbay.md); the
// same as `web/patchbay.js` of the pet module, in Swift.
//
//   let link = Link(id: "pet-face", inputs: [("say", "text/plain")], outputs: [("text", "text/plain")])
//   link.connect(url)                      // connects, and reconnects for ever
//   link.send("text", "text/plain", "hi")  // -> how many subscriptions carried it (0: nobody heard)
//
// Each input is subscribed to the peer's output of the same ID, as soon as the peer offers it; except the inputs in
// `lazy`, which are subscribed only when asked for with `subscribe(_:)` (the face compares `digest` with what it keeps,
// and asks for `skin` and `letters` only when they differ: docs/Mobile.md). With `lazyOnlyWith` set, they are lazy
// only with a peer that offers that output: a module from before `digest` gets every input subscribed, as before.
// `hello` holds what else goes into this node's hello (attributes outside the specification start with `x-`); it is
// read each time a connection is made. `headers` go with each handshake: a native app sends the key as
// `Authorization: Bearer <key>` rather than in the address (docs/Mobile.md). Every callback comes on the main queue.
//
// The key may be in the address (the contract of the pet module): nothing here prints the address or the headers.

import Foundation

// ------------------------------------------------------------------------------------------------ media types

public enum MediaType {
    struct Parsed: Equatable {
        let type: String
        let subtype: String
        let params: String
    }

    static func parse(_ text: String) -> Parsed? {
        let parts = text.split(separator: ";", omittingEmptySubsequences: false).map(String.init)
        let head = parts[0].split(separator: "/", omittingEmptySubsequences: false).map { $0.trimmingCharacters(in: .whitespaces).lowercased() }
        guard head.count == 2, !head[0].isEmpty, !head[1].isEmpty, !(head[0] == "*" && head[1] != "*") else { return nil }
        var params: [String] = []
        for item in parts.dropFirst() {
            guard let at = item.firstIndex(of: "=") else { return nil }
            let name = item[..<at].trimmingCharacters(in: .whitespaces).lowercased()
            let value = item[item.index(after: at)...].trimmingCharacters(in: .whitespaces)
            params.append("\(name)=\(value)")
        }
        if !params.isEmpty && head[1] == "*" { return nil }
        return Parsed(type: head[0], subtype: head[1], params: params.sorted().joined(separator: ";"))
    }

    /// Pattern `a` matches every media type that pattern `b` matches.
    public static func covers(_ a: String, _ b: String) -> Bool {
        guard let a = parse(a), let b = parse(b) else { return false }
        if a.type == "*" { return true }
        if b.type == "*" { return false }
        if a.subtype == "*" { return a.type == b.type }
        if b.subtype == "*" || a.type != b.type || a.subtype != b.subtype { return false }
        return a.params.isEmpty || a.params == b.params
    }

    public static func compatible(_ outputs: [String], _ inputs: [String]) -> Bool {
        outputs.allSatisfy { o in inputs.contains { i in covers(i, o) } }
    }

    static func isJSON(_ text: String) -> Bool {
        guard let m = parse(text) else { return false }
        return (m.type == "application" && m.subtype == "json") || m.subtype.hasSuffix("+json")
    }
}

/// A signal as it came: `data` is a JSON value (dictionaries, arrays, strings, numbers, NSNull) or a string.
public struct Signal {
    public let type: String
    public let data: Any
    public let time: Double?
}

let portID = try! NSRegularExpression(pattern: "^[A-Za-z0-9_-]{1,64}$")

func isID(_ value: Any?) -> Bool {
    guard let text = value as? String else { return false }
    return portID.firstMatch(in: text, range: NSRange(text.startIndex..., in: text)) != nil
}

/// The ports of a hello as [id: types], or nil when the list breaks a rule.
func readPorts(_ items: Any?) -> [String: [String]]? {
    if items == nil || items is NSNull { return [:] }
    guard let list = items as? [Any] else { return nil }
    var ports: [String: [String]] = [:]
    for item in list {
        guard let item = item as? [String: Any], isID(item["id"]), let id = item["id"] as? String, ports[id] == nil,
              let types = item["types"] as? [String], !types.isEmpty, types.allSatisfy({ MediaType.parse($0) != nil })
        else { return nil }
        ports[id] = types
    }
    return ports
}

/// A signal as it came over the wire, checked; or nil.
func readSignal(_ obj: Any?) -> Signal? {
    guard let obj = obj as? [String: Any], let type = obj["type"] as? String, let data = obj["data"],
          let media = MediaType.parse(type), media.type != "*", media.subtype != "*" else { return nil }
    if !MediaType.isJSON(type) && !(data is String) { return nil }
    let time = (obj["time"] as? NSNumber).flatMap { CFGetTypeID($0) == CFBooleanGetTypeID() ? nil : $0.doubleValue }
    return Signal(type: type, data: data, time: time)
}

// ------------------------------------------------------------------------------------------------------ link

public struct LinkTiming {
    public var backoffMin = 1.0 // the first retry comes after this many seconds, each later one after twice as long,
    public var backoffMax = 30.0 // up to this
    public var connectTimeout = 10.0 // a connection that has not brought the peer's hello by then is given up
    public var quiet = 15.0 // after this much silence, ping the peer
    public var pingWait = 10.0 // and take the connection for dead when no pong comes within this
    public init() {}
}

public final class Link: NSObject, URLSessionWebSocketDelegate {
    public static let subprotocol = "patchbay.v1"
    public static let maxSize = 16 * 1024 * 1024

    public let id: String
    public var hello: [String: Any] = [:]
    /// Sent with each handshake (`Authorization`, …); read each time a connection is made.
    public var headers: [String: String] = [:]
    /// Connect directly, not through the system's proxies (a tailnet: `Address.isTailnet`); read each time a
    /// connection is made.
    public var direct = false
    public let inputs: [(String, String)]
    public let outputs: [(String, String)]
    public var timing = LinkTiming()
    public var onSignal: ((String, Signal) -> Void)?
    public var onStatus: ((Bool) -> Void)?
    public var onFail: ((Int) -> Void)?
    /// Inputs subscribed only when asked for (`subscribe(_:)`), on each connection anew.
    public var lazy: Set<String> = []
    /// When set, `lazy` holds only with a peer that offers this output (`digest`); without it, every input is eager.
    public var lazyOnlyWith: String?
    /// For tests: sees each message instead of it being sent.
    var onWrite: (([String: Any]) -> Void)?

    public private(set) var online = false
    public private(set) var attempts = 0 // connections tried since the last one that worked
    public private(set) var peerId: String?

    private var url: URL?
    private var session: URLSession!
    private lazy var directSession = URLSession(configuration: Address.directConfiguration(), delegate: self, delegateQueue: .main)
    var conn: Conn?
    private var delay = 1.0
    private var retry: Timer?
    private var watch: Timer?

    final class Conn {
        let task: URLSessionWebSocketTask
        var peerInputs: [String: [String]]?
        var peerOutputs: [String: [String]] = [:]
        var wanted: Set<String> = [] // lazy inputs asked for on this connection and not yet subscribed
        var mine: [String: String] = [:] // sub -> our input
        var theirs: [String: (output: String, input: String)] = [:] // sub -> what the peer holds on our outputs
        var subs = 0
        var heard = Date()
        var pinging: Date?
        var timeout: Timer?
        init(task: URLSessionWebSocketTask) { self.task = task }
    }

    public init(id: String, inputs: [(String, String)], outputs: [(String, String)]) {
        self.id = id
        self.inputs = inputs
        self.outputs = outputs
        super.init()
        session = URLSession(configuration: .default, delegate: self, delegateQueue: .main)
        watch = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in self?.check() }
    }

    /// Connect to `url` (or stop, with nil), dropping the connection there is.
    public func connect(_ url: URL?) {
        self.url = url
        delay = timing.backoffMin
        attempts = 0
        drop()
        retry?.invalidate()
        if url != nil { open() }
    }

    /// Something happened that puts the connection in doubt (the machine woke up, the network came back): when there
    /// is none, try now instead of waiting out the backoff; when there is one, ping it.
    public func nudge() {
        guard url != nil else { return }
        if online { return ping(wait: 3) }
        if let conn, conn.task.state == .running, conn.peerInputs == nil { return } // still connecting
        delay = timing.backoffMin
        drop()
        retry?.invalidate()
        open()
    }

    /// Send a signal on an output. Returns how many subscriptions carried it.
    @discardableResult
    public func send(_ output: String, _ type: String, _ data: Any) -> Int {
        guard let conn, online else { return 0 }
        var count = 0
        for (sub, held) in conn.theirs where held.output == output {
            write(conn, ["op": "signal", "sub": sub, "signal": ["type": type, "data": data, "time": Date().timeIntervalSince1970]])
            count += 1
        }
        return count
    }

    /// Subscribe a lazy input (any input) on this connection: now when the peer offers it, else as soon as a hello of
    /// the peer does. True when it is subscribed now. Without a connection nothing is kept: ask again on the next.
    /// A subscription the peer ends (its place changed) is not made again by itself.
    @discardableResult
    public func subscribe(_ input: String) -> Bool {
        guard let conn, inputs.contains(where: { $0.0 == input }) else { return false }
        if conn.mine.values.contains(input) { return true }
        conn.wanted.insert(input)
        if conn.peerInputs != nil { subscribeOffered(conn) }
        return conn.mine.values.contains(input)
    }

    /// Whether an input is subscribed on this connection.
    public func subscribed(_ input: String) -> Bool {
        conn?.mine.values.contains(input) ?? false
    }

    /// Whether the peer, in its last hello, offers an output.
    public func offers(_ output: String) -> Bool {
        conn?.peerOutputs[output] != nil
    }

    /// Whether the peer holds a subscription to one of our outputs.
    public func heard(_ output: String) -> Bool {
        conn?.theirs.values.contains { $0.output == output } ?? false
    }

    // -- connecting

    /// The request of a handshake: the address, the subprotocol, and `headers`.
    static func handshake(_ url: URL, headers: [String: String]) -> URLRequest {
        var req = URLRequest(url: url)
        for (name, value) in headers { req.setValue(value, forHTTPHeaderField: name) }
        req.setValue(Link.subprotocol, forHTTPHeaderField: "Sec-WebSocket-Protocol")
        return req
    }

    private func open() {
        guard let url else { return }
        attempts += 1
        let real = (direct ? directSession : session).webSocketTask(with: Link.handshake(url, headers: headers))
        real.maximumMessageSize = Link.maxSize
        let conn = Conn(task: real)
        self.conn = conn
        conn.timeout = Timer.scheduledTimer(withTimeInterval: timing.connectTimeout, repeats: false) { [weak self, weak conn] _ in
            guard let self, let conn else { return }
            self.lost(conn, "no answer")
        }
        real.resume()
        receive(conn)
    }

    public func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask, didOpenWithProtocol protocol: String?) {
        guard let conn, conn.task === webSocketTask else { return }
        conn.heard = Date()
        var message = hello
        message["op"] = "hello"
        message["id"] = id
        message["inputs"] = inputs.map { ["id": $0.0, "types": [$0.1]] }
        message["outputs"] = outputs.map { ["id": $0.0, "types": [$0.1]] }
        write(conn, message)
    }

    public func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask, didCloseWith closeCode: URLSessionWebSocketTask.CloseCode, reason: Data?) {
        guard let conn, conn.task === webSocketTask else { return }
        lost(conn, "closed")
    }

    public func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard let conn, conn.task === task else { return }
        lost(conn, "failed")
    }

    private func receive(_ conn: Conn) {
        conn.task.receive { [weak self, weak conn] result in
            DispatchQueue.main.async {
                guard let self, let conn, conn === self.conn else { return }
                switch result {
                case .failure:
                    self.lost(conn, "failed")
                case .success(let message):
                    conn.heard = Date()
                    conn.pinging = nil
                    switch message {
                    case .string(let text): self.frame(conn, text)
                    case .data: conn.task.cancel(with: CloseCode(rawValue: 4003) ?? .unsupportedData, reason: nil)
                    @unknown default: break
                    }
                    if conn === self.conn { self.receive(conn) }
                }
            }
        }
    }

    private typealias CloseCode = URLSessionWebSocketTask.CloseCode

    private func drop() {
        guard let conn else { return }
        self.conn = nil
        conn.timeout?.invalidate()
        conn.task.cancel(with: .goingAway, reason: nil)
        if online {
            online = false
            onStatus?(false)
        }
    }

    private func lost(_ conn: Conn, _ reason: String) {
        guard conn === self.conn else { return }
        drop()
        later()
    }

    private func later() {
        retry?.invalidate()
        guard url != nil else { return }
        retry = Timer.scheduledTimer(withTimeInterval: delay, repeats: false) { [weak self] _ in self?.open() }
        delay = min(delay * 2, timing.backoffMax)
        onFail?(attempts)
    }

    private var lastTick = Date()

    /// Notice a connection that died without a close: after sleep, or when the network went away.
    private func check() {
        let now = Date()
        let slept = now.timeIntervalSince(lastTick) > 30
        lastTick = now
        if slept { return nudge() }
        guard let conn, online else { return }
        if let pinging = conn.pinging, now >= pinging {
            NSLog("pet: no sign of life from the module; reconnecting")
            lost(conn, "silent")
        } else if conn.pinging == nil && now.timeIntervalSince(conn.heard) >= timing.quiet {
            ping(wait: timing.pingWait)
        }
    }

    private func ping(wait: Double) {
        guard let conn, online else { return }
        let deadline = Date().addingTimeInterval(wait)
        if let pinging = conn.pinging, pinging <= deadline { return }
        conn.pinging = deadline
        conn.task.sendPing { [weak self, weak conn] error in
            DispatchQueue.main.async {
                guard let self, let conn, conn === self.conn else { return }
                if error != nil { return self.lost(conn, "ping failed") }
                conn.heard = Date()
                conn.pinging = nil
            }
        }
    }

    // -- messages

    private func write(_ conn: Conn, _ message: [String: Any]) {
        if let onWrite { return onWrite(message) }
        guard let data = try? JSONSerialization.data(withJSONObject: message), let text = String(data: data, encoding: .utf8) else {
            NSLog("pet: a message could not be written")
            return
        }
        conn.task.send(.string(text)) { error in
            if let error { NSLog("pet: could not send: %@", error.localizedDescription) }
        }
    }

    private func frame(_ conn: Conn, _ text: String) {
        guard let data = text.data(using: .utf8),
              let message = try? JSONSerialization.jsonObject(with: data, options: [.fragmentsAllowed]) as? [String: Any]
        else {
            conn.task.cancel(with: CloseCode(rawValue: 4007) ?? .invalidFramePayloadData, reason: nil)
            return
        }
        handle(conn, message)
    }

    /// Subscribe each of our inputs to the peer's output of the same name, when it offers it and it is not subscribed
    /// already: the eager ones, and the lazy ones asked for.
    private func subscribeOffered(_ conn: Conn) {
        let held = Set(conn.mine.values)
        let lazyNow = lazyOnlyWith.map { conn.peerOutputs[$0] != nil } ?? true
        for (input, type) in inputs {
            guard !held.contains(input), !lazyNow || !lazy.contains(input) || conn.wanted.contains(input),
                  let theirs = conn.peerOutputs[input], MediaType.compatible(theirs, [type]) else { continue }
            conn.subs += 1
            let sub = "s\(conn.subs)"
            conn.mine[sub] = input
            conn.wanted.remove(input)
            write(conn, ["op": "subscribe", "sub": sub, "output": input, "input": input])
        }
    }

    func handle(_ conn: Conn, _ msg: [String: Any]) {
        let op = msg["op"] as? String
        if op == "hello" {
            guard isID(msg["id"]), let peer = msg["id"] as? String, let inputs = readPorts(msg["inputs"]), let outputs = readPorts(msg["outputs"]) else { return }
            conn.peerInputs = inputs
            conn.peerOutputs = outputs
            // end the subscriptions of the peer that its new hello has made invalid
            for (sub, held) in conn.theirs {
                let mine = self.outputs.first { $0.0 == held.output }?.1 ?? ""
                if let theirs = inputs[held.input], MediaType.compatible([mine], theirs) { continue }
                conn.theirs[sub] = nil
                write(conn, ["op": "ended", "sub": sub, "reason": "port removed or incompatible"])
            }
            subscribeOffered(conn)
            peerId = peer
            conn.timeout?.invalidate()
            if !online {
                online = true
                delay = timing.backoffMin
                attempts = 0
                onStatus?(true)
            }
            return
        }
        guard let peerInputs = conn.peerInputs, isID(msg["sub"]), let sub = msg["sub"] as? String else { return }
        switch op {
        case "subscribe":
            if conn.theirs[sub] != nil { return }
            let queue = msg["queue"] ?? 100
            guard let q = queue as? Int, q >= 1, q <= 10000 else { return }
            let refuse = { (reason: String) in self.write(conn, ["op": "ended", "sub": sub, "reason": reason]) }
            guard let output = msg["output"] as? String, let ours = outputs.first(where: { $0.0 == output })?.1 else { return refuse("no such output") }
            guard let input = msg["input"] as? String, let theirs = peerInputs[input] else { return refuse("no such input") }
            guard MediaType.compatible([ours], theirs) else { return refuse("incompatible types") }
            if conn.theirs.values.contains(where: { $0.output == output && $0.input == input }) { return refuse("already subscribed") }
            conn.theirs[sub] = (output, input)
            write(conn, ["op": "subscribed", "sub": sub])
        case "unsubscribe":
            conn.theirs[sub] = nil
        case "ended":
            conn.mine[sub] = nil
        case "signal":
            guard let input = conn.mine[sub], let signal = readSignal(msg["signal"]),
                  let type = inputs.first(where: { $0.0 == input })?.1, MediaType.covers(type, signal.type) else { return }
            onSignal?(input, signal)
        default:
            break
        }
    }
}
