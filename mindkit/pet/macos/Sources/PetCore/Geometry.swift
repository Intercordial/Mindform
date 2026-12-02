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
    /// nil when the request is none of {x, y}, {dx, dy}, {to}.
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

    /// How long walking from `a` to `b` takes, in seconds: a steady pace, a little faster over long distances.
    public static func walkTime(from a: CGRect, to b: CGRect, pace: CGFloat = 160) -> Double {
        let d = hypot(b.minX - a.minX, b.minY - a.minY)
        if d < 1 { return 0 }
        return Double(min(8, max(0.35, d / pace / max(1, sqrt(d / 600)))))
    }
}
