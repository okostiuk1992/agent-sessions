// Agent sessions in the menu bar: how many chats wait for you, and the chats to look at.
// It polls the local page's /summary every 5 s; a click opens a chat's page in the browser.
// Built by the page's Settings (Startup card) into /Applications/Agent Sessions.app: state.build_menu_bar_app.
import AppKit

let base = URL(string: "http://127.0.0.1:7340")!

struct Chat: Decodable {
    let status: String
    let detail: String
    let prompt: String
    let project: String
    let url: String
}

struct Summary: Decodable {
    let counts: [String: Int]
    let chats: [Chat]
    let problems: [String]
}

final class Tray: NSObject, NSApplicationDelegate {
    var item: NSStatusItem!

    func applicationDidFinishLaunching(_ notification: Notification) {
        // A full menu bar puts a new item behind the notch. Ask for a place near the right edge the first time;
        // macOS keeps the place you ⌘-drag it to afterwards.
        UserDefaults.standard.register(defaults: ["NSStatusItem Preferred Position AgentSessions": 120])
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item.autosaveName = "AgentSessions"
        item.button?.image = NSImage(systemSymbolName: "bubble.left.and.bubble.right", accessibilityDescription: "Agent sessions")
        item.button?.imagePosition = .imageLeading
        show(nil)
        refresh()
        Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { _ in self.refresh() }
    }

    func refresh() {
        URLSession.shared.dataTask(with: base.appendingPathComponent("summary")) { data, _, _ in
            // The page's own endpoint: a failed request or a body that does not decode means the page is not running.
            let summary = data.flatMap { try? JSONDecoder().decode(Summary.self, from: $0) }
            DispatchQueue.main.async { self.show(summary) }
        }.resume()
    }

    func show(_ summary: Summary?) {
        let menu = NSMenu()
        guard let summary else {
            item.button?.title = " !"
            menu.addItem(withTitle: "The Agent sessions page is not running", action: nil, keyEquivalent: "")
            menu.addItem(action("Start it", #selector(startPage)))
            finish(menu)
            return
        }
        let waiting = summary.counts["waiting", default: 0], review = summary.counts["review", default: 0]
        item.button?.title = waiting > 0 ? " \(waiting)" : review > 0 ? " ✓\(review)" : ""
        for problem in summary.problems {
            menu.addItem(withTitle: "⚠ \(problem)", action: nil, keyEquivalent: "")
        }
        let groups: [(String, String)] = [("waiting", "Waiting for you"), ("stalled", "Stalled"), ("review", "Ready for review")]
        for (status, heading) in groups {
            let chats = summary.chats.filter { $0.status == status }
            if chats.isEmpty { continue }
            menu.addItem(.separator())
            menu.addItem(withTitle: "\(heading) (\(chats.count))", action: nil, keyEquivalent: "")
            for chat in chats {
                let entry = action(String(chat.prompt.prefix(60)), #selector(openChat(_:)))
                entry.representedObject = chat.url
                entry.toolTip = chat.detail
                entry.attributedTitle = NSAttributedString(string: String(chat.prompt.prefix(60)) + "  " + chat.project,
                                                           attributes: [.font: NSFont.menuFont(ofSize: 0)])
                menu.addItem(entry)
            }
        }
        if waiting + review + summary.counts["stalled", default: 0] == 0 {
            menu.addItem(withTitle: "Nothing waits for you", action: nil, keyEquivalent: "")
        }
        finish(menu)
    }

    func finish(_ menu: NSMenu) {
        menu.addItem(.separator())
        menu.addItem(action("Open Agent sessions", #selector(openPage), key: "o"))
        menu.addItem(action("Settings…", #selector(openSettings), key: ","))
        menu.addItem(.separator())
        menu.addItem(action("Quit the menu bar icon", #selector(quit), key: "q"))
        item.menu = menu
    }

    func action(_ title: String, _ selector: Selector, key: String = "") -> NSMenuItem {
        let entry = NSMenuItem(title: title, action: selector, keyEquivalent: key)
        entry.target = self
        return entry
    }

    @objc func openChat(_ sender: NSMenuItem) {
        if let path = sender.representedObject as? String, let url = URL(string: path, relativeTo: base) {
            NSWorkspace.shared.open(url)
        }
    }

    @objc func openPage() { NSWorkspace.shared.open(base) }
    @objc func openSettings() { NSWorkspace.shared.open(base.appendingPathComponent("settings")) }
    @objc func quit() { NSApp.terminate(nil) }

    @objc func startPage() {
        // The same start the sessions-start script does; the next poll shows whether it came up.
        let page = Process()
        page.executableURL = URL(fileURLWithPath: "/bin/sh")
        page.arguments = ["-c", "\"$HOME/.local/bin/sessions-start\""]
        try? page.run()
    }
}

let app = NSApplication.shared
let tray = Tray()
app.delegate = tray
app.setActivationPolicy(.accessory)  // a menu bar icon only: no Dock icon, no window
app.run()
