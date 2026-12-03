// Pairing a phone (or a watch) with the pet module, and when the app stops opening (docs/Mobile.md, 配对 and 构建与分发).
//
//   mindform-pet://pair?a=<address 1>&a=<address 2>&k=<key>&p=phone&n=Aki
//
// `a` (one or more, tried in order), `k` the key, `p` the place (optional; the app's default otherwise), `n` the
// Mindform's name (optional, for the screen until the module says it). The Mac app shows it as a QR code; the host's
// `mindform pet pair` prints it. The key is a secret: nothing here prints it.

import Foundation

public struct Pairing: Equatable {
    public static let scheme = "mindform-pet"

    public let addresses: [String]
    public let key: String
    public let place: String?
    public let name: String?

    public init(addresses: [String], key: String, place: String? = nil, name: String? = nil) {
        self.addresses = addresses
        self.key = key
        self.place = place
        self.name = name
    }

    /// A pairing link; nil when it is not one or lacks an address or the key. Addresses that are not ws(s)/http(s)
    /// are left out; a place that is not the name of a place is ignored.
    public init?(url: URL) {
        guard url.scheme?.lowercased() == Pairing.scheme,
              let parts = URLComponents(url: url, resolvingAgainstBaseURL: false),
              (parts.host ?? "").lowercased() == "pair" || parts.path.trimmingCharacters(in: CharacterSet(charactersIn: "/")) == "pair"
        else { return nil }
        let items = parts.queryItems ?? []
        let addresses = items.filter { $0.name == "a" }.compactMap(\.value).compactMap { typed -> String? in
            let url = Address.split(typed).url
            return Address.endpoint(url: url, key: "") != nil ? url : nil
        }
        guard !addresses.isEmpty, let key = items.first(where: { $0.name == "k" })?.value, !key.isEmpty else { return nil }
        self.addresses = addresses
        self.key = key
        place = items.first { $0.name == "p" }?.value.flatMap { Address.isPlace($0) ? $0 : nil }
        name = items.first { $0.name == "n" }?.value.flatMap { $0.isEmpty ? nil : $0 }
    }

    /// The link for this pairing (to show as a QR code).
    public var url: URL? {
        var parts = URLComponents()
        parts.scheme = Pairing.scheme
        parts.host = "pair"
        var items = addresses.map { URLQueryItem(name: "a", value: $0) }
        items.append(URLQueryItem(name: "k", value: key))
        if let place { items.append(URLQueryItem(name: "p", value: place)) }
        if let name { items.append(URLQueryItem(name: "n", value: name)) }
        parts.percentEncodedQuery = items.map { item in
            let value = (item.value ?? "").addingPercentEncoding(withAllowedCharacters: .alphanumerics.union(CharacterSet(charactersIn: "-._~"))) ?? ""
            return "\(item.name)=\(value)"
        }.joined(separator: "&")
        return parts.url
    }
}

// --------------------------------------------------------------------------------------------- the signature

public enum Provisioning {
    /// When an app signed with this provisioning profile (`embedded.mobileprovision`: a signed plist) stops opening;
    /// nil when it says nothing (no profile: the simulator, an App Store build). The free Personal Team's last seven
    /// days: the face says it in its hello (`x-expires`) so that the Mindform can remind the owner.
    public static func expires(profile data: Data) -> Date? {
        // the plist sits in the CMS envelope as it is: find it, rather than take the envelope apart
        guard let start = data.range(of: Data("<?xml".utf8)), let end = data.range(of: Data("</plist>".utf8), in: start.lowerBound..<data.endIndex)
        else { return nil }
        let plist = data.subdata(in: start.lowerBound..<end.upperBound)
        guard let d = try? PropertyListSerialization.propertyList(from: plist, format: nil) as? [String: Any] else { return nil }
        return d["ExpirationDate"] as? Date
    }

    /// The expiry of the app this code runs in, from its bundle's `embedded.mobileprovision`.
    public static func expires(bundle: Bundle = .main) -> Date? {
        guard let url = bundle.url(forResource: "embedded", withExtension: "mobileprovision"),
              let data = try? Data(contentsOf: url) else { return nil }
        return expires(profile: data)
    }
}
