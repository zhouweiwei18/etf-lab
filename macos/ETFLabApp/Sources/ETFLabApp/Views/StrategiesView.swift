import SwiftUI

struct StrategiesView: View {
    @Bindable var store: AppStore

    @State private var stopCandidate: StrategyAccountRow?
    @State private var pendingActionAccount: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                catalogSection
                accountsSection
            }
            .padding(20)
        }
        .liquidScrollEdgeEffect()
        .alert("确认永久停止该模拟账户？", isPresented: Binding(
            get: { stopCandidate != nil },
            set: { if !$0 { stopCandidate = nil } }
        )) {
            Button("取消", role: .cancel) { stopCandidate = nil }
            Button("确认停止", role: .destructive) {
                if let acc = stopCandidate {
                    executeAccountAction(account: acc.id, action: "stop")
                    stopCandidate = nil
                }
            }
        } message: {
            if let acc = stopCandidate {
                Text("停止账户「\(acc.id)」将自动撤销其当前 \(acc.openOrdersCount) 笔挂单。已停止的账户不可恢复运行，仅保留历史账本只读记录。")
            }
        }
    }

    private var catalogSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("内置策略说明书")
                .font(.headline)

            if let catalog = store.strategiesData?.catalog {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 320), spacing: 12)], spacing: 12) {
                    ForEach(catalog) { item in
                        VStack(alignment: .leading, spacing: 10) {
                            HStack {
                                Text(item.name)
                                    .font(.title3.weight(.semibold))
                                Spacer()
                                Text(item.version)
                                    .font(.caption.monospaced())
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 2)
                                    .background(Color.primary.opacity(0.06), in: Capsule())
                            }
                            Text(item.summary)
                                .font(.callout)
                                .foregroundStyle(.secondary)

                            VStack(alignment: .leading, spacing: 4) {
                                ForEach(item.rulesDetail, id: \.self) { rule in
                                    HStack(alignment: .top, spacing: 6) {
                                        Text("•").foregroundStyle(Color.accentColor)
                                        Text(rule).font(.caption)
                                    }
                                }
                            }

                            Spacer(minLength: 4)

                            GlassContainer(spacing: 8) {
                                HStack(spacing: 8) {
                                    Button("用此策略回测…") {
                                        store.selectedSection = .research
                                        store.openNewStudy(prefillStrategy: item.id)
                                    }
                                    .liquidGlassButton(.regular)
                                    Button("新建模拟账户…") {
                                        store.openNewAccount(strategy: item.id)
                                    }
                                    .liquidGlassButton(.prominent)
                                }
                            }
                            .controlSize(.small)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .surfaceCard(cornerRadius: GlassTokens.cardRadius, padding: 14)
                    }
                }
            }
        }
    }

    private var accountsSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("模拟账户状态与控制")
                    .font(.headline)
                Spacer()
                if let data = store.strategiesData, !data.accounts.isEmpty {
                    Button("新建模拟账户…") { store.openNewAccount() }
                        .liquidGlassButton(.prominent)
                        .controlSize(.small)
                }
            }

            let accounts = store.strategiesData?.accounts ?? []
            if accounts.isEmpty {
                EmptyStateView(
                    title: "暂无在线模拟账户",
                    systemImage: "person.crop.circle.badge.plus",
                    description: "创建模拟账户后，调度进程会在每日收盘和交易窗口内自动评估信号并记账。",
                    actionTitle: "新建模拟账户…",
                    action: { store.openNewAccount() }
                )
                .frame(height: 220)
            } else {
                VStack(spacing: 0) {
                    ForEach(accounts) { acc in
                        HStack(spacing: 14) {
                            VStack(alignment: .leading, spacing: 3) {
                                HStack(spacing: 8) {
                                    Text(acc.id)
                                        .font(.headline)
                                    StatusBadge(state: acc.state)
                                    if acc.openOrdersCount > 0 {
                                        StatusBadge("\(acc.openOrdersCount) 笔挂单", tone: .blue)
                                    }
                                }
                                Text("\(Formatters.strategyName(acc.strategy)) · 初始本金 \(Formatters.yuan(cents: acc.initialCashCents)) · 净资产 \(Formatters.yuan(cents: acc.navCents)) · 累计 \(Formatters.percent(acc.cumulativeReturn))")
                                    .font(.caption)
                                    .monospacedDigit()
                                    .foregroundStyle(.secondary)
                            }

                            Spacer()

                            GlassContainer(spacing: 8) {
                                HStack(spacing: 8) {
                                    Button("模拟交易") {
                                        Task {
                                            await store.selectPaperAccount(acc.id)
                                            store.selectedSection = .paper
                                        }
                                    }
                                    .liquidGlassButton(.regular)

                                    if acc.state == "frozen" {
                                        Button("查看对账异常") {
                                            store.selectedSection = .system
                                        }
                                        .liquidGlassButton(.destructive)
                                    }
                                    if acc.allowedActions.contains("pause") {
                                        Button("暂停") {
                                            executeAccountAction(account: acc.id, action: "pause")
                                        }
                                        .liquidGlassButton(.regular)
                                        .disabled(pendingActionAccount == acc.id)
                                    }
                                    if acc.allowedActions.contains("resume") {
                                        Button("恢复") {
                                            executeAccountAction(account: acc.id, action: "resume")
                                        }
                                        .liquidGlassButton(.prominent)
                                        .disabled(pendingActionAccount == acc.id)
                                    }
                                    if acc.allowedActions.contains("stop") {
                                        Button("停止", role: .destructive) {
                                            stopCandidate = acc
                                        }
                                        .liquidGlassButton(.destructive)
                                        .disabled(pendingActionAccount == acc.id)
                                    }
                                    if acc.state == "stopped" {
                                        Text("只读归档")
                                            .font(.caption)
                                            .foregroundStyle(.secondary)
                                    }
                                }
                            }
                            .controlSize(.small)
                        }
                        .padding(.horizontal, 14)
                        .padding(.vertical, 12)
                        if acc.id != accounts.last?.id {
                            Divider()
                        }
                    }
                }
                .surfaceCard(cornerRadius: GlassTokens.cardRadius)
            }
        }
    }

    private func executeAccountAction(account: String, action: String) {
        pendingActionAccount = account
        Task {
            defer { pendingActionAccount = nil }
            do {
                let res = try await store.submitCommandAndAwaitResult(
                    CommandSubmitRequest(action: action, account: account, strategy: nil, capitalCents: nil, orderId: nil)
                )
                if res.status == "done" {
                    store.showBanner("账户「\(account)」执行\(actionLabel(action))成功", isError: false)
                } else if res.status == "failed" {
                    store.showBanner("操作失败：\(res.result ?? "未知错误")", isError: true)
                }
            } catch {
                store.showRequestError(error)
            }
        }
    }

    private func actionLabel(_ action: String) -> String {
        switch action {
        case "pause": "暂停"
        case "resume": "恢复"
        case "stop": "停止"
        default: action
        }
    }
}

struct NewAccountSheet: View {
    @Bindable var store: AppStore
    let initialStrategy: String
    @Environment(\.dismiss) private var dismiss

    @State private var accountName = ""
    @State private var strategy = "momentum"
    @State private var capitalYuan = "100000"
    @State private var isSubmitting = false
    @State private var errorMessage: String?
    @State private var fieldErrors: [String: String] = [:]

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: 2) {
                Text("新建模拟策略账户")
                    .font(.title3.weight(.semibold))
                Text("账户将在本地 SQLite 账本创建并由调度守护进程按日推进信号与撮合")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            .padding(18)

            Divider()

            Form {
                TextField("账户名称（1~48 字符）", text: $accountName, prompt: Text("例如：core-momentum"))
                if let err = fieldErrors["account"] {
                    Text(err).font(.caption).foregroundStyle(Color(nsColor: .systemRed))
                }

                Picker("执行策略", selection: $strategy) {
                    Text("动量轮动 (momentum-v1)").tag("momentum")
                    Text("趋势跟踪 (trend-v1)").tag("trend")
                    Text("固定周期定投 (monthly-v1)").tag("monthly")
                }
                if let err = fieldErrors["strategy"] {
                    Text(err).font(.caption).foregroundStyle(Color(nsColor: .systemRed))
                }

                TextField("初始本金（元）", text: $capitalYuan)
                    .monospacedDigit()
                if let err = fieldErrors["capital_cents"] {
                    Text(err).font(.caption).foregroundStyle(Color(nsColor: .systemRed))
                }
            }
            .formStyle(.grouped)

            if let errorMessage {
                Text(errorMessage)
                    .font(.callout)
                    .foregroundStyle(Color(nsColor: .systemRed))
                    .padding(.horizontal, 18)
                    .padding(.bottom, 10)
            }

            Divider()

            GlassContainer(spacing: 8) {
                HStack {
                    Button("取消") { dismiss() }
                        .liquidGlassButton(.regular)
                        .keyboardShortcut(.cancelAction)
                    Spacer()
                    Button(isSubmitting ? "正在创建…" : "创建账户") {
                        submit()
                    }
                    .liquidGlassButton(.prominent)
                    .keyboardShortcut(.defaultAction)
                    .disabled(isSubmitting)
                }
            }
            .padding(16)
        }
        .frame(width: 460, height: 340)
        .onAppear {
            strategy = initialStrategy
        }
    }

    private func submit() {
        fieldErrors = [:]
        errorMessage = nil
        let trimmed = accountName.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed.count <= 48 else {
            fieldErrors["account"] = "请输入 1 至 48 个字符的账户名称"
            return
        }
        guard let cents = Formatters.parseYuanToCents(capitalYuan), cents > 0 else {
            fieldErrors["capital_cents"] = "请输入有效的正数金额（元）"
            return
        }
        isSubmitting = true
        Task {
            defer { isSubmitting = false }
            do {
                let res = try await store.submitCommandAndAwaitResult(
                    CommandSubmitRequest(action: "create", account: trimmed, strategy: strategy, capitalCents: cents, orderId: nil)
                )
                if res.status == "done" {
                    await store.selectPaperAccount(trimmed)
                    store.showBanner("模拟账户「\(trimmed)」已创建并进入运行状态", isError: false)
                    dismiss()
                } else if res.status == "failed" {
                    errorMessage = res.result ?? "创建账户失败"
                } else {
                    store.showBanner("创建请求已排队（#\(res.id)），请在系统与健康中查看结果", isError: false)
                    dismiss()
                }
            } catch let err as APIClientError {
                fieldErrors = err.fieldErrors
                errorMessage = err.localizedDescription
            } catch {
                errorMessage = error.localizedDescription
            }
        }
    }
}
