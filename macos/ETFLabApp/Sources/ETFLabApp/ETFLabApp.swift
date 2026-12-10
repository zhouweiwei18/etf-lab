import Darwin
import SwiftUI

@main
enum ETFLabEntry {
    static func main() {
        Darwin.umask(0o077)
        let args = CommandLine.arguments
        if args.count == 3 && args[1] == "--render-icon" {
            exit(IconRenderer.render(to: args[2]) ? EXIT_SUCCESS : EXIT_FAILURE)
        }
        ETFLabApp.main()
    }
}

struct ETFLabApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @Environment(\.openWindow) private var openWindow

    var body: some Scene {
        WindowGroup("ETF 量化实验室", id: "main") {
            MainSplitView(store: appDelegate.store)
                .onAppear {
                    appDelegate.store.openReportWindowAction = { jobId in
                        openWindow(id: "study-report", value: jobId)
                    }
                }
        }
        .defaultSize(width: 1240, height: 800)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("新建回测…") {
                    appDelegate.store.selectedSection = .research
                    appDelegate.store.openNewStudy()
                }
                .keyboardShortcut("n", modifiers: .command)

                Button("新建模拟账户…") {
                    appDelegate.store.selectedSection = .strategies
                    appDelegate.store.showNewAccountSheet = true
                }
                .keyboardShortcut("n", modifiers: [.command, .shift])

                Divider()

                Button("导入数据快照…") {
                    appDelegate.store.openSnapshotImporterPanel()
                }
                .keyboardShortcut("i", modifiers: .command)

                Divider()

                Button("打开数据目录") {
                    appDelegate.store.openDataFolder()
                }
                Button("打开日志目录") {
                    appDelegate.store.openLogsFolder()
                }
            }

            CommandMenu("视图与模块") {
                Button("工作台") { appDelegate.store.selectedSection = .dashboard }
                    .keyboardShortcut("1", modifiers: .command)
                Button("行情与 AI 预测") { appDelegate.store.selectedSection = .market }
                    .keyboardShortcut("2", modifiers: .command)
                Button("回测实验室") { appDelegate.store.selectedSection = .research }
                    .keyboardShortcut("3", modifiers: .command)
                Button("数据快照库") { appDelegate.store.selectedSection = .snapshots }
                    .keyboardShortcut("4", modifiers: .command)
                Button("模拟交易") { appDelegate.store.selectedSection = .paper }
                    .keyboardShortcut("5", modifiers: .command)
                Button("策略中心") { appDelegate.store.selectedSection = .strategies }
                    .keyboardShortcut("6", modifiers: .command)
                Button("系统与健康") { appDelegate.store.selectedSection = .system }
                    .keyboardShortcut("7", modifiers: .command)

                Divider()

                Button(appDelegate.store.showInspector ? "隐藏右侧检查器" : "显示右侧检查器") {
                    appDelegate.store.showInspector.toggle()
                }
                .keyboardShortcut("i", modifiers: [.option, .command])

                Button("立即刷新当前视图") {
                    Task { await appDelegate.store.refreshCurrentSection() }
                }
                .keyboardShortcut("r", modifiers: .command)
            }

            CommandMenu("引擎") {
                if appDelegate.store.supervisor.state.isRunning {
                    Button("停止本地引擎") {
                        Task { await appDelegate.store.supervisor.stop() }
                    }
                } else {
                    Button("启动本地引擎") {
                        appDelegate.store.supervisor.start()
                    }
                }
            }
        }

        WindowGroup("回测报告", id: "study-report", for: Int.self) { $jobId in
            if let jobId {
                StudyReportStandaloneWindow(store: appDelegate.store, jobId: jobId)
            } else {
                EmptyStateView(
                    title: "未指定报告编号",
                    systemImage: "doc.text.magnifyingglass",
                    description: "请从回测实验室选择已完成的任务并打开报告窗口。"
                )
            }
        }
        .defaultSize(width: 980, height: 760)

        Settings {
            SettingsView(store: appDelegate.store)
        }

        MenuBarExtra {
            MenuBarStatusView(store: appDelegate.store)
        } label: {
            Label(
                "ETF Lab",
                systemImage: appDelegate.store.supervisor.state.isRunning
                    ? "chart.line.uptrend.xyaxis.circle.fill"
                    : "chart.line.uptrend.xyaxis.circle"
            )
        }
        .menuBarExtraStyle(.window)
    }
}
