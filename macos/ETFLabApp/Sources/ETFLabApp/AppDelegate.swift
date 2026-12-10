import AppKit

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    let store: AppStore
    private var sigtermSource: DispatchSourceSignal?

    override init() {
        let parsed = Self.parseArguments()
        let supervisor = EngineSupervisor(
            dataDirectory: parsed.dataDirectory,
            overridePython: parsed.python,
            overrideAppDir: parsed.appDir
        )
        self.store = AppStore(supervisor: supervisor)
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        NSApp.appearance = Preferences.shared.appearanceMode.nsAppearance
        signal(SIGTERM, SIG_IGN)
        let source = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        source.setEventHandler {
            NSApp.terminate(nil)
        }
        source.resume()
        self.sigtermSource = source
        store.requestNotificationPermissionIfAppropriate()
        store.supervisor.start()
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag {
            for window in sender.windows where window.canBecomeMain {
                window.makeKeyAndOrderFront(nil)
                break
            }
        }
        sender.activate(ignoringOtherApps: true)
        return true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        !Preferences.shared.keepRunningWhenWindowClosed
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        let jsonURLs = urls.filter { $0.pathExtension.lowercased() == "json" }
        guard !jsonURLs.isEmpty else { return }
        Task { @MainActor in
            await store.importSnapshotFiles(jsonURLs)
            store.selectedSection = .snapshots
        }
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        let runningStudies = store.dashboard?.health.runningStudiesCount ?? 0
        if runningStudies > 0 && store.supervisor.state.isRunning {
            let alert = NSAlert()
            alert.messageText = "仍有 \(runningStudies) 项回测任务正在隔离执行"
            alert.informativeText = "立即退出将向运行中的回测子进程发送中断信号，并安全保留已生成的账本输出。确定退出吗？"
            alert.alertStyle = .warning
            alert.addButton(withTitle: "安全停机并退出")
            alert.addButton(withTitle: "取消")
            if alert.runModal() != .alertFirstButtonReturn {
                return .terminateCancel
            }
        }
        store.supervisor.stopSynchronouslyOnQuit()
        return .terminateNow
    }

    private static func parseArguments() -> (dataDirectory: URL, python: URL?, appDir: URL?) {
        let args = CommandLine.arguments
        var dataDirectory = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/ETF Lab", isDirectory: true)
        var python: URL?
        var appDir: URL?

        var index = 1
        while index < args.count {
            switch args[index] {
            case "--data-directory":
                if index + 1 < args.count {
                    dataDirectory = URL(fileURLWithPath: args[index + 1], isDirectory: true).standardizedFileURL
                    index += 2
                } else {
                    index += 1
                }
            case "--python":
                if index + 1 < args.count {
                    python = URL(fileURLWithPath: args[index + 1]).standardizedFileURL
                    index += 2
                } else {
                    index += 1
                }
            case "--app-dir":
                if index + 1 < args.count {
                    appDir = URL(fileURLWithPath: args[index + 1], isDirectory: true).standardizedFileURL
                    index += 2
                } else {
                    index += 1
                }
            default:
                index += 1
            }
        }
        return (dataDirectory, python, appDir)
    }
}
