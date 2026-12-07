// Unit tests for LinkRoute: outside web links open in the system browser, configured server and
// local/private machines in the built-in viewer. Run by scripts/agent-state-check.js with Swarm/LinkRoute.swift.
import Foundation

let prevBase = UserDefaults.standard.object(forKey: "base")
UserDefaults.standard.set("https://agentix.example.com", forKey: "base")
defer {
    if let prevBase { UserDefaults.standard.set(prevBase, forKey: "base") }
    else { UserDefaults.standard.removeObject(forKey: "base") }
}

var failures = 0
func expect(_ link: String, inApp: Bool, line: Int = #line) {
    guard let url = URL(string: link) else { failures += 1; print("FAIL line \(line): bad URL \(link)"); return }
    if LinkRoute.opensInApp(url) != inApp {
        failures += 1
        print("FAIL line \(line): \(link) should open \(inApp ? "in the viewer" : "in the browser")")
    }
}

// Configured server host.
expect("https://agentix.example.com/v1/meta", inApp: true)
expect("HTTPS://Agentix.Example.COM/x", inApp: true)
expect("https://agentix.example.com./", inApp: true)
// Local addresses.
expect("http://localhost:3000/", inApp: true)
expect("http://127.0.0.1:8080", inApp: true)
expect("http://0.0.0.0:5173", inApp: true)
expect("http://[::1]:3000/", inApp: true)
expect("http://192.168.1.20/", inApp: true)
expect("http://10.0.0.5:9000", inApp: true)
expect("http://studio.local:8000", inApp: true)
// Tailscale machines.
expect("http://100.108.144.39:41120/", inApp: true)
expect("http://my-mac:3000/", inApp: true)
expect("https://my-mac.tail1234.ts.net/", inApp: true)
expect("http://[fd7a:115c:a1e0::1]:80/", inApp: true)
// The app's own links stay in the app.
expect("file:///Users/alice/report.html", inApp: true)
// Everything else goes to the browser.
expect("https://github.com/example/repo/pull/1", inApp: false)
expect("https://www.google.com/search?q=x", inApp: false)
expect("https://other.example.com/", inApp: false)
expect("https://agentix.example.com.evil.com/", inApp: false)
expect("http://100.200.1.1/", inApp: false)
expect("http://172.32.0.1/", inApp: false)
expect("https://8.8.8.8/", inApp: false)

if failures > 0 { print("link route tests: \(failures) failed"); exit(1) }
print("link route tests: PASSED")
