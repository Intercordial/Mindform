// The skin: the `skin` signal of the pet module read into something that can be drawn (as `web/skin.js`). The
// format is in the module's README ("The skin"). A skin that cannot be read throws; the caller keeps the one it has.

import CoreGraphics
import Foundation
import ImageIO

public struct SkinError: Error, CustomStringConvertible {
    public let description: String
    init(_ text: String) { description = text }
}

/// One animation: a strip of frames, each a CGImage, with the alpha of every pixel for hit testing.
public final class Animation {
    public let frames: [CGImage]
    public let durations: [Double] // seconds
    public let starts: [Double]
    public let total: Double
    public let loop: Bool
    public var seconds: Double = 4 // of an expression
    let alpha: [UInt8] // the strip's alpha, row by row
    let stripWidth: Int
    let cell: (w: Int, h: Int)

    init(strip: CGImage, frames wanted: Int, cell: (Int, Int), fps: Double?, durations given: [Double]?, loop: Bool) throws {
        guard strip.width >= cell.0, strip.height >= cell.1 else { throw SkinError("smaller than a cell") }
        let count = min(wanted, strip.width / cell.0)
        var frames: [CGImage] = []
        for f in 0..<count {
            guard let frame = strip.cropping(to: CGRect(x: f * cell.0, y: 0, width: cell.0, height: cell.1)) else { throw SkinError("a frame cannot be cut") }
            frames.append(frame)
        }
        self.frames = frames
        var durations = Array(repeating: 1 / (fps.flatMap { $0 > 0 ? $0 : nil } ?? 8), count: count)
        if let given, given.count >= count, given.allSatisfy({ $0 > 0 }) { durations = given.prefix(count).map { $0 / 1000 } }
        self.durations = durations
        var starts: [Double] = []
        var total = 0.0
        for d in durations {
            starts.append(total)
            total += d
        }
        self.starts = starts
        self.total = total
        self.loop = loop
        self.cell = cell
        stripWidth = strip.width
        alpha = Animation.alphaOf(strip)
    }

    /// The alpha of every pixel of an image, top row first.
    static func alphaOf(_ image: CGImage) -> [UInt8] {
        let (w, h) = (image.width, image.height)
        var pixels = [UInt8](repeating: 0, count: w * h * 4)
        pixels.withUnsafeMutableBytes { buffer in
            if let ctx = CGContext(data: buffer.baseAddress, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                                   space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) {
                ctx.draw(image, in: CGRect(x: 0, y: 0, width: w, height: h))
            }
        }
        // a bitmap context's memory starts with the top row
        return stride(from: 3, to: pixels.count, by: 4).map { pixels[$0] }
    }

    /// Whether frame `frame` is opaque at the pixel (x, y) of the cell, y from the top.
    public func opaque(frame: Int, x: Int, y: Int) -> Bool {
        guard x >= 0, y >= 0, x < cell.w, y < cell.h, frame >= 0, frame < frames.count else { return false }
        let index = y * stripWidth + frame * cell.w + x
        return index < alpha.count && alpha[index] > 16
    }

    /// The smallest rectangle of the cell (pixels, from the top left) that holds every opaque pixel of every frame;
    /// nil when nothing is drawn.
    public lazy var drawn: CGRect? = {
        var (x0, y0, x1, y1) = (Int.max, Int.max, -1, -1)
        for f in 0..<frames.count {
            for y in 0..<cell.h {
                for x in 0..<cell.w where opaque(frame: f, x: x, y: y) {
                    x0 = min(x0, x); x1 = max(x1, x); y0 = min(y0, y); y1 = max(y1, y)
                }
            }
        }
        return x1 < 0 ? nil : CGRect(x: x0, y: y0, width: x1 - x0 + 1, height: y1 - y0 + 1)
    }()

    /// The frame to show `elapsed` seconds after the animation began.
    public func frame(at elapsed: Double, once: Bool = false) -> Int {
        let looping = loop && !once
        let at = looping ? elapsed.truncatingRemainder(dividingBy: max(total, 0.001)) : min(elapsed, total - 0.0001)
        var frame = frames.count - 1
        while frame > 0 && starts[frame] > at { frame -= 1 }
        return frame
    }

    /// Seconds from `elapsed` until the picture changes, or nil when it never does.
    public func untilNext(at elapsed: Double, once: Bool = false) -> Double? {
        guard frames.count > 1 else { return nil }
        let looping = loop && !once
        let at = looping ? elapsed.truncatingRemainder(dividingBy: max(total, 0.001)) : min(elapsed, total - 0.0001)
        let f = frame(at: elapsed, once: once)
        if !looping && f == frames.count - 1 { return nil }
        return starts[f] + durations[f] - at
    }
}

public final class Skin {
    public let hash: String
    public let name: String
    public let cell: (w: Int, h: Int)
    public let scale: Int
    public let touch: [Double]
    /// Whether the skin set `touch` itself (else it is the whole cell). Where it is set, the Mac divides the pet by it:
    /// pressing there strokes, pressing elsewhere carries.
    public let touchSet: Bool
    public let bubble: [Double]
    public let note: [Double]
    public let states: [String: Animation]
    public let expressions: [String: Animation]
    public let reactions: [String: Animation]
    /// Warnings about animations left out.
    public private(set) var warnings: [String] = []

    init(hash: String, name: String, cell: (Int, Int), scale: Int, touch: [Double], touchSet: Bool = true, bubble: [Double], note: [Double],
         states: [String: Animation], expressions: [String: Animation], reactions: [String: Animation]) {
        self.hash = hash
        self.name = name
        self.cell = cell
        self.scale = scale
        self.touch = touch
        self.touchSet = touchSet
        self.bubble = bubble
        self.note = note
        self.states = states
        self.expressions = expressions
        self.reactions = reactions
    }

    /// {hash, manifest, files} -> a skin ready to draw.
    public static func build(_ payload: Any) throws -> Skin {
        guard let payload = payload as? [String: Any], let manifest = payload["manifest"] as? [String: Any], let files = payload["files"] as? [String: Any] else {
            throw SkinError("no manifest or files")
        }
        guard (manifest["format"] as? NSNumber)?.intValue == 1 else { throw SkinError("the format is not known") }
        guard let cell = manifest["cell"] as? [NSNumber], cell.count == 2, (1...1024).contains(cell[0].intValue), (1...1024).contains(cell[1].intValue) else {
            throw SkinError("cell is not a size")
        }
        let size = (cell[0].intValue, cell[1].intValue)
        let scale = (manifest["scale"] as? NSNumber).map(\.intValue).flatMap { (1...32).contains($0) ? $0 : nil } ?? 4
        func numbers(_ key: String, _ n: Int) -> [Double]? {
            guard let list = manifest[key] as? [NSNumber], list.count == n else { return nil }
            return list.map(\.doubleValue)
        }
        let touchGiven = numbers("touch", 4)
        let touch = touchGiven ?? [0, 0, Double(size.0), Double(size.1)]
        let bubble = numbers("bubble", 2) ?? [Double(size.0) / 2, 0]
        let note = numbers("note", 2) ?? bubble
        var warnings: [String] = []

        func group(_ key: String) -> [String: Animation] {
            var out: [String: Animation] = [:]
            guard let table = manifest[key] as? [String: Any] else { return out }
            for (name, spec) in table {
                do {
                    guard let spec = spec as? [String: Any], let file = spec["file"] as? String, let base64 = files[file] as? String,
                          let data = Data(base64Encoded: base64, options: .ignoreUnknownCharacters),
                          let source = CGImageSourceCreateWithData(data as CFData, nil),
                          let strip = CGImageSourceCreateImageAtIndex(source, 0, nil)
                    else { throw SkinError("the image cannot be read") }
                    let frames = (spec["frames"] as? NSNumber)?.intValue ?? 1
                    guard (1...1024).contains(frames) else { throw SkinError("frames is not a count") }
                    let durations = (spec["durations"] as? [NSNumber])?.map(\.doubleValue)
                    let anim = try Animation(strip: strip, frames: frames, cell: size, fps: (spec["fps"] as? NSNumber)?.doubleValue,
                                             durations: durations, loop: (spec["loop"] as? Bool) ?? true)
                    if key == "expressions" { anim.seconds = (spec["seconds"] as? NSNumber).map(\.doubleValue).flatMap { $0 > 0 ? $0 : nil } ?? 4 }
                    out[name] = anim
                } catch {
                    warnings.append("\(key).\(name) left out: \(error)")
                }
            }
            return out
        }

        let states = group("states")
        guard states["idle"] != nil else { throw SkinError("the state idle is missing or unreadable") }
        let skin = Skin(hash: payload["hash"] as? String ?? "", name: manifest["name"] as? String ?? "", cell: size, scale: scale,
                        touch: touch, touchSet: touchGiven != nil, bubble: bubble, note: note, states: states, expressions: group("expressions"), reactions: group("reactions"))
        skin.warnings = warnings
        return skin
    }

    /// What the pet looks like before it has ever received a skin: a grey blob that blinks.
    public static func placeholder() -> Skin {
        let (w, h, frames) = (16, 16, 2)
        let ctx = CGContext(data: nil, width: w * frames, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        // CoreGraphics counts rows from the bottom
        func fill(_ x: Int, _ y: Int, _ rw: Int, _ rh: Int) { ctx.fill(CGRect(x: x, y: h - y - rh, width: rw, height: rh)) }
        for f in 0..<frames {
            ctx.setFillColor(CGColor(red: 0.6, green: 0.63, blue: 0.65, alpha: 1))
            fill(f * w + 4, 4, 8, 10)
            fill(f * w + 3, 6, 10, 8)
            ctx.setFillColor(CGColor(red: 0.17, green: 0.18, blue: 0.19, alpha: 1))
            fill(f * w + 5, 8, 2, f == 1 ? 1 : 2)
            fill(f * w + 9, 8, 2, f == 1 ? 1 : 2)
        }
        let idle = try! Animation(strip: ctx.makeImage()!, frames: frames, cell: (w, h), fps: nil, durations: [2600, 200], loop: true)
        return Skin(hash: "", name: "", cell: (w, h), scale: 6, touch: [3, 4, 10, 6], bubble: [8, 3], note: [8, 3],
                    states: ["idle": idle], expressions: [:], reactions: [:])
    }
}
