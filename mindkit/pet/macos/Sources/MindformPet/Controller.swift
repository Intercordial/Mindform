// The desktop: a playground where several Mindforms can stand (docs/Embodiment.md, 一张桌面，几位住客). Each
// connection is a guest (Guest.swift: her windows, her settings, her folder, all she does). Here only what is the
// desktop's: the item in the menu bar (the guests, each with her menu; 添加住客…; 登录时启动; 退出), adding and removing
// guests, the pointer over all of them, and what passes between them:
//
// - What the owner types to any guest goes to every guest whose Mindform is here (not an empty chair), each on her
//   own `text`.
// - What a guest says (her bubble) goes to the others here as `heard` `{"from", "text"}`; after `Relay.limit` in a
//   row with no word or touch of the owner's, nothing more is passed on until there is one, and every guest here
//   hears `{"paused": true}` once.
// - Each guest here is told who else is on the desktop: `company` `{"others": [{"name", "here", "x", "y", "w", "h"}]}`,
//   when it changes (the module passes on a change of where they stand at most every `where_seconds`).

import AppKit
import PetCore

final class Controller: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private(set) var guests: [Guest] = []
    var statusItem: NSStatusItem!
    var pointerTimer: Timer?
    var companyTimer: Timer?
    var relay = Relay()

    // ------------------------------------------------------------------------------------------------- starting

    func applicationDidFinishLaunching(_ notification: Notification) {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem.button?.image = NSImage(systemSymbolName: "face.smiling", accessibilityDescription: "Mindform")
        statusItem.button?.image?.isTemplate = true
        let menu = NSMenu()
        menu.delegate = self
        statusItem.menu = menu

        for id in Guests.list() { welcome(id) }

        NSEvent.addGlobalMonitorForEvents(matching: [.mouseMoved, .leftMouseDragged, .rightMouseDragged]) { [weak self] _ in self?.pointer() }
        NSEvent.addLocalMonitorForEvents(matching: [.mouseMoved, .leftMouseDragged, .leftMouseUp]) { [weak self] event in
            self?.pointer()
            return event
        }
        pointerTimer = Timer.scheduledTimer(withTimeInterval: 0.2, repeats: true) { [weak self] _ in self?.pointer() }
        Self.letCursorBeSetInBackground()
        NSWorkspace.shared.notificationCenter.addObserver(forName: NSWorkspace.didWakeNotification, object: nil, queue: .main) { [weak self] _ in
            self?.guests.forEach { $0.link.nudge() }
        }
        NotificationCenter.default.addObserver(forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main) { [weak self] _ in
            self?.guests.forEach { $0.screensChanged() }
        }

        refreshStatus()
        if let path = ProcessInfo.processInfo.environment["PET_DEBUG"] {
            Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in
                self?.dump(to: path)
                self?.guests.first?.snap()
            }
        }
    }

    @discardableResult
    func welcome(_ id: String) -> Guest {
        let guest = Guest(id: id, desk: self)
        guests.append(guest)
        guest.start()
        return guest
    }

    /// For development: what each guest is doing, written to a file every second (PET_DEBUG=<path>): the first one's
    /// at the top (as before there were guests), all of them in `guests`. Never a key.
    func dump(to path: String) {
        let each = guests.map { $0.dump() }
        var info = each.first ?? [:]
        info["guests"] = each
        info["relay"] = ["passed": relay.passed, "paused": relay.paused]
        if let data = try? JSONSerialization.data(withJSONObject: info, options: [.prettyPrinted, .sortedKeys]) { try? data.write(to: URL(fileURLWithPath: path)) }
    }

    // ------------------------------------------------------------------------------------- guests come and go

    @objc func addGuest() {
        let id = Guests.newId()
        Guests.save(guests.map(\.id) + [id])
        NSLog("pet: a guest is added (%@)", id)
        welcome(id) // her settings open: she has no address yet
        companyChanged()
        refreshStatus()
    }

    /// 请她离开: after the owner says yes, disconnect her and forget her (her settings, letters and record here).
    func dismiss(_ guest: Guest) {
        let alert = NSAlert()
        alert.messageText = "请 \(guest.speakerName) 离开？"
        alert.informativeText = "断开和她的连接，这台 Mac 上她的设置、信和对话记录都会删掉。她自己（她的 Mindform）不受影响，以后可以再添加。"
        alert.addButton(withTitle: "请她离开")
        alert.addButton(withTitle: "取消")
        activate()
        guard alert.runModal() == .alertFirstButtonReturn, let index = guests.firstIndex(where: { $0 === guest }) else { return }
        NSLog("pet: a guest leaves (%@)", guest.id)
        guest.leave()
        guests.remove(at: index)
        Guests.save(guests.map(\.id))
        Guests.forget(guest.id)
        companyChanged()
        refreshStatus()
    }

    /// Where a guest with no place of her own stands: the bottom right of the main screen, left of those already there.
    func freeSpot(_ size: CGSize, for guest: Guest) -> CGRect {
        let v = NSScreen.main?.visibleFrame ?? CGRect(x: 0, y: 0, width: 800, height: 600)
        var r = CGRect(x: v.maxX - size.width - 60, y: v.minY, width: size.width, height: size.height)
        let taken = guests.filter { $0 !== guest && $0.view != nil }.map { $0.petOnScreen() }
        while taken.contains(where: { $0.intersects(r) }), r.minX - size.width - 40 >= v.minX {
            r.origin.x -= size.width + 40
        }
        return r
    }

    // --------------------------------------------------------------------------------- what passes between them

    /// Two guests connected to one module are one Mindform (added twice): it is not told of itself, nor hears
    /// itself, nor what the owner typed twice.
    func same(_ a: Guest, _ b: Guest) -> Bool {
        a === b || a.settings.endpoint != nil && a.settings.endpoint == b.settings.endpoint
    }

    /// One guest of each Mindform among `list`, the first.
    func distinct(_ list: [Guest]) -> [Guest] {
        var one: [Guest] = []
        for g in list where !one.contains(where: { same($0, g) }) { one.append(g) }
        return one
    }

    /// The owner typed to `guest`: to every guest here, each on her own `text`. Why not, when it reached none.
    func ownerTyped(_ words: String, at guest: Guest) -> String? {
        relay.owner()
        let to = distinct([guest] + guests.filter(\.present))
        var reached = false
        var why: String?
        for g in to {
            let problem = g.hear(words)
            if problem == nil { reached = true } else if g === guest { why = problem }
        }
        return reached ? nil : why
    }

    /// The owner stroked or carried a guest: the guests may talk again.
    func ownerTouched() {
        relay.owner()
    }

    /// `speaker` said something (her bubble): to the others here, as `heard`, unless they have talked long enough
    /// without the owner.
    func said(_ words: String, by speaker: Guest) {
        let here = distinct(guests.filter(\.present))
        guard here.contains(where: { $0 === speaker }) else { return } // her Mindform's words, from another guest of it
        let listeners = here.filter { $0 !== speaker }
        switch relay.said(listeners: listeners.count) {
        case .pass:
            let data = Company.heard(from: speaker.speakerName, text: words)
            listeners.forEach { $0.heard(data) }
        case .pause:
            NSLog("pet: %d words passed between the guests without the owner; no more until he speaks or touches one", relay.limit)
            here.forEach { $0.heard(Company.paused) }
        case .hold, .alone:
            break
        }
    }

    /// Someone came or went, is here or not, or stands somewhere else: tell the guests here (soon, once for many).
    func companyChanged() {
        guard companyTimer == nil else { return }
        companyTimer = Timer.scheduledTimer(withTimeInterval: 0.3, repeats: false) { [weak self] _ in
            self?.companyTimer = nil
            self?.tellCompany()
        }
    }

    /// Each guest here hears of the others that are connected: their names, where they stand, whether they are here.
    func tellCompany() {
        let started = guests.filter { $0.view != nil && $0.link != nil }
        for guest in started where guest.present {
            let others = distinct(started.filter { !same($0, guest) && $0.link.online }).map { $0.asOther() }
            guest.tell(company: Company.data(others))
        }
    }

    // ----------------------------------------------------------------------------------------------- the pointer

    func pointer() {
        var cursor: NSCursor?
        for guest in guests {
            if let wanted = guest.pointer(), cursor == nil { cursor = wanted }
        }
        showCursor(cursor)
    }

    /// An app that is not the active one may not set the pointer: the window server puts the arrow back. The pet is
    /// seldom active, so it asks the window server to let it (a private call that apps living over others' windows
    /// use; looked up at run time, and without it the pointer only stays the arrow).
    static func letCursorBeSetInBackground() {
        typealias DefaultConnection = @convention(c) () -> Int32
        typealias SetProperty = @convention(c) (Int32, Int32, CFString, CFTypeRef) -> Int32
        guard let handle = dlopen(nil, RTLD_NOW),
              let connection = dlsym(handle, "_CGSDefaultConnection"),
              let setProperty = dlsym(handle, "CGSSetConnectionProperty") else { return }
        let cid = unsafeBitCast(connection, to: DefaultConnection.self)()
        _ = unsafeBitCast(setProperty, to: SetProperty.self)(cid, cid, "SetsCursorInBackground" as CFString, kCFBooleanTrue)
    }

    /// The pointer over a pet tells what a press does there (stroke or carry). It is set again as the pointer moves,
    /// for the app is seldom the active one; off every pet it is given back as an arrow, once.
    private var cursorShown: NSCursor?
    func showCursor(_ cursor: NSCursor?) {
        if let cursor {
            cursor.set()
            cursorShown = cursor
        } else if cursorShown != nil {
            NSCursor.arrow.set()
            cursorShown = nil
        }
    }

    // ----------------------------------------------------------------------------------------- the menu bar

    func refreshStatus() {
        statusItem?.button?.toolTip = guests.isEmpty ? "Mindform Pet：还没有住客" : guests.map(\.title).joined(separator: "\n")
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        menu.autoenablesItems = false
        for guest in guests {
            let line = NSMenuItem(title: guest.whereLine(), action: nil, keyEquivalent: "")
            let sub = NSMenu()
            guest.fill(sub)
            line.submenu = sub
            menu.addItem(line)
        }
        if guests.isEmpty {
            let none = NSMenuItem(title: "还没有住客", action: nil, keyEquivalent: "")
            none.isEnabled = false
            menu.addItem(none)
        }
        menu.addItem(.separator())
        menu.addItem(item("添加住客…", #selector(addGuest)))
        menu.addItem(item("登录时启动", #selector(toggleLogin), on: LoginItem.on))
        menu.addItem(.separator())
        menu.addItem(item("退出", #selector(menuQuit)))
    }

    func item(_ title: String, _ action: Selector, on: Bool? = nil) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: action, keyEquivalent: "")
        item.target = self
        if let on { item.state = on ? .on : .off }
        return item
    }

    @objc func menuQuit() { NSApp.terminate(nil) }
    @objc func toggleLogin() {
        if let problem = LoginItem.set(!LoginItem.on) {
            let alert = NSAlert()
            alert.messageText = "登录时启动没有设上"
            alert.informativeText = problem
            activate()
            alert.runModal()
        }
    }
}
