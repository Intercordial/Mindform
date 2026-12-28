// The windows the owner opens from the menus: the letters (信件), the conversation record (对话记录), the settings.

import AppKit
import PetCore
import ServiceManagement

func activate() {
    NSApp.activate(ignoringOtherApps: true)
}

func window(_ title: String, _ size: NSSize) -> NSWindow {
    let w = NSWindow(contentRect: NSRect(origin: .zero, size: size), styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
    w.title = title
    w.isReleasedWhenClosed = false
    w.level = .floating
    w.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
    w.center()
    return w
}

let dateFormat: DateFormatter = {
    let f = DateFormatter()
    f.dateFormat = "M月d日 HH:mm"
    return f
}()

// ------------------------------------------------------------------------------------------------- the letters

/// A letter's body, with Markdown's headings, lists, quotes, code and bold; nothing in it is taken as markup of its own.
func render(letter body: String) -> NSAttributedString {
    let out = NSMutableAttributedString()
    let base = NSFont.systemFont(ofSize: 13)
    var code = false
    for raw in body.components(separatedBy: "\n") {
        var line = raw
        var font = base
        var color = NSColor.labelColor
        var indent: CGFloat = 0
        if line.hasPrefix("```") {
            code.toggle()
            continue
        }
        if code {
            out.append(NSAttributedString(string: line + "\n", attributes: [.font: NSFont.monospacedSystemFont(ofSize: 12, weight: .regular), .foregroundColor: color]))
            continue
        }
        if let m = line.range(of: "^#{1,6}\\s+", options: .regularExpression) {
            let level = line[m].filter { $0 == "#" }.count
            line = String(line[m.upperBound...])
            font = .boldSystemFont(ofSize: level == 1 ? 17 : level == 2 ? 15 : 13)
        } else if let m = line.range(of: "^\\s*[-*+]\\s+", options: .regularExpression) {
            line = "• " + line[m.upperBound...]
            indent = 12
        } else if let m = line.range(of: "^>\\s?", options: .regularExpression) {
            line = String(line[m.upperBound...])
            color = .secondaryLabelColor
            indent = 14
        }
        let paragraph = NSMutableParagraphStyle()
        paragraph.headIndent = indent
        paragraph.firstLineHeadIndent = indent
        paragraph.paragraphSpacing = 3
        let inline = (try? AttributedString(markdown: line, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace))) ?? AttributedString(line)
        let piece = NSMutableAttributedString(attributedString: NSAttributedString(inline))
        let whole = NSRange(location: 0, length: piece.length)
        piece.addAttributes([.foregroundColor: color, .paragraphStyle: paragraph], range: whole)
        piece.enumerateAttribute(.font, in: whole) { value, range, _ in
            if value == nil { piece.addAttribute(.font, value: font, range: range) }
        }
        piece.enumerateAttribute(.inlinePresentationIntent, in: whole) { value, range, _ in
            guard let raw = value as? UInt else { return }
            let intent = InlinePresentationIntent(rawValue: raw)
            if intent.contains(.stronglyEmphasized) { piece.addAttribute(.font, value: NSFont.boldSystemFont(ofSize: font.pointSize), range: range) }
            if intent.contains(.code) { piece.addAttribute(.font, value: NSFont.monospacedSystemFont(ofSize: font.pointSize - 1, weight: .regular), range: range) }
        }
        out.append(piece)
        out.append(NSAttributedString(string: "\n", attributes: [.font: font]))
    }
    return out
}

final class LettersWindow: NSObject, NSTableViewDataSource, NSTableViewDelegate {
    let window = makeWindow()
    private let table = NSTableView()
    private let reader = NSTextView()
    private let book: Letters
    var name: () -> String = { "Mindform" }
    var onOpen: ((Letter) -> Void)?
    private var shown: [Letter] = [] // the newest first
    private(set) var reading: Letter?

    static func makeWindow() -> NSWindow { MindformPet.window("信件", NSSize(width: 560, height: 420)) }

    init(book: Letters) {
        self.book = book
        super.init()
        let content = NSView(frame: NSRect(x: 0, y: 0, width: 560, height: 420))
        let left = NSScrollView(frame: NSRect(x: 0, y: 0, width: 190, height: 420))
        left.autoresizingMask = [.height]
        let column = NSTableColumn(identifier: .init("letter"))
        column.title = "信"
        column.width = 180
        table.addTableColumn(column)
        table.headerView = nil
        table.rowHeight = 38
        table.dataSource = self
        table.delegate = self
        left.documentView = table
        left.hasVerticalScroller = true
        let right = NSScrollView(frame: NSRect(x: 191, y: 0, width: 369, height: 420))
        right.autoresizingMask = [.width, .height]
        reader.frame = NSRect(x: 0, y: 0, width: 369, height: 420)
        reader.isEditable = false
        reader.textContainerInset = NSSize(width: 14, height: 12)
        reader.autoresizingMask = [.width]
        reader.minSize = NSSize(width: 0, height: 420)
        reader.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: .greatestFiniteMagnitude)
        reader.isVerticallyResizable = true
        reader.textContainer?.widthTracksTextView = true
        right.documentView = reader
        right.hasVerticalScroller = true
        let line = NSBox(frame: NSRect(x: 190, y: 0, width: 1, height: 420))
        line.boxType = .separator
        line.autoresizingMask = [.height]
        content.addSubview(left)
        content.addSubview(line)
        content.addSubview(right)
        window.contentView = content
    }

    var isOpen: Bool { window.isVisible }

    func refresh() {
        shown = book.items.reversed()
        table.reloadData()
        if let reading, let index = shown.firstIndex(where: { $0.key == reading.key }) {
            table.selectRowIndexes([index], byExtendingSelection: false)
        }
    }

    /// Open the letters: `letter`, or the oldest not read, or the newest.
    func open(_ letter: Letter? = nil) {
        refresh()
        let chosen = letter ?? book.unread.first ?? shown.first
        if let chosen { read(chosen) } else { reader.string = "还没有信。" }
        activate()
        window.makeKeyAndOrderFront(nil)
    }

    func read(_ letter: Letter) {
        reading = letter
        let head = NSMutableAttributedString(string: letter.title + "\n", attributes: [.font: NSFont.boldSystemFont(ofSize: 16), .foregroundColor: NSColor.labelColor])
        head.append(NSAttributedString(string: "\(name()) · \(dateFormat.string(from: Date(timeIntervalSince1970: letter.time)))\n\n",
                                       attributes: [.font: NSFont.systemFont(ofSize: 11), .foregroundColor: NSColor.secondaryLabelColor]))
        head.append(render(letter: letter.body))
        reader.textStorage?.setAttributedString(head)
        reader.scrollToBeginningOfDocument(nil)
        onOpen?(letter)
        refresh()
    }

    func close() { window.orderOut(nil) }

    func numberOfRows(in tableView: NSTableView) -> Int { shown.count }

    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        let letter = shown[row]
        let cell = NSTextField(labelWithString: "")
        let unread = !book.isRead(letter)
        let text = NSMutableAttributedString(string: (unread ? "● " : "") + letter.title + "\n",
                                             attributes: [.font: unread ? NSFont.boldSystemFont(ofSize: 13) : NSFont.systemFont(ofSize: 13)])
        text.append(NSAttributedString(string: dateFormat.string(from: Date(timeIntervalSince1970: letter.time)),
                                       attributes: [.font: NSFont.systemFont(ofSize: 10), .foregroundColor: NSColor.secondaryLabelColor]))
        cell.attributedStringValue = text
        cell.lineBreakMode = .byTruncatingTail
        cell.maximumNumberOfLines = 2
        return cell
    }

    func tableViewSelectionDidChange(_ notification: Notification) {
        let row = table.selectedRow
        guard row >= 0, row < shown.count, shown[row].key != reading?.key else { return }
        read(shown[row])
    }
}

// ------------------------------------------------------------------------------------------------- the record

final class HistoryWindow: NSObject {
    let window = MindformPet.window("对话记录", NSSize(width: 420, height: 460))
    // TextKit 1: it lays out the whole record. With TextKit 2, the default, the height of what was not shown yet is
    // an estimate, and scrolling to the end of a long record goes by it.
    private let text = NSTextView(usingTextLayoutManager: false)
    private let scroll = NSScrollView(frame: NSRect(x: 0, y: 40, width: 420, height: 420))
    private let history: History
    var name: () -> String = { "Mindform" }
    var openLetter: ((String) -> Void)?
    private var armed = false

    init(history: History) {
        self.history = history
        super.init()
        let content = NSView(frame: window.contentView!.bounds)
        scroll.autoresizingMask = [.width, .height]
        scroll.hasVerticalScroller = true
        text.frame = NSRect(origin: .zero, size: scroll.contentSize)
        text.minSize = NSSize(width: 0, height: scroll.contentSize.height)
        text.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: .greatestFiniteMagnitude)
        text.isVerticallyResizable = true
        text.textContainer?.widthTracksTextView = true
        text.isEditable = false
        text.textContainerInset = NSSize(width: 12, height: 10)
        text.autoresizingMask = [.width]
        text.delegate = nil
        scroll.documentView = text
        let clear = NSButton(title: "清空", target: self, action: #selector(clearAll))
        clear.frame = NSRect(x: 330, y: 8, width: 80, height: 26)
        clear.autoresizingMask = [.minXMargin]
        content.addSubview(scroll)
        content.addSubview(clear)
        window.contentView = content
        history.onChange = { [weak self] in if self?.window.isVisible == true { self?.refresh() } }
    }

    var isOpen: Bool { window.isVisible }

    /// The window first, then the lines: they are laid out and drawn for the window as it is on the screen.
    func open() {
        activate()
        window.makeKeyAndOrderFront(nil)
        refresh(toEnd: true)
    }

    /// Fill in the record. The newest line is shown, unless the owner has scrolled up and is reading there.
    func refresh(toEnd: Bool = false) {
        let seen = scroll.documentVisibleRect
        let follow = toEnd || seen.maxY >= text.frame.maxY - 40
        let out = NSMutableAttributedString()
        for item in history.items {
            let who = item.who == "me" ? "我" : (item.name ?? name())
            let head = "\(who) · \(dateFormat.string(from: item.time))\n"
            out.append(NSAttributedString(string: head, attributes: [.font: NSFont.systemFont(ofSize: 10), .foregroundColor: NSColor.secondaryLabelColor]))
            let body = item.letter != nil ? "信：\(item.text)" : item.text
            out.append(NSAttributedString(string: body + "\n\n", attributes: [.font: NSFont.systemFont(ofSize: 13), .foregroundColor: item.who == "me" ? NSColor.systemBlue : NSColor.labelColor]))
        }
        if history.items.isEmpty {
            out.append(NSAttributedString(string: "还没有记录。", attributes: [.font: NSFont.systemFont(ofSize: 13), .foregroundColor: NSColor.secondaryLabelColor]))
        }
        text.textStorage?.setAttributedString(out)
        if let container = text.textContainer { text.layoutManager?.ensureLayout(for: container) }
        text.sizeToFit()
        if follow { text.scrollToEndOfDocument(nil) } else { text.scroll(seen.origin) }
        text.needsDisplay = true
    }

    @objc private func clearAll(_ sender: NSButton) {
        if !armed {
            armed = true
            sender.title = "再点一次"
            DispatchQueue.main.asyncAfter(deadline: .now() + 3) { [weak self] in
                self?.armed = false
                sender.title = "清空"
            }
            return
        }
        armed = false
        sender.title = "清空"
        history.clear()
        refresh()
    }
}

// ----------------------------------------------------------------------------------------------- the settings

enum LoginItem {
    static var on: Bool { SMAppService.mainApp.status == .enabled }

    /// Turn launch at login on or off; the reason when it could not be done.
    static func set(_ on: Bool) -> String? {
        do {
            if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
            return nil
        } catch {
            return error.localizedDescription
        }
    }
}

final class SettingsWindow: NSObject {
    let window = MindformPet.window("Mindform Pet 设置", NSSize(width: 460, height: 390))
    private let settings: Settings
    private let address = NSTextField()
    private let key = NSSecureTextField()
    private let place = NSTextField()
    private let scale = NSPopUpButton()
    private let clickThrough = NSButton(checkboxWithTitle: "空白处让鼠标点穿", target: nil, action: nil)
    private let allowScreen = NSButton(checkboxWithTitle: "允许看桌面（她请求时截一张她所在屏幕的图）", target: nil, action: nil)
    private let allowCamera = NSButton(checkboxWithTitle: "允许看摄像头（她请求时拍一张照片）", target: nil, action: nil)
    private let login = NSButton(checkboxWithTitle: "登录时启动", target: nil, action: nil)
    private let status = NSTextField(wrappingLabelWithString: "")
    var describe: () -> String = { "" }
    var defaultPlace: () -> String = { "mac" }
    var onSave: (() -> Void)?

    init(settings: Settings) {
        self.settings = settings
        super.init()
        window.styleMask.remove(.resizable)
        address.placeholderString = "ws://主机:8716/"
        key.placeholderString = "PET_KEY"
        scale.addItems(withTitles: ["跟随形象"] + (1...8).map { "\($0) 倍" })
        for field in [address, key, place] { field.widthAnchor.constraint(equalToConstant: 300).isActive = true }
        let grid = NSGridView(views: [
            [label("地址"), address],
            [label("密钥"), key],
            [label("位置"), place],
            [label("大小"), scale],
            [NSGridCell.emptyContentView, clickThrough],
            [NSGridCell.emptyContentView, login],
            [label("她的眼睛"), allowScreen],
            [NSGridCell.emptyContentView, allowCamera],
        ])
        grid.rowSpacing = 9
        grid.column(at: 0).xPlacement = .trailing
        let note = NSTextField(wrappingLabelWithString: "两个开关默认关着。开着时，她也只在请求时看一次，从不连续；看的时候她头上会亮起一只眼睛。拍下的图会交给她读（遥测开着时也会被记录）。")
        note.font = .systemFont(ofSize: 11)
        note.textColor = .secondaryLabelColor
        status.font = .systemFont(ofSize: 11)
        status.textColor = .secondaryLabelColor
        let save = NSButton(title: "保存", target: self, action: #selector(saveAll))
        save.keyEquivalent = "\r"
        let stack = NSStackView(views: [grid, note, status, save])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 12
        stack.edgeInsets = NSEdgeInsets(top: 18, left: 18, bottom: 18, right: 18)
        note.widthAnchor.constraint(equalToConstant: 420).isActive = true
        status.widthAnchor.constraint(equalToConstant: 420).isActive = true
        window.contentView = stack
    }

    private func label(_ text: String) -> NSTextField { NSTextField(labelWithString: text) }

    var isOpen: Bool { window.isVisible }

    func open() {
        load()
        activate()
        window.makeKeyAndOrderFront(nil)
    }

    func load() {
        address.stringValue = settings.url
        key.stringValue = settings.key
        place.stringValue = settings.place
        place.placeholderString = "空着：\(defaultPlace())"
        scale.selectItem(at: max(0, min(8, settings.scale)))
        clickThrough.state = settings.clickThrough ? .on : .off
        allowScreen.state = settings.allowScreen ? .on : .off
        allowCamera.state = settings.allowCamera ? .on : .off
        login.state = LoginItem.on ? .on : .off
        refresh()
    }

    func refresh() {
        status.stringValue = describe()
        allowScreen.state = settings.allowScreen ? .on : .off
        allowCamera.state = settings.allowCamera ? .on : .off
    }

    func close() { window.orderOut(nil) }

    @objc private func saveAll() {
        let (url, typedKey) = Address.split(address.stringValue)
        let newKey = typedKey ?? key.stringValue
        if url != settings.url || newKey != settings.key { settings.worked = false }
        settings.url = address.stringValue.trimmingCharacters(in: .whitespaces).isEmpty ? "" : url
        settings.key = newKey
        settings.place = place.stringValue.trimmingCharacters(in: .whitespaces)
        settings.scale = scale.indexOfSelectedItem
        settings.clickThrough = clickThrough.state == .on
        settings.allowScreen = allowScreen.state == .on
        settings.allowCamera = allowCamera.state == .on
        var problem: String?
        if (login.state == .on) != LoginItem.on { problem = LoginItem.set(login.state == .on) }
        onSave?()
        refresh()
        if let problem { status.stringValue = "登录时启动没有设上：\(problem)" }
        if !settings.place.isEmpty && !Address.isPlace(settings.place) {
            status.stringValue = "位置只能用字母、数字和 . _ : -；现在用的是 \(defaultPlace())"
        }
    }
}
