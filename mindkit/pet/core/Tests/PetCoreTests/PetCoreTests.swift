// `swift test` with the Command Line Tools: Swift Testing (XCTest comes only with Xcode).

import CoreGraphics
import Foundation
import ImageIO
import Testing
@testable import PetCore

@Suite struct Addresses {
    @Test func theKeyIsTakenOutOfAnAddress() {
        let (url, key) = Address.split("example-host:8716/?key=abc")
        #expect(url == "ws://example-host:8716/")
        #expect(key == "abc")
        #expect(Address.split(" ws://10.0.0.2:8716 ").key == nil)
    }

    @Test func theEndpointCarriesTheKeyEncoded() {
        let url = Address.endpoint(url: "http://h:1/", key: "s3cret+key/==")
        #expect(url?.absoluteString == "ws://h:1/?key=s3cret%2Bkey%2F%3D%3D")
        #expect(Address.endpoint(url: "ftp://h/", key: "k") == nil)
        #expect(Address.endpoint(url: "", key: "k") == nil)
    }

    @Test func aDeviceNameBecomesAPlace() {
        #expect(Address.defaultPlace("Alices-MacBook-Pro.local") == "alices-macbook-pro")
        #expect(Address.defaultPlace("  ") == nil)
        #expect(Address.place(set: "MAC", hostname: "x.local") == "MAC")
        #expect(Address.place(set: "not a name", hostname: "x.local") == "x")
        #expect(!Address.isPlace("天"))
    }
}

@Suite struct Patchbay {
    @Test func mediaTypes() {
        #expect(MediaType.covers("application/json", "application/json"))
        #expect(MediaType.covers("*/*", "image/jpeg"))
        #expect(MediaType.covers("text/*", "text/plain"))
        #expect(!MediaType.covers("text/plain", "application/json"))
        #expect(MediaType.isJSON("application/vnd.x+json"))
    }

    @Test func portsOfAHello() {
        #expect(readPorts([["id": "say", "types": ["text/plain"]]])?["say"] == ["text/plain"])
        #expect(readPorts([["id": "a b", "types": ["text/plain"]]]) == nil)
        #expect(readPorts(nil)?.isEmpty == true)
        #expect(readSignal(["type": "text/plain", "data": 5]) == nil)
        #expect(readSignal(["type": "application/json", "data": ["a": 1], "time": 2.5])?.time == 2.5)
    }
}

/// A strip of `frames` cells of w×h, each with one opaque pixel at (frame, 0).
func strip(_ frames: Int, _ w: Int, _ h: Int) -> String {
    let ctx = CGContext(data: nil, width: w * frames, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                        space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    ctx.setFillColor(CGColor(red: 1, green: 0, blue: 0, alpha: 1))
    for f in 0..<frames { ctx.fill(CGRect(x: f * w + f, y: h - 1, width: 1, height: 1)) } // the top row
    let data = NSMutableData()
    let dest = CGImageDestinationCreateWithData(data, "public.png" as CFString, 1, nil)!
    CGImageDestinationAddImage(dest, ctx.makeImage()!, nil)
    CGImageDestinationFinalize(dest)
    return (data as Data).base64EncodedString()
}

func skin(_ states: [String: Any]) throws -> Skin {
    var files: [String: Any] = [:]
    var table: [String: Any] = [:]
    for (name, frames) in states {
        files["\(name).png"] = strip(frames as! Int, 4, 3)
        table[name] = ["file": "\(name).png", "frames": frames, "fps": 10, "loop": name != "land"]
    }
    return try Skin.build(["hash": "h", "manifest": ["format": 1, "cell": [4, 3], "scale": 2, "states": table, "expressions": [:]], "files": files])
}

@Suite struct Skins {
    @Test func framesAndTheirAlpha() throws {
        let s = try skin(["idle": 3])
        let idle = try #require(s.states["idle"])
        #expect(idle.frames.count == 3)
        #expect(idle.opaque(frame: 1, x: 1, y: 0))
        #expect(!idle.opaque(frame: 1, x: 0, y: 0))
        #expect(!idle.opaque(frame: 1, x: 1, y: 1))
        #expect(idle.frame(at: 0.15) == 1)
        #expect(idle.frame(at: 0.35) == 0) // it loops
        #expect(s.touch == [0, 0, 4, 3])
        #expect(!s.touchSet)
    }

    @Test func aSkinWithoutIdleIsRefused() {
        #expect(throws: SkinError.self) { try skin(["awake": 1]) }
    }

    @Test func liftedAndWalkAreUsedWhenTheSkinHasThem() throws {
        var t = 0.0
        let a = Animator(skin: try skin(["idle": 2, "lifted": 2, "walk": 4, "land": 2]), clock: { t })
        a.setStatus("idle")
        #expect(a.current().shown.name == "idle")
        a.walk(true)
        #expect(a.current().shown.name == "walk")
        a.carry(true)
        #expect(a.current().shown.layer == "carried")
        a.carry(false)
        a.walk(false)
        #expect(a.pass("land"))
        #expect(a.current().shown.name == "land")
        t = 1
        #expect(a.current().shown.name == "idle")
    }

    @Test func withoutThemThePetShowsWhatItWouldOtherwise() throws {
        let a = Animator(skin: try skin(["idle": 2]), clock: { 0 })
        a.carry(true)
        a.walk(true)
        #expect(a.current().shown.name == "idle")
        #expect(!a.pass("land"))
    }
}

@Suite struct Walking {
    let main = ScreenInfo(id: "1", name: "main", frame: CGRect(x: 0, y: 0, width: 1000, height: 800),
                          visible: CGRect(x: 0, y: 50, width: 1000, height: 725), scale: 2)
    let pet = CGRect(x: 100, y: 100, width: 200, height: 200)

    @Test func aPlaceGivenFromTheTopLeft() {
        let r = Geometry.target(of: ["x": 10, "y": 20], pet: pet, screens: [main], top: 800)
        #expect(r == CGRect(x: 10, y: 575, width: 200, height: 200)) // clamped below the menu bar
        #expect(Geometry.json(r!, top: 800)["y"] as? CGFloat == 25)
    }

    @Test func byNameAndBySteps() {
        #expect(Geometry.target(of: ["to": "right"], pet: pet, screens: [main], top: 800)?.minX == 800)
        #expect(Geometry.target(of: ["to": "bottom"], pet: pet, screens: [main], top: 800)?.minY == 50)
        #expect(Geometry.target(of: ["dx": -500, "dy": 0], pet: pet, screens: [main], top: 800)?.minX == 0)
        #expect(Geometry.target(of: ["to": "up"], pet: pet, screens: [main], top: 800) == nil)
    }

    @Test func walkingTakesTime() {
        #expect(Geometry.walkTime(from: pet, to: pet) == 0)
        let far = Geometry.walkTime(from: pet, to: pet.offsetBy(dx: 700, dy: 0))
        #expect(far > 1 && far < 2)
        let near = Geometry.walkTime(from: pet, to: pet.offsetBy(dx: 300, dy: 0))
        #expect(abs(near - 300 / Double(Geometry.walkPace)) < 0.001)
    }

    @Test func sheWalksTwoAndAHalfToThreeTimesAsFastAsAtFirstAndHerFeetKeepUp() {
        #expect(Geometry.walkPace >= 2.5 * 160 && Geometry.walkPace <= 3 * 160)
        #expect(Geometry.walkTime(from: pet, to: pet.offsetBy(dx: 1000, dy: 0)) < Geometry.walkTime(from: pet, to: pet.offsetBy(dx: 1000, dy: 0), pace: 160) / 2.5)
        #expect(abs(Geometry.walkRate - Double(Geometry.walkPace / 160)) < 0.0001)
    }
}

@Suite struct Tucking {
    // the main screen of a laptop: the menu bar above (38) and the Dock below (50)
    let main = ScreenInfo(id: "1", name: "main", frame: CGRect(x: 0, y: 0, width: 1512, height: 982),
                          visible: CGRect(x: 0, y: 50, width: 1512, height: 894), scale: 2)
    let cell = CGSize(width: 56, height: 56)
    let peek = CGRect(x: 1, y: 8, width: 16, height: 26) // what the skin's peek draws, at the left of the cell
    let body = CGRect(x: 13, y: 8, width: 30, height: 46) // what idle draws
    let pet = CGRect(x: 600, y: 300, width: 224, height: 224) // the cell at scale 4

    @Test func outAtAnEdgeTheCellIsAgainstItInsideTheVisiblePart() {
        #expect(Geometry.outside(.left, pet: pet, visible: main.visible) == CGRect(x: 0, y: 300, width: 224, height: 224))
        #expect(Geometry.outside(.right, pet: pet, visible: main.visible) == CGRect(x: 1288, y: 300, width: 224, height: 224))
        #expect(Geometry.outside(.top, pet: pet, visible: main.visible) == CGRect(x: 600, y: 720, width: 224, height: 224))
        #expect(Geometry.outside(.left, pet: pet.offsetBy(dx: 0, dy: -400), visible: main.visible).minY == 50) // above the Dock
    }

    @Test func tuckedInWhatShowsIsFlushWithTheEdge() {
        let left = Geometry.tucked(.left, out: Geometry.outside(.left, pet: pet, visible: main.visible), shown: peek, cell: cell, visible: main.visible)
        #expect(left == CGRect(x: -4, y: 300, width: 224, height: 224)) // the first column drawn is at the edge
        #expect(left.minX + peek.minX * 4 == main.visible.minX)

        let right = Geometry.tucked(.right, out: Geometry.outside(.right, pet: pet, visible: main.visible), shown: peek, cell: cell, visible: main.visible)
        #expect(right.minX + (cell.width - peek.minX) * 4 == main.visible.maxX) // mirrored: its first column is the last
        #expect(right.minX == CGFloat(1512 - 55 * 4))

        let top = Geometry.tucked(.top, out: Geometry.outside(.top, pet: pet, visible: main.visible), shown: peek, cell: cell, visible: main.visible)
        #expect(top.maxY - peek.minY * 4 == main.visible.maxY) // below the menu bar
        #expect(top.minX == 600)
    }

    @Test func alongTheEdgeWhatShowsStaysOnTheScreen() {
        let low = CGRect(x: 0, y: -150, width: 224, height: 224) // out of the visible part, below
        let r = Geometry.tucked(.left, out: low, shown: peek, cell: cell, visible: main.visible)
        #expect(r.maxY - peek.maxY * 4 == main.visible.minY) // the bottom of what shows on the Dock's edge
        let far = CGRect(x: 1480, y: 720, width: 224, height: 224)
        let t = Geometry.tucked(.top, out: far, shown: peek, cell: cell, visible: main.visible)
        #expect(t.minX + peek.maxX * 4 == main.visible.maxX)
    }

    @Test func aSkinWithoutPeekShowsPartOfIdle() {
        let side = Geometry.shownWithout(.left, body: body)
        #expect(side == CGRect(x: 31, y: 8, width: 12, height: 46)) // two fifths, on the side of the screen
        let r = Geometry.tucked(.left, out: Geometry.outside(.left, pet: pet, visible: main.visible), shown: side, cell: cell, visible: main.visible)
        #expect(r.minX + body.maxX * 4 - main.visible.minX == 48) // 12 pixels of it show
        let top = Geometry.shownWithout(.top, body: body)
        #expect(top == CGRect(x: 13, y: 39, width: 30, height: 15)) // its lowest third
    }

    @Test func setDownAgainstAnEdge() {
        let k: CGFloat = 4
        func at(_ x: CGFloat, _ y: CGFloat) -> CGRect { CGRect(x: x, y: y, width: 224, height: 224) }
        #expect(Geometry.edge(at: pet, body: body, cell: cell, visible: main.visible) == nil)
        #expect(Geometry.edge(at: at(-body.minX * k - 30, 300), body: body, cell: cell, visible: main.visible) == .left) // over it
        #expect(Geometry.edge(at: at(-body.minX * k + 5, 300), body: body, cell: cell, visible: main.visible) == .left) // within the slack
        #expect(Geometry.edge(at: at(-body.minX * k + 20, 300), body: body, cell: cell, visible: main.visible) == nil)
        #expect(Geometry.edge(at: at(1512 - body.maxX * k + 10, 300), body: body, cell: cell, visible: main.visible) == .right)
        #expect(Geometry.edge(at: at(600, 944 - 224 + body.minY * k + 2), body: body, cell: cell, visible: main.visible) == .top)
        // in a corner, the edge it is furthest over
        #expect(Geometry.edge(at: at(-body.minX * k - 40, 944 - 224 + body.minY * k + 10), body: body, cell: cell, visible: main.visible) == .left)
    }

    @Test func theSkinsStatesForEachEdge() {
        #expect(Edge.left.peek == "peek" && Edge.right.peek == "peek" && Edge.top.peek == "peek_top")
        #expect(Edge.left.pop == "pop" && Edge.top.pop == "pop_top")
        #expect(Edge.right.mirrored && !Edge.left.mirrored && !Edge.top.mirrored)
        #expect(Edge(rawValue: "bottom") == nil)
    }

    @Test func whatAnAnimationDraws() throws {
        let s = try skin(["idle": 3, "peek": 2])
        #expect(s.states["idle"]?.drawn == CGRect(x: 0, y: 0, width: 3, height: 1)) // one pixel at (frame, 0) in each
        #expect(s.states["peek"]?.drawn == CGRect(x: 0, y: 0, width: 2, height: 1))
    }

    @Test func peekingPoppingAndTuckingBackIn() throws {
        var t = 0.0
        let a = Animator(skin: try skin(["idle": 2, "peek": 2, "pop": 4, "walk": 4]), clock: { t })
        a.setStatus("idle")
        a.peek("peek")
        #expect(a.current().shown.layer == "peeking")
        #expect(a.pass("pop")) // 4 frames at 10 fps
        #expect(a.current().shown == Animator.Shown(layer: "passage", name: "pop", frame: 0))
        t = 0.35
        #expect(a.current().shown.frame == 3)
        t = 0.5
        #expect(a.current().shown.name == "peek") // still tucked in: the controller takes the peek away
        a.peek(nil)
        #expect(a.current().shown.name == "idle")
        #expect(a.pass("pop", backwards: true))
        #expect(a.current().shown.frame == 3)
        t = 0.62
        #expect(a.current().shown.frame == 2)
        t = 0.85
        #expect(a.current().shown.frame == 0)
        a.peek("peek_top") // a skin without it: what it would show otherwise
        t = 1
        #expect(a.current().shown.name == "idle")
    }

    @Test func walkingPlaysFasterToKeepUp() throws {
        var t = 0.0
        let a = Animator(skin: try skin(["idle": 2, "walk": 4]), clock: { t })
        a.walkRate = 2.75
        a.walk(true)
        t = 0.1 // 0.275 s of the skin's walk at 10 fps
        #expect(a.current().shown.frame == 2)
        let next = try #require(a.current().next)
        #expect(abs(next - 0.025 / 2.75) < 0.0001)
    }
}

@Suite struct LettersAndCalls {
    @Test func lettersOpenedHereWaitForTheModule() {
        let book = Letters()
        let fresh = book.receive(["letters": [["id": "l1", "title": "信", "body": "b", "time": 1.5, "read": NSNull()], ["id": 5]]])
        #expect(fresh?.map(\.id) == ["l1"])
        book.open(book.items[0])
        #expect(book.pending.map(\.id) == ["l1"])
        #expect(book.unread.isEmpty)
        _ = book.receive(["letters": [["id": "l1", "title": "信", "body": "b", "time": 1.5, "read": 9]]])
        #expect(book.pending.isEmpty)
        #expect(book.receive("nope") == nil)
    }

    @Test func passagesAndNotes() {
        #expect(Presence.passage(has: { _ in true }, wasAway: true, isAway: false) == "arrive")
        #expect(Presence.passage(has: { _ in false }, wasAway: false, isAway: true) == nil)
        #expect(Presence.awayNote("phone") == "在 phone 那边")
        #expect(Presence.awayNote(nil) == "不在")
    }

    @Test func aCallIsSentOnce() {
        var sent = 0
        let caller = Caller(send: { sent += 1; return true }, onChange: { _ in })
        #expect(caller.call())
        #expect(!caller.call())
        #expect(caller.label == "呼唤中…")
        caller.arrived()
        #expect(caller.phase == .idle)
        #expect(sent == 1)
    }
}

@Suite struct OneDesktop {
    @Test func eightWordsInARowAreRelayedThenTheGuestsArePaused() {
        var relay = Relay()
        #expect(relay.limit == 8)
        for _ in 0..<8 { #expect(relay.said(listeners: 1) == .pass) }
        #expect(relay.said(listeners: 2) == .pause) // the ninth is held back, and everyone here is told once
        #expect(relay.paused)
        #expect(relay.said(listeners: 1) == .hold)
        #expect(relay.said(listeners: 1) == .hold)
        relay.owner() // he typed, or stroked or carried one of them
        #expect(!relay.paused)
        for _ in 0..<8 { #expect(relay.said(listeners: 1) == .pass) }
        #expect(relay.said(listeners: 1) == .pause)
    }

    @Test func theOwnerInBetweenStartsTheCountAgain() {
        var relay = Relay(limit: 3)
        for _ in 0..<3 { #expect(relay.said(listeners: 1) == .pass) }
        relay.owner()
        #expect(relay.passed == 0)
        for _ in 0..<3 { #expect(relay.said(listeners: 1) == .pass) }
        #expect(relay.said(listeners: 1) == .pause)
    }

    @Test func wordsNoOneElseHearsAreNotCounted() {
        var relay = Relay(limit: 2)
        for _ in 0..<5 { #expect(relay.said(listeners: 0) == .alone) }
        #expect(relay.passed == 0)
        #expect(relay.said(listeners: 1) == .pass)
        #expect(relay.said(listeners: 1) == .pass)
        #expect(relay.said(listeners: 0) == .alone) // paused or not, no one to tell
        #expect(relay.said(listeners: 1) == .pause)
    }

    @Test func companyIsWhereTheOthersAreAsInWhere() {
        let other = Company.other(name: "Aki", here: false, rect: CGRect(x: 100, y: 50, width: 200, height: 220), top: 982)
        #expect(other["name"] as? String == "Aki")
        #expect(other["here"] as? Bool == false)
        #expect(other["x"] as? CGFloat == 100)
        #expect(other["y"] as? CGFloat == 712) // 982 - (50 + 220): from the top
        #expect(other["w"] as? CGFloat == 200)
        let one = Company.data([other])
        #expect(Company.same(one, Company.data([other])))
        #expect(!Company.same(nil, one))
        #expect(!Company.same(one, Company.data([])))
        #expect(Company.heard(from: "Aki", text: "早") as NSDictionary == ["from": "Aki", "text": "早"] as NSDictionary)
        #expect(Company.paused as NSDictionary == ["paused": true] as NSDictionary)
    }

    @Test func aGuestGoesByTheMindformsNameElseTheSkins() {
        #expect(Company.name(["Aki", "x"]) == "Aki")
        #expect(Company.name([nil, " ", "slime"]) == "slime")
        #expect(Company.name([nil, 3, ""]) == "Mindform")
    }
}
