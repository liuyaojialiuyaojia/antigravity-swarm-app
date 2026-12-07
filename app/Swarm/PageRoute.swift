import Foundation

/// Where a web pane loads its address from, and what address it shows back for what loaded:
///
/// - A `file://` page (an HTML, PDF or SVG file an agent linked) opens through swarmd's `/__fs/open`
///   endpoint (or the runner's `/v1/fs/<path>` in direct mode), which serves relative assets cleanly.
/// - An `http://localhost:<port>` server opens directly against the runner host in direct mode
///   (replacing `localhost`/`127.0.0.1` with the configured server host).
enum PageRoute {
    /// The runner's default port on a machine, which serves its files at `/v1/fs/<absolute path>`.
    static let runnerPort = 41120

    /// What the page loads for `url`: a `file://` page through `/__fs/open` (or `/v1/fs/` in direct mode),
    /// and a `localhost` page against the configured server host.
    static func load(_ url: URL, machine: String, port: Int, token: String, base: String) -> URL {
        if url.isFileURL { return filePage(url, machine: machine, token: token, base: base) ?? url }
        return directLocalhostPage(url, port: port, base: base) ?? url
    }

    /// The address to show for what the page has loaded: a `/__fs/` or `/v1/fs/` file as its `file://`
    /// address, a rewritten runner-host page as its `localhost` address, and nil while a redirect is in flight.
    static func shown(_ loaded: URL, port: Int?, base: String) -> URL? {
        if let baseHost = URL(string: base)?.host(), loaded.host() == baseHost {
            let path = loaded.path(percentEncoded: false)
            if path == "/__fs/open" { return nil }
            if let file = filePath(in: path) { return URL(fileURLWithPath: file) }
            if path.hasPrefix("/v1/fs/") {
                let file = String(path.dropFirst("/v1/fs".count))
                return URL(fileURLWithPath: file.isEmpty ? "/" : file)
            }
            if let port, loaded.port == port {
                var c = URLComponents(url: loaded, resolvingAgainstBaseURL: false)
                c?.scheme = "http"
                c?.host = "localhost"
                c?.port = port
                return c?.url
            }
            return loaded
        }
        return loaded
    }

    /// The absolute path in `/__fs/<machine>/<absolute path>`, nil for any other path.
    private static func filePath(in path: String) -> String? {
        guard path.hasPrefix("/__fs/") else { return nil }
        let rest = path.dropFirst("/__fs/".count)
        guard let slash = rest.firstIndex(of: "/"), !rest[rest.startIndex..<slash].isEmpty else { return nil }
        let file = String(rest[slash...])
        return file.count > 1 ? file : nil
    }

    /// `<base>/__fs/open?machine=&path=&token=` when linked through swarmd (machine is known), or
    /// `<base>/v1/fs<path>[?token=...]` in direct single-machine mode.
    private static func filePage(_ url: URL, machine: String, token: String, base: String) -> URL? {
        guard var c = URLComponents(string: base) else { return nil }
        var path = url.path(percentEncoded: false)
        if path.isEmpty { path = "/" }
        var root = c.path
        if root.hasSuffix("/") { root.removeLast() }
        if !machine.isEmpty && (c.scheme == "https" || c.port != runnerPort) {
            if let q = url.query(percentEncoded: false) { path += "?" + q }
            c.path = root + "/__fs/open"
            c.percentEncodedQueryItems = [
                URLQueryItem(name: "machine", value: escaped(machine)),
                URLQueryItem(name: "path", value: escaped(path)),
                URLQueryItem(name: "token", value: escaped(token)),
            ]
            return c.url
        }
        c.path = root + "/v1/fs" + path
        var items = url.query.map { URLComponents(string: "http://x?\($0)")?.queryItems ?? [] } ?? []
        if !token.isEmpty {
            items.append(URLQueryItem(name: "token", value: token))
        }
        c.queryItems = items.isEmpty ? nil : items
        return c.url
    }

    private static func directLocalhostPage(_ url: URL, port: Int, base: String) -> URL? {
        guard let host = URL(string: base)?.host(), !host.isEmpty else { return url }
        var c = URLComponents(url: url, resolvingAgainstBaseURL: false)
        c?.scheme = "http"
        c?.host = host
        c?.port = port
        return c?.url
    }

    /// Everything but the unreserved characters, so a `+` or a `?` in a file name survives the round trip.
    private static func escaped(_ text: String) -> String {
        var allowed = CharacterSet.alphanumerics
        allowed.insert(charactersIn: "-._~")
        return text.addingPercentEncoding(withAllowedCharacters: allowed) ?? text
    }
}
