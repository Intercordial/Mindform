// What docs/Mobile.md (第 0 步) adds to PetCore: subscriptions on demand in `Link`, the HTTP of `Glance` (against a
// stubbed URLProtocol, never a live module) and what a face keeps (`Cache`).

import Foundation
import Testing
@testable import PetCore

// ---------------------------------------------------------------------------------------------------- link

/// A Link with a connection that is never opened: what it would write is collected.
func linkForTest(lazy: Set<String>, lazyOnlyWith: String? = "digest") -> (Link, Link.Conn, () -> [[String: Any]]) {
    let link = Link(id: "pet-face", inputs: [("presence", "application/json"), ("digest", "application/json"), ("skin", "application/json"),
                                             ("letters", "application/json"), ("said", "application/json")],
                    outputs: [("text", "text/plain")])
    link.lazy = lazy
    link.lazyOnlyWith = lazyOnlyWith
    var written: [[String: Any]] = []
    link.onWrite = { written.append($0) }
    let conn = Link.Conn(task: URLSession(configuration: .ephemeral).webSocketTask(with: URL(string: "ws://127.0.0.1:9/")!))
    link.conn = conn
    return (link, conn, { written })
}

func hello(_ outputs: [String]) -> [String: Any] {
    ["op": "hello", "id": "pet", "inputs": [["id": "text", "types": ["text/plain"]]],
     "outputs": outputs.map { ["id": $0, "types": ["application/json"]] }]
}

func subscribedTo(_ written: [[String: Any]]) -> [String] {
    written.filter { $0["op"] as? String == "subscribe" }.compactMap { $0["output"] as? String }
}

@Suite struct OnDemand {
    @Test func lazyInputsWaitToBeAskedFor() {
        let (link, conn, written) = linkForTest(lazy: ["skin", "letters"])
        link.handle(conn, hello(["presence", "digest", "skin", "letters", "said"]))
        #expect(Set(subscribedTo(written())) == ["presence", "digest", "said"])
        #expect(link.offers("skin") && !link.subscribed("skin"))
        #expect(link.subscribe("skin"))
        #expect(subscribedTo(written()).last == "skin")
        #expect(link.subscribe("skin")) // already: nothing more is written
        #expect(subscribedTo(written()).filter { $0 == "skin" }.count == 1)
    }

    @Test func aModuleWithoutDigestGetsEverythingAsBefore() {
        let (link, conn, written) = linkForTest(lazy: ["skin", "letters"])
        link.handle(conn, hello(["presence", "skin", "letters"]))
        #expect(Set(subscribedTo(written())) == ["presence", "skin", "letters"])
    }

    @Test func whatIsAskedForBeforeItIsOfferedIsSubscribedWhenItIs() {
        let (link, conn, written) = linkForTest(lazy: ["skin", "letters"])
        link.handle(conn, hello(["presence", "digest", "skin"])) // she is elsewhere: no letters here
        #expect(!link.subscribe("letters"))
        link.handle(conn, hello(["presence", "digest", "skin", "letters", "said"])) // she came
        #expect(link.subscribed("letters"))
        #expect(subscribedTo(written()).filter { $0 == "presence" }.count == 1) // what is held is not asked for again
        #expect(!link.subscribed("skin"))
    }

    @Test func withoutAConnectionNothingIsKept() {
        let (link, _, written) = linkForTest(lazy: ["skin"])
        link.conn = nil
        #expect(!link.subscribe("skin"))
        #expect(!link.subscribe("nope"))
        #expect(written().isEmpty)
    }
}

// --------------------------------------------------------------------------------------------------- glance

/// A URLProtocol that answers from `Stub.answer` and keeps what was asked.
final class Stub: URLProtocol {
    static var answer: (URLRequest) -> (Int, [String: String], Data) = { _ in (500, [:], Data()) }
    static var asked: [(request: URLRequest, body: Data?)] = []

    static func session() -> URLSession {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [Stub.self]
        return URLSession(configuration: config)
    }

    static func json(_ status: Int, _ value: Any, headers: [String: String] = [:]) -> (Int, [String: String], Data) {
        (status, headers.merging(["Content-Type": "application/json"]) { a, _ in a }, try! JSONSerialization.data(withJSONObject: value))
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        var body = request.httpBody
        if body == nil, let stream = request.httpBodyStream {
            stream.open()
            var data = Data()
            var buffer = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable {
                let n = stream.read(&buffer, maxLength: buffer.count)
                if n <= 0 { break }
                data.append(buffer, count: n)
            }
            stream.close()
            body = data
        }
        Stub.asked.append((request, body))
        let (status, headers, data) = Stub.answer(request)
        let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: "HTTP/1.1", headerFields: headers)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: data)
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}

func query(_ req: URLRequest) -> [String: String] {
    let items = URLComponents(url: req.url!, resolvingAgainstBaseURL: false)?.queryItems ?? []
    return Dictionary(items.map { ($0.name, $0.value ?? "") }) { a, _ in a }
}

@Suite(.serialized) struct HTTP {
    let glance = Glance(address: "ws://example-host:8716/?key=nope", key: "s3cret", session: Stub.session())!

    init() { Stub.asked = [] }

    @Test func theAddressBecomesHTTPAndTheKeyAHeader() {
        #expect(glance.base.absoluteString == "http://example-host:8716/")
        let tls = Glance(address: "wss://pet.example.org/aki?key=k1", key: "")!
        #expect(tls.base.absoluteString == "https://pet.example.org/aki/")
        #expect(tls.key == "k1") // taken out of the address when none is given
        #expect(tls.request("glance", timeout: 5).url?.absoluteString == "https://pet.example.org/aki/glance")
        #expect(Glance(address: "ftp://h/", key: "k") == nil)
    }

    @Test func aGlanceWhereSheIs() async throws {
        Stub.answer = { _ in Stub.json(200, [
            "name": "Aki", "here": "phone", "place": "phone", "since": 1764663000, "pocket": 1764664000, "skin": "h1", "etag": "e1",
            "state": ["status": "awake", "name": "Aki"],
            "said": [["text": "二", "time": 20], ["text": "一", "time": 10]],
            "letters": ["unread": 2, "latest": ["id": "l2", "title": "信", "time": 30]],
        ]) }
        let view = try #require(try await glance.glance(place: "phone"))
        #expect(view.isHere && view.status == "awake" && view.name == "Aki")
        #expect(view.pocket == 1764664000 && view.since == 1764663000 && view.skin == "h1" && view.etag == "e1")
        #expect(view.said.map(\.text) == ["一", "二"]) // the oldest first
        #expect(view.unread == 2 && view.latest == LetterHead(id: "l2", title: "信", time: 30))

        let req = try #require(Stub.asked.last?.request)
        #expect(req.httpMethod == "GET" && req.url?.path == "/glance")
        #expect(query(req) == ["place": "phone"]) // no key in the address
        #expect(req.value(forHTTPHeaderField: "Authorization") == "Bearer s3cret")
    }

    @Test func aGlanceFromElsewhereSaysOnlyWhereSheIs() async throws {
        Stub.answer = { _ in Stub.json(200, ["name": "Aki", "here": "mbp", "place": "phone", "since": NSNull(), "skin": "h1", "etag": "e2"]) }
        let view = try #require(try await glance.glance(place: "phone"))
        #expect(!view.isHere && view.here == "mbp" && view.since == nil && view.pocket == nil)
        #expect(view.state == nil && view.said.isEmpty && view.unread == 0 && view.latest == nil)
    }

    @Test func aLongPoll() async throws {
        Stub.answer = { _ in (304, [:], Data()) }
        #expect(try await glance.glance(place: "phone", wait: 90, etag: "e1") == nil) // nothing changed
        let req = try #require(Stub.asked.last?.request)
        #expect(query(req) == ["place": "phone", "wait": "30", "etag": "e1"]) // at most 30
        #expect(req.timeoutInterval > 30)
    }

    @Test func aWrongKeyAndOtherFailures() async throws {
        Stub.answer = { _ in Stub.json(401, ["error": "unauthorized"]) }
        await #expect(throws: GlanceError.unauthorized) { try await glance.glance(place: "phone") }
        Stub.answer = { _ in Stub.json(400, ["error": "no such input"]) }
        await #expect(throws: GlanceError.status(400, "no such input")) { try await glance.act(place: "phone", .call) }
        Stub.answer = { _ in Stub.json(200, ["not": "a glance"]) }
        await #expect(throws: GlanceError.response) { try await glance.glance(place: "phone") }
    }

    @Test func theSkinOnlyWhenItIsNotTheOneKept() async throws {
        let payload: [String: Any] = ["hash": "h2", "manifest": ["format": 1], "files": [:]]
        Stub.answer = { req in
            req.value(forHTTPHeaderField: "If-None-Match") == "\"h2\"" ? (304, ["ETag": "\"h2\""], Data()) : Stub.json(200, payload, headers: ["ETag": "\"h2\""])
        }
        let fresh = try #require(try await glance.skin(hash: "h1"))
        #expect(fresh["hash"] as? String == "h2")
        #expect(try await glance.skin(hash: "h2") == nil)
        #expect(Stub.asked.last?.request.url?.path == "/skin")
        #expect(Stub.asked.last?.request.value(forHTTPHeaderField: "Authorization") == "Bearer s3cret")
    }

    @Test func anAct() async throws {
        Stub.answer = { _ in (204, [:], Data()) }
        let answer = try await glance.act(place: "phone", .sendOff)
        #expect(answer.isEmpty)
        let (req, body) = try #require(Stub.asked.last)
        #expect(req.httpMethod == "POST" && req.url?.path == "/act")
        #expect(req.value(forHTTPHeaderField: "Content-Type") == "application/json")
        let bytes = try #require(body)
        let sent = try #require(try JSONSerialization.jsonObject(with: bytes) as? [String: Any])
        #expect(sent["place"] as? String == "phone" && sent["input"] as? String == "send_off")
        #expect((sent["data"] as? [String: Any])?.isEmpty == true)

        Stub.answer = { _ in Stub.json(200, ["ok": true]) }
        #expect(try await glance.act(place: "phone", .text, "在吗")["ok"] as? Bool == true)
        let textBytes = try #require(Stub.asked.last?.body)
        let text = try JSONSerialization.jsonObject(with: textBytes) as? [String: Any]
        #expect(text?["data"] as? String == "在吗")
    }
}

// ---------------------------------------------------------------------------------------------------- cache

func scratch() -> URL {
    FileManager.default.temporaryDirectory.appendingPathComponent("petcore-\(UUID().uuidString)", isDirectory: true)
}

@Suite struct Keeping {
    @Test func theDigestSaysWhatToFetch() {
        let folder = scratch()
        defer { try? FileManager.default.removeItem(at: folder) }
        let cache = Cache(folder: folder)
        #expect(cache.differs(["skin": "h1", "letters": "L1"]) == (true, true)) // nothing kept
        cache.keepSkin(["hash": "h1", "manifest": [:], "files": [:]])
        let book = Letters()
        _ = book.receive(["letters": [["id": "l1", "title": "信", "body": "b", "time": 1.5, "read": NSNull()]]])
        book.open(book.items[0])
        cache.keep(book, digest: "L1")
        #expect(cache.differs(["skin": "h1", "letters": "L1"]) == (false, false))
        #expect(cache.differs(["skin": "h1", "letters": "L2"]) == (false, true))
        #expect(cache.differs(["skin": "h1", "letters": "L1"], skinHash: "h0") == (true, false)) // what is drawn counts
        #expect(cache.differs(["skin": "h1"]) == (false, true)) // no word of the letters: fetch them

        let again = Cache(folder: folder) // after a restart
        #expect(again.skinHash == "h1" && again.lettersDigest == "L1")
        #expect((again.skin as? [String: Any])?["hash"] as? String == "h1")
        let kept = again.letters()
        #expect(kept.items.map(\.id) == ["l1"] && kept.pending.map(\.id) == ["l1"])
    }

    @Test func whatWasSaidWhileThisFaceWasNotListening() {
        let folder = scratch()
        defer { try? FileManager.default.removeItem(at: folder) }
        let cache = Cache(folder: folder)
        let said = [Said(text: "早", time: 100), Said(text: "好", time: 200), Said(text: "好", time: 210), Said(text: "走吧", time: 300)]
        // heard live: 早, and one of the two 好 (the face's clock 5 s ahead)
        let missed = cache.receive(said: said, heard: [Said(text: "早", time: 105), Said(text: "好", time: 205)])
        #expect(missed == [Said(text: "好", time: 210), Said(text: "走吧", time: 300)])
        #expect(cache.receive(said: said, heard: []).isEmpty) // the same `said` again (a reconnection)
        #expect(Cache(folder: folder).receive(said: said + [Said(text: "嗯", time: 400)], heard: []) == [Said(text: "嗯", time: 400)])
        #expect(Cache(folder: folder).said.count == 5)
        #expect(Said.list(["said": [["text": "a", "time": 2], ["text": 1, "time": 1]]]) == [Said(text: "a", time: 2)])
        #expect(Said.list("nope") == nil)
    }

    @Test func theOutbox() {
        let folder = scratch()
        defer { try? FileManager.default.removeItem(at: folder) }
        let cache = Cache(folder: folder)
        cache.outbox.add("read", "application/json", ["id": "l1"], auto: true)
        let typed = cache.outbox.add("text", "text/plain", "在吗", auto: false)
        cache.outbox.add("read", "application/json", ["id": "l2"], auto: true)
        var sent: [String] = []
        cache.outbox.flush { item in
            sent.append((item.data as? [String: Any])?["id"] as? String ?? "")
            return sent.count < 2 // the second does not go
        }
        #expect(sent == ["l1", "l2"])
        let after = Cache(folder: folder).outbox
        #expect(after.items.count == 2 && after.unsent.map(\.id) == [typed.id]) // l2 waits, and the line typed
        after.remove(typed.id)
        #expect(Cache(folder: folder).outbox.items.map(\.output) == ["read"])
    }

    @Test func theLastPresence() {
        let folder = scratch()
        defer { try? FileManager.default.removeItem(at: folder) }
        Cache(folder: folder).keepPresence(["here": "mbp", "name": "Aki"], at: Date(timeIntervalSince1970: 50))
        let kept = Cache(folder: folder).presence
        #expect(kept?.data["here"] as? String == "mbp" && kept?.at == 50)
    }
}

// ------------------------------------------------------------------------------------ the phone (第 1 阶段)

@Suite struct Phone {
    @Test func theHandshakeCarriesTheKeyInAHeader() {
        let req = Link.handshake(URL(string: "ws://100.1.2.3:8716/")!, headers: ["Authorization": "Bearer s3cret"])
        #expect(req.url?.absoluteString == "ws://100.1.2.3:8716/") // not in the address
        #expect(req.value(forHTTPHeaderField: "Authorization") == "Bearer s3cret")
        #expect(req.value(forHTTPHeaderField: "Sec-WebSocket-Protocol") == "patchbay.v1")
    }

    @Test func anActThatDidNotPassIsNotDelivered() {
        #expect(ActAnswer(["passed": true, "here": "phone"]) == ActAnswer(["passed": true, "here": "phone"]))
        #expect(ActAnswer(["passed": true, "here": "phone"]).passed && ActAnswer(["passed": true]).why == nil)
        let dropped = ActAnswer(["passed": false, "here": "mbp", "why": "a text from phone, where the Mindform is not, is dropped"])
        #expect(!dropped.passed && dropped.here == "mbp" && dropped.why?.hasPrefix("a text") == true)
        #expect(!ActAnswer([:]).passed && ActAnswer([:]).why != nil) // a 2xx that says nothing did not pass
        #expect(!ActAnswer(["passed": "yes"]).passed)
    }

    @Test func aPairingLink() throws {
        let url = URL(string: "mindform-pet://pair?a=ws://100.64.0.1:8716/&a=wss%3A%2F%2Fpet.example.org%2Frem%2F&k=a%2Bb%2Fc%3D&p=phone&n=Aki")!
        let p = try #require(Pairing(url: url))
        #expect(p.addresses == ["ws://100.64.0.1:8716/", "wss://pet.example.org/aki/"])
        #expect(p.key == "a+b/c=" && p.place == "phone" && p.name == "Aki")
        #expect(Pairing(url: try #require(p.url)) == p) // round trip
        #expect(Pairing(url: URL(string: "mindform-pet://pair?a=ws://h:1/&p=phone")!) == nil) // no key
        #expect(Pairing(url: URL(string: "mindform-pet://pair?k=x")!) == nil) // no address
        #expect(Pairing(url: URL(string: "https://pair?a=ws://h:1/&k=x")!) == nil)
        let odd = try #require(Pairing(url: URL(string: "mindform-pet://pair?a=ftp://h/&a=h:8716&k=x&p=no%20place")!))
        #expect(odd.addresses == ["ws://h:8716/"] && odd.place == nil && odd.name == nil)
    }

    @Test func aTailnetAddressIsReachedDirectly() {
        #expect(Address.isTailnet("ws://100.100.1.2:8716/"))
        #expect(Address.isTailnet("ws://example-host.tail0000.ts.net:8716/?key=x"))
        #expect(Address.isTailnet("100.127.0.1:8716"))
        #expect(!Address.isTailnet("ws://100.128.0.1:8716/") && !Address.isTailnet("ws://100.63.0.1/"))
        #expect(!Address.isTailnet("wss://pet.example.org/aki/") && !Address.isTailnet("ws://192.168.1.2:8716/"))
        #expect(!Address.isTailnet("ws://100.64.1.2.example.org/"))
    }

    @Test func theExpiryOfAProvisioningProfile() {
        let plist = """
        <?xml version="1.0" encoding="UTF-8"?>
        <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
        <plist version="1.0"><dict><key>ExpirationDate</key><date>2026-12-10T08:00:00Z</date><key>Name</key><string>x</string></dict></plist>
        """
        var envelope = Data([0x30, 0x82, 0x01, 0x00, 0xFF]) // the CMS around it
        envelope.append(Data(plist.utf8))
        envelope.append(Data([0x00, 0xA0, 0x82]))
        #expect(Provisioning.expires(profile: envelope) == ISO8601DateFormatter().date(from: "2026-12-10T08:00:00Z"))
        #expect(Provisioning.expires(profile: Data("nothing".utf8)) == nil)
        #expect(Provisioning.expires(bundle: Bundle(for: Cache.self)) == nil)
    }
}
