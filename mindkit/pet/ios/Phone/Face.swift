// The phone as a face of the pet module (mindkit/pet/module/README.md, "Toward a face"; docs/Mobile.md), as the Mac
// app's Controller is on the desktop, without the screen: no walking, no peeking, no pictures of the screen.
//
// It says in its hello at which place it is (`phone` unless the owner named another), that it is carried
// (`"x-carried": true`: closed, the place is in his pocket rather than gone) and, when the app is signed with a
// profile that ends, when it stops opening (`x-expires`). It receives `presence`, `digest` and `skin`, and where she is
// here also `state`, `say`, `said`, `express` and `letters`; it sends `text`, `touch`, `read`, `call` and `send_off`.
// `skin` and `letters` are subscribed only when `digest` says they are not the ones kept.
//
// The life of an iOS app (docs/Mobile.md, iOS 的生命周期): in front, one WebSocket; going to the background, it sends
// the reads that wait and closes the connection itself (iOS would suspend it a few seconds later anyway); coming back,
// it draws what it kept at once, asks `GET /glance` (a few hundred bytes: where she is, before the WebSocket is up)
// and connects again. A network that changes (Wi-Fi, cellular, out of the subway) nudges the connection.
//
// Without a connection, `call`, `send_off` and a `text` sent again go as one `POST /act`; its `{"passed": false}` is
// shown as not delivered, though the answer is a 200.
//
// TODO(第 1 阶段, later cuts): background refresh (`BGAppRefreshTask`) and local notifications; 给她看 (`show`); the
// 「隐私」page and its five switches: location (`locate` / `location`), camera (`see` / `sight`), 听 (voice to `text`),
// 说出声 (`say` spoken, with the skin's `voice`), haptics (`tap`). Not subscribed until then: she hears `error`.
// TODO(第 2 阶段): the Watch app and the widgets share `Shared/` and PetCore's `Glance`; settings go to the watch with
// WatchConnectivity. Each device its own key.

import Foundation
import Network
import Observation
import PetCore
import UIKit

@Observable
final class Face {
    let settings = Settings()
    let history = History()
    let stage = Stage()
    let cache: Cache // the skin, the letters, `said`, the last presence, the outbox
    let book: Letters
    @ObservationIgnored var link: Link!
    @ObservationIgnored var caller: Caller!

    // what is known
    private(set) var paired: Bool
    private(set) var online = false
    private(set) var attempts = 0 // connections tried since the last one that worked
    private(set) var state: [String: Any]? // the last `state`
    private(set) var presence: [String: Any]? // the last `presence` (or glance): where she is
    private(set) var presenceAt: Date?
    private(set) var away: Bool
    private(set) var glanced: Date? // since coming to the front, a glance has said where she is
    private(set) var callPhase = Caller.Phase.idle
    private(set) var active = false

    // what is shown
    private(set) var bubble: String?
    /// What she said here while this face was not listening: "你没看的时候她说了".
    var missed: [Said] = []
    private(set) var letters: [Letter] = [] // the oldest first
    private(set) var unreadKeys: Set<String> = []
    private(set) var unsent: [Outbox.Item] = []
    private(set) var notice: String?
    /// A pairing link that came while already paired: it waits for the owner to say yes.
    var pendingPairing: Pairing?
    /// She is elsewhere and the skin has no `away`: nothing of her is drawn.
    private(set) var gone = false

    @ObservationIgnored private var digest: [String: Any]?
    @ObservationIgnored private var asked: Set<String> = [] // letters whose `read` went out on this connection
    @ObservationIgnored private var awaited: (name: String, until: Date)? // an expression that came before its skin
    @ObservationIgnored private var bubbleTimer: Timer?
    @ObservationIgnored private var noticeTimer: Timer?
    @ObservationIgnored private var rotations = 0 // addresses tried in turn since one worked
    @ObservationIgnored private var glancing: Task<Void, Never>?
    private let paths = NWPathMonitor()

    init() {
        let cache = Cache(folder: Files.folder)
        self.cache = cache
        book = cache.letters()
        paired = false
        away = false
        paired = settings.paired
        if let payload = cache.skin, let kept = try? Skin.build(payload) { stage.apply(kept) }
        if let kept = cache.presence {
            presence = kept.data
            presenceAt = Date(timeIntervalSince1970: kept.at)
            away = (kept.data["here"] as? String) != settings.place
        }
        unsent = cache.outbox.unsent
        link = makeLink()
        caller = Caller(send: { [weak self] in self?.sendCall() ?? false },
                        onChange: { [weak self] phase in
                            self?.callPhase = phase
                            self?.refresh()
                        })
        syncLetters()
        paths.pathUpdateHandler = { [weak self] path in
            let cellular = path.usesInterfaceType(.cellular) || path.isExpensive
            let up = path.status == .satisfied
            DispatchQueue.main.async { self?.pathChanged(up: up, cellular: cellular) }
        }
        paths.start(queue: DispatchQueue(label: "pet.paths"))
        refresh()
    }

    private func makeLink() -> Link {
        let link = Link(
            id: "pet-face",
            inputs: [("presence", "application/json"), ("digest", "application/json"), ("skin", "application/json"), ("state", "application/json"),
                     ("say", "text/plain"), ("said", "application/json"), ("express", "text/plain"), ("letters", "application/json")],
            // TODO(能力): ("see", …), ("locate", …), ("tap", …), each only while the owner's switch is on
            outputs: [("text", "text/plain"), ("touch", "application/json"), ("read", "application/json"), ("call", "application/json"),
                      ("send_off", "application/json")]
            // TODO(能力): ("show", …), ("sight", …), ("location", …)
        )
        link.lazy = ["skin", "letters"] // asked for when `digest` says they changed
        link.lazyOnlyWith = "digest"
        link.onStatus = { [weak self] online in self?.status(online) }
        link.onFail = { [weak self] attempts in self?.failed(attempts) }
        link.onSignal = { [weak self] input, signal in self?.signal(input, signal) }
        return link
    }

    // ------------------------------------------------------------------------------------------------ the life

    /// The app came to the front.
    func foreground() {
        active = true
        stage.running = true
        #if DEBUG
        pairFromFile()
        #endif
        refresh()
        guard paired else { return }
        glance()
        connect()
    }

    /// The app went to the background: send what waits, close the connection, draw nothing.
    func background() {
        active = false
        stage.running = false
        glancing?.cancel()
        glanced = nil
        let waiting = !book.pending.isEmpty
        sendReads()
        MainActor.assumeIsolated {
            let app = UIApplication.shared
            let task = BackgroundTask()
            task.id = app.beginBackgroundTask(withName: "pet: close") { task.end() }
            // a moment for the reads to leave before the close
            DispatchQueue.main.asyncAfter(deadline: .now() + (waiting ? 1 : 0)) { [weak self] in
                if self?.active == false { self?.link.connect(nil) }
                task.end()
            }
        }
        // TODO(后台刷新): schedule a BGAppRefreshTask: GET /glance, a local notification for what she said ("Aki：……")
        // and for her coming here ("Aki 来你身边了", on by default)
    }

    func connect() {
        guard paired, active, let address = settings.address, let url = Address.endpoint(url: address, key: "") else { return }
        var hello: [String: Any] = ["x-place": settings.place]
        if settings.carried { hello["x-carried"] = true }
        if let expires = Provisioning.expires() { hello["x-expires"] = Int(expires.timeIntervalSince1970) }
        link.hello = hello
        link.headers = ["Authorization": "Bearer \(settings.key)"] // not in the address: it would reach a proxy's log
        link.direct = Address.isTailnet(address) // no proxy reaches a tailnet
        link.connect(url)
        refresh()
    }

    private func pathChanged(up: Bool, cellular: Bool) {
        link.timing.connectTimeout = cellular ? 20 : 10 // a lossy line takes several round trips to say hello
        if active && up && paired { link.nudge() }
    }

    /// The HTTP side of the module at the address in use; nil when not paired.
    private var http: Glance? {
        guard paired, let address = settings.address else { return nil }
        return Glance(address: address, key: settings.key, session: Address.isTailnet(address) ? Face.direct : .shared)
    }

    /// A session that ignores the system's proxies: for a tailnet, which no proxy can reach.
    static let direct = URLSession(configuration: Address.directConfiguration())

    /// Where she is, at once, before the WebSocket is up: `GET /glance`. Not being here: it does not make the place
    /// come nor bring her.
    func glance() {
        guard let http else { return }
        glancing?.cancel()
        let place = settings.place
        glancing = Task { @MainActor [weak self] in
            do {
                guard let view = try await http.glance(place: place), !Task.isCancelled else { return }
                self?.glanced(view)
            } catch {
                if !Task.isCancelled { NSLog("pet: a glance did not come back: %@", Face.describe(error)) }
            }
        }
    }

    private func glanced(_ view: GlanceView) {
        NSLog("pet: a glance: she is %@", view.here.map { "at \($0)" } ?? "at no place")
        guard active, !online else { return } // the connection knows better
        glanced = Date()
        takePresence(["here": view.here.map { $0 as Any } ?? NSNull(), "name": view.name])
        if view.isHere {
            if let s = view.state { state = s }
            receiveSaid(view.said.map(\.json))
        }
        refresh()
    }

    // --------------------------------------------------------------------------------------------- pairing

    /// A `mindform-pet://pair?…` link. The first pairing is taken at once (he opened it to pair); one that would
    /// replace a pairing waits for him to say yes (`pendingPairing`).
    func open(_ url: URL) {
        guard let p = Pairing(url: url) else { return show("这不是配对的链接") }
        if paired { pendingPairing = p } else { pair(p) }
    }

    #if DEBUG
    /// For the simulator: a pairing link left in the app's Documents/pair-link (`xcrun simctl get_app_container booted
    /// <id> data`) is taken once and deleted, and replaces any pairing. A test then needs neither the system's "open in" prompt, which cannot be
    /// answered from a script, nor the key on a command line. Debug builds only.
    private func pairFromFile() {
        let file = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0].appendingPathComponent("pair-link")
        guard let text = try? String(contentsOf: file, encoding: .utf8) else { return }
        try? FileManager.default.removeItem(at: file)
        guard let url = URL(string: text.trimmingCharacters(in: .whitespacesAndNewlines)), let p = Pairing(url: url) else { return }
        pair(p) // no question: only a developer can put the file there
    }
    #endif

    @discardableResult
    func pair(_ p: Pairing) -> Bool {
        pendingPairing = nil
        link.connect(nil)
        guard settings.pair(p) else {
            show("钥匙串没有收下密钥")
            return false
        }
        paired = true
        rotations = 0
        attempts = 0
        show("已配对 · 位置 \(settings.place)")
        if active {
            glance()
            connect()
        }
        refresh()
        return true
    }

    /// Pair with what was typed; an error to show, or nil.
    func pair(address typed: String, key typedKey: String, place: String) -> String? {
        let (url, keyInAddress) = Address.split(typed)
        guard Address.endpoint(url: url, key: "") != nil else { return "这个地址用不了，应是 ws://主机:端口/" }
        let key = typedKey.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let key = key.isEmpty ? keyInAddress : key, !key.isEmpty else { return "还没有填密钥" }
        let place = place.trimmingCharacters(in: .whitespaces)
        guard place.isEmpty || Address.isPlace(place) else { return "位置名只能用字母、数字和 . _ : -" }
        return pair(Pairing(addresses: [url], key: key, place: place.isEmpty ? Settings.defaultPlace : place, name: nil)) ? nil : "钥匙串没有收下密钥"
    }

    func unpair() {
        link.connect(nil)
        settings.unpair()
        paired = false
        online = false
        state = nil
        refresh()
    }

    /// Name this place anew (empty: `phone`); the face says hello again from there.
    func setPlace(_ name: String) -> String? {
        let name = name.trimmingCharacters(in: .whitespaces)
        guard name.isEmpty || Address.isPlace(name) else { return "位置名只能用字母、数字和 . _ : -" }
        guard name != settings.placeSet else { return nil }
        settings.placeSet = name
        if let here = presence?["here"] as? String { setAway(here != settings.place) }
        connect()
        return nil
    }

    // ------------------------------------------------------------------------------------------- the signals

    private func status(_ on: Bool) {
        online = on
        digest = nil
        asked = []
        if on {
            attempts = 0
            rotations = 0
            settings.worked = true
            sendReads()
        } else {
            state = nil
        }
        refresh()
    }

    /// A connection failed: after two in a row, try the next address (a Tailscale one, a TLS one), a few rounds.
    private func failed(_ n: Int) {
        attempts = n
        let count = settings.addresses.count
        if n == 2 && count > 1 && rotations < count * 2 {
            rotations += 1
            settings.preferred = (settings.preferred + 1) % count
            connect()
        }
        refresh()
    }

    private func signal(_ input: String, _ signal: Signal) {
        let data = signal.data
        switch input {
        case "presence":
            guard let d = data as? [String: Any], d.keys.contains("here") else { return }
            takePresence(d)
        case "state":
            guard let d = data as? [String: Any], d["status"] is String else { return }
            state = d
            refresh()
        case "say":
            guard let words = data as? String, !words.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
            history.add("pet", words, name: name)
            say(words)
            if stage.animator.reaction != "petted" { stage.animator.react("talk", seconds: min(3, 0.8 + Double(words.count) * 0.04)) }
            stage.draw()
        case "express":
            guard let name = (data as? String)?.trimmingCharacters(in: .whitespacesAndNewlines) else { return }
            awaited = nil
            if stage.animator.express(name) { return stage.draw() }
            if stage.skin.hash.isEmpty { awaited = (name, Date().addingTimeInterval(3)) } // before a skin that has it
        case "digest":
            receiveDigest(data)
        case "said":
            receiveSaid(data)
        case "skin":
            receiveSkin(data)
        case "letters":
            receiveLetters(data)
        default:
            break
        }
    }

    private func takePresence(_ d: [String: Any]) {
        presence = d
        presenceAt = Date()
        cache.keepPresence(d)
        setAway((d["here"] as? String) != settings.place)
    }

    /// `{"skin": "<hash>", "letters": "<hash>"}`: ask for the skin and the letters only when they are not the ones kept.
    private func receiveDigest(_ data: Any) {
        guard let d = data as? [String: Any] else { return }
        digest = d
        let differs = cache.differs(d, skinHash: stage.skin.hash)
        if !link.subscribed("skin") {
            if differs.skin {
                NSLog("pet: the skin is not the one kept; fetching it")
                link.subscribe("skin")
            } else {
                NSLog("pet: the skin is the one kept (%@); not fetched again", String(stage.skin.hash.prefix(12)))
            }
        }
        if differs.letters { link.subscribe("letters") }
    }

    private func receiveSkin(_ payload: Any) {
        guard let d = payload as? [String: Any] else { return }
        if let hash = d["hash"] as? String, !hash.isEmpty, hash == stage.skin.hash { return }
        do {
            let next = try Skin.build(payload)
            next.warnings.forEach { NSLog("pet: skin: %@", $0) }
            NSLog("pet: skin received (%@)", String((d["hash"] as? String ?? "").prefix(12)))
            stage.apply(next)
            if let awaited, awaited.until > Date(), stage.animator.express(awaited.name) { self.awaited = nil }
            cache.keepSkin(payload)
            refresh()
        } catch {
            NSLog("pet: skin not used: %@", "\(error)")
        }
    }

    private func receiveLetters(_ data: Any) {
        guard let fresh = book.receive(data) else { return NSLog("pet: not letters") }
        cache.keep(book, digest: digest?["letters"] as? String)
        for letter in fresh where !book.isRead(letter) {
            history.add("pet", letter.title, name: name, letter: letter.id, time: Date(timeIntervalSince1970: letter.time))
        }
        syncLetters()
        sendReads()
    }

    /// `{"said": [{"text", "time"}]}` (or the list of a glance): what she said here lately. Lines this face did not
    /// hear go into the record at their time and under her ("你没看的时候她说了"); the last into the bubble too, if it
    /// would still be there.
    private func receiveSaid(_ data: Any) {
        guard let lines = Said.list(data) else { return }
        let heard = history.items.suffix(Cache.saidKept).filter { $0.who == "pet" && $0.letter == nil }
            .map { Said(text: $0.text, time: $0.time.timeIntervalSince1970) }
        let fresh = cache.receive(said: lines, heard: heard)
        guard !fresh.isEmpty else { return }
        NSLog("pet: %d line(s) said here while this face was not listening", fresh.count)
        for line in fresh { history.add("pet", line.text, name: name, time: Date(timeIntervalSince1970: line.time)) }
        if !away, let last = fresh.last, Date().timeIntervalSince1970 - last.time < readingTime(last.text) {
            say(last.text)
            missed.append(contentsOf: fresh.dropLast())
        } else {
            missed.append(contentsOf: fresh)
        }
    }

    // ---------------------------------------------------------------------------------------------- letters

    func isRead(_ letter: Letter) -> Bool { !unreadKeys.contains(letter.key) }

    /// The owner opened a letter: `read`, now or on the next connection.
    func opened(_ letter: Letter) {
        book.open(letter)
        cache.keepOpened(book)
        syncLetters()
        sendReads()
    }

    /// Tell the module which letters the owner has opened here: once on each connection, until it says it knows.
    private func sendReads() {
        guard online else { return }
        for letter in book.pending where !asked.contains(letter.key) {
            if link.send("read", "application/json", ["id": letter.id]) > 0 { asked.insert(letter.key) }
        }
    }

    private func syncLetters() {
        letters = book.items
        unreadKeys = Set(book.unread.map(\.key))
    }

    // ------------------------------------------------------------------------------------------ what it shows

    /// What she shows: her state, or `offline` while nothing current is known.
    var currentStatus: String {
        online || glanced != nil ? (state?["status"] as? String ?? "offline") : "offline"
    }

    var name: String {
        (state?["name"] as? String).flatMap { $0.isEmpty ? nil : $0 }
            ?? (presence?["name"] as? String).flatMap { $0.isEmpty ? nil : $0 }
            ?? settings.name ?? "Mindform"
    }

    var place: String { settings.place }
    var here: String? { presence?["here"] as? String }
    var unread: Int { unreadKeys.count }

    /// Drawn grey: no connection, and it has failed (not in the first moment after coming to the front).
    var dimmed: Bool { paired && !online && glanced == nil && (attempts >= 1 || !active) }

    var canCall: Bool { away && paired && callPhase == .idle }
    var callLabel: String { caller.label }

    /// The line at the top: how it is connected.
    var connection: String {
        if !paired { return "还没有配对" }
        if online { return "已连接 · 位置 \(place)" }
        if attempts >= 1 || glanced == nil && !active {
            let when = presenceAt.map { "（\(Words.ago($0))）" } ?? ""
            let last: String
            if let here { last = here == place ? "上次她在这里" : "上次她在 \(here) 那边" } else { last = presence == nil ? "" : "上次她哪里都不在" }
            let tries = attempts >= 3 ? "试了 \(attempts) 次" : ""
            return ["连不上", tries, last.isEmpty ? "" : last + when].filter { !$0.isEmpty }.joined(separator: " · ")
        }
        return "正在连接…"
    }

    func refresh() {
        let hasAway = stage.skin.states["away"] != nil
        stage.animator.setStatus(away && hasAway ? "away" : currentStatus)
        gone = away && !hasAway && stage.animator.passing == nil
        stage.draw()
    }

    /// She is at another place (or here again): `leave` (`arrive`) when the skin has it, then `away` (or her state).
    private func setAway(_ on: Bool) {
        if on != away {
            let played = Presence.passage(has: { [stage] in stage.skin.states[$0] != nil }, wasAway: away, isAway: on)
            away = on
            if on {
                hideBubble()
                stage.animator.express("none")
                stage.animator.stopReaction("petted")
                stage.animator.stopReaction("talk")
            } else {
                caller.arrived()
            }
            if let played { stage.animator.pass(played) { [weak self] in self?.refresh() } }
        }
        refresh()
    }

    private func say(_ words: String) {
        bubble = words
        bubbleTimer?.invalidate()
        bubbleTimer = Timer.scheduledTimer(withTimeInterval: readingTime(words), repeats: false) { [weak self] _ in self?.hideBubble() }
    }

    private func hideBubble() {
        bubbleTimer?.invalidate()
        bubbleTimer = nil
        bubble = nil
    }

    func show(_ text: String) {
        notice = text
        noticeTimer?.invalidate()
        noticeTimer = Timer.scheduledTimer(withTimeInterval: 4, repeats: false) { [weak self] _ in self?.notice = nil }
    }

    // ------------------------------------------------------------------------------------- what the owner does

    /// A finger came down on her: she reacts at once, without asking anyone.
    func pressed() {
        guard !away else { return }
        stage.animator.react("petted")
        stage.draw()
    }

    /// The finger lifted: one `touch` with how long it lasted. Without a connection it is gone (not kept).
    func released(seconds: Double) {
        stage.animator.stopReaction("petted")
        guard !away else { return stage.draw() }
        stage.animator.react("petted", seconds: 0.9)
        stage.draw()
        if online && currentStatus != "offline" {
            link.send("touch", "application/json", ["kind": "pet", "seconds": (seconds * 100).rounded() / 100])
        }
        // TODO(第 1 阶段): stroking across the head (the skin's `touch` area), as the page and the Mac do
    }

    /// Whether a point of the figure (points from its top left, drawn at `pixel`) is on her.
    func onHer(_ point: CGPoint, pixel: CGFloat) -> Bool {
        !away && stage.opaque(x: Int(point.x / pixel), y: Int(point.y / pixel))
    }

    /// What the owner typed. Over the connection when there is one; else as one `POST /act`. A line that does not
    /// reach her stays below the field, marked 没送到, until he sends it again: never by itself (hours later it would be
    /// taken for a line of now).
    func send(text: String, again item: Outbox.Item? = nil) {
        let words = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !words.isEmpty else { return }
        if let item {
            cache.outbox.remove(item.id)
            unsent = cache.outbox.unsent
        }
        if online {
            if currentStatus == "offline" { return keepUnsent(words, "她现在不在线") }
            if link.send("text", "text/plain", words) > 0 { return history.add("me", words) }
        }
        Task { @MainActor [weak self] in
            guard let self else { return }
            let answer = await self.act(.text, words)
            if answer.passed { self.history.add("me", words) } else { self.keepUnsent(words, Face.why(answer)) }
        }
    }

    private func keepUnsent(_ words: String, _ why: String) {
        cache.outbox.add("text", "text/plain", words, auto: false)
        unsent = cache.outbox.unsent
        show("没送到：\(why)")
    }

    func discard(_ item: Outbox.Item) {
        cache.outbox.remove(item.id)
        unsent = cache.outbox.unsent
    }

    func call() { caller.call() }

    /// 呼唤: over the connection, or as one `POST /act` (then the call is answered or not by what it says).
    private func sendCall() -> Bool {
        guard away, paired else { return false }
        if online { return link.send("call", "application/json", [String: Any]()) > 0 }
        Task { @MainActor [weak self] in
            guard let self else { return }
            let answer = await self.act(.call)
            if !answer.passed {
                self.caller.arrived() // nothing to wait for
                self.show("呼唤没送到：\(Face.why(answer))")
            }
        }
        return true
    }

    /// 送走 (the second step: the view asks first).
    func sendOff() {
        guard !away, paired else { return }
        if online && link.send("send_off", "application/json", [String: Any]()) > 0 { return }
        Task { @MainActor [weak self] in
            guard let self else { return }
            let answer = await self.act(.sendOff)
            if !answer.passed { self.show("送走没送到：\(Face.why(answer))") }
        }
    }

    /// One input as `POST /act`: delivered only when the module says `"passed": true`.
    private func act(_ input: Glance.Input, _ data: Any = [String: Any]()) async -> ActAnswer {
        guard let http else { return ActAnswer(["passed": false, "why": "还没有配对"]) }
        do {
            let answer = try await http.deliver(place: settings.place, input, data)
            if !answer.passed { NSLog("pet: %@ did not pass: %@", input.rawValue, answer.why ?? "") }
            return answer
        } catch {
            return ActAnswer(["passed": false, "why": Face.describe(error)])
        }
    }

    static func why(_ answer: ActAnswer) -> String {
        guard let why = answer.why else { return "没有到她那里" }
        if why.contains("is dropped") || why.contains("where the Mindform is not") { return "她不在这里" }
        if why.contains("not connected") { return "她现在不在线" }
        if why.contains("again within") { return "刚呼唤过" }
        return why
    }

    /// An error for the screen and the log: never an address with a key (there is none in ours) nor the key.
    static func describe(_ error: Error) -> String {
        switch error {
        case GlanceError.unauthorized: return "密钥不对"
        case GlanceError.status(let code, let text): return "模块回答 \(code)\(text.map { "：\($0)" } ?? "")"
        case GlanceError.response, GlanceError.address: return "模块的回答看不懂"
        case let e as URLError:
            switch e.code {
            case .notConnectedToInternet: return "没有网络"
            case .timedOut: return "超时"
            case .cannotConnectToHost, .cannotFindHost: return "连不上主机"
            default: return "网络错误 \(e.code.rawValue)"
            }
        default: return "出错了"
        }
    }
}

/// A few seconds the system gives an app going to the background.
final class BackgroundTask {
    var id = UIBackgroundTaskIdentifier.invalid

    func end() {
        guard id != .invalid else { return }
        let id = self.id
        self.id = .invalid
        MainActor.assumeIsolated { UIApplication.shared.endBackgroundTask(id) }
    }
}
