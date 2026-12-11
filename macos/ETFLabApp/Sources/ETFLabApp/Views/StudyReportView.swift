import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct StudyReportStandaloneWindow: View {
    @Bindable var store: AppStore
    let jobId: Int

    var body: some View {
        StudyReportView(store: store, jobId: jobId, isStandaloneWindow: true)
            .frame(minWidth: 820, minHeight: 620)
    }
}

struct StudyReportView: View {
    @Bindable var store: AppStore
    let jobId: Int
    var isStandaloneWindow: Bool = false

    @State private var detail: StudyDetailResponse?
    @State private var isLoading = false
    @State private var loadError: String?
    @State private var activeTab: DetailTab = .trades
    @State private var isDiagnosing = false
    @State private var diagnosis: DeepSeekStudyDiagnosis?
    @State private var diagnosisError: String?
    @State private var showDiagnosisSheet = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    enum DetailTab: String, CaseIterable, Identifiable {
        case trades = "成交明细"
        case signals = "策略信号"
        case coverage = "分钟覆盖诊断"
        case metadata = "数据指纹与复现"
        var id: String { rawValue }
    }

    var body: some View {
        Group {
            if isLoading && detail == nil {
                ProgressView("正在加载回测报告 #\(jobId)…")
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if let loadError, detail == nil {
                EmptyStateView(
                    title: "加载报告失败",
                    systemImage: "exclamationmark.triangle",
                    description: loadError,
                    actionTitle: "重试",
                    action: { Task { await load() } }
                )
            } else if let detail {
                ScrollView {
                    VStack(alignment: .leading, spacing: 18) {
                        headerBar(detail)
                        if detail.state == "done", let summary = detail.summary {
                            if summary.strategy.missing.contains(detail.first)
                                || summary.strategy.missing.contains(detail.last)
                                || summary.benchmark.missing.contains(detail.first)
                                || summary.benchmark.missing.contains(detail.last) {
                                missingBoundaryWarning
                            }
                            metricsGrid(detail: detail, summary: summary)
                            NavChartsView(
                                navSeries: detail.navSeries,
                                initialCapitalCents: detail.capitalCents,
                                trades: detail.trades
                            )
                            detailTabsSection(detail: detail, summary: summary)
                        } else if detail.state == "failed" {
                            failedStateBox(detail)
                        } else {
                            inProgressBox(detail)
                        }
                    }
                    .padding(18)
                }
                .liquidScrollEdgeEffect()
            }
        }
        .task(id: jobId) {
            await load()
        }
        .onChange(of: store.studies.first(where: { $0.id == jobId })?.state) { _, _ in
            Task { await load() }
        }
        .sheet(isPresented: $showDiagnosisSheet) {
            diagnosisSheet
        }
    }

    private func load() async {
        guard let client = store.client else { return }
        isLoading = true
        loadError = nil
        defer { isLoading = false }
        do {
            detail = try await client.fetchStudyDetail(jobId: jobId)
        } catch {
            loadError = error.localizedDescription
        }
    }

    private func headerBar(_ detail: StudyDetailResponse) -> some View {
        HStack(alignment: .top, spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 8) {
                    Text("回测 #\(detail.id) · \(Formatters.strategyName(detail.strategy))")
                        .font(.title2.weight(.semibold))
                    StatusBadge(state: detail.state)
                }
                Text("\(detail.snapshot) · \(Formatters.modeName(detail.mode)) · \(detail.first) 至 \(detail.last) · 本金 \(Formatters.yuan(cents: detail.capitalCents)) · 滑点 \(detail.slippageBps) bps")
                    .font(.caption)
                    .monospacedDigit()
                    .foregroundStyle(.secondary)
            }
            Spacer()
            GlassContainer(spacing: 8) {
                HStack(spacing: 8) {
                    if detail.state == "done" {
                        Button(isDiagnosing ? "DeepSeek 诊断中…" : "DeepSeek AI 诊断") {
                            runDiagnosis()
                        }
                        .liquidGlassButton(.prominent)
                        .disabled(isDiagnosing)
                    }
                    if detail.state == "done" && !detail.trades.isEmpty {
                        Button("导出成交 CSV") {
                            exportTradesCSV(detail)
                        }
                        .liquidGlassButton(.regular)
                    }
                    Button("复用重跑…") {
                        let row = StudySummaryRow(
                            id: detail.id, snapshot: detail.snapshot, mode: detail.mode,
                            strategy: detail.strategy, first: detail.first, last: detail.last,
                            capitalCents: detail.capitalCents, slippageBps: detail.slippageBps,
                            state: detail.state, error: detail.error,
                            strategyReturn: detail.strategyReturn, benchmarkReturn: detail.benchmarkReturn,
                            excessReturn: detail.excessReturn, maxDrawdown: detail.maxDrawdown,
                            sharpe: detail.sharpe, missingDaysCount: detail.missingDaysCount
                        )
                        store.openNewStudy(copyFrom: row)
                    }
                    .liquidGlassButton(.regular)
                    if !isStandaloneWindow {
                        Button {
                            store.openReportWindowAction?(detail.id)
                        } label: {
                            Image(systemName: "macwindow.badge.plus")
                        }
                        .liquidGlassButton(.regular)
                        .help("在独立窗口打开报告")
                    }
                    Button {
                        NSWorkspace.shared.open(URL(fileURLWithPath: detail.studyDir, isDirectory: true))
                    } label: {
                        Image(systemName: "folder")
                    }
                    .liquidGlassButton(.regular)
                    .help("在 Finder 中打开实验目录")
                }
            }
            .controlSize(.small)
        }
    }

    private var missingBoundaryWarning: some View {
        HStack(spacing: 10) {
            Image(systemName: "exclamationmark.triangle.fill")
                .foregroundStyle(.orange)
            Text("该回测区间起点或终点缺少最终正式估值，系统已按规范拦截区间超额收益比较，缺失日将在曲线中断开标示。")
                .font(.callout)
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.orange.opacity(0.12), in: RoundedRectangle(cornerRadius: 10))
    }

    private func metricsGrid(detail: StudyDetailResponse, summary: StudyReportSummary) -> some View {
        let s = summary.strategy
        let b = summary.benchmark
        return VStack(alignment: .leading, spacing: 10) {
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 155), spacing: 10)], spacing: 10) {
                MetricCard(
                    title: "策略累计收益",
                    value: Formatters.percent(s.cumulativeReturn),
                    subtitle: "基准 \(Formatters.percent(b.cumulativeReturn))",
                    valueColor: Formatters.pnlColor(s.cumulativeReturn)
                )
                MetricCard(
                    title: "超额收益 (vs 基准)",
                    value: Formatters.percent(summary.excessReturn),
                    subtitle: "截至 \(s.lastFinalDate ?? "不可用")",
                    valueColor: Formatters.pnlColor(summary.excessReturn)
                )
                MetricCard(
                    title: "年化收益",
                    value: Formatters.percent(s.annualizedReturn),
                    subtitle: "基准 \(Formatters.percent(b.annualizedReturn))",
                    valueColor: Formatters.pnlColor(s.annualizedReturn)
                )
                MetricCard(
                    title: "最大回撤",
                    value: Formatters.percent(s.maximumDrawdown, signed: false),
                    subtitle: "基准 \(Formatters.percent(b.maximumDrawdown, signed: false))"
                )
                MetricCard(
                    title: "夏普 / 卡玛比率",
                    value: "\(Formatters.ratio(s.sharpe)) / \(Formatters.ratio(s.calmar))",
                    subtitle: "有效估值日 \(s.finalDays) 天"
                )
                MetricCard(
                    title: "胜率 / 盈亏比",
                    value: "\(Formatters.percent(s.winRate, signed: false)) / \(Formatters.ratio(s.profitLossRatio))",
                    subtitle: "成交率 \(Formatters.percent(s.fillRate, signed: false))"
                )
                MetricCard(
                    title: "总交易费用",
                    value: Formatters.yuan(cents: s.feesCents),
                    subtitle: "基准费用 \(Formatters.yuan(cents: b.feesCents))"
                )
                MetricCard(
                    title: "换手率",
                    value: Formatters.percent(s.turnover, signed: false),
                    subtitle: s.missing.isEmpty ? "估值完整" : "缺失 \(s.missing.count) 个估值日"
                )
            }
        }
    }

    private func detailTabsSection(detail: StudyDetailResponse, summary: StudyReportSummary) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            GlassSegmentedControl(title: "明细视图", selection: $activeTab, options: DetailTab.allCases.filter { $0 != .coverage || summary.minuteCoverage != nil }, label: { $0.rawValue })
                .frame(maxWidth: 480)

            Group {
                switch activeTab {
                case .trades:
                    if let total = detail.tradeTotal, total > detail.trades.count {
                        Text("仅预览前 \(detail.trades.count) 笔，共 \(total) 笔成交；导出 CSV 将包含全部成交。")
                            .font(.caption)
                            .foregroundStyle(.orange)
                            .padding(.horizontal, 14)
                            .padding(.top, 8)
                    }
                    tradesTable(detail.trades)
                case .signals:
                    signalsTable(detail.signals)
                case .coverage:
                    coverageView(summary)
                case .metadata:
                    metadataView(detail: detail, summary: summary)
                }
            }
            .transition(reduceMotion ? .identity : .opacity)
            .animation(GlassTokens.animation(GlassTokens.smoothSpring, reduceMotion: reduceMotion), value: activeTab)
        }
    }

    @ViewBuilder
    private func tradesTable(_ trades: [StudyTradeRow]) -> some View {
        if trades.isEmpty {
            Text("本次回测无成交记录。")
                .font(.callout)
                .foregroundStyle(.secondary)
                .padding(14)
        } else {
            Table(trades) {
                TableColumn("账户") { row in
                    Text(row.account == "strategy" ? "策略" : "基准")
                        .foregroundStyle(row.account == "strategy" ? Color.accentColor : .orange)
                }
                .width(56)
                TableColumn("日期") { row in
                    Text(row.day).monospacedDigit()
                }
                .width(92)
                TableColumn("证券") { row in
                    Text(row.security)
                }
                .width(88)
                TableColumn("方向") { row in
                    StatusBadge(Formatters.stateLabel(row.side), tone: row.side == "buy" ? .blue : .orange)
                }
                .width(58)
                TableColumn("份额") { row in
                    Text(Formatters.shares(row.qty)).monospacedDigit()
                }
                .width(84)
                TableColumn("成交价") { row in
                    Text(row.price).monospacedDigit()
                }
                .width(74)
                TableColumn("成交额") { row in
                    Text(Formatters.yuan(cents: row.grossCents)).monospacedDigit()
                }
                .width(100)
                TableColumn("手续费") { row in
                    Text(Formatters.yuan(cents: row.feeCents)).monospacedDigit()
                }
                .width(78)
                TableColumn("已实现盈亏") { row in
                    Text(row.pnlCents.map { Formatters.signedYuan(cents: $0) } ?? "—")
                        .monospacedDigit()
                        .foregroundStyle(Formatters.pnlColor(row.pnlCents.map(Double.init)))
                }
                .width(100)
            }
            .frame(height: 260)
        }
    }

    @ViewBuilder
    private func signalsTable(_ signals: [StudySignalRow]) -> some View {
        if signals.isEmpty {
            Text("无策略信号记录。")
                .font(.callout)
                .foregroundStyle(.secondary)
                .padding(14)
        } else {
            Table(signals) {
                TableColumn("信号日") { sig in
                    Text(sig.day).monospacedDigit()
                }
                .width(96)
                TableColumn("触发原因") { sig in
                    Text(sig.reason ?? "—")
                }
                .width(min: 180, ideal: 240)
                TableColumn("目标权重 / 预算") { sig in
                    if let budget = sig.budgetCents {
                        Text("预算 \(Formatters.yuan(cents: budget))").monospacedDigit()
                    } else if !sig.weights.isEmpty {
                        Text(sig.weights.sorted(by: { $0.key < $1.key }).map { "\($0.key): \($0.value)" }.joined(separator: "，"))
                            .monospacedDigit()
                    } else {
                        Text("—")
                    }
                }
                .width(min: 180, ideal: 260)
                TableColumn("策略版本") { sig in
                    Text(sig.version).foregroundStyle(.secondary)
                }
                .width(100)
            }
            .frame(height: 240)
        }
    }

    @ViewBuilder
    private func coverageView(_ summary: StudyReportSummary) -> some View {
        if let cov = summary.minuteCoverage {
            VStack(alignment: .leading, spacing: 10) {
                if let arrival = summary.arrival {
                    HStack(spacing: 8) {
                        Image(systemName: "clock.badge.exclamationmark")
                            .foregroundStyle(.orange)
                        Text("到达时间说明：\(arrival)")
                            .font(.callout)
                    }
                    .padding(10)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Color.orange.opacity(0.1), in: RoundedRectangle(cornerRadius: 8))
                }
                ForEach(cov.keys.sorted(), id: \.self) { symbol in
                    if let item = cov[symbol] {
                        VStack(alignment: .leading, spacing: 6) {
                            HStack {
                                Text(Formatters.securityName(symbol))
                                    .font(.subheadline.weight(.semibold))
                                Spacer()
                                Text("合格 \(item.qualified) / 预期 \(item.expected) 根 · 推定到达输入 \(item.inferredInput) 根")
                                    .font(.caption.monospacedDigit())
                                    .foregroundStyle(.secondary)
                            }
                            if !item.missingOrUnusable.isEmpty {
                                Text("缺失或不可用时段（前 20 条）：\(item.missingOrUnusable.prefix(20).joined(separator: "，"))")
                                    .font(.caption2.monospacedDigit())
                                    .foregroundStyle(.secondary)
                            }
                        }
                        .padding(12)
                        .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 8))
                    }
                }
            }
        } else {
            Text("当前为日线近似模式，无分钟 Bar 覆盖明细。")
                .font(.callout)
                .foregroundStyle(.secondary)
        }
    }

    private func metadataView(detail: StudyDetailResponse, summary: StudyReportSummary) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            metaLine("运行模式说明", summary.mode)
            metaLine("策略实现版本", summary.version)
            metaLine("冻结快照文件", detail.snapshot)
            metaLine("冻结快照 SHA-256", summary.snapshot)
            metaLine("实验独立目录", detail.studyDir)
            if !summary.strategy.missing.isEmpty {
                metaLine("策略缺失正式估值日", summary.strategy.missing.joined(separator: "、"))
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .surfaceCard(cornerRadius: GlassTokens.cardRadius, padding: 14)
    }

    private func metaLine(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label).font(.caption).foregroundStyle(.secondary)
            Text(value).font(.callout).monospacedDigit().textSelection(.enabled)
        }
    }

    private func failedStateBox(_ detail: StudyDetailResponse) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Label("回测任务执行失败", systemImage: "xmark.octagon.fill")
                .font(.headline)
                .foregroundStyle(Color(nsColor: .systemRed))
            Text(detail.error ?? "未知错误")
                .font(.callout)
            if let log = detail.errorLog, !log.isEmpty {
                Text("子进程错误输出（error.log）：")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.secondary)
                ScrollView {
                    Text(log)
                        .font(.system(.caption, design: .monospaced))
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .textSelection(.enabled)
                }
                .frame(maxHeight: 260)
                .padding(10)
                .background(Color(nsColor: .textBackgroundColor), in: RoundedRectangle(cornerRadius: 8))
            }
        }
        .padding(16)
        .background(Color.red.opacity(0.08), in: RoundedRectangle(cornerRadius: 12))
    }

    private func inProgressBox(_ detail: StudyDetailResponse) -> some View {
        HStack(spacing: 14) {
            ProgressView()
            VStack(alignment: .leading, spacing: 4) {
                Text(detail.state == "running" ? "正在 sandbox-exec 断网沙箱中执行回测…" : "任务正在排队等待调度槽位…")
                    .font(.headline)
                Text("完成后将自动通过本地事件流刷新此报告页面。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .surfaceCard(cornerRadius: GlassTokens.cardRadius, padding: 18)
    }

    private func exportTradesCSV(_ detail: StudyDetailResponse) {
        let panel = NSSavePanel()
        panel.title = "导出回测成交明细"
        panel.allowedContentTypes = [.commaSeparatedText]
        panel.nameFieldStringValue = "study-\(detail.id)-\(detail.strategy)-trades.csv"
        guard panel.runModal() == .OK, let url = panel.url else { return }
        guard let client = store.client else { return }

        Task {
            // 报告详情最多携带 500 笔成交，导出需分页读取全量
            var allTrades: [StudyTradeRow] = []
            do {
                var offset = 0
                while true {
                    let page = try await client.fetchStudyTrades(jobId: detail.id, offset: offset)
                    allTrades.append(contentsOf: page.trades)
                    offset += page.trades.count
                    if page.trades.isEmpty || offset >= page.total { break }
                }
            } catch {
                store.showBanner("导出失败：\(error.localizedDescription)", isError: true)
                return
            }
            writeTradesCSV(allTrades, to: url)
        }
    }

    private func writeTradesCSV(_ trades: [StudyTradeRow], to url: URL) {
        var lines = ["account,day,security,side,bar,qty,price,gross_yuan,fee_yuan,pnl_yuan,revision"]
        for row in trades {
            let gross = String(format: "%.2f", Double(row.grossCents) / 100.0)
            let fee = String(format: "%.2f", Double(row.feeCents) / 100.0)
            let pnl = row.pnlCents.map { String(format: "%.2f", Double($0) / 100.0) } ?? ""
            lines.append("\(row.account),\(row.day),\(row.security),\(row.side),\(row.bar),\(row.qty),\(row.price),\(gross),\(fee),\(pnl),\(row.revision)")
        }
        do {
            try lines.joined(separator: "\n").write(to: url, atomically: true, encoding: .utf8)
            store.showBanner("已导出成交明细至 \(url.lastPathComponent)", isError: false)
        } catch {
            store.showBanner("导出失败：\(error.localizedDescription)", isError: true)
        }
    }

    private func runDiagnosis() {
        guard let client = store.client else { return }
        let prefs = Preferences.shared
        diagnosisError = nil
        diagnosis = nil
        showDiagnosisSheet = true
        isDiagnosing = true
        Task {
            defer { isDiagnosing = false }
            do {
                let res = try await client.diagnoseStudyWithDeepSeek(
                    jobId: jobId,
                    apiKey: prefs.readDeepSeekKey(),
                    baseURL: prefs.deepseekBaseURL,
                    model: prefs.deepseekModel
                )
                diagnosis = res.diagnosis
            } catch {
                diagnosisError = error.localizedDescription
            }
        }
    }

    private var diagnosisSheet: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Label("DeepSeek 回测报告深度诊断 · #\(jobId)", systemImage: "sparkles")
                    .font(.headline)
                Spacer()
                Button("关闭") { showDiagnosisSheet = false }
                    .liquidGlassButton(.regular)
                    .keyboardShortcut(.cancelAction)
            }
            .padding(16)
            Divider()

            if isDiagnosing {
                ProgressView("DeepSeek 正在研读净值指标、费用与交易信号…")
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if let diagnosisError {
                EmptyStateView(
                    title: "DeepSeek 诊断未完成",
                    systemImage: "exclamationmark.triangle",
                    description: diagnosisError
                )
            } else if let d = diagnosis {
                ScrollView {
                    VStack(alignment: .leading, spacing: 12) {
                        HStack {
                            StatusBadge("综合评级：\(d.rating)", tone: .blue)
                            Text("模型 \(d.model)")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        Text(d.summary)
                            .font(.title3.weight(.semibold))

                        if !d.strengths.isEmpty {
                            Text("核心优势").font(.caption.weight(.semibold)).foregroundStyle(Color(nsColor: .systemGreen))
                            ForEach(d.strengths, id: \.self) { item in Text("• \(item)").font(.callout) }
                        }
                        if !d.weaknesses.isEmpty {
                            Text("短板与风险").font(.caption.weight(.semibold)).foregroundStyle(.orange)
                            ForEach(d.weaknesses, id: \.self) { item in Text("• \(item)").font(.callout) }
                        }
                        Text("费用与回撤分析").font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                        Text(d.costAndDrawdownAnalysis).font(.callout)
                        if !d.improvements.isEmpty {
                            Text("可验证改进方向").font(.caption.weight(.semibold)).foregroundStyle(Color.accentColor)
                            ForEach(d.improvements, id: \.self) { item in Text("• \(item)").font(.callout) }
                        }
                    }
                    .padding(18)
                }
                .liquidScrollEdgeEffect()
            }
        }
        .frame(width: 620, height: 500)
    }
}
