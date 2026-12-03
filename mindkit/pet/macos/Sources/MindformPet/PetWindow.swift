// The pet's window: a borderless, transparent panel that never takes the focus, a little larger than the pet. In it:
// the pet (one frame of the skin, scaled without smoothing, mirrored while it walks left), the round buttons that
// fade in beside it when the pointer comes near, the envelope at its feet, the note where it is not (在 X 那边 and
// 呼唤), the rings of a call, and the eye above its head while a picture is taken.
//
// Where nothing is drawn the window lets the pointer through: the controller asks `solid(at:)` as the pointer moves
// and sets `ignoresMouseEvents`.
//
// Tucked in at an edge of the screen (peek), most of the window is beyond the edge: the pet is clipped to the
// visible part of the screen (`clip`), and what shows (`shown`) is where the pointer counts as near, where the
// envelope goes and what the bubble points at.

import AppKit
import PetCore
import QuartzCore

final class PetPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
    /// Where it is put, even partly off the screen or over the menu bar: tucked in at the top edge, or carried there.
    override func constrainFrameRect(_ frameRect: NSRect, to screen: NSScreen?) -> NSRect { frameRect }

    init() {
        super.init(contentRect: NSRect(x: 0, y: 0, width: 300, height: 300), styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        isOpaque = false
        backgroundColor = .clear
        hasShadow = false
        level = .floating
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
        isMovable = false // the view moves it, so that it can play `lifted` while it does
        hidesOnDeactivate = false
        acceptsMouseMovedEvents = true
        isReleasedWhenClosed = false
    }
}

/// A round button with a symbol, used beside the pet.
final class RoundButton: NSButton {
    var run: (() -> Void)?
    let size: CGFloat

    init(symbol: String, tip: String, size: CGFloat = 30, run: @escaping () -> Void) {
        self.size = size
        self.run = run
        super.init(frame: NSRect(x: 0, y: 0, width: size, height: size))
        isBordered = false
        imagePosition = .imageOnly
        setSymbol(symbol, tip: tip)
        wantsLayer = true
        layer?.cornerRadius = size / 2
        layer?.backgroundColor = NSColor(white: 1, alpha: 0.94).cgColor
        layer?.borderColor = NSColor(white: 0, alpha: 0.18).cgColor
        layer?.borderWidth = 1
        layer?.shadowOpacity = 0.15
        contentTintColor = NSColor(calibratedRed: 0.28, green: 0.32, blue: 0.45, alpha: 1)
        target = self
        action = #selector(clicked)
    }

    required init?(coder: NSCoder) { fatalError() }

    func setSymbol(_ symbol: String, tip: String) {
        image = NSImage(systemSymbolName: symbol, accessibilityDescription: tip)?.withSymbolConfiguration(.init(pointSize: size * 0.45, weight: .semibold))
        toolTip = tip
    }

    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    @objc private func clicked() { run?() }
}

protocol PetViewDelegate: AnyObject {
    /// Whether a press on the part that is stroked would stroke it now (it is here, out, awake to touch).
    var strokable: Bool { get }
    func pressed(onPet: Bool, stroking: Bool)
    func clicked(seconds: Double, onPet: Bool, stroking: Bool)
    func dragBegan()
    func dragMoved()
    func dragEnded()
    func menu() -> NSMenu
}

final class PetView: NSView {
    static let side: CGFloat = 52 // room beside the pet for the buttons
    static let top: CGFloat = 46 // room above it for the eye and the rings

    weak var delegate: PetViewDelegate?
    let sprite = CALayer()
    private let holder = CALayer() // the sprite's frame: clips it to the screen while it is tucked in
    /// While tucked in: the part of the view on the screen (the rest is clipped), and what shows of the pet.
    private(set) var clip: CGRect?
    private(set) var shown: CGRect?
    private(set) var petRect = CGRect.zero
    private(set) var anim: Animation?
    private(set) var frameIndex = 0
    private(set) var mirrored = false
    private var cell = (w: 1, h: 1)
    var scale: CGFloat = 4

    // controls
    var buttons: [String: RoundButton] = [:]
    var order: [String] = [] // which buttons are offered now, top first
    private(set) var hovering = false
    var buttonsLeft = false
    let envelope: RoundButton
    let note = NSView()
    let noteLabel = NSTextField(labelWithString: "")
    let noteCall = NSButton(title: "呼唤", target: nil, action: nil)
    let eye = NSImageView()
    private let rings = CALayer()

    // the press in progress
    private var press: (at: NSPoint, origin: NSPoint, time: Date, onPet: Bool, stroking: Bool)?
    private(set) var dragging = false
    var pressing: Bool { press != nil }
    /// Whether the press in progress strokes the pet (it began on the part that is stroked), rather than carrying it.
    var stroking: Bool { press?.stroking ?? false }

    init(envelope: RoundButton) {
        self.envelope = envelope
        super.init(frame: .zero)
        wantsLayer = true
        layer?.masksToBounds = false
        sprite.magnificationFilter = .nearest
        sprite.minificationFilter = .nearest
        sprite.actions = ["contents": NSNull(), "transform": NSNull(), "bounds": NSNull(), "position": NSNull(), "opacity": NSNull()]
        holder.masksToBounds = true
        holder.actions = ["bounds": NSNull(), "position": NSNull(), "frame": NSNull()]
        holder.addSublayer(sprite)
        layer?.addSublayer(rings)
        layer?.addSublayer(holder)

        envelope.alphaValue = 0
        envelope.isHidden = true
        addSubview(envelope)

        note.wantsLayer = true
        note.layer?.cornerRadius = 9
        note.layer?.backgroundColor = NSColor(white: 1, alpha: 0.9).cgColor
        note.layer?.borderColor = NSColor(white: 0, alpha: 0.15).cgColor
        note.layer?.borderWidth = 1
        noteLabel.font = .systemFont(ofSize: 11)
        noteLabel.textColor = NSColor(white: 0.25, alpha: 1)
        noteLabel.lineBreakMode = .byTruncatingMiddle
        noteCall.isBordered = false
        noteCall.font = .systemFont(ofSize: 11, weight: .semibold)
        noteCall.contentTintColor = NSColor(calibratedRed: 0.2, green: 0.4, blue: 0.85, alpha: 1)
        note.addSubview(noteLabel)
        note.addSubview(noteCall)
        note.isHidden = true
        addSubview(note)

        eye.imageScaling = .scaleProportionallyUpOrDown
        eye.contentTintColor = NSColor(calibratedRed: 0.85, green: 0.2, blue: 0.25, alpha: 1)
        eye.wantsLayer = true
        eye.layer?.backgroundColor = NSColor(white: 1, alpha: 0.92).cgColor
        eye.layer?.cornerRadius = 11
        eye.alphaValue = 0
        addSubview(eye)
    }

    required init?(coder: NSCoder) { fatalError() }

    override var isFlipped: Bool { false }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

    /// Lay the window out for a pet of `cell` image pixels at `scale`. The window's bottom left moves so that the pet's
    /// feet stay where they were.
    func fit(cell: (w: Int, h: Int), scale: CGFloat) {
        self.cell = cell
        self.scale = scale
        let pw = CGFloat(cell.w) * scale
        let ph = CGFloat(cell.h) * scale
        let column = CGFloat(5 * 30 + 4 * 8) // the buttons, one above the other
        let size = NSSize(width: pw + 2 * PetView.side, height: max(ph, column) + PetView.top)
        let feet = window.map { $0.frame.origin.x + petRect.minX } ?? 0
        let ground = window?.frame.origin.y ?? 0
        petRect = CGRect(x: PetView.side, y: 0, width: pw, height: ph)
        if let window {
            window.setFrame(NSRect(x: feet - PetView.side, y: ground, width: size.width, height: size.height), display: true)
        }
        setFrameSize(size)
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        sprite.bounds = CGRect(origin: .zero, size: petRect.size)
        sprite.position = CGPoint(x: petRect.midX, y: petRect.midY)
        CATransaction.commit()
        tuck(clip: clip, shown: shown)
    }

    /// Tucked in (the part of the view on the screen, and what shows of the pet, in the view), or out (nil, nil).
    func tuck(clip: CGRect?, shown: CGRect?) {
        self.clip = clip
        self.shown = shown
        let r = clip.map { $0.intersection(bounds) } ?? bounds
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        holder.frame = r.isNull ? .zero : r
        holder.bounds = r.isNull ? .zero : r // the sprite keeps the view's coordinates
        CATransaction.commit()
        layoutControls()
    }

    /// Show one frame. `mirror`: drawn mirrored (walking left).
    func show(_ anim: Animation, frame: Int, mirror: Bool) {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        if self.anim !== anim || frameIndex != frame { sprite.contents = anim.frames[min(frame, anim.frames.count - 1)] }
        if mirror != mirrored { sprite.transform = mirror ? CATransform3DMakeScale(-1, 1, 1) : CATransform3DIdentity }
        CATransaction.commit()
        self.anim = anim
        frameIndex = frame
        mirrored = mirror
    }

    func dim(_ on: Bool) {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        sprite.opacity = on ? 0.5 : 1
        CATransaction.commit()
    }

    // -- what the pointer is over

    /// The point of the pet's cell (image pixels, y from the top) under a point of the view.
    func cellPoint(_ p: NSPoint) -> (Int, Int)? {
        guard petRect.contains(p) else { return nil }
        var x = Int(floor((p.x - petRect.minX) / scale))
        let y = Int(floor((petRect.maxY - p.y) / scale))
        if mirrored { x = cell.w - 1 - x }
        return (x, y)
    }

    func onPet(_ p: NSPoint) -> Bool {
        if let clip, !clip.contains(p) { return false }
        guard let anim, let (x, y) = cellPoint(p), alphaValue > 0.05, sprite.opacity > 0 else { return false }
        return anim.opaque(frame: frameIndex, x: x, y: y)
    }

    /// Whether a point of the view is on the part of the pet that is stroked (the skin's `touch`). With no such part
    /// set, the whole pet is.
    func onStrokeArea(_ p: NSPoint) -> Bool {
        guard onPet(p), let (x, y) = cellPoint(p) else { return false }
        guard let strokeArea else { return true }
        return strokeArea.contains(CGPoint(x: Double(x) + 0.5, y: Double(y) + 0.5))
    }

    /// The pointer over a point of the view: a pointing hand where a press strokes the pet, an open hand where it
    /// carries it, a closed hand while carrying; nil off the pet.
    func cursor(at p: NSPoint, strokable: Bool) -> NSCursor? {
        if dragging { return .closedHand }
        if pressing { return stroking ? .pointingHand : .closedHand }
        guard onPet(p) else { return nil }
        if strokeArea == nil { return .pointingHand } // no part set: a click strokes, a drag carries, anywhere
        return strokable && onStrokeArea(p) ? .pointingHand : .openHand
    }

    /// Whether the window should take the pointer at a point of the view: a control that shows, or the pet's picture.
    func solid(at p: NSPoint, wholePet: Bool) -> Bool {
        if pressing { return true }
        for view in [envelope, note, eye] + Array(buttons.values) where !view.isHidden && view.alphaValue > 0.3 && view.frame.contains(p) {
            return view !== eye
        }
        if alphaValue < 0.05 { return false }
        if let shown, wholePet { return shown.contains(p) }
        return wholePet ? petRect.contains(p) : onPet(p)
    }

    /// Whether the pointer is near enough for the buttons to show.
    func near(_ p: NSPoint) -> Bool {
        if let shown { return shown.insetBy(dx: -30, dy: -30).contains(p) }
        if petRect.insetBy(dx: -26, dy: -22).contains(p) { return true }
        return hovering && buttons.values.contains { !$0.isHidden && $0.frame.insetBy(dx: -12, dy: -12).contains(p) }
    }

    // -- the controls

    func setButtons(_ ids: [String]) {
        order = ids
        for (id, button) in buttons where !ids.contains(id) {
            button.isHidden = true
            button.alphaValue = 0
        }
        layoutControls()
        hover(hovering, animated: false)
    }

    func hover(_ on: Bool, animated: Bool = true) {
        hovering = on
        NSAnimationContext.runAnimationGroup { ctx in
            ctx.duration = animated ? (on ? 0.16 : 0.3) : 0
            for id in order {
                guard let button = buttons[id] else { continue }
                if on { button.isHidden = false }
                button.animator().alphaValue = on ? 1 : 0
            }
        } completionHandler: { [weak self] in
            guard let self, !self.hovering else { return }
            for button in self.buttons.values { button.isHidden = true }
        }
    }

    func layoutControls() {
        let size: CGFloat = 30
        let gap: CGFloat = 8
        let shown = order.compactMap { buttons[$0] }
        let total = CGFloat(shown.count) * size + CGFloat(max(0, shown.count - 1)) * gap
        let x = buttonsLeft ? petRect.minX - 10 - size : petRect.maxX + 10
        var y = min(petRect.midY + total / 2, bounds.height - 2) - size
        for button in shown {
            button.frame = NSRect(x: x, y: y, width: size, height: size)
            if button.superview == nil { addSubview(button) }
            y -= size + gap
        }
        envelope.frame = NSRect(x: petRect.maxX - envelope.size - 2, y: 4, width: envelope.size, height: envelope.size)
        if let shown = self.shown { // beside what shows, on the side of the screen
            let room = clip ?? bounds
            let x = shown.maxX + 4 + envelope.size <= room.maxX ? shown.maxX + 4 : shown.minX - 4 - envelope.size
            envelope.frame.origin = NSPoint(x: x, y: max(room.minY + 2, shown.minY))
        }
        layoutNote()
        let anchor = anchorPoint()
        eye.frame = NSRect(x: anchor.x - 15, y: min(anchor.y + 6, bounds.height - 26), width: 30, height: 22)
        rings.frame = bounds
    }

    var noteAt = CGPoint.zero // the skin's `note`, in image pixels
    /// The skin's `touch`, in image pixels (y from the top): pressing there strokes the pet, pressing elsewhere on it
    /// carries it. Nil when the skin does not set it: then a click anywhere strokes and a drag anywhere carries.
    var strokeArea: CGRect?
    var bubbleAt = CGPoint.zero // the skin's `bubble`, in image pixels

    /// The point the bubble points at, in the view.
    func anchorPoint() -> NSPoint {
        if let shown { return NSPoint(x: shown.midX, y: shown.maxY) }
        return NSPoint(x: petRect.minX + bubbleAt.x * scale, y: petRect.maxY - bubbleAt.y * scale)
    }

    func setNote(_ text: String, call: String, canCall: Bool) {
        noteLabel.stringValue = text
        let color = canCall ? NSColor(calibratedRed: 0.2, green: 0.4, blue: 0.85, alpha: 1) : NSColor(white: 0.45, alpha: 1)
        noteCall.attributedTitle = NSAttributedString(string: call, attributes: [.font: NSFont.systemFont(ofSize: 11, weight: .semibold), .foregroundColor: color])
        noteCall.isEnabled = canCall
        layoutNote()
    }

    private func layoutNote() {
        noteLabel.sizeToFit()
        noteCall.sizeToFit()
        let w = min(bounds.width - 4, noteLabel.frame.width + noteCall.frame.width + 22)
        let h: CGFloat = 22
        let cx = petRect.minX + noteAt.x * scale
        let bottom = petRect.maxY - noteAt.y * scale
        let x = min(max(2, cx - w / 2), bounds.width - w - 2)
        note.frame = NSRect(x: x, y: bottom, width: w, height: h)
        let labelW = max(10, w - noteCall.frame.width - 22)
        noteLabel.frame = NSRect(x: 8, y: (h - noteLabel.frame.height) / 2, width: labelW, height: noteLabel.frame.height)
        noteCall.frame = NSRect(x: w - noteCall.frame.width - 6, y: (h - noteCall.frame.height) / 2, width: noteCall.frame.width, height: noteCall.frame.height)
    }

    /// The rings around the empty chair while a call waits.
    func ring(_ on: Bool) {
        if !on {
            rings.sublayers?.forEach { $0.removeFromSuperlayer() }
            return
        }
        guard rings.sublayers?.isEmpty ?? true else { return }
        let center = CGPoint(x: petRect.midX, y: petRect.minY + petRect.height * 0.3)
        for i in 0..<3 {
            let ring = CAShapeLayer()
            let r = petRect.width * 0.32
            ring.path = CGPath(ellipseIn: CGRect(x: -r, y: -r * 0.45, width: 2 * r, height: 0.9 * r), transform: nil)
            ring.position = center
            ring.fillColor = nil
            ring.strokeColor = NSColor(calibratedRed: 0.45, green: 0.6, blue: 0.95, alpha: 0.8).cgColor
            ring.lineWidth = 2
            ring.opacity = 0
            let grow = CABasicAnimation(keyPath: "transform.scale")
            grow.fromValue = 0.4
            grow.toValue = 1.5
            let fade = CABasicAnimation(keyPath: "opacity")
            fade.fromValue = 0.9
            fade.toValue = 0
            let both = CAAnimationGroup()
            both.animations = [grow, fade]
            both.duration = 2.1
            both.repeatCount = .infinity
            both.beginTime = CACurrentMediaTime() + Double(i) * 0.7
            ring.add(both, forKey: "ring")
            rings.addSublayer(ring)
        }
    }

    /// The eye above the pet's head while a picture is taken: `symbol` eye.fill (the screen) or camera.fill.
    func showEye(_ symbol: String?) {
        if let symbol { eye.image = NSImage(systemSymbolName: symbol, accessibilityDescription: "正在看")?.withSymbolConfiguration(.init(pointSize: 13, weight: .bold)) }
        NSAnimationContext.runAnimationGroup { ctx in
            ctx.duration = 0.2
            eye.animator().alphaValue = symbol == nil ? 0 : 1
        }
    }

    func hop(_ view: NSView) {
        guard let layer = view.layer else { return }
        let hop = CAKeyframeAnimation(keyPath: "transform.translation.y")
        hop.values = [0, 8, 0, 4, 0]
        hop.duration = 0.6
        layer.add(hop, forKey: "hop")
    }

    // -- the pointer

    override func mouseDown(with event: NSEvent) {
        let p = convert(event.locationInWindow, from: nil)
        let on = onPet(p)
        // a press on the part that is stroked strokes it however the pointer moves; with no part set, it strokes
        // only if it does not become a drag (so it is not counted as stroking while it may still)
        let stroking = on && strokeArea != nil && onStrokeArea(p) && (delegate?.strokable ?? false)
        press = (NSEvent.mouseLocation, window?.frame.origin ?? .zero, Date(), on, stroking)
        dragging = false
        delegate?.pressed(onPet: on, stroking: stroking || (on && strokeArea == nil))
    }

    override func mouseDragged(with event: NSEvent) {
        guard let press, let window, !press.stroking else { return }
        let now = NSEvent.mouseLocation
        let dx = now.x - press.at.x
        let dy = now.y - press.at.y
        if !dragging {
            guard hypot(dx, dy) > 4 else { return }
            dragging = true
            delegate?.dragBegan()
        }
        window.setFrameOrigin(NSPoint(x: press.origin.x + dx, y: press.origin.y + dy))
        delegate?.dragMoved()
    }

    override func mouseUp(with event: NSEvent) {
        guard let press else { return }
        self.press = nil
        if dragging {
            dragging = false
            delegate?.dragEnded()
        } else {
            let seconds = max(0.1, (Date().timeIntervalSince(press.time) * 10).rounded() / 10)
            delegate?.clicked(seconds: seconds, onPet: press.onPet, stroking: press.stroking || (press.onPet && strokeArea == nil))
        }
    }

    override func rightMouseDown(with event: NSEvent) {
        guard let delegate else { return }
        NSMenu.popUpContextMenu(delegate.menu(), with: event, for: self)
    }
}
