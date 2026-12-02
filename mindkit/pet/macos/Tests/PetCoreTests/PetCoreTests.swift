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
        #expect(Address.place(set: "MBP", hostname: "x.local") == "MBP")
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
        #expect(far > 1 && far < 8)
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
