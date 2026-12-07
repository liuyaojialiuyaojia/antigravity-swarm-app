// Unit tests for PageRoute: a `file://` page opens through swarmd's /__fs/open (or direct /v1/fs/),
// a localhost page opens against the configured host, and both show their own address back.
// Run by scripts/agent-state-check.js with Swarm/PageRoute.swift.
import Foundation

var failures = 0
let base = "https://agentix.example.com"
let token = "app-token-xyz"

func fail(_ why: String, line: Int) {
    failures += 1
    print("FAIL line \(line): \(why)")
}

func check(_ what: String, _ got: String?, _ want: String?, line: Int = #line) {
    if got != want { fail("\(what)\n  got  \(got ?? "nil")\n  want \(want ?? "nil")", line: line) }
}

/// Where `address` loads from, split into its site, its path and its query parameters (decoded), so a
/// test reads what matters and not Foundation's choice of escapes.
func opened(_ address: String, machine: String = "cloud", port: Int = PageRoute.runnerPort, site base: String = base)
    -> (site: String, path: String, query: [String: String])? {
    guard let url = URL(string: address) else { return nil }
    let out = PageRoute.load(url, machine: machine, port: port, token: token, base: base)
    guard let c = URLComponents(url: out, resolvingAgainstBaseURL: false), let scheme = c.scheme, let host = c.host else { return nil }
    var query: [String: String] = [:]
    for item in c.queryItems ?? [] { query[item.name] = item.value ?? "" }
    let portSuffix = c.port.map { ":\($0)" } ?? ""
    return ("\(scheme)://\(host)\(portSuffix)", c.path, query)
}

func shown(_ address: String, port: Int?, site base: String = base) -> String? {
    guard let url = URL(string: address) else { return nil }
    return PageRoute.shown(url, port: port, base: base)?.absoluteString
}

// --- A file:// page goes to swarmd's /__fs/open ---

if let page = opened("file:///home/user/artifacts/demo/mockups.html") {
    check("a file:// HTML page opens on swarmd", page.site, "https://agentix.example.com")
    check("through /__fs/open", page.path, "/__fs/open")
    check("naming the machine", page.query["machine"], "cloud")
    check("with the file's absolute path", page.query["path"], "/home/user/artifacts/demo/mockups.html")
    check("and the app's token", page.query["token"], token)
} else { fail("a file:// page produced no address", line: #line) }

if let page = opened("file:///Users/alice/artifacts/release/notes.pdf", machine: "dev-mac") {
    check("a PDF on a Mac names that machine", page.query["machine"], "dev-mac")
    check("with its Mac path", page.query["path"], "/Users/alice/artifacts/release/notes.pdf")
} else { fail("a PDF produced no address", line: #line) }

// A space and a plus must come back as themselves: `URLComponents.queryItems` leaves `+` alone and a
// server reads that as a space, so PageRoute escapes the path itself.
if let page = opened("file:///home/user/artifacts/a%20b/c+d.svg") {
    check("a space and a plus in a file name survive", page.query["path"], "/home/user/artifacts/a b/c+d.svg")
} else { fail("an SVG produced no address", line: #line) }

// A base set by hand in Settings is used as it is.
if let page = opened("file:///home/user/artifacts/x/p.html", site: "https://staging.example.com/") {
    check("a custom base keeps its host", page.site, "https://staging.example.com")
    check("and still uses /__fs/open", page.path, "/__fs/open")
} else { fail("a custom base produced no address", line: #line) }

// Direct single-machine runner base uses /v1/fs/.
if let page = opened("file:///Users/alice/report.html", machine: "", site: "http://192.168.1.10:41120") {
    check("a direct file:// page opens on the runner host", page.site, "http://192.168.1.10:41120")
    check("through /v1/fs", page.path, "/v1/fs/Users/alice/report.html")
    check("carrying token", page.query["token"], token)
} else { fail("a direct file:// page produced no address", line: #line) }

// --- A localhost page rewrites its host to the configured server host ---

if let page = opened("http://localhost:5173/app?x=1", machine: "dev", port: 5173, site: "http://192.168.1.10:41120") {
    check("a localhost server opens on the configured host", page.site, "http://192.168.1.10:5173")
    check("with its path", page.path, "/app")
    check("and query", page.query["x"], "1")
} else { fail("a localhost page produced no address", line: #line) }

// --- What the address field shows back ---

check(
    "a swarmd file shows its file:// address, not the internal one",
    shown("https://agentix.example.com/__fs/cloud/home/user/artifacts/demo/mockups.html", port: nil),
    "file:///home/user/artifacts/demo/mockups.html"
)
check(
    "a relative file of the page shows its own file:// address",
    shown("https://agentix.example.com/__fs/cloud/home/user/artifacts/demo/img/a.png", port: nil),
    "file:///home/user/artifacts/demo/img/a.png"
)
check(
    "an encoded space in the address comes back as the file's real path",
    shown("https://agentix.example.com/__fs/dev-mac/Users/alice/artifacts/a%20b/c.html", port: nil),
    "file:///Users/alice/artifacts/a%20b/c.html"
)
check(
    "a direct /v1/fs file shows its file:// address",
    shown("http://192.168.1.10:41120/v1/fs/Users/alice/report.html", port: nil, site: "http://192.168.1.10:41120"),
    "file:///Users/alice/report.html"
)
check("the /__fs/open redirect shows nothing while it is in flight", shown("https://agentix.example.com/__fs/open?machine=cloud", port: nil), nil)
check("a page on swarmd that is not a file shows itself", shown("https://agentix.example.com/v1/meta", port: nil), "https://agentix.example.com/v1/meta")
check("a bare /__fs/<machine> with no path shows itself", shown("https://agentix.example.com/__fs/cloud", port: nil), "https://agentix.example.com/__fs/cloud")
check("a rewritten localhost page shows its localhost address", shown("http://192.168.1.10:5173/app/x", port: 5173, site: "http://192.168.1.10:41120"), "http://localhost:5173/app/x")
check("any other web page shows itself", shown("https://github.com/example/repo", port: nil), "https://github.com/example/repo")

// The address the tab keeps never carries the token.
for address in [
    "https://agentix.example.com/__fs/cloud/home/user/artifacts/x/p.html",
    "http://192.168.1.10:5173/app/x",
] {
    if let got = shown(address, port: 5173), got.contains(token) {
        fail("the shown address carries the token: \(got)", line: #line)
    }
}

if failures > 0 {
    print("page route tests: \(failures) FAILED")
    exit(1)
}
print("page route tests: PASSED")
