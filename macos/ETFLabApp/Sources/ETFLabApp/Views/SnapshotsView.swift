import AppKit
import SwiftUI

struct SnapshotsView: View {
    @Bindable var store: AppStore
    @State private var searchText = ""
    @State private var deleteCandidate: SnapshotInfo?

    private var filtered: [SnapshotInfo] {
        if searchText.isEmpty { return store.snapshots }
        let query = searchText.lowercased()
        return store.snapshots.filter { $0.filename.lowercased().contains(query) }
    }

    private var selectedSnapshot: SnapshotInfo? {
        store.snapshots.first { $0.filename == store.selectedSnapshotFilename }
    }

    var body: some View {
        Group {
            if store.snapshots.isEmpty {
                EmptyStateView(
                    title: "尚无数据快照",
                    systemImage: "archivebox",
                    description: "直接将 JSON 快照文件拖入应用窗口，或点击下方按钮通过 Finder 选择导入。同名导入会自动保留原文件。",
                    actionTitle: "导入数据快照…",
                    action: { store.openSnapshotImporterPanel() }
                )
            } else {
                Table(filtered, selection: $store.selectedSnapshotFilename) {
                    TableColumn("文件名") { snap in
                        HStack(spacing: 6) {
                            Image(systemName: snap.valid ? "doc.text.fill" : "exclamationmark.triangle.fill")
                                .foregroundStyle(snap.valid ? Color.accentColor : Color(nsColor: .systemRed))
                            Text(snap.filename)
                                .fontWeight(.medium)
                        }
                    }
                    .width(min: 170, ideal: 220)

                    TableColumn("数据区间") { snap in
                        if let first = snap.firstDay, let last = snap.lastDay {
                            Text("\(first) 至 \(last)")
                                .monospacedDigit()
                        } else {
                            Text("—").foregroundStyle(.secondary)
                        }
                    }
                    .width(min: 175, ideal: 195)

                    TableColumn("交易日") { snap in
                        Text("\(snap.sessionCount) 天")
                            .monospacedDigit()
                    }
                    .width(65)

                    TableColumn("支持模式") { snap in
                        HStack(spacing: 4) {
                            StatusBadge("日线", tone: snap.valid ? .blue : .gray)
                            if snap.hasMinutes {
                                StatusBadge("分钟", tone: .green)
                            }
                        }
                    }
                    .width(110)

                    TableColumn("状态") { snap in
                        StatusBadge(snap.valid ? "已通过校验" : "校验异常", tone: snap.valid ? .green : .red)
                    }
                    .width(95)

                    TableColumn("大小") { snap in
                        Text(Formatters.bytes(snap.sizeBytes))
                            .monospacedDigit()
                            .foregroundStyle(.secondary)
                    }
                    .width(75)
                }
                .searchable(text: $searchText, prompt: "筛选快照文件名")
                .contextMenu(forSelectionType: String.self) { items in
                    if let name = items.first, let snap = store.snapshots.first(where: { $0.filename == name }) {
                        if snap.valid {
                            Button("使用此快照新建回测…") {
                                store.selectedSection = .research
                                store.openNewStudy(prefillSnapshot: snap.filename)
                            }
                        }
                        Button("在 Finder 中显示") {
                            let url = store.supervisor.snapshotsDirectory.appendingPathComponent(snap.filename)
                            NSWorkspace.shared.activateFileViewerSelecting([url])
                        }
                        Divider()
                        Button("删除快照", role: .destructive) {
                            deleteCandidate = snap
                        }
                    }
                }
            }
        }
        .inspector(isPresented: $store.showInspector) {
            inspectorContent
                .inspectorColumnWidth(min: 280, ideal: 320, max: 380)
        }
        .alert("确认删除快照？", isPresented: Binding(
            get: { deleteCandidate != nil },
            set: { if !$0 { deleteCandidate = nil } }
        )) {
            Button("取消", role: .cancel) { deleteCandidate = nil }
            Button("删除", role: .destructive) {
                if let candidate = deleteCandidate {
                    Task {
                        do {
                            try await store.client?.deleteSnapshot(filename: candidate.filename)
                            await store.refreshSnapshots()
                            await store.refreshDashboard()
                            store.showBanner("已删除快照 \(candidate.filename)（已运行的历史回测不受影响）", isError: false)
                        } catch {
                            store.showBanner(error.localizedDescription, isError: true)
                        }
                        deleteCandidate = nil
                    }
                }
            }
        } message: {
            if let candidate = deleteCandidate {
                Text("将从快照库移除 \(candidate.filename)。已提交并冻结在实验目录内的历史回测不受影响。")
            }
        }
    }

    @ViewBuilder
    private var inspectorContent: some View {
        if let snap = selectedSnapshot {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    HStack {
                        Text(snap.filename)
                            .font(.headline)
                        Spacer()
                        StatusBadge(snap.valid ? "有效" : "无效", tone: snap.valid ? .green : .red, prominentGlass: true)
                    }

                    if let err = snap.error {
                        Text("校验错误：\(err)")
                            .font(.callout)
                            .foregroundStyle(Color(nsColor: .systemRed))
                            .padding(10)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(Color.red.opacity(0.1), in: RoundedRectangle(cornerRadius: GlassTokens.innerRadius, style: .continuous))
                    }

                    if snap.valid {
                        GlassContainer(spacing: 8) {
                            HStack(spacing: 8) {
                                Button("发起回测…") {
                                    store.selectedSection = .research
                                    store.openNewStudy(prefillSnapshot: snap.filename)
                                }
                                .liquidGlassButton(.prominent)
                                Button("在 Finder 中显示") {
                                    let url = store.supervisor.snapshotsDirectory.appendingPathComponent(snap.filename)
                                    NSWorkspace.shared.activateFileViewerSelecting([url])
                                }
                                .liquidGlassButton(.regular)
                            }
                        }
                        .controlSize(.small)
                    }

                    Divider()

                    Group {
                        detailRow("交易日范围", snap.firstDay != nil ? "\(snap.firstDay!) 至 \(snap.lastDay!)" : "—")
                        detailRow("交易日总数", "\(snap.sessionCount) 天（已核验 \(snap.verifiedDaysCount) 天）")
                        detailRow("分钟回放", snap.hasMinutes ? "支持（含 \(snap.minuteDaysCount) 天分钟 Bar）" : "仅支持日线近似")
                        detailRow("分红现金事件", "\(snap.cashEventCount) 条")
                        detailRow("文件大小", Formatters.bytes(snap.sizeBytes))
                        if let sha = snap.sha256 {
                            detailRow("SHA-256", sha)
                        }
                        if let source = snap.source {
                            detailRow("行情来源", source)
                        }
                        if let cutoff = snap.cutoff {
                            detailRow("冻结截止时刻", cutoff)
                        }
                    }

                    if !snap.listed.isEmpty {
                        Divider()
                        Text("包含标的与上市日")
                            .font(.subheadline.weight(.semibold))
                        ForEach(snap.listed.keys.sorted(), id: \.self) { symbol in
                            HStack {
                                Text(Formatters.securityName(symbol))
                                    .font(.caption)
                                Spacer()
                                Text(snap.listed[symbol] ?? "")
                                    .font(.caption.monospacedDigit())
                                    .foregroundStyle(.secondary)
                            }
                        }
                    }

                    if !snap.unsupportedActions.isEmpty {
                        Divider()
                        Text("未支持权益事件日")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(.orange)
                        Text("截止日至以下日期之后的区间会被系统拦截：\(snap.unsupportedActions.joined(separator: "、"))")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
                .padding(16)
            }
            .liquidScrollEdgeEffect()
        } else {
            EmptyStateView(
                title: "未选中快照",
                systemImage: "sidebar.right",
                description: "在左侧列表选择任意快照，即可查看区间范围、标的列表与校验指纹。"
            )
        }
    }

    private func detailRow(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label)
                .font(.caption)
                .foregroundStyle(.secondary)
            Text(value)
                .font(.callout)
                .monospacedDigit()
                .textSelection(.enabled)
        }
    }
}
