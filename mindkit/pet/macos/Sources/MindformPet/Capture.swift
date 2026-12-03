// One picture, on request: of the screen the pet is on (ScreenCaptureKit), or from the camera (AVFoundation). Never
// continuous: each request takes one picture and lets go of the screen or the camera. Both are made into a JPEG
// small enough to send (the long edge at most 1600 px for the screen, 1280 for the camera).

import AppKit
import AVFoundation
import CoreImage
import ImageIO
import ScreenCaptureKit
import UniformTypeIdentifiers

struct Picture {
    let jpeg: Data
    let width: Int
    let height: Int
}

enum CaptureError: Error, CustomStringConvertible {
    case denied(String)
    case failed(String)
    var description: String {
        switch self {
        case .denied(let why), .failed(let why): return why
        }
    }
}

enum Capture {
    /// `image` scaled down so that its long edge is at most `edge` pixels, as a JPEG.
    static func jpeg(_ image: CGImage, edge: Int, quality: Double = 0.8) throws -> Picture {
        let long = max(image.width, image.height)
        var out = image
        if long > edge {
            let f = Double(edge) / Double(long)
            let (w, h) = (max(1, Int(Double(image.width) * f)), max(1, Int(Double(image.height) * f)))
            guard let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
                                      bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { throw CaptureError.failed("the picture could not be scaled") }
            ctx.interpolationQuality = .high
            ctx.draw(image, in: CGRect(x: 0, y: 0, width: w, height: h))
            guard let scaled = ctx.makeImage() else { throw CaptureError.failed("the picture could not be scaled") }
            out = scaled
        }
        let data = NSMutableData()
        guard let dest = CGImageDestinationCreateWithData(data, UTType.jpeg.identifier as CFString, 1, nil) else { throw CaptureError.failed("no JPEG encoder") }
        CGImageDestinationAddImage(dest, out, [kCGImageDestinationLossyCompressionQuality: quality] as CFDictionary)
        guard CGImageDestinationFinalize(dest) else { throw CaptureError.failed("the JPEG could not be written") }
        return Picture(jpeg: data as Data, width: out.width, height: out.height)
    }

    /// The screen `screen` (the one the pet is on), without the windows numbered `without` (those of the guest who
    /// looks; the other guests are in the picture, as anything else on the desktop).
    static func screen(_ screen: NSScreen, without: [Int]) async throws -> Picture {
        guard let number = screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber else { throw CaptureError.failed("the screen has no number") }
        let content: SCShareableContent
        do {
            content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        } catch {
            throw CaptureError.denied("macOS did not let the pet record the screen (System Settings › Privacy & Security › Screen & System Audio Recording): \(error.localizedDescription)")
        }
        guard let display = content.displays.first(where: { $0.displayID == number.uint32Value }) ?? content.displays.first else {
            throw CaptureError.failed("the screen was not found")
        }
        let pid = ProcessInfo.processInfo.processIdentifier
        let hers = Set(without.map { CGWindowID($0) })
        let mine = content.windows.filter { $0.owningApplication?.processID == pid && hers.contains($0.windowID) } // she is not what she looks at
        let filter = SCContentFilter(display: display, excludingWindows: mine)
        let config = SCStreamConfiguration()
        let scale = screen.backingScaleFactor
        let (w, h) = (Double(display.width) * scale, Double(display.height) * scale)
        let f = min(1, 1600 / max(w, h))
        config.width = Int(w * f)
        config.height = Int(h * f)
        config.showsCursor = true
        let image = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: config)
        return try jpeg(image, edge: 1600)
    }

    /// One frame from the camera, after it has had a moment to set its exposure.
    static func camera() async throws -> Picture {
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .authorized: break
        case .notDetermined:
            guard await AVCaptureDevice.requestAccess(for: .video) else { throw CaptureError.denied("the owner did not let the pet use the camera (macOS asked)") }
        default:
            throw CaptureError.denied("macOS does not let the pet use the camera (System Settings › Privacy & Security › Camera)")
        }
        let grabber = FrameGrabber()
        let image = try await grabber.grab()
        return try jpeg(image, edge: 1280)
    }
}

/// A capture session that runs until it has a frame worth keeping (the tenth, or after 1.5 s), then stops.
// Confined to its own queue: what it holds is touched only there (and before the session starts).
final class FrameGrabber: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate, @unchecked Sendable {
    private let session = AVCaptureSession()
    private let queue = DispatchQueue(label: "pet.camera")
    private var continuation: CheckedContinuation<CGImage, Error>?
    private var count = 0
    private var started = Date()
    private let context = CIContext()

    func grab() async throws -> CGImage {
        guard let device = AVCaptureDevice.default(for: .video) else { throw CaptureError.failed("this Mac has no camera") }
        let input = try AVCaptureDeviceInput(device: device)
        let output = AVCaptureVideoDataOutput()
        output.videoSettings = [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA]
        output.alwaysDiscardsLateVideoFrames = true
        session.beginConfiguration()
        session.sessionPreset = .high
        guard session.canAddInput(input), session.canAddOutput(output) else { throw CaptureError.failed("the camera cannot be used now") }
        session.addInput(input)
        session.addOutput(output)
        session.commitConfiguration()
        output.setSampleBufferDelegate(self, queue: queue)
        return try await withCheckedThrowingContinuation { continuation in
            queue.async {
                self.continuation = continuation
                self.started = Date()
                self.session.startRunning()
                self.queue.asyncAfter(deadline: .now() + 8) {
                    self.finish(.failure(CaptureError.failed("the camera gave no picture")))
                }
            }
        }
    }

    func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer, from connection: AVCaptureConnection) {
        count += 1
        guard continuation != nil, count >= 10 || Date().timeIntervalSince(started) > 1.5, let buffer = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
        let image = CIImage(cvPixelBuffer: buffer)
        if let cg = context.createCGImage(image, from: image.extent) {
            finish(.success(cg))
        }
    }

    private func finish(_ result: Result<CGImage, Error>) {
        guard let continuation else { return }
        self.continuation = nil
        session.stopRunning()
        continuation.resume(with: result)
    }
}
