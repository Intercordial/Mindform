// The pet module over plain HTTP, for what cannot keep a WebSocket (the Watch, widgets, background refresh,
// shortcuts): docs/Mobile.md, 「HTTP：不连 WebSocket 时」. Three requests on `face_listen`, each with the key in an
// `Authorization: Bearer` header, never in the address (it would land in a reverse proxy's access log):
//
//   let g = Glance(address: "wss://pet.example/", key: key)!
//   let view = try await g.glance(place: "phone")                       // where she is, and more where she is here
//   let next = try await g.glance(place: "phone", wait: 25, etag: view?.etag) // long poll: when something changed
//   let skin = try await g.skin(hash: cached)                            // nil: the one kept is the module's
//   try await g.act(place: "phone", .call)                               // a face for one input: 呼唤
//
// A glance is not being there: it does not make a place, nor bring the Mindform anywhere. An act is: the module takes
// it as a carried face of that place that connects, sends the one input and leaves.

import Foundation

public enum GlanceError: Error, Equatable {
    /// The address is not one this can make an HTTP address of.
    case address
    /// 401: the key is wrong.
    case unauthorized
    /// Any other status but 200 (and 304 where it means "not changed"), with the module's `error` when it gave one.
    case status(Int, String?)
    /// An answer that is not what was asked for.
    case response
}

/// The newest letter, as a glance tells of it: no body.
public struct LetterHead: Equatable {
    public let id: String
    public let title: String
    public let time: Double?
}

/// What `GET /glance` answers.
///
///     {"name", "here", "place", "since", "pocket"?, "skin", "etag",
///      "state"?, "said"?, "letters"?: {"unread", "latest": {"id", "title", "time"} | null}}
///
/// `state`, `said` (the newest five) and `letters` only when `here` is `place`: elsewhere a glance, like a face, learns
/// only where she is.
public struct GlanceView {
    public let name: String
    public let here: String?
    public let place: String
    /// The place's `since` (as in `places`): since when it has been there; nil when it is not there.
    public let since: Double?
    /// Since when the place has been carried (揣着), when it is.
    public let pocket: Double?
    /// The hash of the skin: fetch it with `skin(hash:)` when it is not the one kept.
    public let skin: String?
    public let etag: String
    public let state: [String: Any]?
    public let said: [Said]
    public let unread: Int
    public let latest: LetterHead?
    /// All of it, as it came.
    public let raw: [String: Any]

    /// She is at the place glanced from.
    public var isHere: Bool { here != nil && here == place }
    public var status: String? { state?["status"] as? String }

    public init?(_ any: Any) {
        guard let d = any as? [String: Any], let place = d["place"] as? String, let etag = d["etag"] as? String else { return nil }
        raw = d
        self.place = place
        self.etag = etag
        name = d["name"] as? String ?? ""
        here = d["here"] as? String
        since = (d["since"] as? NSNumber)?.doubleValue
        pocket = (d["pocket"] as? NSNumber)?.doubleValue
        skin = d["skin"] as? String
        state = d["state"] as? [String: Any]
        said = Said.list(d["said"]) ?? []
        let letters = d["letters"] as? [String: Any]
        unread = (letters?["unread"] as? NSNumber)?.intValue ?? 0
        if let l = letters?["latest"] as? [String: Any], let title = l["title"] as? String {
            latest = LetterHead(id: l["id"] as? String ?? "", title: title, time: (l["time"] as? NSNumber)?.doubleValue)
        } else {
            latest = nil
        }
    }
}

/// What `POST /act` answered: `{"passed", "here", "why"?}`. A 2xx without `"passed": true` did not reach her: the
/// module took the request and dropped the input (a `text` from where she is not, a call again within 10 seconds,
/// her node not connected), and a face shows it as not delivered.
public struct ActAnswer: Equatable {
    public let passed: Bool
    public let here: String?
    public let why: String?

    public init(_ answer: [String: Any]) {
        passed = answer["passed"] as? Bool == true
        here = answer["here"] as? String
        why = answer["why"] as? String ?? (passed ? nil : "the module did not say it passed")
    }
}

public final class Glance {
    /// The longest a long poll may wait, in seconds (the module's limit).
    public static let longestWait = 30
    /// How long a request may take beyond its wait, on a slow line.
    public static let slack = 20.0

    /// The module's HTTP address (`http(s)://host:port/…/`), without the key.
    public let base: URL
    let key: String
    let session: URLSession

    /// The pet's address as a face has it (`ws://`, `wss://`, `http://`, `https://`; a `?key=` in it is taken out and
    /// used when `key` is empty); nil when it does not make an address.
    public init?(address: String, key: String, session: URLSession = .shared) {
        let (url, inAddress) = Address.split(address)
        guard var parts = URLComponents(string: url), let scheme = parts.scheme?.lowercased(), let host = parts.host, !host.isEmpty else { return nil }
        switch scheme {
        case "ws", "http": parts.scheme = "http"
        case "wss", "https": parts.scheme = "https"
        default: return nil
        }
        parts.query = nil
        parts.fragment = nil
        if !parts.path.hasSuffix("/") { parts.path += "/" }
        guard let base = parts.url else { return nil }
        self.base = base
        self.key = key.isEmpty ? inAddress ?? "" : key
        self.session = session
    }

    // -- the three requests

    /// `GET /glance?place=…`: where she is. With `wait` (seconds, at most 30), a long poll: the module answers when
    /// something has changed since `etag`, or when `wait` is up. Nil when the module answers 304 (nothing changed);
    /// a module that answers 200 with the same `etag` says the same.
    public func glance(place: String, wait: Int? = nil, etag: String? = nil) async throws -> GlanceView? {
        var query = [URLQueryItem(name: "place", value: place)]
        var timeout = Glance.slack + 10
        if let wait, wait > 0 {
            let wait = min(wait, Glance.longestWait)
            query.append(URLQueryItem(name: "wait", value: String(wait)))
            timeout = Double(wait) + Glance.slack
        }
        if let etag { query.append(URLQueryItem(name: "etag", value: etag)) }
        let (status, body) = try await send(request("glance", query: query, timeout: timeout))
        if status == 304 { return nil }
        guard let view = GlanceView(body as Any) else { throw GlanceError.response }
        return view
    }

    /// `GET /skin`: the skin as the `skin` signal has it (`{"hash", "manifest", "files"}`); nil when `hash` is the
    /// module's (304, `If-None-Match`).
    public func skin(hash: String? = nil) async throws -> [String: Any]? {
        var req = request("skin", timeout: 120) // ~170 KB at 12 KB/s
        if let hash, !hash.isEmpty { req.setValue("\"\(hash)\"", forHTTPHeaderField: "If-None-Match") }
        let (status, body) = try await send(req)
        if status == 304 { return nil }
        guard let payload = body as? [String: Any], payload["manifest"] is [String: Any] else { throw GlanceError.response }
        return payload
    }

    /// What `POST /act` can send: the inputs of a face.
    public enum Input: String {
        case text, touch, call, read, show
        case sendOff = "send_off"
    }

    /// `POST /act` `{"place", "input", "data"}`: a face of `place` for one input. `data` as the input takes it (a
    /// string for `text`, `{}` for `call` and `send_off`, `{"id"}` for `read`, …). Answers what the module answered
    /// (`{}` when it said nothing).
    @discardableResult
    public func act(place: String, _ input: Input, _ data: Any = [String: Any]()) async throws -> [String: Any] {
        var req = request("act", timeout: input == .show ? 120 : Glance.slack + 10)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let message: [String: Any] = ["place": place, "input": input.rawValue, "data": data]
        guard JSONSerialization.isValidJSONObject(message) else { throw GlanceError.response }
        req.httpBody = try JSONSerialization.data(withJSONObject: message)
        let (_, body) = try await send(req)
        return body as? [String: Any] ?? [:]
    }

    /// `act`, read: whether the input reached her.
    public func deliver(place: String, _ input: Input, _ data: Any = [String: Any]()) async throws -> ActAnswer {
        ActAnswer(try await act(place: place, input, data))
    }

    // -- underneath

    func request(_ path: String, query: [URLQueryItem] = [], timeout: Double) -> URLRequest {
        var parts = URLComponents(url: base.appendingPathComponent(path), resolvingAgainstBaseURL: false)!
        if !query.isEmpty { parts.queryItems = query }
        var req = URLRequest(url: parts.url!, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
        if !key.isEmpty { req.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization") }
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        return req
    }

    /// The status and the JSON of the answer (nil without a body); throws for 401 and any status but 200 and 304.
    func send(_ req: URLRequest) async throws -> (Int, Any?) {
        let (data, response) = try await session.data(for: req)
        guard let http = response as? HTTPURLResponse else { throw GlanceError.response }
        let body = data.isEmpty ? nil : try? JSONSerialization.jsonObject(with: data, options: [.fragmentsAllowed])
        switch http.statusCode {
        case 200..<300, 304: return (http.statusCode, body)
        case 401: throw GlanceError.unauthorized
        default: throw GlanceError.status(http.statusCode, (body as? [String: Any])?["error"] as? String)
        }
    }
}
