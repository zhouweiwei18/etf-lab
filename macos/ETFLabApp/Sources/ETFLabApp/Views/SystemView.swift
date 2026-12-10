import AppKit
import SwiftUI

struct SystemView: View {
    @Bindable var store: AppStore

    @State private var selectedLogSource = "engine"
    @State private var logSearch = ""
    @State private var auditTab: AuditTab = .commands
    @State private var isBackingUp = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    enum AuditTab: String, CaseIterable, Identifiable {
        case commands = "操作审计记录"
        case operations = "调度运行记录"
        var id: String { rawValue }
    }

    private var filteredLogLines: [String] {
        let lines = store.logsData?.lines ?? []
        if logSearch.isEmpty { return lines }
        let q = logSearch.lowercased()
        return lines.filter { $0.lowercased().contains(q) }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                engineHealthSection
                marketAdmissionSection
                reconciliationSection
                reportsAndBackupsSection
                logsViewerSection
                auditRecordsSection
            }
            .padding(20)
        }
        .liquidScrollEdgeEffect()
        .task {
            await store.refreshSystem()
            await store.refreshLogs(source: selectedLogSource)
        }
    }

    private var engineHealthSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("本地引擎与数据目录")
                    .font(.headline)
                Spacer()
                StatusBadge(
                    store.supervisor.state.isRunning ? "服务正常" : "服务已停",
                    tone: store.supervisor.state.isRunning ? .green : .gray,
                    prominentGlass: true
                )
            }
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(store.supervisor.state.label)
                        .font(.callout.weight(.medium))
                    if let health = store.systemStatus?.health {
                        Text("PID: \(health.pid) · 调度心跳：\(health.schedulerHeartbeat ?? "等待中") · 数据目录：\(health.root)")
                            .font(.caption)
                            .monospacedDigit()
                            .foregroundStyle(.secondary)
                    }
                }
                Spacer()
                GlassContainer(spacing: 8) {
                    HStack(spacing: 8) {
                        if store.supervisor.state.isRunning {
                            Button("停止引擎") {
                                Task { await store.supervisor.stop() }
                            }
                            .liquidGlassButton(.regular)
                        } else {
                            Button("启动引擎") {
                                store.supervisor.start()
                            }
                            .liquidGlassButton(.prominent)
                        }
                        Button("打开数据目录") { store.openDataFolder() }
                            .liquidGlassButton(.regular)
                        Button("打开日志目录") { store.openLogsFolder() }
                            .liquidGlassButton(.regular)
                    }
                }
            }
            .controlSize(.small)
            .surfaceCard(cornerRadius: GlassTokens.cardRadius, padding: 14)
        }
    }

    @ViewBuilder
    private var marketAdmissionSection: some View {
        if let adm = store.systemStatus?.marketAdmission {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Text("盘中行情准入与质量")
                        .font(.headline)
                    Spacer()
                    StatusBadge(
                        adm.status == "unconfigured" ? "未配置在线清单" : Formatters.stateLabel(adm.status),
                        tone: adm.status == "pass" ? .green : (adm.status == "fail" ? .red : (adm.status == "unverified" ? .orange : .gray))
                    )
                }
                VStack(alignment: .leading, spacing: 8) {
                    Text(adm.message)
                        .font(.callout)
                    if !adm.symbols.isEmpty {
                        ForEach(adm.symbols.keys.sorted(), id: \.self) { symbol in
                            if let q = adm.symbols[symbol] {
                                HStack {
                                    Text(Formatters.securityName(symbol))
                                        .font(.caption.weight(.medium))
                                    Spacer()
                                    Text("合格 \(q.qualified) / \(q.expected) 根 · P95 延迟 \(q.p95Seconds.map { String(format: "%.1fs", $0) } ?? "—")")
                                        .font(.caption.monospacedDigit())
                                        .foregroundStyle(.secondary)
                                    StatusBadge(q.pass ? "达标" : "未达标", tone: q.pass ? .green : .red)
                                }
                            }
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .surfaceCard(cornerRadius: GlassTokens.cardRadius, padding: 14)
            }
        }
    }

    private var reconciliationSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            let issues = store.systemStatus?.reconcileIssues ?? []
            HStack {
                Text("账本一致性对账")
                    .font(.headline)
                Spacer()
                StatusBadge(issues.isEmpty ? "对账一致" : "\(issues.count) 项异常", tone: issues.isEmpty ? .green : .red)
            }
            if issues.isEmpty {
                HStack(spacing: 8) {
                    Image(systemName: "checkmark.seal.fill")
                        .foregroundStyle(Color(nsColor: .systemGreen))
                    Text("所有模拟账户资金流水、委托冻结、持仓批次与 Bar 消费量对账一致。")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .surfaceCard(cornerRadius: GlassTokens.cardRadius, padding: 14)
            } else {
                ForEach(issues) { issue in
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Text("账户：\(issue.account)")
                                .font(.callout.weight(.semibold))
                            Spacer()
                            Text(issue.recorded)
                                .font(.caption.monospacedDigit())
                                .foregroundStyle(.secondary)
                        }
                        ForEach(Array(issue.differences.enumerated()), id: \.offset) { _, diff in
                            let summary = diff.sorted(by: { $0.key < $1.key })
                                .map { "\($0.key): \($0.value.displayText)" }
                                .joined(separator: " · ")
                            Text(summary)
                                .font(.caption.monospacedDigit())
                        }
                    }
                    .padding(12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Color.red.opacity(0.08), in: RoundedRectangle(cornerRadius: 10))
                }
            }
        }
    }

    private var reportsAndBackupsSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("账本备份与一致性校验")
                    .font(.headline)
                Spacer()
                Button(isBackingUp ? "正在备份并校验…" : "立即手动备份") {
                    triggerBackup()
                }
                .liquidGlassButton(.prominent)
                .controlSize(.small)
                .disabled(isBackingUp || !store.supervisor.state.isRunning)
            }

            let backups = store.systemStatus?.backups ?? []
            if backups.isEmpty {
                Text("尚无备份文件。调度每日 18:00 后会自动执行一次完整性备份，也可点击右上角随时手动备份。")
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .surfaceCard(cornerRadius: GlassTokens.cardRadius, padding: 14)
            } else {
                Table(backups) {
                    TableColumn("备份文件名") { b in Text(b.filename).fontWeight(.medium) }.width(min: 180, ideal: 240)
                    TableColumn("文件大小") { b in Text(Formatters.bytes(b.sizeBytes)).monospacedDigit() }.width(85)
                    TableColumn("生成时间") { b in Text(b.modifiedAt).monospacedDigit() }.width(170)
                    TableColumn("操作") { b in
                        Button("在 Finder 中显示") {
                            NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: b.path)])
                        }
                        .liquidGlassButton(.regular)
                        .controlSize(.small)
                    }.width(126)
                }
                .frame(height: 150)
            }

            if let sys = store.systemStatus, !sys.dailyReport.isEmpty {
                Text("交易日报（\(sys.dailySession ?? "")）")
                    .font(.subheadline.weight(.semibold))
                operationsReportTable(sys.dailyReport)
            }
            if let sys = store.systemStatus, !sys.weeklyReport.isEmpty {
                Text("交易周报（\(sys.weeklyRange ?? "")）")
                    .font(.subheadline.weight(.semibold))
                operationsReportTable(sys.weeklyReport)
            }
        }
    }

    private func operationsReportTable(_ rows: [OperationsReportRow]) -> some View {
        Table(rows) {
            TableColumn("账户") { r in Text(r.account) }.width(min: 120, ideal: 150)
            TableColumn("期初资产") { r in Text(Formatters.yuan(cents: r.initialCents)).monospacedDigit() }.width(105)
            TableColumn("期末资产") { r in Text(Formatters.yuan(cents: r.finalCents)).monospacedDigit() }.width(105)
            TableColumn("区间盈亏") { r in
                Text(Formatters.signedYuan(cents: r.pnlCents))
                    .monospacedDigit()
                    .foregroundStyle(Formatters.pnlColor(r.pnlCents.map(Double.init)))
            }.width(105)
            TableColumn("区间收益") { r in
                Text(Formatters.percent(r.periodReturn))
                    .monospacedDigit()
                    .foregroundStyle(Formatters.pnlColor(r.periodReturn))
            }.width(85)
            TableColumn("委托 / 成交") { r in Text("\(r.ordersCount) / \(r.fillsCount)").monospacedDigit() }.width(84)
            TableColumn("费用") { r in Text(Formatters.yuan(cents: r.feesCents)).monospacedDigit() }.width(80)
        }
        .frame(height: 150)
    }

    private var logsViewerSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("内置实时日志查看器")
                    .font(.headline)
                Spacer()
                GlassContainer(spacing: 8) {
                    HStack(spacing: 8) {
                        if let sources = store.logsData?.availableSources, !sources.isEmpty {
                            GlassSelect(
                                title: "日志源",
                                selection: $selectedLogSource,
                                options: sources,
                                label: { "\($0).log" },
                                symbol: "doc.text"
                            )
                            .onChange(of: selectedLogSource) { _, src in
                                Task { await store.refreshLogs(source: src) }
                            }
                        }
                        GlassSearchField(prompt: "关键词过滤", text: $logSearch, width: 175)
                        Button("刷新日志") {
                            Task { await store.refreshLogs(source: selectedLogSource) }
                        }
                        .liquidGlassButton(.regular)
                        Button("复制全部") {
                            let content = filteredLogLines.joined(separator: "\n")
                            NSPasteboard.general.clearContents()
                            NSPasteboard.general.setString(content, forType: .string)
                            store.showBanner("已复制 \(filteredLogLines.count) 行日志到剪贴板", isError: false)
                        }
                        .liquidGlassButton(.regular)
                    }
                }
            }
            .controlSize(.small)

            ScrollView {
                LazyVStack(alignment: .leading, spacing: 2) {
                    if filteredLogLines.isEmpty {
                        Text("暂无日志内容")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    } else {
                        ForEach(Array(filteredLogLines.enumerated()), id: \.offset) { _, line in
                            Text(line)
                                .font(.system(.caption, design: .monospaced))
                                .textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }
                }
                .padding(10)
            }
            .frame(height: 220)
            .background(Color(nsColor: .textBackgroundColor), in: RoundedRectangle(cornerRadius: 8))
            .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.primary.opacity(0.08), lineWidth: 1))
        }
    }

    private var auditRecordsSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("调度与操作审计")
                    .font(.headline)
                Spacer()
                GlassSegmentedControl(title: "审计类型", selection: $auditTab, options: AuditTab.allCases, label: { $0.rawValue })
                    .frame(width: 270)
            }

            Group {
                if auditTab == .commands {
                    let cmds = store.systemStatus?.commands ?? []
                    if cmds.isEmpty {
                        Text("暂无账户操作记录。").font(.callout).foregroundStyle(.secondary)
                    } else {
                        Table(cmds) {
                            TableColumn("编号") { c in Text("\(c.id)").monospacedDigit() }.width(44)
                            TableColumn("账户") { c in Text(c.account) }.width(110)
                            TableColumn("操作") { c in Text(c.action) }.width(75)
                            TableColumn("发起时间") { c in Text(c.recorded).monospacedDigit() }.width(155)
                            TableColumn("处理结果") { c in Text(c.result ?? "排队中") }.width(min: 140, ideal: 220)
                        }
                        .frame(height: 200)
                    }
                } else {
                    let ops = store.systemStatus?.operations ?? []
                    if ops.isEmpty {
                        Text("暂无调度运行记录。").font(.callout).foregroundStyle(.secondary)
                    } else {
                        Table(ops) {
                            TableColumn("类型") { o in Text(o.kind) }.width(75)
                            TableColumn("实例") { o in Text(o.instance) }.width(105)
                            TableColumn("日期") { o in Text(o.day).monospacedDigit() }.width(95)
                            TableColumn("时段") { o in Text(o.slot).monospacedDigit() }.width(130)
                            TableColumn("结果") { o in Text(o.result) }.width(min: 160, ideal: 240)
                        }
                        .frame(height: 200)
                    }
                }
            }
            .transition(reduceMotion ? .identity : .opacity)
            .animation(GlassTokens.animation(GlassTokens.smoothSpring, reduceMotion: reduceMotion), value: auditTab)
        }
    }

    private func triggerBackup() {
        guard let client = store.client else { return }
        isBackingUp = true
        Task {
            defer { isBackingUp = false }
            do {
                let res = try await client.createManualBackup()
                await store.refreshSystem()
                store.showBanner("备份校验通过：\(res.filename)（\(Formatters.bytes(res.sizeBytes))）", isError: false)
            } catch {
                store.showBanner("备份失败：\(error.localizedDescription)", isError: true)
            }
        }
    }
}
