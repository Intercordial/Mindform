// The speech bubble above the pet's head, and the line to type in (说话). Both are small windows of their own,
// children of the pet's window, so they go where it goes.

import AppKit
import PetCore

/// A borderless panel that can take the keyboard without making the app active (for the line to type in).
final class KeyPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }

    init(size: NSSize) {
        super.init(contentRect: NSRect(origin: .zero, size: size), styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        isOpaque = false
        backgroundColor = .clear
        hasShadow = true
        level = .floating
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
        hidesOnDeactivate = false
        becomesKeyOnlyIfNeeded = false
        isReleasedWhenClosed = false
    }
}

final class BubbleView: NSView {
    static let tail: CGFloat = 8
    var onClick: (() -> Void)?
    var onHover: ((Bool) -> Void)?

    override func draw(_ dirtyRect: NSRect) {
        let box = bounds.insetBy(dx: 1, dy: 1).divided(atDistance: BubbleView.tail, from: .minYEdge).remainder
        let path = NSBezierPath(roundedRect: box, xRadius: 10, yRadius: 10)
        let mid = bounds.midX
        let tail = NSBezierPath()
        tail.move(to: NSPoint(x: mid - 7, y: box.minY + 1))
        tail.line(to: NSPoint(x: mid, y: 1))
        tail.line(to: NSPoint(x: mid + 7, y: box.minY + 1))
        tail.close()
        NSColor(white: 1, alpha: 0.97).setFill()
        path.fill()
        tail.fill()
        NSColor(white: 0, alpha: 0.22).setStroke()
        path.lineWidth = 1
        path.stroke()
    }

    override func updateTrackingAreas() {
        trackingAreas.forEach(removeTrackingArea)
        addTrackingArea(NSTrackingArea(rect: bounds, options: [.mouseEnteredAndExited, .activeAlways, .inVisibleRect], owner: self))
    }

    override func mouseEntered(with event: NSEvent) { onHover?(true) }
    override func mouseExited(with event: NSEvent) { onHover?(false) }
    override func mouseDown(with event: NSEvent) { onClick?() }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

/// What the Mindform says: up to five lines, shown for their reading time (longer while the pointer is on them);
/// a click puts it away. Text only, never markup.
final class Bubble {
    let window = KeyPanel(size: NSSize(width: 200, height: 60))
    private let view = BubbleView()
    private let scroll = NSScrollView()
    private let text = NSTextView()
    private var lines: [String] = []
    private var until = Date.distantPast
    private var hovered = false
    private var timer: Timer?
    private var turn = 0 // a hide that is overtaken by new words does not take the window away
    var anchor: () -> NSPoint? = { nil } // the point above the head, on the screen
    var above: () -> CGFloat = { 0 } // room taken above the anchor (the line to type in)
    var onHidden: () -> Void = {} // it has gone (faded out and put away)
    var visible: Bool { window.isVisible }

    init() {
        window.hasShadow = false
        window.contentView = view
        view.onClick = { [weak self] in self?.hide() }
        view.onHover = { [weak self] on in
            self?.hovered = on
            if !on { self?.schedule() }
        }
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        scroll.borderType = .noBorder
        text.isEditable = false
        text.isSelectable = false
        text.drawsBackground = false
        text.textContainerInset = .zero
        text.font = .systemFont(ofSize: 13)
        text.textColor = NSColor(white: 0.12, alpha: 1)
        scroll.documentView = text
        view.addSubview(scroll)
    }

    func say(_ words: String) {
        if !visible { lines = [] }
        lines.append(words)
        lines = Array(lines.suffix(5))
        until = max(until, Date()).addingTimeInterval(readingTime(words))
        turn += 1
        render()
        if !visible { window.alphaValue = 0 }
        window.orderFront(nil)
        NSAnimationContext.runAnimationGroup { ctx in
            ctx.duration = 0.15
            window.animator().alphaValue = 1
        }
        schedule()
    }

    func hide() {
        timer?.invalidate()
        guard visible else { return }
        let mine = turn
        NSAnimationContext.runAnimationGroup { ctx in
            ctx.duration = 0.35
            window.animator().alphaValue = 0
        } completionHandler: { [weak self] in
            guard let self, self.turn == mine else { return }
            self.window.orderOut(nil)
            self.lines = []
            self.onHidden()
        }
    }

    private func schedule() {
        timer?.invalidate()
        let wait = max(0.2, until.timeIntervalSinceNow)
        timer = Timer.scheduledTimer(withTimeInterval: wait, repeats: false) { [weak self] _ in
            guard let self else { return }
            if self.hovered { return } // it stays while the pointer is on it
            if self.until.timeIntervalSinceNow > 0.1 { return self.schedule() }
            self.hide()
        }
    }

    private func render() {
        let paragraph = NSMutableParagraphStyle()
        paragraph.paragraphSpacing = 4
        paragraph.lineBreakMode = .byWordWrapping
        let attributes: [NSAttributedString.Key: Any] = [.font: NSFont.systemFont(ofSize: 13), .foregroundColor: NSColor(white: 0.12, alpha: 1), .paragraphStyle: paragraph]
        text.textStorage?.setAttributedString(NSAttributedString(string: lines.joined(separator: "\n"), attributes: attributes))
        let maxWidth: CGFloat = 250
        text.textContainer?.containerSize = NSSize(width: maxWidth, height: .greatestFiniteMagnitude)
        text.textContainer?.widthTracksTextView = false
        text.layoutManager?.ensureLayout(for: text.textContainer!)
        let used = text.layoutManager?.usedRect(for: text.textContainer!).size ?? NSSize(width: 100, height: 20)
        let width = min(maxWidth, max(40, ceil(used.width) + 2))
        let height = min(200, ceil(used.height) + 1)
        text.frame = NSRect(x: 0, y: 0, width: width, height: ceil(used.height) + 1)
        text.textContainer?.containerSize = NSSize(width: width, height: .greatestFiniteMagnitude)
        let pad: CGFloat = 10
        let size = NSSize(width: width + 2 * pad, height: height + 2 * pad - 2 + BubbleView.tail)
        scroll.frame = NSRect(x: pad, y: BubbleView.tail + pad - 1, width: width, height: height)
        text.scrollToEndOfDocument(nil)
        window.setContentSize(size)
        view.needsDisplay = true
        place()
    }

    /// Put the bubble's tail on the point above the pet's head (or above the line to type in), inside the screen.
    func place() {
        guard let anchor = anchor() else { return }
        let size = window.frame.size
        var origin = NSPoint(x: anchor.x - size.width / 2, y: anchor.y + above())
        if let screen = NSScreen.screens.first(where: { $0.frame.contains(anchor) }) ?? NSScreen.main {
            let v = screen.visibleFrame
            origin.x = min(max(origin.x, v.minX + 2), v.maxX - size.width - 2)
            origin.y = min(origin.y, v.maxY - size.height)
        }
        window.setFrameOrigin(origin)
    }
}

/// The line to type in: Enter sends it, Escape puts it away. `send` returns nil when it went out, or a note
/// (offline, not connected) that is shown in its place while the text stays.
final class Ask: NSObject, NSTextFieldDelegate {
    let window = KeyPanel(size: NSSize(width: 250, height: 34))
    private let field = NSTextField()
    var send: (String) -> String? = { _ in nil }
    var anchor: () -> NSPoint? = { nil }
    var onClose: (() -> Void)?
    var isOpen: Bool { window.isVisible }

    override init() {
        super.init()
        let box = NSVisualEffectView(frame: NSRect(x: 0, y: 0, width: 250, height: 34))
        box.material = .popover
        box.state = .active
        box.wantsLayer = true
        box.layer?.cornerRadius = 10
        field.frame = NSRect(x: 8, y: 6, width: 234, height: 22)
        field.isBordered = false
        field.drawsBackground = false
        field.focusRingType = .none
        field.font = .systemFont(ofSize: 13)
        field.placeholderString = "说点什么…"
        field.delegate = self
        field.cell?.isScrollable = true
        field.cell?.wraps = false
        box.addSubview(field)
        window.contentView = box
    }

    func open(name: String) {
        field.placeholderString = "对 \(name) 说…"
        place()
        window.makeKeyAndOrderFront(nil)
        window.makeFirstResponder(field)
    }

    func close() {
        guard isOpen else { return }
        window.orderOut(nil)
        onClose?()
    }

    func toggle(name: String) { isOpen ? close() : open(name: name) }

    func place() {
        guard let anchor = anchor() else { return }
        window.setFrameOrigin(NSPoint(x: anchor.x - window.frame.width / 2, y: anchor.y + 4))
    }

    func control(_ control: NSControl, textView: NSTextView, doCommandBy selector: Selector) -> Bool {
        if selector == #selector(NSResponder.cancelOperation(_:)) {
            close()
            return true
        }
        if selector == #selector(NSResponder.insertNewline(_:)) {
            let words = field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
            if words.isEmpty { return true }
            if let note = send(words) {
                field.placeholderString = note
            } else {
                field.stringValue = ""
                close()
            }
            return true
        }
        return false
    }
}
