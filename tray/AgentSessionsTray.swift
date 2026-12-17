// Agent sessions in the menu bar: how many chats wait for you, and the chats to look at.
// It polls the local page's /summary every 5 s. A chat opens in its own app;
// with ⌥ (Option) held, its page opens in the browser. Opening the app yourself opens the page.
// Built by the page's Settings (Startup card) into /Applications/Agent Sessions.app: state.build_menu_bar_app.
import AppKit
import UserNotifications

let base = URL(string: "http://127.0.0.1:7340")!
let amber = NSColor(red: 0.96, green: 0.69, blue: 0.25, alpha: 1)  // the app icon's "waiting for you" dot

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
    let statuses: [String: String]  // "tool:id" -> status, for every chat waiting, stalled or ready for review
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
    let kind: String?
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
        let byLaunchAgent = ProcessInfo.processInfo.environment["XPC_SERVICE_NAME"] == "local.agent-sessions.tray"
        let others = NSRunningApplication.runningApplications(withBundleIdentifier: Bundle.main.bundleIdentifier ?? "")
            .filter { $0 != NSRunningApplication.current }
        if byLaunchAgent {
            others.forEach { $0.terminate() }  // started at login or after a rebuild: this copy replaces any other
        } else {
            if !CommandLine.arguments.contains("--updated") { openPage() }
            if !others.isEmpty {  // one icon is enough
                NSApp.terminate(nil)
                return
            }
        }
        // A full menu bar puts a new item behind the notch. Ask for a place near the right edge the first time;
        // macOS keeps the place you ⌘-drag it to afterwards.
        UserDefaults.standard.register(defaults: ["NSStatusItem Preferred Position AgentSessions": 120])
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item.autosaveName = "AgentSessions"
        item.button?.imagePosition = .imageLeading
        show(nil)
        refresh()
        Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { _ in self.refresh() }
        // Mac notifications: shown by this app once you allow it, so a click opens the chat.
        UNUserNotificationCenter.current().delegate = self
        // Buttons on a chat's notification (hover over it): its page, and for one ready for review, Mark reviewed.
        let page = UNNotificationAction(identifier: "page", title: "Open page", options: [])
        let reviewed = UNNotificationAction(identifier: "reviewed", title: "Mark reviewed", options: [])
        UNUserNotificationCenter.current().setNotificationCategories([
            UNNotificationCategory(identifier: "chat", actions: [page], intentIdentifiers: []),
            UNNotificationCategory(identifier: "review", actions: [reviewed, page], intentIdentifiers: []),
        ])
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { granted, error in
            NSLog("Notifications allowed: %@ %@", granted ? "yes" : "no", error.map { "\($0)" } ?? "")  // in tray.log
        }
        Timer.scheduledTimer(withTimeInterval: 3, repeats: true) { _ in self.pollNotices() }
    }

    /// The menu bar icon, with a badge at its top right: a dot, or a circle with count when count > 0.
    func icon(badge: NSColor?, count: Int) -> NSImage {
        let symbol = NSImage(systemSymbolName: "bubble.left.and.bubble.right", accessibilityDescription: "Agent sessions")!
        guard let badge else {
            symbol.isTemplate = true  // macOS colors it for light and dark menu bars
            return symbol
        }
        let text = count > 9 ? "9+" : count > 0 ? String(count) : ""
        let font = NSFont.systemFont(ofSize: 9, weight: .bold)
        let label = NSAttributedString(string: text, attributes: [.font: font, .foregroundColor: NSColor.black])
        let side = text.isEmpty ? 7 : max(11, label.size().width + 4)
        let size = NSSize(width: symbol.size.width + side / 2, height: 18)
        let image = NSImage(size: size, flipped: false) { _ in
            // Drawn when shown, so labelColor follows the menu bar's light or dark look.
            let mark = NSRect(x: 0, y: (size.height - symbol.size.height) / 2, width: symbol.size.width, height: symbol.size.height)
            symbol.draw(in: mark)
            NSColor.labelColor.set()
            mark.fill(using: .sourceAtop)
            let dot = NSRect(x: size.width - side, y: size.height - min(side, 11), width: side, height: min(side, 11))
            NSGraphicsContext.current?.compositingOperation = .clear  // a gap between the bubbles and the badge
            NSBezierPath(roundedRect: dot.insetBy(dx: -1.5, dy: -1.5), xRadius: 7, yRadius: 7).fill()
            NSGraphicsContext.current?.compositingOperation = .sourceOver
            badge.set()
            NSBezierPath(roundedRect: dot, xRadius: dot.height / 2, yRadius: dot.height / 2).fill()
            label.draw(at: NSPoint(x: dot.midX - label.size().width / 2, y: dot.midY - label.size().height / 2))
            return true
        }
        image.accessibilityDescription = count > 0 ? "Agent sessions: \(count) waiting" : "Agent sessions"
        return image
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
            item.button?.image = icon(badge: nil, count: 0)
            item.button?.title = " !"
            menu.addItem(withTitle: "The Agent sessions page is not running", action: nil, keyEquivalent: "")
            menu.addItem(action("Start it", #selector(startPage)))
            finish(menu)
            return
        }
        clearStale(summary)
        let waiting = summary.counts["waiting", default: 0], stalled = summary.counts["stalled", default: 0]
        let review = summary.counts["review", default: 0]
        // A badge on the icon: amber with the count while chats wait for you, else a red dot (stalled) or a green one (ready).
        item.button?.image = waiting > 0 ? icon(badge: amber, count: waiting)
            : stalled > 0 ? icon(badge: .systemRed, count: 0) : review > 0 ? icon(badge: .systemGreen, count: 0) : icon(badge: nil, count: 0)
        item.button?.title = ""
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
                let label = String(chat.prompt.prefix(60)) + "  " + chat.project
                let hint = status == "review" ? "Click: open in its app · ⌥: open its page · ⌘: mark reviewed" : "Click: open in its app · ⌥: open its page"
                let entry = action(label, #selector(openChat(_:)))
                entry.toolTip = [chat.detail, hint].filter { !$0.isEmpty }.joined(separator: "\n")
                // Holding ⌥ or ⌘ while the menu is open swaps the item for its other action.
                var choices = [entry, alternate("Open page: " + label, #selector(openChatPage(_:)), .option)]
                if status == "review" { choices.append(alternate("Mark reviewed: " + label, #selector(markChatReviewed(_:)), .command)) }
                for choice in choices {
                    choice.representedObject = chat
                    menu.addItem(choice)
                }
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
        if updating {
            menu.addItem(withTitle: "Checking for updates…", action: nil, keyEquivalent: "")
        } else {
            menu.addItem(action("Check for Updates", #selector(checkForUpdates)))
            menu.addItem(action("Restart to Update", #selector(restartToUpdate)))
        }
        menu.addItem(.separator())
        menu.addItem(action("Quit the menu bar icon", #selector(quit), key: "q"))
        item.menu = menu
    }

    private var updating = false

    @objc func checkForUpdates() { runUpdate() }
    @objc func restartToUpdate() { runUpdate(confirm: true) }

    private func runUpdate(confirm: Bool = false, target: String? = nil) {
        guard !updating else { return }
        guard let script = Bundle.main.path(forResource: "update", ofType: "sh"),
              let root = Bundle.main.infoDictionary?["Checkout"] as? String,
              let revision = Bundle.main.infoDictionary?["Revision"] as? String,
              let runtime = Bundle.main.infoDictionary?["PythonPath"] as? String else {
            notifyUpdate("Reinstall Agent Sessions to enable updates.")
            return
        }
        updating = true
        DispatchQueue.global(qos: .userInitiated).async {
            let job = Process(), pipe = Pipe()
            job.executableURL = URL(fileURLWithPath: "/bin/sh")
            job.arguments = [script, target == nil ? "check" : "apply", root, target ?? "", runtime]
            job.standardOutput = pipe
            job.standardInput = FileHandle.nullDevice
            let result: String
            let success: Bool
            do {
                try job.run()
                let output = pipe.fileHandleForReading.readDataToEndOfFile()
                job.waitUntilExit()
                result = String(decoding: output, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
                success = job.terminationStatus == 0
            } catch {
                DispatchQueue.main.async {
                    self.updating = false
                    self.notifyUpdate(error.localizedDescription)
                }
                return
            }
            DispatchQueue.main.async {
                self.updating = false
                if !success {
                    self.notifyUpdate(result.isEmpty ? "Cannot update Agent Sessions. Check the installation." : result)
                } else if target != nil {
                    NSApp.terminate(nil)
                } else if result == revision {
                    self.notifyUpdate("Agent Sessions is up to date (\(revision.prefix(8))).")
                } else {
                    let alert = NSAlert()
                    alert.messageText = "An update is available for Agent Sessions."
                    alert.informativeText = "Installed: \(revision.prefix(8))\nAvailable: \(result.prefix(8))\n\nThe app will update main and restart the menu bar and local server."
                    alert.addButton(withTitle: "Restart to Update")
                    alert.addButton(withTitle: "Later")
                    if !confirm { alert.buttons[0].keyEquivalent = "" }
                    NSApp.activate(ignoringOtherApps: true)
                    if alert.runModal() == .alertFirstButtonReturn { self.runUpdate(target: result) }
                }
            }
        }
    }

    private func notifyUpdate(_ message: String) {
        let alert = NSAlert()
        alert.messageText = message
        NSApp.activate(ignoringOtherApps: true)
        alert.runModal()
    }

    func action(_ title: String, _ selector: Selector, key: String = "") -> NSMenuItem {
        let entry = NSMenuItem(title: title, action: selector, keyEquivalent: key)
        entry.target = self
        return entry
    }

    func alternate(_ title: String, _ selector: Selector, _ modifier: NSEvent.ModifierFlags) -> NSMenuItem {
        let entry = action(title, selector)
        entry.keyEquivalentModifierMask = modifier
        entry.isAlternate = true
        return entry
    }

    @objc func openChat(_ sender: NSMenuItem) {
        guard let chat = sender.representedObject as? Chat else { return }
        openInApp(tool: chat.tool, id: chat.id)
    }

    @objc func openChatPage(_ sender: NSMenuItem) {
        guard let chat = sender.representedObject as? Chat, let url = URL(string: chat.url, relativeTo: base) else { return }
        NSWorkspace.shared.open(url)
    }

    @objc func markChatReviewed(_ sender: NSMenuItem) {
        guard let chat = sender.representedObject as? Chat else { return }
        send("reviewed", tool: chat.tool, id: chat.id)
    }

    /// The page's Open button: the chat in its harness's own app (Terminal when the app cannot show it).
    func openInApp(tool: String, id: String) {
        send("open", tool: tool, id: id)
    }

    /// One of the page's chat actions (open, reviewed), as its buttons send it.
    func send(_ path: String, tool: String, id: String) {
        var request = URLRequest(url: base.appendingPathComponent(path))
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
            guard settings.authorizationStatus == .authorized else {
                // Not allowed: the page keeps showing them through Script Editor, and Settings says why.
                URLSession.shared.dataTask(with: base.appendingPathComponent("notices").appending(queryItems: [URLQueryItem(name: "mac", value: "0")])).resume()
                return
            }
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
        content.userInfo = ["url": notice.url, "kind": notice.kind ?? "", "tool": notice.chat?.tool ?? "", "id": notice.chat?.id ?? ""]
        if notice.chat != nil { content.categoryIdentifier = notice.kind == "review" ? "review" : "chat" }
        // One per chat: a newer notice about it replaces the one before.
        let identifier = notice.chat.map { "chat-\($0.tool):\($0.id)" } ?? "notice-\(notice.id)"
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: identifier, content: content, trigger: nil))
    }

    /// Take a chat's notification out of Notification Center once it no longer applies: you answered it, reviewed it, it moved on.
    func clearStale(_ summary: Summary) {
        let status = ["wait": "waiting", "review": "review", "stalled": "stalled"]  // notice kind -> the chat status it reports
        let center = UNUserNotificationCenter.current()
        center.getDeliveredNotifications { delivered in
            let stale = delivered.filter { note in
                let info = note.request.content.userInfo
                guard let kind = info["kind"] as? String, let expected = status[kind],
                      let tool = info["tool"] as? String, let id = info["id"] as? String else { return false }  // other kinds stay
                return summary.statuses["\(tool):\(id)"] != expected
            }
            center.removeDeliveredNotifications(withIdentifiers: stale.map { $0.request.identifier })
        }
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
            if !tool.isEmpty && response.actionIdentifier == "reviewed" {
                self.send("reviewed", tool: tool, id: id)
            } else if !tool.isEmpty && response.actionIdentifier != "page" {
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
        // Opened from Finder, the app has only the system PATH: an old python3 and no gh. Your login shell sets yours.
        let page = Process()
        page.executableURL = URL(fileURLWithPath: ProcessInfo.processInfo.environment["SHELL"] ?? "/bin/zsh")
        page.arguments = ["-lic", "\"$HOME/.local/bin/sessions-start\""]
        page.standardInput = FileHandle.nullDevice
        try? page.run()
    }
}

let app = NSApplication.shared
let tray = Tray()
app.delegate = tray
app.setActivationPolicy(.accessory)  // a menu bar icon only: no Dock icon, no window
app.run()
