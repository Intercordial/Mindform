// The main screen (docs/Mobile.md, 画她): she stands on quiet ground in the upper half, the bubble over her head, an
// envelope at her feet for letters not read; at the bottom, a line to talk to her, the letters, the record and "…"
// (settings, 送走 in two steps). Where she is not: the skin's `away` (the empty chair), "在 X 那边", and 呼唤 with
// echoes while it waits. Without a connection: the last that was known, greyer, and a line that says so.

import PetCore
import SwiftUI

struct HomeView: View {
    @Environment(Face.self) private var face
    @State private var words = ""
    @State private var sheet: Sheet?
    @State private var confirmSendOff = false
    @State private var pressedAt: Date?
    @State private var pressOff = false
    @FocusState private var typing: Bool

    enum Sheet: String, Identifiable {
        case letters, history, settings
        var id: String { rawValue }
    }

    var body: some View {
        VStack(spacing: 0) {
            header
            GeometryReader { geo in scene(geo.size) }
            if !face.missed.isEmpty { missedCard }
            bottom
        }
        .background(Ground())
        .sheet(item: $sheet) { which in
            switch which {
            case .letters: LettersView()
            case .history: HistoryView()
            case .settings: SettingsView()
            }
        }
        .confirmationDialog("送走\(face.name)？", isPresented: $confirmSendOff, titleVisibility: .visible) {
            Button("送走她", role: .destructive) { face.sendOff() }
            Button("不了", role: .cancel) {}
        } message: {
            Text("她会离开这里，哪里都不在，直到她自己去别处。从这里不会再把她带回来，除非你呼唤她。")
        }
    }

    // -- the top line

    private var header: some View {
        VStack(spacing: 2) {
            Text(title).font(.headline)
            Text(face.connection).font(.caption).foregroundStyle(.secondary).lineLimit(1)
        }
        .padding(.top, 8)
        .padding(.bottom, 4)
        .frame(maxWidth: .infinity)
    }

    private var title: String {
        if face.away {
            guard let here = face.here else { return "\(face.name) 哪里都不在" }
            return "\(face.name) 在 \(here)"
        }
        return "\(face.name) · \(Words.status[face.currentStatus] ?? face.currentStatus)"
    }

    // -- her

    private func scene(_ size: CGSize) -> some View {
        let skin = face.stage.skin
        let k = Stage.pixel(cell: skin.cell, in: CGSize(width: size.width * 0.78, height: size.height * 0.8))
        let w = CGFloat(skin.cell.w) * k
        let h = CGFloat(skin.cell.h) * k
        return ZStack {
            if face.away && face.callPhase == .calling {
                Rings().frame(width: w * 1.1, height: w * 1.1)
            }
            Ellipse()
                .fill(.black.opacity(0.07))
                .frame(width: w * 0.62, height: max(6, k * 3))
                .offset(y: h / 2 - k * 2)
            Figure(stage: face.stage, pixel: k)
                .saturation(face.dimmed ? 0.15 : 1)
                .opacity(face.dimmed ? 0.55 : 1)
                .opacity(face.gone ? 0 : 1)
                .animation(.easeInOut(duration: 0.6), value: face.gone)
                .contentShape(Rectangle())
                .gesture(petting(k))
                .overlay(alignment: .top) { pinned(k) }
                .overlay(alignment: .bottomTrailing) { envelope(k) }
                .accessibilityElement()
                .accessibilityLabel(face.away ? "\(face.name)不在这里" : face.name)
                .accessibilityAddTraits(face.away ? [] : .isButton)
                .accessibilityAction { if !face.away { face.pressed(); face.released(seconds: 0.3) } }
        }
        .frame(width: size.width, height: size.height)
    }

    @ViewBuilder
    private func pinned(_ k: CGFloat) -> some View {
        let skin = face.stage.skin
        if face.away {
            NoteView(text: Presence.awayNote(face.here))
                .fixedSize()
                .pinned(at: skin.note, pixel: k, cell: skin.cell)
        } else if let words = face.bubble {
            BubbleView(text: words)
                .frame(maxWidth: 300)
                .fixedSize(horizontal: false, vertical: true)
                .pinned(at: skin.bubble, pixel: k, cell: skin.cell)
                .onTapGesture { sheet = .history }
                .transition(.opacity)
        }
    }

    @ViewBuilder
    private func envelope(_ k: CGFloat) -> some View {
        if !face.away && face.unread > 0 {
            Button { sheet = .letters } label: {
                Image(systemName: "envelope.fill")
                    .font(.system(size: 22))
                    .foregroundStyle(.white, Color.accentColor)
                    .padding(8)
                    .background(Circle().fill(Color.accentColor))
            }
            .accessibilityLabel("\(face.unread) 封没读的信")
            .offset(x: -k * 4, y: -k * 2)
        }
    }

    /// A finger on her is a touch: `touch` with how long it lasted, when it lifts.
    private func petting(_ k: CGFloat) -> some Gesture {
        DragGesture(minimumDistance: 0)
            .onChanged { g in
                guard pressedAt == nil, !pressOff else { return }
                if face.onHer(g.startLocation, pixel: k) {
                    pressedAt = Date()
                    face.pressed()
                } else {
                    pressOff = true
                }
            }
            .onEnded { _ in
                if let at = pressedAt { face.released(seconds: Date().timeIntervalSince(at)) }
                pressedAt = nil
                pressOff = false
            }
    }

    // -- what she said while he was not looking

    private var missedCard: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("你没看的时候她说了").font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                Spacer()
                Button { face.missed = [] } label: { Image(systemName: "xmark").font(.caption) }
                    .accessibilityLabel("知道了")
            }
            ForEach(Array(face.missed.suffix(3).enumerated()), id: \.offset) { _, line in
                MissedLine(line: line)
            }
            if face.missed.count > 3 {
                Button("还有 \(face.missed.count - 3) 句 · 看记录") { sheet = .history }.font(.caption)
            }
        }
        .padding(12)
        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(.regularMaterial))
        .padding(.horizontal, 16)
        .padding(.bottom, 8)
    }

    struct MissedLine: View {
        let line: Said
        @State private var open = false

        var body: some View {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(Words.time(Date(timeIntervalSince1970: line.time))).font(.caption2).foregroundStyle(.secondary).monospacedDigit()
                Text(line.text).font(.callout).lineLimit(open ? nil : 2)
            }
            .contentShape(Rectangle())
            .onTapGesture { open.toggle() }
        }
    }

    // -- the bottom

    @ViewBuilder
    private var bottom: some View {
        VStack(spacing: 10) {
            if face.away { awayBar } else { hereBar }
        }
        .padding(.horizontal, 16)
        .padding(.top, 6)
        .padding(.bottom, 10)
    }

    private var hereBar: some View {
        VStack(spacing: 8) {
            ForEach(face.unsent, id: \.id) { item in
                HStack(spacing: 8) {
                    Image(systemName: "exclamationmark.circle").foregroundStyle(.orange)
                    Text(item.data as? String ?? "").lineLimit(1).font(.callout)
                    Spacer()
                    Text("没送到 · 点一下重送").font(.caption).foregroundStyle(.secondary)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 6)
                .background(RoundedRectangle(cornerRadius: 10).fill(.orange.opacity(0.12)))
                .contentShape(Rectangle())
                .onTapGesture { face.send(text: item.data as? String ?? "", again: item) }
                .contextMenu { Button("不要了", role: .destructive) { face.discard(item) } }
            }
            HStack(spacing: 8) {
                TextField("对\(face.name)说…", text: $words, axis: .vertical)
                    .lineLimit(1...4)
                    .focused($typing)
                    .submitLabel(.send)
                    .onSubmit(send)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 10)
                    .background(RoundedRectangle(cornerRadius: 20, style: .continuous).fill(.background))
                Button(action: send) {
                    Image(systemName: "arrow.up.circle.fill").font(.system(size: 32))
                }
                .disabled(words.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                .accessibilityLabel("送出")
            }
            HStack(spacing: 28) {
                barButton("信", "envelope", badge: face.unread) { sheet = .letters }
                barButton("记录", "clock.arrow.circlepath") { sheet = .history }
                Spacer()
                Menu {
                    Button { sheet = .settings } label: { Label("设置", systemImage: "gearshape") }
                    Button(role: .destructive) { confirmSendOff = true } label: { Label("送走她…", systemImage: "door.left.hand.open") }
                } label: {
                    Image(systemName: "ellipsis.circle").font(.title2)
                }
                .accessibilityLabel("更多")
            }
            .padding(.horizontal, 4)
        }
    }

    private var awayBar: some View {
        VStack(spacing: 12) {
            Button { face.call() } label: {
                Label(face.callLabel, systemImage: "hand.wave.fill")
                    .font(.headline)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 6)
            }
            .buttonStyle(.borderedProminent)
            .disabled(!face.canCall)
            HStack(spacing: 28) {
                barButton("信", "envelope", badge: 0) { sheet = .letters }
                barButton("记录", "clock.arrow.circlepath") { sheet = .history }
                Spacer()
                barButton("设置", "gearshape") { sheet = .settings }
            }
            .padding(.horizontal, 4)
        }
    }

    private func barButton(_ title: String, _ symbol: String, badge: Int = 0, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.title2)
                .overlay(alignment: .topTrailing) {
                    if badge > 0 {
                        Text("\(badge)").font(.caption2.bold()).foregroundStyle(.white)
                            .padding(.horizontal, 5).padding(.vertical, 1)
                            .background(Capsule().fill(.red))
                            .offset(x: 10, y: -8)
                    }
                }
        }
        .accessibilityLabel(badge > 0 ? "\(title)，\(badge) 封没读" : title)
    }

    private func send() {
        let text = words
        words = ""
        face.send(text: text)
    }
}

/// The quiet ground she stands on.
struct Ground: View {
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        LinearGradient(colors: scheme == .dark
                       ? [Color(red: 0.11, green: 0.12, blue: 0.14), Color(red: 0.14, green: 0.17, blue: 0.16)]
                       : [Color(red: 0.95, green: 0.96, blue: 0.98), Color(red: 0.88, green: 0.92, blue: 0.9)],
                       startPoint: .top, endPoint: .bottom)
            .ignoresSafeArea()
    }
}
