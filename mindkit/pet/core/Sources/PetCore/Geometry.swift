// Where the pet is on the screens, and where `move` takes it. AppKit counts from the bottom left of the main screen,
// upwards; what the Mindform is told (`where`) and asks for (`move`) counts from the top left of the main screen,
// downwards, in points, as a screenshot does.

import CoreGraphics
import Foundation

public struct ScreenInfo {
    public let id: String
    public let name: String
    public let frame: CGRect // AppKit's coordinates
    public let visible: CGRect // without the menu bar and the Dock
    public let scale: Double

    public init(id: String, name: String, frame: CGRect, visible: CGRect, scale: Double) {
        self.id = id
        self.name = name
        self.frame = frame
        self.visible = visible
        self.scale = scale
    }
}

public enum Geometry {
    /// A rectangle of AppKit's as the Mindform reads it: from the top left of the main screen (height `top`).
    public static func flip(_ r: CGRect, top: CGFloat) -> CGRect {
        CGRect(x: r.minX, y: top - r.maxY, width: r.width, height: r.height)
    }

    public static func json(_ r: CGRect, top: CGFloat) -> [String: Any] {
        let f = flip(r, top: top)
        return ["x": round(f.minX), "y": round(f.minY), "w": round(f.width), "h": round(f.height)]
    }

    public static func json(_ s: ScreenInfo, top: CGFloat) -> [String: Any] {
        ["id": s.id, "name": s.name, "frame": json(s.frame, top: top), "visible": json(s.visible, top: top), "scale": s.scale]
    }

    /// The screen a rectangle is on: the one that holds its centre, else the nearest.
    public static func screen(of r: CGRect, among screens: [ScreenInfo]) -> ScreenInfo? {
        let c = CGPoint(x: r.midX, y: r.midY)
        if let s = screens.first(where: { $0.frame.contains(c) }) { return s }
        return screens.min { distance(c, $0.frame) < distance(c, $1.frame) }
    }

    static func distance(_ p: CGPoint, _ r: CGRect) -> CGFloat {
        let dx = max(r.minX - p.x, 0, p.x - r.maxX)
        let dy = max(r.minY - p.y, 0, p.y - r.maxY)
        return hypot(dx, dy)
    }

    /// `r` moved as little as can be to lie inside `bounds` (as much of it as fits).
    public static func clamp(_ r: CGRect, into bounds: CGRect) -> CGRect {
        var o = r.origin
        o.x = min(max(o.x, bounds.minX), max(bounds.minX, bounds.maxX - r.width))
        o.y = min(max(o.y, bounds.minY), max(bounds.minY, bounds.maxY - r.height))
        return CGRect(origin: o, size: r.size)
    }

    /// Where a `move` takes the pet, at `pet` now: the rectangle it ends at, inside the visible part of a screen.
    /// nil when the request is none of {x, y}, {dx, dy}, {to} ({peek} is the controller's: see `outside`).
    public static func target(of request: [String: Any], pet: CGRect, screens: [ScreenInfo], top: CGFloat) -> CGRect? {
        guard let here = screen(of: pet, among: screens) else { return nil }
        let number = { (key: String) -> CGFloat? in (request[key] as? NSNumber).flatMap { CFGetTypeID($0) == CFBooleanGetTypeID() ? nil : CGFloat($0.doubleValue) } }
        var goal = pet
        if let x = number("x"), let y = number("y") {
            goal.origin = CGPoint(x: x, y: top - y - pet.height) // the top left the Mindform gave, in AppKit's terms
        } else if let dx = number("dx"), let dy = number("dy") {
            goal.origin = CGPoint(x: pet.minX + dx, y: pet.minY - dy)
        } else if let to = request["to"] as? String {
            let v = here.visible
            switch to {
            case "left": goal.origin.x = v.minX
            case "right": goal.origin.x = v.maxX - pet.width
            case "center": goal.origin = CGPoint(x: v.midX - pet.width / 2, y: v.midY - pet.height / 2)
            case "bottom": goal.origin.y = v.minY
            default: return nil
            }
        } else {
            return nil
        }
        let on = screen(of: goal, among: screens) ?? here
        return clamp(goal, into: on.visible)
    }

    /// How fast the pet walks, in points a second (a little faster over long distances): the one place to change it.
    public static let walkPace: CGFloat = 440
    /// The pace a skin's `walk` is drawn for: its frames play `walkPace / walkGait` times as fast, so the feet keep up.
    public static let walkGait: CGFloat = 160
    public static var walkRate: Double { Double(walkPace / walkGait) }

    /// How long walking from `a` to `b` takes, in seconds: a steady pace, a little faster over long distances.
    public static func walkTime(from a: CGRect, to b: CGRect, pace: CGFloat = walkPace) -> Double {
        let d = hypot(b.minX - a.minX, b.minY - a.minY)
        if d < 1 { return 0 }
        return Double(min(8, max(0.25, d / pace / max(1, sqrt(d / 600)))))
    }

    // -- tucked in at an edge of the screen (peek)
    //
    // `shown` is what shows of the pet tucked in: a rectangle of the cell, in its pixels from the top left, as drawn
    // for the left edge (the skin's `peek`); at the right edge the picture is mirrored. `cell` is the cell's size in
    // pixels; the pet's rectangle is the cell at its scale.

    /// Where the pet stands when it is out at an edge: the cell against the edge, inside the visible part, at the
    /// place along the edge where `pet` is.
    public static func outside(_ edge: Edge, pet: CGRect, visible v: CGRect) -> CGRect {
        var r = pet
        switch edge {
        case .left: r.origin.x = v.minX
        case .right: r.origin.x = v.maxX - r.width
        case .top: r.origin.y = v.maxY - r.height
        }
        return clamp(r, into: v)
    }

    /// The pet's rectangle tucked in at an edge, from where it is out (`out`): what shows is flush with the edge of
    /// the visible part and inside it along the edge; the rest is beyond the edge.
    public static func tucked(_ edge: Edge, out: CGRect, shown s: CGRect, cell: CGSize, visible v: CGRect) -> CGRect {
        let k = out.width / max(1, cell.width) // points a pixel
        var r = out
        switch edge {
        case .left: r.origin.x = v.minX - s.minX * k
        case .right: r.origin.x = v.maxX - (cell.width - s.minX) * k
        case .top: r.origin.y = v.maxY - (cell.height - s.minY) * k
        }
        if edge == .top {
            let lo = v.minX - s.minX * k, hi = v.maxX - s.maxX * k
            r.origin.x = min(max(r.origin.x, lo), max(lo, hi))
        } else {
            let lo = v.minY - (cell.height - s.maxY) * k, hi = v.maxY - (cell.height - s.minY) * k
            r.origin.y = min(max(r.origin.y, lo), max(lo, hi))
        }
        return r
    }

    /// The edge of the visible part that a pet set down at `pet` is against: what is drawn of it (`body`, cell
    /// pixels) reaches the edge, or comes within `slack` points of it. The one it goes furthest over; nil: none.
    public static func edge(at pet: CGRect, body b: CGRect, cell: CGSize, visible v: CGRect, slack: CGFloat = 6) -> Edge? {
        let k = pet.width / max(1, cell.width)
        let over: [(Edge, CGFloat)] = [
            (.left, v.minX - (pet.minX + b.minX * k)),
            (.right, pet.minX + b.maxX * k - v.maxX),
            (.top, pet.maxY - b.minY * k - v.maxY),
        ]
        guard let most = over.max(by: { $0.1 < $1.1 }), most.1 >= -slack else { return nil }
        return most.0
    }

    /// What shows of a skin without `peek` (`peek_top`) tucked in: the part of its `idle` (`body`) nearest the
    /// screen, two fifths of its width at a side (as drawn for the left edge), a third of its height at the top.
    public static func shownWithout(_ edge: Edge, body b: CGRect) -> CGRect {
        switch edge {
        case .left, .right:
            let w = max(1, (b.width * 0.4).rounded())
            return CGRect(x: b.maxX - w, y: b.minY, width: w, height: b.height)
        case .top:
            let h = max(1, (b.height / 3).rounded())
            return CGRect(x: b.minX, y: b.maxY - h, width: b.width, height: h)
        }
    }
}

/// An edge of the screen the pet can tuck itself in at.
public enum Edge: String, CaseIterable {
    case left, right, top

    /// The skin's states for it: tucked in, and jumping out.
    public var peek: String { self == .top ? "peek_top" : "peek" }
    public var pop: String { self == .top ? "pop_top" : "pop" }
    /// The skin draws the left edge; the right is its mirror image.
    public var mirrored: Bool { self == .right }
}
