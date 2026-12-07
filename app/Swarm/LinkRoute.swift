import Foundation

/// Where a tapped link opens. Every place with a link (messages, posts, progress outputs, the
/// Overview) goes through `Nav.openWeb`, which asks this: local/private hosts and the configured
/// server host open in the built-in viewer, any other web address opens in the system browser.
enum LinkRoute {
    /// Whether `url` opens in the built-in viewer. Anything that is not `http(s)` (a `file://` page,
    /// a runner file) is the app's own and stays in it.
    static func opensInApp(_ url: URL) -> Bool {
        guard let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https" else { return true }
        guard var host = url.host(percentEncoded: false)?.lowercased(), !host.isEmpty else { return false }
        if host.hasPrefix("[") && host.hasSuffix("]") { host = String(host.dropFirst().dropLast()) }
        if host.hasSuffix(".") { host.removeLast() }
        if let rawBase = UserDefaults.standard.string(forKey: "base"),
           let baseHost = URL(string: rawBase)?.host(percentEncoded: false)?.lowercased(),
           !baseHost.isEmpty, host == baseHost {
            return true
        }
        if host == "localhost" || host.hasSuffix(".localhost") { return true }
        // A bare machine name (Tailscale MagicDNS, `http://my-mac:3000`), `.local` or a tailnet name.
        if !host.contains(".") && !host.contains(":") { return true }
        if host.hasSuffix(".local") || host.hasSuffix(".ts.net") { return true }
        if let v4 = ipv4(host) { return localV4(v4) }
        if host.contains(":") { return localV6(host) }
        return false
    }

    private static func ipv4(_ host: String) -> [Int]? {
        let parts = host.split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 4 else { return nil }
        let bytes = parts.compactMap { Int($0) }.filter { (0...255).contains($0) }
        return bytes.count == 4 ? bytes : nil
    }

    /// Loopback, this machine, private networks, and Tailscale's 100.64.0.0/10.
    private static func localV4(_ b: [Int]) -> Bool {
        switch b[0] {
        case 127, 10, 0: return true
        case 100: return (64...127).contains(b[1])
        case 172: return (16...31).contains(b[1])
        case 192: return b[1] == 168
        case 169: return b[1] == 254
        default: return false
        }
    }

    /// Loopback, unique local addresses (Tailscale's fd7a:115c:a1e0::/48 among them) and link-local.
    private static func localV6(_ host: String) -> Bool {
        if host == "::1" || host == "::" { return true }
        return host.hasPrefix("fc") || host.hasPrefix("fd") || host.hasPrefix("fe80:")
    }
}
