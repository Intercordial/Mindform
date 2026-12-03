// The record (记录): what she said here, the letters that came, what he typed, the newest at the bottom. Lines she said
// while the phone was in his pocket come in from `said` at their own time.

import SwiftUI

struct HistoryView: View {
    @Environment(Face.self) private var face
    @Environment(\.dismiss) private var dismiss
    @State private var confirmClear = false

    var body: some View {
        NavigationStack {
            ScrollViewReader { reader in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 10) {
                        ForEach(face.history.items) { item in
                            Line(item: item, name: face.name).id(item.id)
                        }
                    }
                    .padding(16)
                }
                .onAppear { if let last = face.history.items.last { reader.scrollTo(last.id, anchor: .bottom) } }
            }
            .overlay {
                if face.history.items.isEmpty {
                    ContentUnavailableView("还没有记录", systemImage: "clock", description: Text("她在这里说的话和你打的字会记在这里。"))
                }
            }
            .navigationTitle("记录")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) { Button("好") { dismiss() } }
                ToolbarItem(placement: .destructiveAction) {
                    Button("清空") { confirmClear = true }.disabled(face.history.items.isEmpty)
                }
            }
            .confirmationDialog("清空这台手机上的记录？", isPresented: $confirmClear, titleVisibility: .visible) {
                Button("清空", role: .destructive) { face.history.clear() }
            }
        }
    }

    struct Line: View {
        let item: History.Item
        let name: String

        var body: some View {
            let mine = item.who == "me"
            VStack(alignment: mine ? .trailing : .leading, spacing: 3) {
                Text("\(mine ? "我" : item.name ?? name) · \(Words.time(item.time))").font(.caption2).foregroundStyle(.secondary)
                Group {
                    if item.letter != nil {
                        Label(item.text, systemImage: "envelope")
                    } else {
                        Text(item.text)
                    }
                }
                .font(.callout)
                .textSelection(.enabled)
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .background(RoundedRectangle(cornerRadius: 14, style: .continuous)
                    .fill(mine ? Color.accentColor.opacity(0.18) : Color.secondary.opacity(0.12)))
            }
            .frame(maxWidth: .infinity, alignment: mine ? .trailing : .leading)
        }
    }
}
