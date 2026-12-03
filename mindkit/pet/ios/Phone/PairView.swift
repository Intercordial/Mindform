// Pairing (配对; docs/Mobile.md): by the link the Mac shows as a QR code (`mindform-pet://pair?…`: the Camera app
// opens it in this app), or by typing the address and the key. The key goes into the Keychain.

import PetCore
import SwiftUI

struct PairView: View {
    @Environment(Face.self) private var face
    @Environment(\.dismiss) private var dismiss
    /// The first screen of an app not yet paired (else a sheet from the settings).
    var first = false
    @State private var address = ""
    @State private var key = ""
    @State private var place = ""
    @State private var error: String?

    var body: some View {
        Form {
            Section {
                VStack(alignment: .leading, spacing: 8) {
                    Text("和你的 Mindform 配对").font(.title3.weight(.semibold))
                    Text("用相机扫配对的二维码（一个 mindform-pet://pair 链接），这里就配好了。没有二维码时，在下面手填。")
                        .font(.callout).foregroundStyle(.secondary)
                }
                .padding(.vertical, 4)
                // TODO(扫码): scan in the app (AVCaptureMetadataOutput or VisionKit's DataScannerViewController; the camera
                // only for this, not 允许看摄像头). Until then the Camera app opens the link.
                Label("在这里扫码：下一版", systemImage: "qrcode.viewfinder").foregroundStyle(.secondary)
            }
            Section {
                TextField("ws://100.x.y.z:8716/", text: $address)
                    .keyboardType(.URL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                SecureField("密钥（PET_KEY）", text: $key)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
            } header: {
                Text("地址和密钥")
            } footer: {
                Text("地址是宠物模块的 face_listen，经 Tailscale 或 TLS 入口。密钥存进这台手机的钥匙串，不进 iCloud。")
            }
            Section {
                TextField(Settings.defaultPlace, text: $place)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
            } header: {
                Text("位置")
            } footer: {
                Text("这台手机是哪一处；空着就是 \(Settings.defaultPlace)。")
            }
            if let error {
                Text(error).foregroundStyle(.red)
            }
            Button("配对") {
                error = face.pair(address: address, key: key, place: place)
                if error == nil && !first { dismiss() }
            }
            .disabled(address.trimmingCharacters(in: .whitespaces).isEmpty)
        }
        .navigationTitle(first ? "Mindform" : "重新配对")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear {
            if place.isEmpty { place = face.settings.placeSet }
            if address.isEmpty { address = face.settings.address ?? "" }
        }
    }
}
