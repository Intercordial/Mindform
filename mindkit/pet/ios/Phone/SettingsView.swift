// The settings (设置): the connection, the place, the pairing, and when this build stops opening.

import PetCore
import SwiftUI

struct SettingsView: View {
    @Environment(Face.self) private var face
    @Environment(\.dismiss) private var dismiss
    @State private var place = ""
    @State private var placeError: String?
    @State private var repair = false
    @State private var confirmUnpair = false

    var body: some View {
        NavigationStack {
            Form {
                Section("连接") {
                    Text(face.connection)
                    ForEach(Array(face.settings.addresses.enumerated()), id: \.offset) { i, address in
                        HStack {
                            Text(address).font(.footnote.monospaced()).lineLimit(1).truncationMode(.middle)
                            Spacer()
                            if i == face.settings.preferred { Text("在用").font(.caption).foregroundStyle(.secondary) }
                        }
                    }
                    LabeledContent("密钥", value: face.settings.key.isEmpty ? "没有" : "在钥匙串里")
                }
                Section {
                    TextField(Settings.defaultPlace, text: $place)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .onSubmit { placeError = face.setPlace(place) }
                    if let placeError { Text(placeError).foregroundStyle(.red) }
                } header: {
                    Text("位置")
                } footer: {
                    Text("这台手机是哪一处；空着就是 \(Settings.defaultPlace)。手表以后默认和手机是同一处。")
                }
                Section {
                    if let expires = Provisioning.expires() {
                        LabeledContent("签名到期", value: Words.time(expires))
                        Text("到期后 App 打不开。到时在 Xcode 里再 Run 一次，配对和信都还在。")
                            .font(.footnote).foregroundStyle(.secondary)
                    } else {
                        LabeledContent("签名到期", value: "无（模拟器或没有描述文件）")
                    }
                }
                Section {
                    // TODO(「隐私」): the five switches, all off by default: 允许知道大概位置, 允许看摄像头, 听, 说出声, 触感;
                    // the last 20 uses listed below them.
                    Text("位置、摄像头、听、说出声、触感：下一版。现在她问了也只会得到“做不到”。")
                        .font(.footnote).foregroundStyle(.secondary)
                } header: {
                    Text("隐私")
                }
                Section {
                    Button("重新配对…") { repair = true }
                    Button("解除配对", role: .destructive) { confirmUnpair = true }
                }
            }
            .navigationTitle("设置")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("好") {
                        placeError = face.setPlace(place)
                        if placeError == nil { dismiss() }
                    }
                }
            }
            .onAppear { place = face.settings.placeSet }
            .sheet(isPresented: $repair) { NavigationStack { PairView() } }
            .confirmationDialog("解除配对？", isPresented: $confirmUnpair, titleVisibility: .visible) {
                Button("解除配对", role: .destructive) {
                    face.unpair()
                    dismiss()
                }
            } message: {
                Text("密钥会从钥匙串里删掉；信和记录留在这台手机上。")
            }
        }
    }
}
