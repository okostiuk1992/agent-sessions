// Agent sessions in the menu bar: how many chats wait for you, and the chats to look at.
// It polls the local page's /summary every 5 s. A chat opens in its own app (and counts as reviewed);
// with ⌥ (Option) held, its page opens in the browser. Opening the app yourself opens the page.
// Built by the page's Settings (Startup card) into /Applications/Agent Sessions.app: state.build_menu_bar_app.
import AppKit
import UserNotifications

let base = URL(string: "http://127.0.0.1:7340")!

struct Chat: Decodable {
    let tool: String
    let id: String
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

struct ChatRef: Decodable {
    let tool: String
    let id: String
}

struct Notice: Decodable {
    let id: Int
    let title: String
    let message: String
    let url: String
    let chat: ChatRef?
    let mac: Bool
    let sound: Bool
}

struct Notices: Decodable {
    let latest: Int
    let notices: [Notice]
}

final class Tray: NSObject, NSApplicationDelegate, UNUserNotificationCenterDelegate {
    var item: NSStatusItem!

    func applicationDidFinishLaunching(_ notification: Notification) {
        // Opened again from Applications or Spotlight while one runs: the page is what you came for; one icon is enough.
        let others = NSRunningApplication.runningApplications(withBundleIdentifier: Bundle.main.bundleIdentifier ?? "")
            .filter { $0 != NSRunningApplication.current }
        if !others.isEmpty {
            openPage()
            NSApp.terminate(nil)
            return
        }
        // Opened by you (not started at login by its LaunchAgent): open the page too.
        if ProcessInfo.processInfo.environment["XPC_SERVICE_NAME"] != "local.agent-sessions.tray" {
            openPage()
        }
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
        // Mac notifications: shown by this app once you allow it, so a click opens the chat.
        UNUserNotificationCenter.current().delegate = self
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { _, _ in }
        Timer.scheduledTimer(withTimeInterval: 3, repeats: true) { _ in self.pollNotices() }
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
                entry.representedObject = chat
                entry.toolTip = [chat.detail, "Click: open in its app · ⌥-click: open its page"].filter { !$0.isEmpty }.joined(separator: "\n")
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
        guard let chat = sender.representedObject as? Chat else { return }
        if NSEvent.modifierFlags.contains(.option) {
            if let url = URL(string: chat.url, relativeTo: base) { NSWorkspace.shared.open(url) }
            return
        }
        openInApp(tool: chat.tool, id: chat.id)
    }

    /// The page's Open button: the chat in its harness's own app (Terminal when the app cannot show it), marked reviewed.
    func openInApp(tool: String, id: String) {
        var request = URLRequest(url: base.appendingPathComponent("open"))
        request.httpMethod = "POST"
        request.setValue(base.absoluteString, forHTTPHeaderField: "Origin")  // the page accepts actions only from itself
        request.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
        var form = URLComponents()
        form.queryItems = [URLQueryItem(name: "tool", value: tool), URLQueryItem(name: "id", value: id), URLQueryItem(name: "where", value: "app")]
        request.httpBody = form.percentEncodedQuery?.data(using: .utf8)
        URLSession.shared.dataTask(with: request) { _, _, _ in
            DispatchQueue.main.async { self.refresh() }  // it is reviewed now: the menu drops it
        }.resume()
    }

    /// New notices for this Mac, every 3 s while you allow notifications; asking tells the page this app shows them now.
    func pollNotices() {
        UNUserNotificationCenter.current().getNotificationSettings { settings in
            guard settings.authorizationStatus == .authorized else { return }  // not allowed: the page keeps its own notifications
            let last = UserDefaults.standard.integer(forKey: "lastNotice")
            var parts = URLComponents(url: base.appendingPathComponent("notices"), resolvingAgainstBaseURL: false)!
            parts.queryItems = [URLQueryItem(name: "mac", value: "1")] + (last > 0 ? [URLQueryItem(name: "after", value: String(last))] : [])
            URLSession.shared.dataTask(with: parts.url!) { data, _, _ in
                guard let data, let found = try? JSONDecoder().decode(Notices.self, from: data) else { return }  // the page is down
                if last == 0 || found.latest < last {  // first time, or the page restarted: count from now
                    UserDefaults.standard.set(found.latest, forKey: "lastNotice")
                    return
                }
                for notice in found.notices where notice.id > UserDefaults.standard.integer(forKey: "lastNotice") {
                    UserDefaults.standard.set(notice.id, forKey: "lastNotice")
                    if notice.mac { self.post(notice) }
                }
            }.resume()
        }
    }

    func post(_ notice: Notice) {
        let content = UNMutableNotificationContent()
        content.title = notice.title
        content.body = notice.message
        content.sound = notice.sound ? .default : nil
        content.userInfo = ["url": notice.url, "tool": notice.chat?.tool ?? "", "id": notice.chat?.id ?? ""]
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "notice-\(notice.id)", content: content, trigger: nil))
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        done([.banner, .list, .sound])  // show it even though this app counts as in front
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler done: @escaping () -> Void) {
        let info = response.notification.request.content.userInfo
        let tool = info["tool"] as? String ?? "", id = info["id"] as? String ?? "", path = info["url"] as? String ?? "/"
        DispatchQueue.main.async {
            if !tool.isEmpty {
                self.openInApp(tool: tool, id: id)  // a chat: where you answer it
            } else if let url = URL(string: path, relativeTo: base) {
                NSWorkspace.shared.open(url)  // a pull request, or the page
            }
        }
        done()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        openPage()  // clicked in the Dock, Applications or Spotlight while it runs
        return false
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
