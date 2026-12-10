import Charts
import SwiftUI

struct DashboardView: View {
    @Bindable var store: AppStore

    private var totalNavCents: Int {
        store.accounts.reduce(0) { $0 + $1.navCents }
    }

    private var activeAccountsCount: Int {
        store.accounts.filter { $0.state == "active" }.count
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                if !store.supervisor.state.isRunning {
                    engineNotReadyCard
                } else if let dash = store.dashboard {
                    kpiRow(dash)
                    if !dash.alerts.isEmpty {
                        alertsSection(dash.alerts)
                    }
                    if dash.accounts.isEmpty && dash.recentStudies.isEmpty && dash.snapshotCount == 0 {
                        onboardingCard
                    }
                    accountsSection(dash.accounts)
                    recentStudiesSection(dash.recentStudies)
                    admissionFootNote(dash)
                } else {
                    ProgressView("正在加载工作台…")
                        .frame(maxWidth: .infinity, minHeight: 240)
                }
            }
            .padding(20)
        }
        .liquidScrollEdgeEffect()
    }

    private var engineNotReadyCard: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label(store.supervisor.state.label, systemImage: "power.circle")
                .font(.headline)
            Text("原生桌面应用正在托管本地调度与 SQLite 账本引擎。若引擎处于停止或异常状态，可查看日志或重新启动。")
                .font(.callout)
                .foregroundStyle(.secondary)
            GlassContainer(spacing: 8) {
                HStack(spacing: 8) {
                    Button("启动引擎") { store.supervisor.start() }
                        .liquidGlassButton(.prominent)
                    Button("打开日志目录") { store.openLogsFolder() }
                        .liquidGlassButton(.regular)
                    Button("打开数据目录") { store.openDataFolder() }
                        .liquidGlassButton(.regular)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .surfaceCard(cornerRadius: GlassTokens.cardRadius, padding: 16)
    }

    private func kpiRow(_ dash: DashboardResponse) -> some View {
        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 12), count: 4), spacing: 12) {
            MetricCard(
                title: "模拟账户总资产",
                value: dash.accounts.isEmpty ? "暂无账户" : Formatters.yuan(cents: totalNavCents),
                subtitle: "活跃 \(activeAccountsCount) / 总计 \(dash.accounts.count) 个账户",
                symbol: "banknote"
            )
            MetricCard(
                title: "研究快照与回测",
                value: "\(dash.snapshotCount) 份快照",
                subtitle: "运行中 \(dash.health.runningStudiesCount) · 排队 \(dash.health.queuedStudiesCount)",
                symbol: "chart.xyaxis.line"
            )
            MetricCard(
                title: "行情准入状态",
                value: admissionShortLabel(dash.health.admissionStatus),
                subtitle: dash.latestCapture.map { "最近接收 \($0.security)" } ?? "离线研究已就绪",
                valueColor: admissionColor(dash.health.admissionStatus),
                symbol: "antenna.radiowaves.left.and.right"
            )
            MetricCard(
                title: "账本对账与引擎",
                value: dash.health.reconcileIssueCount == 0 ? "对账一致" : "\(dash.health.reconcileIssueCount) 项异常",
                subtitle: dash.health.heartbeatAgeSeconds.map { String(format: "心跳延迟 %.1fs", $0) } ?? "等待调度心跳",
                valueColor: dash.health.reconcileIssueCount == 0 ? Color(nsColor: .systemGreen) : Color(nsColor: .systemRed),
                symbol: "checkmark.shield"
            )
        }
    }

    private func alertsSection(_ alerts: [DashboardAlert]) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("需要关注的异常")
                .font(.headline)
            ForEach(alerts) { alert in
                HStack(spacing: 12) {
                    Image(systemName: alert.severity == "error" ? "xmark.octagon.fill" : "exclamationmark.triangle.fill")
                        .font(.title3)
                        .foregroundStyle(alert.severity == "error" ? Color(nsColor: .systemRed) : Color(nsColor: .systemOrange))
                    VStack(alignment: .leading, spacing: 2) {
                        Text(alert.title)
                            .font(.callout.weight(.semibold))
                        Text(alert.detail)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button("前往处理") {
                        if alert.route == "system" {
                            store.selectedSection = .system
                        } else if alert.route == "research" {
                            if let target = alert.targetId, let id = Int(target) {
                                store.selectedStudyId = id
                            }
                            store.selectedSection = .research
                        }
                    }
                    .liquidGlassButton(.regular, tint: .red)
                    .controlSize(.small)
                }
                .padding(12)
                .background(Color.red.opacity(0.08), in: RoundedRectangle(cornerRadius: GlassTokens.innerRadius, style: .continuous))
                .overlay {
                    RoundedRectangle(cornerRadius: GlassTokens.innerRadius, style: .continuous)
                        .strokeBorder(Color.red.opacity(0.22), lineWidth: 1)
                        .allowsHitTesting(false)
                }
            }
        }
    }

    private var onboardingCard: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("快速开始你的量化研究")
                .font(.headline)
            Text("当前处于全新数据目录。你可以按以下三步立即开始本地离线回测与模拟交易：")
                .font(.callout)
                .foregroundStyle(.secondary)
            HStack(spacing: 12) {
                onboardingStep(
                    num: "1",
                    title: "看盘与一键同步数据",
                    detail: "查看自选 ETF 实时行情，点一下即可拉取历史日线并生成快照",
                    button: "打开行情与 AI"
                ) {
                    store.selectedSection = .market
                }
                onboardingStep(num: "2", title: "运行历史回测", detail: "支持日线近似与分钟逐 Bar 回放", button: "新建回测") {
                    store.selectedSection = .research
                    store.openNewStudy()
                }
                onboardingStep(num: "3", title: "创建模拟账户", detail: "跟踪策略每日信号与成交账本", button: "前往策略中心") {
                    store.selectedSection = .strategies
                    store.openNewAccount()
                }
            }
        }
        .surfaceCard(cornerRadius: GlassTokens.cardRadius, padding: 16)
    }

    private func onboardingStep(num: String, title: String, detail: String, button: String, action: @escaping () -> Void) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(num)
                    .font(.caption.weight(.bold))
                    .frame(width: 20, height: 20)
                    .background(Color.accentColor.opacity(0.18), in: Circle())
                Text(title)
                    .font(.subheadline.weight(.semibold))
            }
            Text(detail)
                .font(.caption)
                .foregroundStyle(.secondary)
            Spacer(minLength: 0)
            Button(button, action: action)
                .liquidGlassButton(.regular)
                .controlSize(.small)
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.primary.opacity(0.03), in: RoundedRectangle(cornerRadius: GlassTokens.innerRadius, style: .continuous))
        .overlay {
            RoundedRectangle(cornerRadius: GlassTokens.innerRadius, style: .continuous)
                .strokeBorder(Color.primary.opacity(0.07), lineWidth: 1)
                .allowsHitTesting(false)
        }
    }

    private func accountsSection(_ accounts: [AccountOverview]) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("模拟账户概览")
                    .font(.headline)
                Spacer()
                Button("管理账户") { store.selectedSection = .strategies }
                    .liquidGlassButton(.regular)
                    .controlSize(.small)
            }
            if accounts.isEmpty {
                HStack {
                    Text("尚未创建模拟账户。离线历史回测无需创建在线模拟账户即可运行。")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                    Spacer()
                    Button("创建模拟账户") {
                        store.selectedSection = .strategies
                        store.openNewAccount()
                    }
                    .liquidGlassButton(.prominent)
                    .controlSize(.small)
                }
                .surfaceCard(cornerRadius: GlassTokens.cardRadius, padding: 14)
            } else {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 290), spacing: 12)], spacing: 12) {
                    ForEach(accounts) { account in
                        Button {
                            Task {
                                await store.selectPaperAccount(account.id)
                                store.selectedSection = .paper
                            }
                        } label: {
                            accountCard(account)
                        }
                        .buttonStyle(InteractiveCardButtonStyle())
                    }
                }
            }
        }
    }

    private func accountCard(_ account: AccountOverview) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(account.id)
                        .font(.headline)
                    Text(Formatters.strategyName(account.strategy))
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                StatusBadge(state: account.state)
            }
            HStack(alignment: .bottom) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("净资产")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                    Text(Formatters.yuan(cents: account.navCents))
                        .font(.title3.weight(.semibold))
                        .monospacedDigit()
                }
                Spacer()
                VStack(alignment: .trailing, spacing: 2) {
                    Text("累计收益")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                    Text(Formatters.percent(account.cumulativeReturn))
                        .font(.callout.weight(.semibold))
                        .monospacedDigit()
                        .foregroundStyle(Formatters.pnlColor(account.cumulativeReturn))
                }
            }
            if account.navSparkline.count >= 2 {
                Chart(account.navSparkline) { pt in
                    LineMark(
                        x: .value("日", pt.day),
                        y: .value("净值", Double(pt.navCents) / 100.0)
                    )
                    .foregroundStyle(Formatters.pnlColor(account.cumulativeReturn))
                }
                .chartXAxis(.hidden)
                .chartYAxis(.hidden)
                .chartYScale(domain: .automatic(includesZero: false))
                .frame(height: 34)
            }
            HStack {
                Text("可用 \(Formatters.yuan(cents: account.availableCents))")
                Spacer()
                Text("回撤 \(Formatters.percent(account.maxDrawdown, signed: false))")
            }
            .font(.caption2)
            .monospacedDigit()
            .foregroundStyle(.secondary)
        }
        .surfaceCard(cornerRadius: GlassTokens.cardRadius, padding: 14)
    }

    private func recentStudiesSection(_ studies: [StudySummaryRow]) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("最近回测研究")
                    .font(.headline)
                Spacer()
                Button("进入回测实验室") { store.selectedSection = .research }
                    .liquidGlassButton(.regular)
                    .controlSize(.small)
            }
            if studies.isEmpty {
                HStack {
                    Text("暂无历史回测任务。")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                    Spacer()
                    Button("发起第一次回测") {
                        store.selectedSection = .research
                        store.openNewStudy()
                    }
                    .liquidGlassButton(.prominent)
                    .controlSize(.small)
                }
                .surfaceCard(cornerRadius: GlassTokens.cardRadius, padding: 14)
            } else {
                VStack(spacing: 0) {
                    ForEach(studies) { job in
                        HStack(spacing: 12) {
                            Text("#\(job.id)")
                                .font(.caption.monospacedDigit())
                                .foregroundStyle(.secondary)
                                .frame(width: 34, alignment: .leading)
                            VStack(alignment: .leading, spacing: 2) {
                                Text("\(Formatters.strategyName(job.strategy)) · \(Formatters.modeName(job.mode))")
                                    .font(.callout.weight(.medium))
                                if job.state == "done" && (job.missingDaysCount > 0 || (job.lastFinalDate != nil && job.lastFinalDate != job.last)) {
                                    Text("\(job.snapshot) · \(job.first) 至 \(job.last)（估值截至 \(job.lastFinalDate ?? "无") · 缺 \(job.missingDaysCount) 日）")
                                        .font(.caption)
                                        .foregroundStyle(.orange)
                                } else {
                                    Text("\(job.snapshot) · \(job.first) 至 \(job.last)")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                            }
                            Spacer()
                            if job.state == "done" {
                                VStack(alignment: .trailing, spacing: 2) {
                                    Text(Formatters.percent(job.strategyReturn))
                                        .font(.callout.weight(.semibold))
                                        .monospacedDigit()
                                        .foregroundStyle(Formatters.pnlColor(job.strategyReturn))
                                    Text("超额 \(Formatters.percent(job.excessReturn))")
                                        .font(.caption2)
                                        .monospacedDigit()
                                        .foregroundStyle(.secondary)
                                }
                            }
                            StatusBadge(state: job.state)
                            Button("查看") {
                                store.selectedStudyId = job.id
                                store.selectedSection = .research
                            }
                            .liquidGlassButton(.regular)
                            .controlSize(.small)
                        }
                        .padding(.horizontal, 14)
                        .padding(.vertical, 10)
                        if job.id != studies.last?.id {
                            Divider()
                        }
                    }
                }
                .surfaceCard(cornerRadius: GlassTokens.cardRadius)
            }
        }
    }

    private func admissionFootNote(_ dash: DashboardResponse) -> some View {
        HStack(spacing: 8) {
            Image(systemName: "info.circle")
                .foregroundStyle(.secondary)
            if dash.health.admissionStatus == "unconfigured" {
                Text("当前未接入在线盘中行情清单（online-feed.json），应用运行完全正常，可使用「数据快照库」与「回测实验室」进行完整本地研究。")
            } else {
                Text("最近行情接收：\(dash.latestCapture?.received ?? "暂无") · 最近撮合：\(dash.latestFillProcessed ?? "暂无")")
            }
        }
        .font(.caption)
        .foregroundStyle(.secondary)
    }

    private func admissionShortLabel(_ status: String) -> String {
        switch status {
        case "unconfigured": "未接入行情"
        case "unverified": "待三日准入"
        case "pass": "准入已通过"
        case "fail": "准入未通过"
        default: status
        }
    }

    private func admissionColor(_ status: String) -> Color {
        switch status {
        case "pass": Color(nsColor: .systemGreen)
        case "fail": Color(nsColor: .systemRed)
        case "unverified": Color(nsColor: .systemOrange)
        default: .secondary
        }
    }
}
