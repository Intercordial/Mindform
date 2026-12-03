// Several Mindforms on one desktop (docs/Embodiment.md, 一张桌面，几位住客): each connection of the Mac app is a guest.
// What the owner types goes to every guest that is here; what a guest says (its bubble) is passed to the others that
// are here as `heard`; and each is told who else is on the desktop (`company`). Here: what of that can be tested
// without a screen.

import CoreGraphics
import Foundation

/// The words passed between guests, counted: two Mindforms that talk with no one there burn the usage of both. After
/// `limit` passed in a row with no word or touch of the owner's (on any guest), nothing more is passed until there
/// is one; when the next is held back, every guest here is told once (`heard` `{"paused": true}`).
public struct Relay {
    public enum Verdict: Equatable {
        case pass // pass it on to the others
        case pause // hold it back, and tell every guest here that nothing more is passed on (once)
        case hold // hold it back: already paused
        case alone // no one else here to hear it: nothing passed, nothing counted
    }

    public static let defaultLimit = 8
    public let limit: Int
    /// Passed in a row since the owner last spoke or touched a guest.
    public private(set) var passed = 0
    public private(set) var paused = false

    public init(limit: Int = Relay.defaultLimit) {
        self.limit = limit
    }

    /// The owner typed, or stroked or carried a guest: the guests may talk again.
    public mutating func owner() {
        passed = 0
        paused = false
    }

    /// A guest said something, and `listeners` others are here to hear it.
    public mutating func said(listeners: Int) -> Verdict {
        guard listeners > 0 else { return .alone }
        if paused { return .hold }
        if passed >= limit {
            paused = true
            return .pause
        }
        passed += 1
        return .pass
    }
}

public enum Company {
    /// What a guest hears another say: `heard` `{"from", "text"}`.
    public static func heard(from name: String, text: String) -> [String: Any] {
        ["from": name, "text": text]
    }

    /// What every guest here hears when the guests' words are no longer passed on.
    public static let paused: [String: Any] = ["paused": true]

    /// One of the others on the desktop, in `company`: her name, whether her Mindform is here (not an empty chair),
    /// and where she is, as in `where` (points from the top left of the main screen).
    public static func other(name: String, here: Bool, rect: CGRect, top: CGFloat) -> [String: Any] {
        var d = Geometry.json(rect, top: top)
        d["name"] = name
        d["here"] = here
        return d
    }

    /// `company` `{"others": [...]}`.
    public static func data(_ others: [[String: Any]]) -> [String: Any] {
        ["others": others]
    }

    /// Whether two `company`s say the same (to send one only when it changed).
    public static func same(_ a: [String: Any]?, _ b: [String: Any]) -> Bool {
        guard let a else { return false }
        return NSDictionary(dictionary: a).isEqual(to: b)
    }

    /// The name a guest goes by: the Mindform's, as the module gives it (`state`, `presence`), else the skin's.
    public static func name(_ candidates: [Any?]) -> String {
        for c in candidates {
            if let s = (c as? String)?.trimmingCharacters(in: .whitespacesAndNewlines), !s.isEmpty { return s }
        }
        return "Mindform"
    }
}
