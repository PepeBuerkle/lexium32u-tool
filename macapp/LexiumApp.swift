// Lexium 32U Inbetriebnahme – Mac-App
//
// Startet den lokalen Python-Server des Projekts (.venv/bin/lexium32u web) und zeigt
// die Oberfläche in einem eigenen Fenster (WebKit). Kein Internet nötig.
// Beim Beenden bekommt der Server SIGINT, trennt die Verbindung und gibt den
// exklusiven Zugriff am Antrieb frei.
//
// Bauen: tools/build_mac_app.sh

import Cocoa
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate, WKDownloadDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var server: Process?
    var port = 8032
    var quitting = false
    var termSource: DispatchSourceSignal?
    let logURL = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Logs/Lexium32U.log")

    // MARK: Start

    func applicationDidFinishLaunching(_ notification: Notification) {
        // SIGTERM (Abmelden, kill) wie "Beenden" behandeln, damit der Server sauber trennt
        signal(SIGTERM, SIG_IGN)
        termSource = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        // nicht direkt im Dispatch-Handler beenden: terminate wartet sonst auf die Hauptwarteschlange
        termSource?.setEventHandler { NSApp.perform(#selector(NSApplication.terminate(_:)), with: nil, afterDelay: 0) }
        termSource?.resume()
        buildMenu()
        let config = WKWebViewConfiguration()
        web = WKWebView(frame: .zero, configuration: config)
        web.uiDelegate = self
        web.navigationDelegate = self
        web.setValue(false, forKey: "drawsBackground")

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1440, height: 920),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "Lexium 32U Inbetriebnahme"
        window.minSize = NSSize(width: 900, height: 600)
        window.contentView = web
        window.setFrameAutosaveName("LexiumMain")
        if !window.setFrameUsingName("LexiumMain") { window.center() }
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        web.loadHTMLString(Self.splash("Antriebssoftware wird gestartet …"), baseURL: nil)
        startServer()
    }

    func startServer() {
        guard let dir = Bundle.main.object(forInfoDictionaryKey: "LexiumProjectDir") as? String else {
            return fail("Projektordner fehlt in der App-Konfiguration. App mit tools/build_mac_app.sh neu bauen.")
        }
        let exe = URL(fileURLWithPath: dir).appendingPathComponent(".venv/bin/lexium32u")
        guard FileManager.default.isExecutableFile(atPath: exe.path) else {
            return fail("Programm nicht gefunden:\n\(exe.path)\n\nWurde der Projektordner verschoben? Dann dort die Installation ausführen und die App neu bauen.")
        }
        port = Self.isFree(8032) ? 8032 : Self.freePort()

        FileManager.default.createFile(atPath: logURL.path, contents: nil)
        let log = try? FileHandle(forWritingTo: logURL)

        let p = Process()
        p.executableURL = exe
        p.arguments = ["web", "--no-browser", "--port", String(port), "--enable-control"]
        p.currentDirectoryURL = URL(fileURLWithPath: dir)
        var env = ProcessInfo.processInfo.environment
        env["PYTHONUNBUFFERED"] = "1"
        p.environment = env
        p.standardOutput = log
        p.standardError = log
        p.terminationHandler = { [weak self] proc in
            DispatchQueue.main.async {
                guard let self, !self.quitting else { return }
                self.fail("Der Server wurde unerwartet beendet (Code \(proc.terminationStatus)).\n\n\(self.logTail())")
            }
        }
        do { try p.run() } catch { return fail("Start fehlgeschlagen: \(error.localizedDescription)") }
        server = p
        waitForServer(tries: 0)
    }

    func waitForServer(tries: Int) {
        let url = URL(string: "http://127.0.0.1:\(port)/api/state")!
        URLSession.shared.dataTask(with: url) { [weak self] _, response, _ in
            DispatchQueue.main.async {
                guard let self, !self.quitting else { return }
                if (response as? HTTPURLResponse)?.statusCode == 200 {
                    self.web.load(URLRequest(url: URL(string: "http://127.0.0.1:\(self.port)/")!))
                } else if tries < 100 {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { self.waitForServer(tries: tries + 1) }
                } else {
                    self.fail("Der Server antwortet nicht.\n\n\(self.logTail())")
                }
            }
        }.resume()
    }

    func fail(_ text: String) {
        let alert = NSAlert()
        alert.messageText = "Lexium 32U kann nicht starten"
        alert.informativeText = text
        alert.alertStyle = .critical
        alert.addButton(withTitle: "Beenden")
        alert.runModal()
        NSApp.terminate(nil)
    }

    func logTail() -> String {
        let text = (try? String(contentsOf: logURL, encoding: .utf8)) ?? ""
        return text.split(separator: "\n").suffix(8).joined(separator: "\n")
    }

    // MARK: Beenden

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        quitting = true
        guard let p = server, p.isRunning else { return .terminateNow }
        p.interrupt()                                   // SIGINT → Verbindung trennen, Zugriff freigeben
        DispatchQueue.global().async {
            let deadline = Date().addingTimeInterval(5)
            while p.isRunning && Date() < deadline { usleep(50_000) }
            if p.isRunning { p.terminate() }
            RunLoop.main.perform(inModes: [.default, .modalPanel, .eventTracking]) {
                sender.reply(toApplicationShouldTerminate: true)
            }
        }
        return .terminateLater
    }

    // MARK: JavaScript-Dialoge (confirm/alert) und Datei öffnen

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let a = NSAlert()
        a.messageText = message
        a.addButton(withTitle: "OK")
        a.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert()
        let parts = message.components(separatedBy: "\n\n")
        a.messageText = parts.first ?? message
        a.informativeText = parts.dropFirst().joined(separator: "\n\n")
        a.alertStyle = .warning
        a.addButton(withTitle: "OK")
        a.addButton(withTitle: "Abbrechen")
        a.beginSheetModal(for: window) { r in completionHandler(r == .alertFirstButtonReturn) }
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = false
        panel.beginSheetModal(for: window) { r in completionHandler(r == .OK ? panel.urls : nil) }
    }

    // MARK: Downloads (Parameterdatei, CSV)

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if action.shouldPerformDownload { return decisionHandler(.download) }
        if let url = action.request.url, let host = url.host, !["127.0.0.1", "localhost"].contains(host),
           url.scheme?.hasPrefix("http") == true {
            NSWorkspace.shared.open(url)                 // externe Links im Standardbrowser
            return decisionHandler(.cancel)
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        let disposition = (response.response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Disposition") ?? ""
        decisionHandler(!response.canShowMIMEType || disposition.contains("attachment") ? .download : .allow)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse,
                  suggestedFilename: String, completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
        panel.beginSheetModal(for: window) { r in
            guard r == .OK, let url = panel.url else { return completionHandler(nil) }
            try? FileManager.default.removeItem(at: url)  // WebKit überschreibt nicht selbst
            completionHandler(url)
        }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        let a = NSAlert()
        a.messageText = "Speichern fehlgeschlagen"
        a.informativeText = error.localizedDescription
        a.beginSheetModal(for: window)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        guard !quitting else { return }
        webView.loadHTMLString(Self.splash("Verbindung zum lokalen Server verloren. Ansicht → Neu laden (⌘R)."), baseURL: nil)
    }

    // MARK: Menü

    @objc func reload(_ sender: Any?) { web.load(URLRequest(url: URL(string: "http://127.0.0.1:\(port)/")!)) }
    @objc func openLog(_ sender: Any?) { NSWorkspace.shared.open(logURL) }

    func buildMenu() {
        let main = NSMenu()
        func add(_ title: String, _ items: [NSMenuItem]) {
            let m = NSMenu(title: title)
            items.forEach { m.addItem($0) }
            let holder = NSMenuItem()
            holder.submenu = m
            main.addItem(holder)
        }
        func item(_ t: String, _ a: Selector?, _ k: String = "", _ mods: NSEvent.ModifierFlags = .command) -> NSMenuItem {
            let i = NSMenuItem(title: t, action: a, keyEquivalent: k)
            i.keyEquivalentModifierMask = mods
            return i
        }
        add("Lexium 32U", [
            item("Über Lexium 32U Inbetriebnahme", #selector(NSApplication.orderFrontStandardAboutPanel(_:))),
            .separator(),
            item("Lexium 32U ausblenden", #selector(NSApplication.hide(_:)), "h"),
            .separator(),
            item("Lexium 32U beenden", #selector(NSApplication.terminate(_:)), "q"),
        ])
        add("Bearbeiten", [
            item("Widerrufen", Selector(("undo:")), "z"),
            item("Wiederholen", Selector(("redo:")), "z", [.command, .shift]),
            .separator(),
            item("Ausschneiden", #selector(NSText.cut(_:)), "x"),
            item("Kopieren", #selector(NSText.copy(_:)), "c"),
            item("Einsetzen", #selector(NSText.paste(_:)), "v"),
            item("Alles auswählen", #selector(NSText.selectAll(_:)), "a"),
        ])
        add("Ansicht", [
            item("Neu laden", #selector(reload(_:)), "r"),
            item("Vollbild", #selector(NSWindow.toggleFullScreen(_:)), "f", [.command, .control]),
            .separator(),
            item("Server-Protokoll öffnen", #selector(openLog(_:))),
        ])
        add("Fenster", [
            item("Minimieren", #selector(NSWindow.performMiniaturize(_:)), "m"),
            item("Zoomen", #selector(NSWindow.performZoom(_:))),
        ])
        NSApp.mainMenu = main
    }

    // MARK: Hilfen

    static func splash(_ text: String) -> String {
        """
        <html><body style="margin:0;height:100vh;display:grid;place-items:center;background:#F6F7F6;
        font:15px 'Trebuchet MS',Arial,sans-serif;color:#404040"><div style="text-align:center">
        <div style="font:24px 'Century Gothic',Arial,sans-serif">Lexium 32U <span style="color:#3DCD58">Inbetriebnahme</span></div>
        <p style="color:#626469">\(text)</p></div></body></html>
        """
    }

    static func isFree(_ port: Int) -> Bool { bind(port) != nil }

    static func freePort() -> Int { bind(0) ?? 8033 }

    /// Bindet kurz einen Socket an 127.0.0.1:port und gibt den tatsächlich vergebenen Port zurück.
    static func bind(_ port: Int) -> Int? {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { return nil }
        defer { close(fd) }
        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = in_port_t(UInt16(port).bigEndian)
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")
        let ok = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) == 0
            }
        }
        guard ok else { return nil }
        var bound = sockaddr_in()
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        withUnsafeMutablePointer(to: &bound) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { _ = getsockname(fd, $0, &len) }
        }
        return Int(UInt16(bigEndian: bound.sin_port))
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
