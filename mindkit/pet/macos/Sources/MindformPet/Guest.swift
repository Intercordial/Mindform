// A guest: one connection of the app, one Mindform on this desktop, and her own windows (the pet, the bubble, the
// line to type in, the letters, the record, the settings). Each is a face of the pet module
// (mindkit/pet/module/README.md in the Mindform repository), as `web/main.js` is in a browser. It says in its hello at which place it is; it receives `presence`, `digest` and `skin`, and where the
// Mindform is here also `state`, `say`, `said`, `express`, `letters`, `move`, `look` and `see`; it sends `text`,
// `touch`, `read`, `call`, `send_off`, `where` and `sight`.
//
// `skin` and `letters` are subscribed only when `digest` says they differ from what is kept (docs/Mobile.md): a
// reconnection does not bring the whole skin again. A module that has no `digest` gets them subscribed as before.
// `said` fills in the record with what the Mindform said here while this face was not listening.
//
// Where the Mindform is at another place, the skin's `away` is drawn (its empty chair) with a note that says where
// it is and calls it (呼唤); it plays `leave` as it goes and `arrive` as it comes. A skin without them: nothing is
// drawn, the window lets every click through, and the menu-bar item says where it is and can call it.
//
// Tucked in at an edge of the screen (peek): the pet lives at an edge (`peekEdge`, kept in the settings), set down
// against it by the owner or sent there by `move` {"peek"}. Tucked in, only the skin's `peek` shows, flush with the
// edge. It hides there only while the Mindform rests (idle, dreaming, offline): when it works (awake, birth) or
// speaks (the bubble), and when the pointer comes near, it pops out (`pop`) to where it stands out there, and is the
// pet as usual; a few seconds after all of that is over it tucks itself in again (`pop` backwards). Carried away, or
// any other `move`, it lives at no edge.
//
// What concerns the desktop goes through the controller (`desk`): what the owner types goes to every guest here,
// what she says is passed to the others (`heard`), and she is told who else is on the desktop (`company`).

import AppKit
import PetCore

let STATUS = ["idle": "空闲", "awake": "醒着", "dreaming": "在做梦", "birth": "正在诞生", "offline": "离线", "unwell": "想不了事情"]
// why it cannot think, while it is `unwell` (its turns keep failing): the kernel's `trouble.kind`
let TROUBLE = ["auth": "登录不了", "limit": "用量到了上限", "network": "连不上网络", "other": "出了错"]

final class Guest: NSObject, PetViewDelegate {
    let id: String
    weak var desk: Controller?
    let settings: Settings
    let history: History
    let cache: Cache // the skin, the letters, `said`, kept in her folder
    let book: Letters
    var link: Link!
    var skin = Skin.placeholder()
    var animator: Animator
    var state: [String: Any]? // the last `state` on this connection
    var presence: [String: Any]? // the last `presence`: where the Mindform is
    var digest: [String: Any]? // the last `digest` on this connection
    var away: Bool
    let panel = PetPanel()
    var view: PetView!
    let bubble = Bubble()
    let ask = Ask()
    var letters: LettersWindow!
    var historyWindow: HistoryWindow!
    var settingsWindow: SettingsWindow!
    var caller: Caller!
    let hostname = ProcessInfo.processInfo.hostName
    var frameTimer: Timer?
    var hoverOut: Timer?
    var whereTimer: Timer?
    var asked: Set<String> = [] // letters whose `read` went out on this connection
    var awaited: (name: String, until: Date)? // an expression that came before a skin that has it
    var looking = 0 // pictures being taken
    var walking: (from: CGRect, to: CGRect, start: Date, time: Double, left: Bool, timer: Timer, then: () -> Void)?
    enum Tuck: String { case out, tucking, tucked, popping }
    var tuck = Tuck.out
    var peekEdge: Edge? // the edge it lives at, tucked in while the Mindform rests and the pointer is not near
    var tuckedAt: (edge: Edge, out: CGRect)? // the edge it is tucked in at (or going in, or coming out), and where it is out there
    var slide: (from: CGRect, to: CGRect, start: Date, time: Double, timer: Timer, done: () -> Void)?
    var tuckTimer: Timer?
    var popArmed = true // the pointer has been away since it tucked in: coming near pops it out
    static let tuckAfter = 3.0 // seconds after the pointer has gone (and the Mindform rests), it tucks itself in again
    var gone = false
    var company: [String: Any]? // the last `company` sent on this connection
    var events: [String] = [] // for development (PET_DEBUG): what the owner did, the newest last

    func note(_ event: String) {
        events.append("\(Int(Date().timeIntervalSince1970) % 100000) \(event)")
        events = Array(events.suffix(30))
    }

    var place: String { Address.place(set: settings.place, hostname: hostname) }

    init(id: String, desk: Controller) {
        self.id = id
        self.desk = desk
        settings = Settings(id: id)
        let folder = Files.folder(id)
        history = History(folder: folder)
        let cache = Cache(folder: folder)
        self.cache = cache
        book = cache.letters()
        away = settings.away
        animator = Animator(skin: skin)
        super.init()
    }

    // ------------------------------------------------------------------------------------------------- starting

    /// Her windows, and her connection (her settings open while she has no address).
    func start() {
        caller = Caller(send: { [weak self] in
            guard let self, self.away, self.link.online else { return false }
            return self.link.send("call", "application/json", [String: Any]()) > 0
        }, onChange: { [weak self] _ in self?.refresh() })

        let envelope = RoundButton(symbol: "envelope.fill", tip: "信", size: 26) { [weak self] in self?.openLetters() }
        view = PetView(envelope: envelope)
        view.delegate = self
        panel.contentView = view
        view.noteCall.target = self
        view.noteCall.action = #selector(callHere)
        view.buttons = [
            "say": RoundButton(symbol: "text.bubble.fill", tip: "说话") { [weak self] in self?.talk() },
            "letters": RoundButton(symbol: "envelope", tip: "信") { [weak self] in self?.openLetters() },
            "history": RoundButton(symbol: "clock.arrow.circlepath", tip: "记录") { [weak self] in self?.openHistory() },
            "call": RoundButton(symbol: "hand.wave.fill", tip: "呼唤") { [weak self] in self?.caller.call() },
            "sendOff": RoundButton(symbol: "door.left.hand.open", tip: "送走") { [weak self] in self?.sendOff() },
            "settings": RoundButton(symbol: "gearshape.fill", tip: "设置") { [weak self] in self?.openSettings() },
        ]

        letters = LettersWindow(book: book)
        letters.name = { [weak self] in self?.mindName ?? "Mindform" }
        letters.onOpen = { [weak self] letter in self?.opened(letter) }
        historyWindow = HistoryWindow(history: history)
        historyWindow.name = { [weak self] in self?.mindName ?? "Mindform" }
        settingsWindow = SettingsWindow(settings: settings)
        settingsWindow.describe = { [weak self] in self?.describe() ?? "" }
        settingsWindow.defaultPlace = { [weak self] in Address.defaultPlace(self?.hostname) ?? "mac" }
        settingsWindow.onSave = { [weak self] in self?.saved() }

        bubble.anchor = { [weak self] in self?.anchorOnScreen() }
        bubble.above = { [weak self] in (self?.ask.isOpen ?? false) ? 40 : 0 }
        bubble.onHidden = { [weak self] in self?.followEngagement() }
        ask.anchor = { [weak self] in self?.anchorOnScreen() }
        ask.send = { [weak self] words in self?.typed(words) }
        ask.onClose = { [weak self] in self?.bubble.place() }

        if let payload = cache.skin, let cached = try? Skin.build(payload) { skin = cached }
        apply(skin)
        putDown()
        panel.addChildWindow(bubble.window, ordered: .above)
        panel.addChildWindow(ask.window, ordered: .above)
        bubble.window.orderOut(nil)
        ask.window.orderOut(nil)
        panel.orderFrontRegardless()

        link = Link(
            id: "pet-face",
            inputs: [("presence", "application/json"), ("digest", "application/json"), ("skin", "application/json"), ("state", "application/json"),
                     ("say", "text/plain"), ("said", "application/json"), ("express", "text/plain"), ("letters", "application/json"),
                     ("move", "application/json"), ("look", "application/json"), ("see", "application/json")],
            outputs: [("text", "text/plain"), ("touch", "application/json"), ("read", "application/json"), ("call", "application/json"),
                      ("send_off", "application/json"), ("where", "application/json"), ("sight", "application/json"),
                      ("heard", "application/json"), ("company", "application/json")]
        )
        link.lazy = ["skin", "letters"] // asked for when `digest` says they changed
        link.lazyOnlyWith = "digest"
        link.onStatus = { [weak self] online in self?.status(online) }
        link.onFail = { [weak self] attempts in
            guard let self else { return }
            self.refresh()
            // three failures in a row with an address that has never worked: most likely the address or the key
            if attempts == 3 && !self.settings.worked && !self.settingsWindow.isOpen { self.openSettings() }
        }
        link.onSignal = { [weak self] input, signal in self?.signal(input, signal) }

        refresh()
        if settings.endpoint != nil { connect() } else { openSettings() }
    }

    /// The screens changed: on the screen still, and tell where.
    func screensChanged() {
        keepOnScreen()
        tellWhere("screens", after: 1)
    }

    /// 请她离开: disconnect, and put her windows away for good. (Her settings and folder are the controller's to forget.)
    func leave() {
        link.onStatus = nil
        link.onFail = nil
        link.onSignal = nil
        link.connect(nil)
        caller.arrived()
        stopWalking()
        stopSlide()
        for timer in [frameTimer, hoverOut, whereTimer, tuckTimer] { timer?.invalidate() }
        letters.close()
        historyWindow.window.orderOut(nil)
        settingsWindow.close()
        ask.close()
        bubble.hide()
        panel.removeChildWindow(bubble.window)
        panel.removeChildWindow(ask.window)
        bubble.window.orderOut(nil)
        ask.window.orderOut(nil)
        panel.orderOut(nil)
    }

    /// The windows of hers, for a picture of the screen without them.
    var windowNumbers: [Int] {
        [panel, bubble.window, ask.window, letters.window, historyWindow.window, settingsWindow.window].map(\.windowNumber).filter { $0 > 0 }
    }

    /// With several guests, the windows say whose they are.
    func titled(_ base: String) -> String {
        (desk?.guests.count ?? 1) > 1 ? "\(base) · \(speakerName)" : base
    }

    func openLetters() {
        letters.window.title = titled("信件")
        letters.open()
    }

    func openHistory() {
        historyWindow.window.title = titled("对话记录")
        historyWindow.open()
    }

    func openSettings() {
        settingsWindow.window.title = titled("Mindform Pet 设置")
        settingsWindow.open()
    }

    /// For development: draw a window into a PNG without showing it (/tmp/pet-snap-<name>.png), when the file
    /// /tmp/pet-debug-do names it: settings, letters, history, ask.
    func snap() {
        let request = "/tmp/pet-debug-do"
        guard let what = try? String(contentsOfFile: request, encoding: .utf8) else { return }
        try? FileManager.default.removeItem(atPath: request)
        for name in what.split(whereSeparator: \.isWhitespace).map(String.init) {
            var target: NSView?
            switch name {
            case "settings": settingsWindow.load(); target = settingsWindow.window.contentView
            case "letters": letters.refresh(); if let l = book.items.last { letters.read(l) }; target = letters.window.contentView
            case "history": historyWindow.refresh(); target = historyWindow.window.contentView
            case "ask": ask.place(); target = ask.window.contentView
            case "bubble": target = bubble.window.contentView
            default: continue
            }
            guard let view = target else { continue }
            view.layoutSubtreeIfNeeded()
            guard let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { continue }
            view.cacheDisplay(in: view.bounds, to: rep)
            try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: "/tmp/pet-snap-\(name).png"))
        }
    }

    /// For development: what the pet is doing, written to a file every second (PET_DEBUG=<path>). Never the key.
    func dump() -> [String: Any] {
        let r = { (r: CGRect) in [r.minX, r.minY, r.width, r.height].map { Double($0) } }
        let (shown, _, _) = animator.current()
        return [
            "id": id, "name": speakerName, "company": company ?? [:],
            "online": link.online, "place": place, "away": away, "gone": gone, "status": currentStatus(),
            "presence": presence ?? [:], "skin": ["name": skin.name, "hash": String(skin.hash.prefix(12)), "cell": [skin.cell.w, skin.cell.h], "states": Array(skin.states.keys).sorted()],
            "shown": ["layer": shown.layer, "name": shown.name, "frame": shown.frame], "panel": r(panel.frame), "view": r(view.frame),
            "pet": r(view.petRect), "sprite": [Double(view.sprite.position.x), Double(view.sprite.position.y), Double(view.sprite.bounds.width), Double(view.sprite.bounds.height)],
            "alpha": Double(view.alphaValue), "ignoresMouse": panel.ignoresMouseEvents, "hovering": view.hovering,
            "buttons": view.order.map { id in [id, view.buttons[id]!.isHidden ? "hidden" : "shown", Double(view.buttons[id]!.alphaValue)] as [Any] },
            "envelope": !view.envelope.isHidden, "note": view.note.isHidden ? "" : view.noteLabel.stringValue, "eye": Double(view.eye.alphaValue),
            "bubble": bubble.visible, "ask": ask.isOpen, "walking": walking != nil, "unread": book.unread.count, "letters": book.items.count,
            "caller": caller.phase.rawValue, "events": events, "tuck": tuck.rawValue, "peek": peekEdge?.rawValue ?? "",
            "tuckShown": view.shown.map(r) ?? [], "clip": view.clip.map(r) ?? [], "popArmed": popArmed,
            "solidAtHead": view.solid(at: NSPoint(x: view.petRect.midX, y: view.petRect.maxY - 70), wholePet: false),
            "solidAtCorner": view.solid(at: NSPoint(x: view.petRect.minX + 3, y: view.petRect.maxY - 3), wholePet: false), "mouse": [Double(NSEvent.mouseLocation.x), Double(NSEvent.mouseLocation.y)],
        ]
    }

    func connect() {
        state = nil
        link.hello = ["x-place": place]
        link.direct = Address.isTailnet(settings.url) // no proxy of the system reaches a tailnet (as on the iPhone)
        link.connect(settings.endpoint)
        refresh()
    }

    func saved() {
        let endpoint = settings.endpoint
        apply(skin)
        if endpoint != nil { connect() }
        refresh()
    }

    // ------------------------------------------------------------------------------------------------ the signals

    func status(_ online: Bool) {
        state = nil
        digest = nil
        asked = []
        company = nil
        desk?.companyChanged()
        if online {
            settings.worked = true
            sendReads()
            if !away { tellWhere("connect", after: 1.5) }
        }
        refresh()
    }

    func signal(_ input: String, _ signal: Signal) {
        let data = signal.data
        switch input {
        case "presence":
            guard let d = data as? [String: Any], d.keys.contains("here") else { return }
            presence = d
            setAway((d["here"] as? String) != place)
            desk?.companyChanged()
        case "state":
            guard let d = data as? [String: Any], d["status"] is String else { return }
            let named = state?["name"] as? String
            state = d
            refresh()
            if d["name"] as? String != named { desk?.companyChanged() }
        case "say":
            guard let words = data as? String, !words.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
            history.add("pet", words, name: state?["name"] as? String)
            bubble.say(words)
            if animator.reaction != "petted" { animator.react("talk", seconds: min(3, 0.8 + Double(words.count) * 0.04)) }
            draw()
            followEngagement()
            if !away { desk?.said(words, by: self) } // to the others here, as `heard`
        case "express":
            guard let name = (data as? String)?.trimmingCharacters(in: .whitespacesAndNewlines) else { return }
            awaited = nil
            if animator.express(name) { return draw() }
            if skin.hash.isEmpty { awaited = (name, Date().addingTimeInterval(3)) } // come to a new place before its skin
        case "digest":
            receiveDigest(data)
        case "said":
            receiveSaid(data)
        case "skin":
            receiveSkin(data)
        case "letters":
            receiveLetters(data)
        case "move":
            guard !away, let request = data as? [String: Any] else { return }
            move(request)
        case "look", "see":
            guard let id = (data as? [String: Any])?["id"] as? String else { return }
            picture(input, id: id)
        default:
            break
        }
    }

    /// `{"skin": "<hash>", "letters": "<hash>"}`: ask for the skin and the letters only when they are not the ones kept.
    func receiveDigest(_ data: Any) {
        guard let d = data as? [String: Any] else { return }
        digest = d
        let differs = cache.differs(d, skinHash: skin.hash)
        if !link.subscribed("skin") {
            if differs.skin {
                NSLog("pet: the skin is not the one kept; fetching it")
                link.subscribe("skin")
            } else {
                NSLog("pet: the skin is the one kept (%@); not fetched again", String(skin.hash.prefix(12)))
            }
        }
        if differs.letters { link.subscribe("letters") }
    }

    func receiveSkin(_ payload: Any) {
        guard let d = payload as? [String: Any] else { return }
        if let hash = d["hash"] as? String, !hash.isEmpty, hash == skin.hash { return }
        do {
            let next = try Skin.build(payload)
            next.warnings.forEach { NSLog("pet: skin: %@", $0) }
            NSLog("pet: skin received (%@)", String((d["hash"] as? String ?? "").prefix(12)))
            apply(next)
            cache.keepSkin(payload)
        } catch {
            NSLog("pet: skin not used: %@", "\(error)")
        }
    }

    func apply(_ next: Skin) {
        skin = next
        animator.setSkin(next)
        if let awaited, awaited.until > Date(), animator.express(awaited.name) { self.awaited = nil }
        view.noteAt = CGPoint(x: next.note[0], y: next.note[1])
        view.strokeArea = next.touchSet ? CGRect(x: next.touch[0], y: next.touch[1], width: next.touch[2], height: next.touch[3]) : nil
        view.bubbleAt = CGPoint(x: next.bubble[0], y: next.bubble[1])
        view.fit(cell: next.cell, scale: CGFloat(settings.scale > 0 ? settings.scale : next.scale))
        if view.window != nil, panel.isVisible { keepOnScreen() } // a larger cell stays on the screen; tucked in, as this skin is
        bubble.place()
        ask.place()
        refresh()
        desk?.companyChanged() // another size, perhaps another name
    }

    func receiveLetters(_ data: Any) {
        guard let fresh = book.receive(data) else { return NSLog("pet: not letters") }
        cache.keep(book, digest: digest?["letters"] as? String)
        var came = false
        for letter in fresh where !book.isRead(letter) {
            history.add("pet", letter.title, name: state?["name"] as? String, letter: letter.id, time: Date(timeIntervalSince1970: letter.time))
            came = true
        }
        if came { view.hop(view.envelope) }
        letters.refresh()
        sendReads()
        refresh()
    }

    /// `{"said": [{"text", "time"}]}`: what the Mindform said here lately. Lines this face did not hear (it was not
    /// connected) go into the record at their time; the last one into the bubble too, if it would still be there.
    func receiveSaid(_ data: Any) {
        guard let lines = Said.list(data) else { return }
        let heard = history.items.suffix(Cache.saidKept).filter { $0.who == "pet" && $0.letter == nil }
            .map { Said(text: $0.text, time: $0.time.timeIntervalSince1970) }
        let missed = cache.receive(said: lines, heard: heard)
        guard !missed.isEmpty else { return }
        NSLog("pet: %d line(s) said here while this face was not listening", missed.count)
        for line in missed { history.add("pet", line.text, name: state?["name"] as? String, time: Date(timeIntervalSince1970: line.time)) }
        if !away, let last = missed.last, Date().timeIntervalSince1970 - last.time < readingTime(last.text) {
            bubble.say(last.text)
            draw()
        }
    }

    func opened(_ letter: Letter) {
        book.open(letter)
        cache.keepOpened(book)
        sendReads()
        refresh()
    }

    /// Tell the module which letters the owner has opened here: once on each connection, until it says it knows.
    func sendReads() {
        guard link?.online == true else { return }
        for letter in book.pending where !asked.contains(letter.key) {
            if link.send("read", "application/json", ["id": letter.id]) > 0 { asked.insert(letter.key) }
        }
    }

    // --------------------------------------------------------------------------------------------- what it shows

    /// What the pet shows: the Mindform's state, or `offline` while there is no connection or no state yet.
    func currentStatus() -> String {
        link?.online == true ? (state?["status"] as? String ?? "offline") : "offline"
    }

    /// The status in words; while unwell, why, and (resting for the subscription's limit) until when, in the
    /// owner's time as the kernel wrote it (ISO 8601: its characters 11..<16 are HH:MM).
    func statusWord(_ status: String) -> String {
        var word = STATUS[status] ?? status
        if status == "unwell", let trouble = state?["trouble"] as? [String: Any] {
            let kind = trouble["kind"] as? String ?? "other"
            var why = TROUBLE[kind] ?? kind
            if let until = trouble["resting_until"] as? String, until.count >= 16 {
                let chars = Array(until)
                why += "，歇到 " + String(chars[11..<16])
            }
            word += "（\(why)）"
        }
        return word
    }

    var mindName: String { (link?.online == true ? state?["name"] as? String : nil) ?? presence?["name"] as? String ?? "Mindform" }

    /// The name she goes by on the desktop (`heard`'s `from`, `company`): the Mindform's, as the module gives it, else
    /// the skin's.
    var speakerName: String { Company.name([link?.online == true ? state?["name"] : nil, presence?["name"], state?["name"], skin.name]) }

    /// Her Mindform is here (not at another place, not an empty chair) and connected: she hears what the owner types
    /// and what the others say.
    var present: Bool { link?.online == true && !away }

    func describe() -> String {
        if settings.endpoint == nil { return settings.url.isEmpty ? "还没有填地址" : "这个地址用不了，应是 ws://主机:端口/" }
        if link.online {
            guard let state else { return "已连接 · 位置 \(place)" }
            let status = state["status"] as? String ?? ""
            return "已连接 \(state["name"] as? String ?? link.peerId ?? "") · \(statusWord(status)) · 位置 \(place)"
        }
        if link.attempts >= 3 { return "连不上（试了 \(link.attempts) 次）：请检查地址和密钥，以及对面是否在运行" }
        return "正在连接…"
    }

    /// Where the Mindform is, in a line: for the menus.
    func whereLine() -> String {
        let name = (presence?["name"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? (state?["name"] as? String) ?? "Mindform"
        if !away { return "\(name) 在这里" }
        if link?.online == true, let here = presence?["here"] as? String { return "\(name) 在 \(here)" }
        return link?.online == true ? "\(name) 现在哪里都不在" : "\(name) 不在这里"
    }

    var hasAway: Bool { skin.states["away"] != nil }

    func refresh() {
        guard view != nil else { return }
        animator.setStatus(away && hasAway ? "away" : currentStatus())
        let figure = away && hasAway && animator.passing == nil
        let nowGone = away && !figure && animator.passing == nil
        if nowGone != gone {
            gone = nowGone
            NSAnimationContext.runAnimationGroup { ctx in
                ctx.duration = 0.6
                view.animator().alphaValue = nowGone ? 0 : 1
            }
        }
        view.dim(!away && currentStatus() == "offline" && skin.states["offline"] == nil)
        let canCall = away && link?.online == true && caller.phase == .idle
        view.note.isHidden = !figure
        view.setNote(Presence.awayNote(presence?["here"] as? String), call: caller.label, canCall: canCall)
        view.ring(caller.phase == .calling && figure)
        view.setButtons(away ? (gone ? [] : ["call", "settings"]) : ["say", "letters", "history", "sendOff", "settings"])
        if let call = view.buttons["call"] {
            call.toolTip = caller.label
            call.isEnabled = canCall
        }
        let showEnvelope = !away && !book.unread.isEmpty
        if showEnvelope == view.envelope.isHidden {
            view.envelope.isHidden = false
            NSAnimationContext.runAnimationGroup { ctx in
                ctx.duration = 0.3
                view.envelope.animator().alphaValue = showEnvelope ? 1 : 0
            } completionHandler: { [weak self] in
                guard let self else { return }
                self.view.envelope.isHidden = !(!self.away && !self.book.unread.isEmpty)
            }
        }
        desk?.refreshStatus()
        view.toolTip = nil
        if settingsWindow?.isOpen == true { settingsWindow.refresh() }
        draw()
        followEngagement()
    }

    /// Draw what is due now, and wake when the picture changes next.
    func draw() {
        frameTimer?.invalidate()
        let (shown, anim, next) = animator.current()
        var mirror = shown.layer == "walking" && (walking?.left ?? false)
        if let t = tuckedAt, t.edge.mirrored, shown.layer == "peeking" || shown.layer == "passage" && shown.name == t.edge.pop && shown.frame < anim.frames.count - 1 {
            mirror = true // the skin draws the left edge; at the right one, till it stands as in idle
        }
        view.show(anim, frame: shown.frame, mirror: mirror)
        if let next { frameTimer = Timer.scheduledTimer(withTimeInterval: max(0.004, next), repeats: false) { [weak self] _ in self?.draw() } }
    }

    /// The Mindform is at another place (or here again): `leave` (`arrive`) when the skin has it, then `away` (its
    /// state); without them it fades out (in). What is open here is put away.
    func setAway(_ on: Bool) {
        if on != away {
            let played = Presence.passage(has: { self.skin.states[$0] != nil }, wasAway: away, isAway: on)
            away = on
            settings.away = on
            if on {
                letters.close()
                ask.close()
                bubble.hide()
                animator.express("none")
                animator.stopReaction("petted")
                animator.stopReaction("talk")
                stopWalking()
                outAtOnce()
            } else {
                caller.arrived()
                tellWhere("arrive", after: 1.5)
            }
            if let played { animator.pass(played) { [weak self] in self?.refresh() } }
        }
        refresh()
    }

    /// Her line in the menu bar's tooltip.
    var title: String {
        away ? "\(whereLine()) · \(link?.online == true ? "已连接" : "未连接")"
            : "\(mindName) · \(link?.online == true ? statusWord(currentStatus()) : "未连接")"
    }

    @objc func callHere() { caller.call() }

    func sendOff() {
        guard !away, link.online else { return }
        link.send("send_off", "application/json", [String: Any]())
    }

    func talk() {
        note("talk")
        if away { return }
        let everyone = (desk?.guests.filter(\.present).count ?? 0) > 1 // what he types goes to every guest here
        ask.toggle(name: everyone ? "大家" : mindName)
        bubble.place()
    }

    /// The owner typed to her: it goes to every guest here (the desk); why not, when it reached none.
    func typed(_ words: String) -> String? {
        guard let desk else { return hear(words) }
        return desk.ownerTyped(words, at: self)
    }

    /// What the owner typed, to her Mindform (`text`); why not, when it could not go.
    func hear(_ words: String) -> String? {
        // the module drops what arrives while the Mindform is not connected to it: better to keep the text here
        if currentStatus() == "offline" { return link.online ? "她现在不在线，先留在这里" : "还没连上，先留在这里" }
        if link.send("text", "text/plain", words) == 0 { return "发不出去，稍后再试" }
        history.add("me", words)
        return nil
    }

    /// Another guest here said something (or, `paused`, the guests' words are no longer passed on).
    func heard(_ data: [String: Any]) {
        guard present else { return }
        link.send("heard", "application/json", data)
    }

    /// Who else is on the desktop, when it is not what she was last told.
    func tell(company data: [String: Any]) {
        guard present, !Company.same(company, data) else { return }
        if link.send("company", "application/json", data) > 0 { company = data }
    }

    /// Her, as the others are told of her in `company`.
    func asOther() -> [String: Any] {
        Company.other(name: speakerName, here: !away, rect: home().0, top: top)
    }

    // ----------------------------------------------------------------------------------------------- the pointer

    /// Let the pointer through where nothing is drawn; show the buttons when it comes near. The pointer it wants
    /// over it (the desk sets it: there may be others).
    func pointer() -> NSCursor? {
        guard view != nil, panel.isVisible else { return nil }
        let local = pointerInView()
        let solid = view.solid(at: local, wholePet: !settings.clickThrough)
        if panel.ignoresMouseEvents == solid { panel.ignoresMouseEvents = !solid }
        let cursor = solid ? view.cursor(at: local, strokable: strokable) : nil
        if tuck == .tucked || tuck == .tucking {
            let near = !gone && !view.pressing && view.near(local)
            if !near { popArmed = true }
            if engaged || (near && popArmed) { popOut() }
            return cursor
        }
        if tuck == .popping { return cursor }
        let near = !gone && !view.dragging && walking == nil && view.near(local)
        defer { considerTuck(near: near) }
        if near {
            hoverOut?.invalidate()
            hoverOut = nil
            if !view.hovering {
                let screen = panel.screen?.visibleFrame ?? .zero
                view.buttonsLeft = panel.frame.minX + view.petRect.maxX + 50 > screen.maxX
                view.layoutControls()
                view.hover(true)
                note("hover in")
            }
        } else if view.hovering && hoverOut == nil {
            hoverOut = Timer.scheduledTimer(withTimeInterval: 0.6, repeats: false) { [weak self] _ in
                self?.hoverOut = nil
                self?.view.hover(false)
                self?.note("hover out")
            }
        }
        return cursor
    }

    var strokable: Bool { !away && tuck == .out }

    func pressed(onPet: Bool, stroking: Bool) {
        note("press onPet=\(onPet) stroking=\(stroking)")
        guard !away, stroking, tuck == .out else { return }
        animator.react("petted") // at once, without asking anyone
        draw()
    }

    /// A press on the part that is stroked (the skin's `touch`, the head) is petting it: one `touch` with how long
    /// the press lasted. A click elsewhere on it does nothing; a drag there carries it.
    func clicked(seconds: Double, onPet: Bool, stroking: Bool) {
        note("click \(seconds)s onPet=\(onPet) stroking=\(stroking)")
        animator.stopReaction("petted")
        if tuck != .out { return onPet ? popOut() : draw() } // a click on it tucked in brings it out
        guard !away, stroking else { return draw() }
        animator.react("petted", seconds: 0.9)
        draw()
        desk?.ownerTouched()
        if currentStatus() != "offline" { link.send("touch", "application/json", ["kind": "pet", "seconds": seconds]) }
    }

    func dragBegan() {
        note("drag began")
        stopWalking()
        outAtOnce(stay: true)
        tuckTimer?.invalidate()
        tuckTimer = nil
        animator.stopReaction("petted")
        if !away { animator.carry(true) }
        view.hover(false)
        draw()
        desk?.ownerTouched()
    }

    func dragMoved() {}

    func dragEnded() {
        note("drag ended")
        animator.carry(false)
        if !away, let edge = edgeOfDrop() { // set down against an edge: tucked in there
            popArmed = false // till the pointer has gone away once
            setPet(outRect(edge))
            if engaged { animator.pass("land") } // working or speaking: it stands there, and tucks in once it rests
            tuckIn(edge, animated: true)
            return tellWhere("drag", after: 1)
        }
        peekEdge = nil // carried away from an edge: out
        settings.peek = nil
        if !away { animator.pass("land") }
        keepOnScreen()
        settings.spot = petOnScreen().origin
        draw()
        tellWhere("drag", after: 0.8)
    }

    func menu() -> NSMenu {
        let menu = NSMenu()
        fill(menu)
        return menu
    }

    /// Her menu: beside her (a right-click), and in the menu bar's list of guests.
    func fill(_ menu: NSMenu) {
        let line = NSMenuItem(title: whereLine(), action: nil, keyEquivalent: "")
        line.isEnabled = false
        menu.addItem(line)
        menu.autoenablesItems = false
        if away {
            let call = item(caller.label, #selector(callHere))
            call.isEnabled = link.online && caller.phase == .idle
            menu.addItem(call)
        } else {
            let off = item("送走", #selector(menuSendOff))
            off.isEnabled = link.online
            menu.addItem(off)
        }
        menu.addItem(.separator())
        if !away {
            menu.addItem(item("说话…", #selector(menuTalk)))
            menu.addItem(item("信件", #selector(menuLetters)))
        }
        menu.addItem(item("对话记录", #selector(menuHistory)))
        menu.addItem(.separator())
        menu.addItem(item("允许看桌面", #selector(toggleScreen), on: settings.allowScreen))
        menu.addItem(item("允许看摄像头", #selector(toggleCamera), on: settings.allowCamera))
        menu.addItem(item("设置…", #selector(menuSettings)))
        menu.addItem(item("重新连接", #selector(menuReconnect)))
        menu.addItem(.separator())
        menu.addItem(item("请她离开…", #selector(menuDismiss)))
    }

    func item(_ title: String, _ action: Selector, on: Bool? = nil) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: action, keyEquivalent: "")
        item.target = self
        if let on { item.state = on ? .on : .off }
        return item
    }

    @objc func menuSendOff() { sendOff() }
    @objc func menuTalk() { talk() }
    @objc func menuLetters() { openLetters() }
    @objc func menuHistory() { openHistory() }
    @objc func menuSettings() { openSettings() }
    @objc func menuReconnect() { connect() }
    @objc func menuDismiss() { desk?.dismiss(self) }
    @objc func toggleScreen() {
        settings.allowScreen.toggle()
        settingsWindow.refresh()
    }
    @objc func toggleCamera() {
        settings.allowCamera.toggle()
        settingsWindow.refresh()
    }

    // ----------------------------------------------------------------------------------- where it is on the screen

    var screens: [ScreenInfo] {
        NSScreen.screens.map { s in
            let number = (s.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.stringValue ?? "?"
            return ScreenInfo(id: number, name: s.localizedName, frame: s.frame, visible: s.visibleFrame, scale: Double(s.backingScaleFactor))
        }
    }

    var top: CGFloat { NSScreen.screens.first?.frame.maxY ?? 0 }

    /// The pet's picture on the screen, in AppKit's coordinates.
    func petOnScreen() -> CGRect {
        view.petRect.offsetBy(dx: panel.frame.minX, dy: panel.frame.minY)
    }

    func setPet(_ r: CGRect) {
        panel.setFrameOrigin(NSPoint(x: r.minX - view.petRect.minX, y: r.minY - view.petRect.minY))
        updateClip()
    }

    func anchorOnScreen() -> NSPoint? {
        guard view != nil else { return nil }
        let a = view.anchorPoint()
        return NSPoint(x: a.x + panel.frame.minX, y: a.y + panel.frame.minY)
    }

    /// Where the pet stood last time, or the bottom right of the main screen.
    func putDown() {
        let size = view.petRect.size
        var r: CGRect
        if let spot = settings.spot {
            r = CGRect(origin: spot, size: size)
        } else {
            r = desk?.freeSpot(size, for: self) ?? {
                let v = NSScreen.main?.visibleFrame ?? CGRect(x: 0, y: 0, width: 800, height: 600)
                return CGRect(x: v.maxX - size.width - 60, y: v.minY, width: size.width, height: size.height)
            }()
        }
        if let screen = Geometry.screen(of: r, among: screens) { r = Geometry.clamp(r, into: screen.visible) }
        setPet(r)
        peekEdge = settings.peek
        if let edge = peekEdge, !away { // it was tucked in: it is again
            setPet(outRect(edge))
            tuckIn(edge, animated: false)
        }
    }

    func keepOnScreen() {
        if let t = tuckedAt { // tucked in: at the same edge of the screen it is on now, and as this skin shows
            stopSlide()
            animator.endPassage()
            let out = outRect(t.edge, from: CGRect(origin: t.out.origin, size: view.petRect.size))
            tuckedAt = (t.edge, out)
            tuck = .tucked
            animator.peek(skin.states[t.edge.peek] != nil ? t.edge.peek : nil)
            setPet(tuckedRect(t.edge, out: out))
            return draw()
        }
        let r = petOnScreen()
        guard let screen = Geometry.screen(of: r, among: screens) else { return }
        let kept = Geometry.clamp(r, into: screen.visible)
        if kept != r { setPet(kept) }
    }

    /// Tell the module where the pet is (it passes it on when it changed, at most every few seconds).
    func tellWhere(_ by: String, after: Double = 0) {
        whereTimer?.invalidate()
        whereTimer = Timer.scheduledTimer(withTimeInterval: after, repeats: false) { [weak self] _ in
            self?.desk?.companyChanged() // the others are told where she is too
            guard let self, self.link.online, !self.away else { return }
            let (r, out) = self.home()
            var data = Geometry.json(r, top: self.top)
            if let screen = Geometry.screen(of: out, among: self.screens) { data["screen"] = Geometry.json(screen, top: self.top) }
            data["screens"] = self.screens.map { Geometry.json($0, top: self.top) }
            data["peek"] = self.peekEdge?.rawValue ?? NSNull()
            data["by"] = by
            self.link.send("where", "application/json", data)
        }
    }

    /// `move`: walk there, playing `walk` (mirrored to go left), kept inside the screen; {"peek": edge}: walk to
    /// that edge and tuck in there; {"peek": false}: come out and stay out. Tucked in, any other move comes out first.
    func move(_ request: [String: Any]) {
        if let wanted = request["peek"] {
            if let name = wanted as? String, let edge = Edge(rawValue: name) { return peek(at: edge) }
            if let no = wanted as? NSNumber, CFGetTypeID(no) == CFBooleanGetTypeID(), !no.boolValue { return comeOut() }
            return NSLog("pet: a peek that is not one")
        }
        let from = petOnScreen()
        guard Geometry.target(of: request, pet: from, screens: screens, top: top) != nil else { return NSLog("pet: a move that is not one") }
        peekEdge = nil
        settings.peek = nil
        if tuck != .out { return popOut { [weak self] in self?.move(request) } }
        guard let to = Geometry.target(of: request, pet: from, screens: screens, top: top) else { return }
        walk(to: to) { [weak self] in self?.tellWhere("move") }
    }

    /// Walk to `to`, then `then` (not when the walk is stopped on the way).
    func walk(to: CGRect, then: @escaping () -> Void) {
        let from = petOnScreen()
        stopWalking()
        let time = Geometry.walkTime(from: from, to: to)
        if time == 0 { return then() }
        view.hover(false)
        let timer = Timer(timeInterval: 1.0 / 60, repeats: true) { [weak self] _ in self?.step() }
        RunLoop.main.add(timer, forMode: .common)
        walking = (from, to, Date(), time, to.minX < from.minX - 0.5, timer, then)
        animator.walk(true)
        draw()
    }

    func step() {
        guard let w = walking else { return }
        let t = min(1, Date().timeIntervalSince(w.start) / w.time)
        let x = w.from.minX + (w.to.minX - w.from.minX) * t
        let y = w.from.minY + (w.to.minY - w.from.minY) * t
        setPet(CGRect(x: x, y: y, width: w.from.width, height: w.from.height))
        if t >= 1 {
            stopWalking()
            settings.spot = petOnScreen().origin
            w.then()
        }
    }

    func stopWalking() {
        guard let w = walking else { return }
        w.timer.invalidate()
        walking = nil
        animator.walk(false)
        draw()
    }

    // ------------------------------------------------------------------------------- tucked in at an edge (peek)

    var cellSize: CGSize { CGSize(width: skin.cell.w, height: skin.cell.h) }

    /// What shows of the pet tucked in at `edge`, in pixels of the cell as drawn for the left edge: the skin's peek,
    /// or a part of its idle.
    func shownCell(_ edge: Edge) -> CGRect {
        if let peek = skin.states[edge.peek], let drawn = peek.drawn { return drawn }
        let body = skin.states["idle"]?.drawn ?? CGRect(origin: .zero, size: cellSize)
        return Geometry.shownWithout(edge, body: body)
    }

    /// Where the pet stands out at `edge` of the screen it is on (from `r`, or where it is).
    func outRect(_ edge: Edge, from r: CGRect? = nil) -> CGRect {
        let r = r ?? petOnScreen()
        guard let screen = Geometry.screen(of: r, among: screens) else { return r }
        return Geometry.outside(edge, pet: r, visible: screen.visible)
    }

    func tuckedRect(_ edge: Edge, out: CGRect) -> CGRect {
        guard let screen = Geometry.screen(of: out, among: screens) else { return out }
        return Geometry.tucked(edge, out: out, shown: shownCell(edge), cell: cellSize, visible: screen.visible)
    }

    /// Where the pet lives, for `where`: tucked in at its edge even while it is out for the pointer; and where it is
    /// out (on the screen, which a tucked-in rectangle may not be).
    func home() -> (CGRect, CGRect) {
        if let t = tuckedAt { return (tuckedRect(t.edge, out: t.out), t.out) }
        if let edge = peekEdge, walking == nil {
            let out = outRect(edge)
            return (tuckedRect(edge, out: out), out)
        }
        return (petOnScreen(), petOnScreen())
    }

    /// The edge the pet was set down against, if any.
    func edgeOfDrop() -> Edge? {
        let r = petOnScreen()
        guard let screen = Geometry.screen(of: r, among: screens) else { return nil }
        let body = skin.states["idle"]?.drawn ?? CGRect(origin: .zero, size: cellSize)
        return Geometry.edge(at: r, body: body, cell: cellSize, visible: screen.visible)
    }

    func pointerInView() -> NSPoint {
        view.convert(panel.convertPoint(fromScreen: NSEvent.mouseLocation), from: nil)
    }

    /// Tucked in, the pet is clipped to the screen it is on, and what shows of it is where the pointer is near.
    func updateClip() {
        guard view != nil else { return }
        guard let t = tuckedAt, let screen = Geometry.screen(of: t.out, among: screens) else {
            if view.clip != nil || view.shown != nil {
                view.tuck(clip: nil, shown: nil)
                bubble.place()
            }
            return
        }
        let o = panel.frame.origin
        var c = shownCell(t.edge)
        if t.edge.mirrored { c.origin.x = cellSize.width - c.maxX }
        let k = view.petRect.width / max(1, cellSize.width)
        let shown = CGRect(x: view.petRect.minX + c.minX * k, y: view.petRect.maxY - c.maxY * k, width: c.width * k, height: c.height * k)
        let was = view.shown
        view.tuck(clip: screen.visible.offsetBy(dx: -o.x, dy: -o.y), shown: tuck == .tucked ? shown : nil)
        if (was == nil) != (view.shown == nil) {
            bubble.place()
            ask.place()
        }
    }

    /// Tuck in at `edge`, from where the pet stands out there (`pop` backwards while it slides in), or at once.
    /// While the Mindform works or speaks it only takes its place out there, and tucks in once it rests (considerTuck).
    func tuckIn(_ edge: Edge, animated: Bool, then done: (() -> Void)? = nil) {
        stopSlide()
        tuckTimer?.invalidate()
        tuckTimer = nil
        let out = outRect(edge)
        peekEdge = edge
        settings.peek = edge
        settings.spot = out.origin
        if animated && engaged && tuck == .out {
            note("at \(edge.rawValue), out while busy")
            setPet(out)
            draw()
            done?()
            considerTuck(near: view.near(pointerInView()))
            return
        }
        tuckedAt = (edge, out)
        view.hover(false)
        note("tuck in \(edge.rawValue)")
        animator.peek(skin.states[edge.peek] != nil ? edge.peek : nil)
        let into = tuckedRect(edge, out: out)
        guard animated else {
            tuck = .tucked
            setPet(into)
            draw()
            done?()
            return
        }
        tuck = .tucking
        setPet(out)
        let time = animator.pass(edge.pop, backwards: true) ? skin.states[edge.pop]!.total : 0.3
        glide(from: out, to: into, time: time) { [weak self] in
            guard let self else { return }
            self.tuck = .tucked
            self.updateClip()
            self.draw()
            done?()
        }
        draw()
    }

    /// Out from the edge it is tucked in at: `pop` while it slides out to where it stands out there.
    func popOut(then done: (() -> Void)? = nil) {
        guard let t = tuckedAt, tuck != .out else {
            done?()
            return
        }
        note("pop out")
        stopSlide()
        tuck = .popping
        updateClip()
        let time = animator.pass(t.edge.pop) ? skin.states[t.edge.pop]!.total : 0.25
        glide(from: petOnScreen(), to: t.out, time: time) { [weak self] in
            guard let self else { return }
            self.outAtOnce()
            done?()
        }
        draw()
    }

    /// Out where it stands at its edge, at once (the Mindform goes away, the owner picks it up). `stay`: where it
    /// is, not where it stands out there.
    func outAtOnce(stay: Bool = false) {
        guard let t = tuckedAt else { return }
        stopSlide()
        if tuck != .popping || stay { animator.endPassage() }
        tuck = .out
        tuckedAt = nil
        animator.peek(nil)
        if stay { updateClip() } else { setPet(t.out) }
        draw()
    }

    /// `move` {"peek": edge}: walk to that edge and tuck in there; `where` once it is in.
    func peek(at edge: Edge) {
        if tuck != .out {
            if tuckedAt?.edge == edge && tuck == .tucked { return tellWhere("move") }
            return popOut { [weak self] in self?.peek(at: edge) }
        }
        peekEdge = nil // until it is there
        walk(to: outRect(edge)) { [weak self] in
            self?.popArmed = true
            self?.tuckIn(edge, animated: true) { self?.tellWhere("move") }
        }
    }

    /// `move` {"peek": false}: out, and it lives at no edge.
    func comeOut() {
        peekEdge = nil
        settings.peek = nil
        tuckTimer?.invalidate()
        tuckTimer = nil
        if tuck != .out { return popOut { [weak self] in self?.tellWhere("move") } }
        tellWhere("move")
    }

    /// Out at the edge it lives at: tuck in again once the pointer has been away for a while and nothing is going on
    /// (the Mindform rests, nothing is said).
    func considerTuck(near: Bool) {
        guard let edge = peekEdge, tuck == .out, !busy(near: near) else {
            tuckTimer?.invalidate()
            tuckTimer = nil
            return
        }
        guard tuckTimer == nil else { return }
        tuckTimer = Timer.scheduledTimer(withTimeInterval: Guest.tuckAfter, repeats: false) { [weak self] _ in
            guard let self else { return }
            self.tuckTimer = nil
            guard self.peekEdge == edge, self.tuck == .out, !self.busy(near: self.view.near(self.pointerInView())) else { return }
            self.tuckIn(edge, animated: true)
        }
    }

    func busy(near: Bool) -> Bool {
        near || engaged || view.hovering || view.pressing || view.dragging || walking != nil || away || gone || ask.isOpen || animator.passing != nil
    }

    /// The Mindform is here and working (`awake`, `birth`) or speaking (the bubble, the `talk` reaction): the pet does
    /// not hide at its edge. It rests in `idle`, `dreaming` and `offline`.
    var engaged: Bool {
        guard !away else { return false }
        let status = currentStatus()
        return status == "awake" || status == "birth" || bubble.visible || animator.reaction == "talk"
    }

    /// It began to work or to speak, or it rests again: out at its edge at once, or tucked in after `tuckAfter`.
    func followEngagement() {
        guard view != nil, peekEdge != nil else { return }
        if engaged && (tuck == .tucked || tuck == .tucking) { return popOut() }
        if tuck == .out { considerTuck(near: !gone && view.near(pointerInView())) }
    }

    func glide(from: CGRect, to: CGRect, time: Double, done: @escaping () -> Void) {
        stopSlide()
        let timer = Timer(timeInterval: 1.0 / 60, repeats: true) { [weak self] _ in self?.glideStep() }
        RunLoop.main.add(timer, forMode: .common)
        slide = (from, to, Date(), max(0.01, time), timer, done)
        setPet(from)
    }

    func glideStep() {
        guard let g = slide else { return }
        let t = min(1, Date().timeIntervalSince(g.start) / g.time)
        let e = CGFloat(t * t * (3 - 2 * t))
        setPet(CGRect(x: g.from.minX + (g.to.minX - g.from.minX) * e, y: g.from.minY + (g.to.minY - g.from.minY) * e,
                      width: g.from.width, height: g.from.height))
        if t >= 1 {
            g.timer.invalidate()
            slide = nil
            g.done()
        }
    }

    func stopSlide() {
        slide?.timer.invalidate()
        slide = nil
    }

    // ------------------------------------------------------------------------------------------- the pictures

    /// `look` or `see`: one picture, if the owner allows it, with the eye above the head while it is taken.
    func picture(_ input: String, id: String) {
        let kind = input == "look" ? "screen" : "camera"
        let allowed = input == "look" ? settings.allowScreen : settings.allowCamera
        guard allowed else {
            let why = input == "look"
                ? "the owner has not allowed looking at the desktop (允许看桌面 is off on the pet at \(place))"
                : "the owner has not allowed the camera (允许看摄像头 is off on the pet at \(place))"
            link.send("sight", "application/json", ["id": id, "kind": kind, "error": why])
            return
        }
        looking += 1
        view.showEye(input == "look" ? "eye.fill" : "camera.fill")
        let began = Date()
        let screen = panel.screen ?? NSScreen.main ?? NSScreen.screens[0]
        let mine = windowNumbers // her own windows are not in the picture; the other guests are, as anything else
        Task { @MainActor in
            var answer: [String: Any] = ["id": id, "kind": kind]
            do {
                let picture = input == "look" ? try await Capture.screen(screen, without: mine) : try await Capture.camera()
                answer["jpeg"] = picture.jpeg.base64EncodedString()
                answer["w"] = picture.width
                answer["h"] = picture.height
            } catch {
                answer["error"] = "\(error)"
            }
            self.link.send("sight", "application/json", answer)
            let shown = Date().timeIntervalSince(began)
            DispatchQueue.main.asyncAfter(deadline: .now() + max(0, 2 - shown)) { [weak self] in
                guard let self else { return }
                self.looking -= 1
                if self.looking == 0 { self.view.showEye(nil) }
            }
        }
    }
}
