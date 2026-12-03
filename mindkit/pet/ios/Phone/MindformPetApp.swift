// The iPhone app: one face of the pet module, at the place `phone` (docs/Mobile.md). Until it is paired it shows the
// pairing; then her. A `mindform-pet://pair?…` link (the QR code on the Mac, opened with the Camera app) pairs it.

import PetCore
import SwiftUI

@main
struct MindformPetApp: App {
    @State private var face = Face()

    var body: some Scene {
        WindowGroup {
            Root()
                .environment(face)
                .onOpenURL { face.open($0) }
        }
    }
}

struct Root: View {
    @Environment(Face.self) private var face
    @Environment(\.scenePhase) private var phase

    var body: some View {
        Group {
            if face.paired {
                HomeView()
            } else {
                NavigationStack { PairView(first: true) }
            }
        }
        .overlay(alignment: .top) {
            if let notice = face.notice {
                Text(notice)
                    .font(.footnote)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .background(Capsule().fill(.regularMaterial))
                    .padding(.top, 4)
                    .transition(.move(edge: .top).combined(with: .opacity))
            }
        }
        .animation(.easeInOut(duration: 0.25), value: face.notice)
        .alert("换一个配对？", isPresented: Binding(get: { face.pendingPairing != nil }, set: { if !$0 { face.pendingPairing = nil } }),
               presenting: face.pendingPairing) { p in
            Button("配对") { face.pair(p) }
            Button("取消", role: .cancel) { face.pendingPairing = nil }
        } message: { p in
            Text("这个链接会把这里换成 \(p.name ?? "另一个 Mindform")（\(p.addresses.first.map(host) ?? "")），位置 \(p.place ?? face.place)。")
        }
        .onChange(of: phase, initial: true) { _, phase in
            switch phase {
            case .active: face.foreground()
            case .background: face.background()
            default: break
            }
        }
    }

    private func host(_ address: String) -> String {
        URLComponents(string: address)?.host ?? address
    }
}
