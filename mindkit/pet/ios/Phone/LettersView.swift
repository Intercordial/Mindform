// Her letters (信): all of them, kept on the phone, readable without a connection. Opening one the first time sends
// `read` (now, or on the next connection: PetCore's `Letters.pending`).

import PetCore
import SwiftUI

struct LettersView: View {
    @Environment(Face.self) private var face
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            List(face.letters.reversed(), id: \.key) { letter in
                NavigationLink {
                    LetterView(letter: letter)
                } label: {
                    HStack(alignment: .firstTextBaseline, spacing: 10) {
                        Circle().fill(face.isRead(letter) ? Color.clear : Color.accentColor).frame(width: 8, height: 8)
                        VStack(alignment: .leading, spacing: 3) {
                            Text(letter.title).font(face.isRead(letter) ? .body : .body.weight(.semibold)).lineLimit(2)
                            Text(Words.ago(Date(timeIntervalSince1970: letter.time))).font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
            }
            .overlay {
                if face.letters.isEmpty {
                    ContentUnavailableView("还没有信", systemImage: "envelope", description: Text("\(face.name)写给你的信会放在这里。"))
                }
            }
            .navigationTitle("信")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("好") { dismiss() } } }
        }
    }
}

struct LetterView: View {
    @Environment(Face.self) private var face
    let letter: Letter

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                Text(letter.title).font(.title2.weight(.semibold))
                Text("\(face.name) · \(Words.time(Date(timeIntervalSince1970: letter.time)))").font(.footnote).foregroundStyle(.secondary)
                Text(letter.body).font(.body).lineSpacing(5).textSelection(.enabled)
            }
            .padding(20)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .navigationBarTitleDisplayMode(.inline)
        .onAppear { face.opened(letter) }
    }
}
