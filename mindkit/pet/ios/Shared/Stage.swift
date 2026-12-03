// What is drawn of her now: PetCore's skin and animator (the same layers as the Mac face: a passage over a
// reaction over an expression over the state), and the frame that is due. It is redrawn only when the animation says
// the picture changes (the skin's own fps, 2 to 8; docs/Mobile.md, 画她), never at 60 Hz, and not at all while
// `running` is off (the app is not in front). Shared by the iPhone app and, later, the Watch app.

import CoreGraphics
import Foundation
import Observation
import PetCore

@Observable
final class Stage {
    private(set) var skin: Skin
    /// The picture to show now.
    private(set) var frame: CGImage?
    @ObservationIgnored let animator: Animator
    @ObservationIgnored private var animation: Animation?
    @ObservationIgnored private var shownFrame = 0
    @ObservationIgnored private var timer: Timer?
    /// Whether frames follow one another; off, the last one stays.
    @ObservationIgnored var running = false {
        didSet {
            guard running != oldValue else { return }
            if running { draw() } else { stop() }
        }
    }

    init(skin: Skin = .placeholder()) {
        self.skin = skin
        animator = Animator(skin: skin)
        draw()
    }

    func apply(_ next: Skin) {
        skin = next
        animator.setSkin(next)
        draw()
    }

    /// Show what is due now, and wake when the picture changes next.
    func draw() {
        timer?.invalidate()
        timer = nil
        let (shown, anim, next) = animator.current()
        animation = anim
        shownFrame = shown.frame
        let image = anim.frames[shown.frame]
        if image !== frame { frame = image }
        guard running, let next else { return }
        timer = Timer.scheduledTimer(withTimeInterval: max(0.004, next), repeats: false) { [weak self] _ in self?.draw() }
    }

    private func stop() {
        timer?.invalidate()
        timer = nil
    }

    /// Whether what is shown is drawn at a pixel of the cell (from its top left): a touch there touches her.
    func opaque(x: Int, y: Int) -> Bool {
        animation?.opaque(frame: shownFrame, x: x, y: y) ?? false
    }

    /// The size of an image pixel, in points, for her to fit `box`: a whole number, so that she is never blurred.
    static func pixel(cell: (w: Int, h: Int), in box: CGSize) -> CGFloat {
        max(1, floor(min(box.width / CGFloat(cell.w), box.height / CGFloat(cell.h))))
    }
}
