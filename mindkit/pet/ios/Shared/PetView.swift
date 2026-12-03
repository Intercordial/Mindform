// Drawing her, the bubble over her head, and the note where she is not (docs/Mobile.md, 画她): plain SwiftUI that the
// Watch app can use as it is (no UIKit here).

import PetCore
import SwiftUI

/// Her figure: the frame of the stage, scaled by a whole number, nearest neighbour.
struct Figure: View {
    let stage: Stage
    let pixel: CGFloat

    var body: some View {
        Group {
            if let frame = stage.frame {
                Image(decorative: frame, scale: 1).interpolation(.none).resizable()
            } else {
                Color.clear
            }
        }
        .frame(width: CGFloat(stage.skin.cell.w) * pixel, height: CGFloat(stage.skin.cell.h) * pixel)
        .accessibilityHidden(true)
    }
}

/// What she says, in a bubble with its tail down.
struct BubbleView: View {
    let text: String

    var body: some View {
        VStack(spacing: 0) {
            Text(text)
                .font(.callout)
                .multilineTextAlignment(.leading)
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(.background))
            Tail().fill(.background).frame(width: 14, height: 8)
        }
        .compositingGroup()
        .shadow(color: .black.opacity(0.18), radius: 3, y: 1)
    }

    struct Tail: Shape {
        func path(in r: CGRect) -> Path {
            Path { p in
                p.move(to: CGPoint(x: r.minX, y: r.minY))
                p.addLine(to: CGPoint(x: r.maxX, y: r.minY))
                p.addLine(to: CGPoint(x: r.midX, y: r.maxY))
                p.closeSubpath()
            }
        }
    }
}

/// The line pinned by the empty chair: where she is (在 mbp 那边; 不在).
struct NoteView: View {
    let text: String

    var body: some View {
        Text(text)
            .font(.footnote.weight(.medium))
            .foregroundStyle(.secondary)
            .padding(.horizontal, 10)
            .padding(.vertical, 4)
            .background(Capsule().fill(.background.opacity(0.85)))
    }
}

/// Echoes going out while she is being called (呼唤中).
struct Rings: View {
    @State private var grow = false

    var body: some View {
        ZStack {
            ForEach(0..<3, id: \.self) { i in
                Circle()
                    .stroke(Color.accentColor.opacity(0.55), lineWidth: 2)
                    .scaleEffect(grow ? 1.25 : 0.45)
                    .opacity(grow ? 0 : 0.9)
                    .animation(.easeOut(duration: 2.4).repeatForever(autoreverses: false).delay(Double(i) * 0.8), value: grow)
            }
        }
        .onAppear { grow = true }
        .accessibilityHidden(true)
    }
}

extension View {
    /// Pin this view's bottom centre to a point of the skin's cell (`bubble`, `note`), on a figure drawn at `pixel`
    /// points per image pixel; use in `.overlay(alignment: .top)` of the figure.
    func pinned(at point: [Double], pixel: CGFloat, cell: (w: Int, h: Int)) -> some View {
        alignmentGuide(.top) { d in d[.bottom] - CGFloat(point.count > 1 ? point[1] : 0) * pixel }
            .offset(x: (CGFloat(point.first ?? Double(cell.w) / 2) - CGFloat(cell.w) / 2) * pixel)
    }
}
