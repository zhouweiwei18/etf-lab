import AppKit
import SwiftUI

struct MenuBarStatusView: View {
    @Bindable var store: AppStore
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("ETF 量化实验室")
                        .font(.headline)
                    Text(store.supervisor.state.label)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                StatusBadge(
                    store.supervisor.state.isRunning ? "运行中" : "已停止",
                    tone: store.supervisor.state.isRunning ? .green : .gray,
                    prominentGlass: true
                )
            }

            if let dash = store.dashboard {
                Divider()
                HStack {
                    Text("模拟账户")
                    Spacer()
                    Text("\(dash.accounts.count) 个")
                        .monospacedDigit()
                }
                .font(.caption)

                HStack {
                    Text("回测队列")
                    Spacer()
                    Text("运行 \(dash.health.runningStudiesCount) · 排队 \(dash.health.queuedStudiesCount)")
                        .monospacedDigit()
                }
                .font(.caption)

                if dash.health.reconcileIssueCount > 0 {
                    HStack {
                        Image(systemName: "exclamationmark.triangle.fill")
                            .foregroundStyle(.red)
                        Text("发现 \(dash.health.reconcileIssueCount) 项对账异常")
                            .foregroundStyle(.red)
                    }
                    .font(.caption.weight(.medium))
                }
            }

            Divider()

            GlassContainer(spacing: 8) {
                HStack {
                    Button("显示主窗口") {
                        openMainWindow()
                    }
                    .liquidGlassButton(.prominent)
                    Spacer()
                    if store.supervisor.state.isRunning {
                        Button("停止引擎") {
                            Task { await store.supervisor.stop() }
                        }
                        .liquidGlassButton(.regular)
                    } else {
                        Button("启动引擎") {
                            store.supervisor.start()
                        }
                        .liquidGlassButton(.regular)
                    }
                }
            }
            .controlSize(.small)

            GlassContainer(spacing: 8) {
                HStack {
                    Button("打开数据目录") { store.openDataFolder() }
                        .liquidGlassButton(.regular)
                    Spacer()
                    Button("退出应用") { NSApp.terminate(nil) }
                        .liquidGlassButton(.regular)
                }
            }
            .controlSize(.small)
        }
        .padding(14)
        .frame(width: 280)
    }

    private func openMainWindow() {
        NSApp.activate(ignoringOtherApps: true)
        if let existing = NSApp.windows.first(where: { $0.canBecomeMain }) {
            existing.makeKeyAndOrderFront(nil)
        } else {
            openWindow(id: "main")
        }
    }
}
