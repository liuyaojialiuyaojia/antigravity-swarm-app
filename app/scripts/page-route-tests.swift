// Unit tests for PageRoute: a `file://` page opens through swarmd's /__fs/open (or runner /v1/fs in direct mode),
// a localhost page opens against the configured server host, and both show their own address back.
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

func opened(_ address: String, machine: String = "cloud", port: Int = PageRoute.runnerPort, site base: String = base)
    -> (site: String, path: String, query: [String: String])? {
    guard let url = URL(string: address) else { return nil }
    let out = PageRoute.load(url, machine: machine, port: port, token: token, base: base)
    guard let c = URLComponents(url: out, resolvingAgainstBaseURL: false), let scheme = c.scheme, let host = c.host else { return nil }
    let portStr = c.port.map { ":\($0)" } ?? ""
    var query: [String: String] = [:]
    for item in c.queryItems ?? [] { query[item.name] = item.value ?? "" }
    return ("\(scheme)://\(host)\(portStr)", c.path, query)
}

func shown(_ address: String, port: Int?, site base: String = base) -> String? {
    guard let url = URL(string: address) else { return nil }
    return PageRoute.shown(url, port: port, base: base)?.absoluteString
}

// --- A file:// page goes to swarmd /__fs/open in hub mode ---

if let page = opened("file:///home/alice/artifacts/wiki/mockups.html") {
    check("a file:// HTML page opens on swarmd", page.site, "https://agentix.example.com")
    check("through /__fs/open", page.path, "/__fs/open")
    check("naming the machine", page.query["machine"], "cloud")
    check("with the file's absolute path", page.query["path"], "/home/alice/artifacts/wiki/mockups.html")
    check("and the app's token", page.query["token"], token)
} else { fail("a file:// page produced no address", line: #line) }

if let page = opened("file:///Users/alice/artifacts/release/notes.pdf", machine: "dev-mac") {
    check("a PDF on a Mac names that machine", page.query["machine"], "dev-mac")
    check("with its Mac path", page.query["path"], "/Users/alice/artifacts/release/notes.pdf")
} else { fail("a PDF produced no address", line: #line) }

if let page = opened("file:///home/alice/artifacts/a%20b/c+d.svg") {
    check("a space and a plus in a file name survive", page.query["path"], "/home/alice/artifacts/a b/c+d.svg")
} else { fail("an SVG produced no address", line: #line) }

// Direct single-machine runner mode falls back to /v1/fs.
if let page = opened("file:///Users/alice/report.html", machine: "dev-mac", site: "http://127.0.0.1:41120") {
    check("direct runner opens file:// at /v1/fs", page.path, "/v1/fs/Users/alice/report.html")
    check("carrying the runner token", page.query["token"], token)
} else { fail("direct mode file:// failed", line: #line) }

// --- A localhost page rewrites host to configured base host ---

if let page = opened("http://localhost:5173/app?x=1", machine: "devbox", port: 5173) {
    check("a localhost page opens on base host with target port", page.site, "http://agentix.example.com:5173")
    check("keeping path", page.path, "/app")
    check("keeping query", page.query["x"], "1")
} else { fail("a localhost page produced no address", line: #line) }

// --- What the address field shows back ---

check(
    "a swarmd file shows its file:// address",
    shown("https://agentix.example.com/__fs/cloud/home/alice/artifacts/wiki/mockups.html", port: nil),
    "file:///home/alice/artifacts/wiki/mockups.html"
)
check(
    "a direct runner file shows its file:// address",
    shown("http://127.0.0.1:41120/v1/fs/Users/alice/report.html", port: nil, site: "http://127.0.0.1:41120"),
    "file:///Users/alice/report.html"
)
check("the /__fs/open redirect shows nothing while in flight", shown("https://agentix.example.com/__fs/open?machine=cloud", port: nil), nil)
check("a page on swarmd that is not a file shows itself", shown("https://agentix.example.com/v1/meta", port: nil), "https://agentix.example.com/v1/meta")
check("a localhost page shows its localhost address", shown("http://agentix.example.com:5173/app/x", port: 5173), "http://localhost:5173/app/x")
check("any other web page shows itself", shown("https://github.com/org/repo", port: nil), "https://github.com/org/repo")

if failures > 0 {
    print("page route tests: \(failures) FAILED")
    exit(1)
}
print("page route tests: PASSED")
