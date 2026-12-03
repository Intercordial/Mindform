// Several Mindforms on one desktop (docs/Embodiment.md, 一张桌面，几位住客): each connection of the Mac app is a guest.
// What the owner types goes to every guest that is here; what a guest says (its bubble) is passed to the others that
// are here as `heard`; and each is told who else is on the desktop (`company`). Here: what of that can be tested
// without a screen.

import CoreGraphics
import Foundation

public enum Company {
    /// What a guest hears another say: `heard` `{"from", "text"}`.
    public static func heard(from name: String, text: String) -> [String: Any] {
        ["from": name, "text": text]
    }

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
