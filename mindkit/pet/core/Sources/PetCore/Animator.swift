// What to draw now (as `web/sprite.js`'s Player, without the drawing). Layers, of which the topmost that is active
// and that the skin has a picture for is the one drawn:
//
//   carried      `lifted`, while the owner drags the pet (picked up by the collar)
//   the passage  `arrive`, `leave`, `land`, `pop`: a state of the skin played once over everything else (`pop`
//                backwards as the pet tucks itself in)
//   walking      `walk`, while the pet walks somewhere (`move`); drawn mirrored when it walks left; its frames
//                play `walkRate` times as fast as the skin says, to keep up with the pace (Geometry.walkPace)
//   peeking      `peek` or `peek_top`, while the pet is tucked in at an edge of the screen
//   the reaction what the face plays by itself (petted, talk); `name@status` is preferred in that state
//   the expression replaces the state for its `seconds`
//   the state    idle, awake, dreaming, birth, offline, away: always there; a missing state is drawn as idle
//
// A skin without `lifted`, `land`, `walk` or `peek` shows what it would show otherwise.

import Foundation

public final class Animator {
    public struct Shown: Equatable {
        public let layer: String
        public let name: String
        public let frame: Int
        public static func == (a: Shown, b: Shown) -> Bool { a.layer == b.layer && a.name == b.name && a.frame == b.frame }
    }

    struct Layer {
        let name: String
        let since: Double
        var until: Double
    }

    public private(set) var skin: Skin
    public private(set) var status = "offline"
    public private(set) var reaction: String?
    private var reactionLayer: Layer?
    private var stateSince: Double
    private var expression: Layer?
    private var passage: (layer: Layer, backwards: Bool, onEnd: (() -> Void)?)?
    private var carried: Double?
    private var walking: Double?
    private var peeking: (name: String, since: Double)?
    /// How much faster than the skin says `walk` plays.
    public var walkRate = Geometry.walkRate
    public let clock: () -> Double

    public init(skin: Skin, clock: @escaping () -> Double = { ProcessInfo.processInfo.systemUptime }) {
        self.skin = skin
        self.clock = clock
        stateSince = clock()
    }

    public func setSkin(_ skin: Skin) {
        self.skin = skin
        stateSince = clock()
        if let e = expression, skin.expressions[e.name] == nil { expression = nil }
    }

    /// Returns whether the status changed.
    @discardableResult
    public func setStatus(_ status: String) -> Bool {
        guard status != self.status else { return false }
        self.status = status
        stateSince = clock()
        return true
    }

    /// Show an expression for its seconds; `none` ends the one showing. False when the skin has no such expression.
    @discardableResult
    public func express(_ name: String) -> Bool {
        if name == "none" {
            expression = nil
            return true
        }
        guard let anim = skin.expressions[name] else { return false }
        let now = clock()
        expression = Layer(name: name, since: now, until: now + anim.seconds)
        return true
    }

    public var expressing: String? { expression?.name }

    /// Play a state of the skin once over everything (`arrive`, `leave`, `land`, `pop`), from its last frame to its
    /// first when `backwards`, then call onEnd. False when the skin has no such state. One that is playing is ended
    /// first, without its onEnd.
    @discardableResult
    public func pass(_ name: String, backwards: Bool = false, onEnd: (() -> Void)? = nil) -> Bool {
        guard let anim = skin.states[name] else { return false }
        let now = clock()
        passage = (Layer(name: name, since: now, until: now + anim.total), backwards, onEnd)
        return true
    }

    /// End the passage that is playing, without its onEnd.
    public func endPassage() { passage = nil }

    public var passing: String? { passage?.layer.name }

    /// Play a reaction: for `seconds`, or until stopReaction when nil.
    public func react(_ name: String, seconds: Double? = nil) {
        let now = clock()
        var until = seconds.map { now + $0 } ?? .infinity
        if let anim = reactionAnim(name), !anim.loop, seconds != nil { until = now + anim.total }
        reactionLayer = Layer(name: name, since: now, until: until)
        reaction = name
    }

    public func stopReaction(_ name: String) {
        guard reaction == name else { return }
        reactionLayer = nil
        reaction = nil
    }

    /// Being carried by the owner (dragged): `lifted`.
    public func carry(_ on: Bool) { carried = on ? (carried ?? clock()) : nil }
    public var isCarried: Bool { carried != nil }

    /// Walking somewhere: `walk`.
    public func walk(_ on: Bool) { walking = on ? (walking ?? clock()) : nil }
    public var isWalking: Bool { walking != nil }

    /// Tucked in at an edge: the state `name` (peek, peek_top), or nil: out.
    public func peek(_ name: String?) {
        guard name != peeking?.name else { return }
        peeking = name.map { ($0, clock()) }
    }
    public var isPeeking: Bool { peeking != nil }

    public func has(_ state: String) -> Bool { skin.states[state] != nil }

    func reactionAnim(_ name: String) -> Animation? {
        skin.reactions["\(name)@\(status)"] ?? skin.reactions[name]
    }

    /// What to draw now, and in how many seconds the picture changes next (nil: not by itself).
    public func current() -> (shown: Shown, anim: Animation, next: Double?) {
        let now = clock()
        if let p = passage, now >= p.layer.until || skin.states[p.layer.name] == nil {
            passage = nil
            if let end = p.onEnd { DispatchQueue.main.async(execute: end) }
        }
        if let r = reactionLayer, now >= r.until {
            reactionLayer = nil
            reaction = nil
        }
        if let e = expression, now >= e.until { expression = nil }

        var layer = "state"
        var name = skin.states[status] != nil ? status : "idle"
        var anim = skin.states[name]!
        var since = stateSince
        var once = false
        var backwards = false
        var rate = 1.0
        var ends = Double.infinity
        if let since0 = carried, let a = skin.states["lifted"] {
            (layer, name, anim, since) = ("carried", "lifted", a, since0)
        } else if let p = passage, let a = skin.states[p.layer.name] {
            (layer, name, anim, since, once, ends) = ("passage", p.layer.name, a, p.layer.since, true, p.layer.until)
            backwards = p.backwards
        } else if let since0 = walking, let a = skin.states["walk"] {
            (layer, name, anim, since) = ("walking", "walk", a, since0)
            rate = max(0.1, walkRate)
        } else if let p = peeking, let a = skin.states[p.name] {
            (layer, name, anim, since) = ("peeking", p.name, a, p.since)
        } else if let r = reactionLayer, let a = reactionAnim(r.name) {
            (layer, name, anim, since, ends) = ("reaction", r.name, a, r.since, r.until)
        } else if let e = expression, let a = skin.expressions[e.name] {
            (layer, name, anim, since, ends) = ("expression", e.name, a, e.since, e.until)
        }
        let elapsed = (now - since) * rate
        var frame = anim.frame(at: elapsed, once: once)
        var next = anim.untilNext(at: elapsed, once: once).map { $0 / rate }
        if backwards {
            let at = max(0, anim.total - elapsed - 0.0001)
            frame = anim.frame(at: at, once: true)
            next = frame > 0 ? at - anim.starts[frame] + 0.0002 : nil
        }
        for until in [passage?.layer.until, reactionLayer?.until, expression?.until, ends].compactMap({ $0 }) where until.isFinite {
            next = min(next ?? .infinity, max(0.004, until - now))
        }
        return (Shown(layer: layer, name: name, frame: frame), anim, next)
    }
}
