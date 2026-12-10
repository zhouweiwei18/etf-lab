import SwiftUI

struct PaperTradingView: View {
    @Bindable var store: AppStore

    @State private var activeTab: PaperTab = .orders
    @State private var orderFilter: String = "all"
    @State private var cancelCandidate: PaperOrderRow?
    @State private var isCancelling = false
    @Namespace private var tabNS
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    enum PaperTab: String, CaseIterable, Identifiable {
        case orders = "委托管理"
        case positions = "持仓与可卖"
        case fills = "成交记录"
        case signals = "信号与流水"
        var id: String { rawValue }
    }

    private var filteredOrders: [PaperOrderRow] {
        guard let orders = store.paperAccount?.orders else { return [] }
        switch orderFilter {
        case "open": return orders.filter { $0.state == "pending" || $0.state == "partial" }
        case "filled": return orders.filter { $0.state == "filled" }
        case "cancelled": return orders.filter { $0.state == "cancelled" }
        case "rejected": return orders.filter { $0.state == "rejected" }
        case "expired": return orders.filter { $0.state == "expired" }
        default: return orders
        }
    }

    private var selectedOrder: PaperOrderRow? {
        guard let orders = store.paperAccount?.orders else { return nil }
        if let id = store.selectedOrderId, let match = orders.first(where: { $0.id == id }) {
            return match
        }
        return nil
    }

    var body: some View {
        Group {
            if store.accounts.isEmpty {
                EmptyStateView(
                    title: "尚未创建模拟账户",
                    systemImage: "briefcase",
                    description: "请先在策略中心创建一个模拟策略账户，随后可在此按账户浏览资金、持仓、可卖份额与委托溯源。",
                    actionTitle: "前往策略中心创建…",
                    action: {
                        store.selectedSection = .strategies
                        store.openNewAccount()
                    }
                )
            } else {
                VStack(spacing: 0) {
                    accountHeaderBar
                    Divider()
                    if let paper = store.paperAccount {
                        ScrollView {
                            VStack(alignment: .leading, spacing: 16) {
                                summaryCards(paper.account)
                                tabBar
                                tabContent(paper)
                            }
                            .padding(18)
                        }
                        .liquidScrollEdgeEffect()
                    } else {
                        ProgressView("正在加载账户账本…")
                            .frame(maxWidth: .infinity, maxHeight: .infinity)
                    }
                }
            }
        }
        .onChange(of: store.selectedAccountId) { _, _ in
            cancelCandidate = nil
        }
        .inspector(isPresented: $store.showInspector) {
            orderInspector
                .inspectorColumnWidth(min: 290, ideal: 340, max: 400)
        }
        .alert("确认撤销委托余单？", isPresented: Binding(
            get: { cancelCandidate != nil },
            set: { if !$0 { cancelCandidate = nil } }
        )) {
            Button("取消", role: .cancel) { cancelCandidate = nil }
            Button("确认撤单", role: .destructive) {
                if let order = cancelCandidate {
                    performCancel(order)
                }
            }
        } message: {
            if let order = cancelCandidate {
                Text("将向调度队列提交撤销 \(order.security) 剩余 \(Formatters.shares(order.remaining)) 的指令，已成交部分保持有效，未成交冻结资金/份额将自动解冻。")
            }
        }
    }

    private var accountHeaderBar: some View {
        GlassContainer(spacing: 10) {
            HStack(spacing: 12) {
                Text("当前账户")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                GlassSelect(
                    title: "选择账户",
                    selection: Binding(
                        get: { store.selectedAccountId ?? store.accounts.first?.id ?? "" },
                        set: { newId in
                            Task { await store.selectPaperAccount(newId) }
                        }
                    ),
                    options: store.accounts.map(\.id),
                    label: { id in
                        if let acc = store.accounts.first(where: { $0.id == id }) {
                            return "\(acc.id)（\(Formatters.strategyName(acc.strategy))）"
                        }
                        return id
                    },
                    symbol: "briefcase"
                )

                if let acc = store.paperAccount?.account {
                    StatusBadge(state: acc.state, prominentGlass: true)
                    if let bmRet = acc.benchmarkReturn {
                        Text("同期基准：\(Formatters.percent(bmRet))")
                            .font(.caption)
                            .monospacedDigit()
                            .foregroundStyle(.secondary)
                    }
                    if acc.reconcileIssueCount > 0 {
                        Button("存在对账异常 · 查看") {
                            store.selectedSection = .system
                        }
                        .liquidGlassButton(.destructive)
                        .controlSize(.small)
                    }
                }
                Spacer()
            }
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 10)
        .background(.bar)
    }

    private func summaryCards(_ acc: AccountOverview) -> some View {
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 155), spacing: 10)], spacing: 10) {
            MetricCard(
                title: "账户净资产",
                value: Formatters.yuan(cents: acc.navCents),
                subtitle: acc.lastMarkDay.map { "估值日 \($0)" } ?? "暂无日终估值"
            )
            MetricCard(
                title: "可用现金",
                value: Formatters.yuan(cents: acc.availableCents),
                subtitle: "现金余额 \(Formatters.yuan(cents: acc.cashCents))"
            )
            MetricCard(
                title: "冻结资金",
                value: Formatters.yuan(cents: acc.frozenCents),
                subtitle: "挂单 \(acc.openOrdersCount) 笔"
            )
            MetricCard(
                title: "持仓市值 / 应收",
                value: Formatters.yuan(cents: acc.holdingsCents),
                subtitle: "应收分红 \(Formatters.yuan(cents: acc.receivableCents))"
            )
            MetricCard(
                title: "累计收益率",
                value: Formatters.percent(acc.cumulativeReturn),
                subtitle: "当日 \(Formatters.percent(acc.dailyReturn))",
                valueColor: Formatters.pnlColor(acc.cumulativeReturn)
            )
            MetricCard(
                title: "最大回撤",
                value: Formatters.percent(acc.maxDrawdown, signed: false),
                subtitle: "初始本金 \(Formatters.yuan(cents: acc.initialCashCents))"
            )
        }
    }

    private var tabBar: some View {
        GlassContainer(spacing: 10) {
            HStack {
                GlassSegmentedControl(title: "分区", selection: $activeTab, options: PaperTab.allCases, label: { $0.rawValue })
                    .frame(maxWidth: 420)
                    .liquidGlassID("paper-tabs", in: tabNS)

                Spacer()

                if activeTab == .orders {
                    GlassSelect(
                        title: "委托状态",
                        selection: $orderFilter,
                        options: ["all", "open", "filled", "cancelled", "rejected", "expired"],
                        label: { key in
                            switch key {
                            case "open": "进行中"
                            case "filled": "已成交"
                            case "cancelled": "已撤单"
                            case "rejected": "已拒绝"
                            case "expired": "已到期"
                            default: "全部状态"
                            }
                        },
                        symbol: "line.3.horizontal.decrease.circle",
                        minWidth: 105
                    )
                    .liquidGlassID("order-filter", in: tabNS)
                    .liquidGlassTransition(.matchedGeometry)
                }
            }
            .animation(GlassTokens.animation(GlassTokens.morphSpring, reduceMotion: reduceMotion), value: activeTab)
        }
    }

    @ViewBuilder
    private func tabContent(_ paper: PaperAccountResponse) -> some View {
        Group {
            switch activeTab {
            case .orders:
                ordersView(paper.orders)
            case .positions:
                positionsView(paper.positions)
            case .fills:
                fillsView(paper.fills)
            case .signals:
                signalsAndCashflowsView(paper)
            }
        }
        .transition(reduceMotion ? .identity : .opacity)
        .animation(GlassTokens.animation(GlassTokens.smoothSpring, reduceMotion: reduceMotion), value: activeTab)
    }

    @ViewBuilder
    private func ordersView(_ allOrders: [PaperOrderRow]) -> some View {
        if filteredOrders.isEmpty {
            Text(allOrders.isEmpty ? "该账户暂无委托记录。" : "当前筛选条件下无委托记录。")
                .font(.callout)
                .foregroundStyle(.secondary)
                .padding(16)
        } else {
            Table(filteredOrders, selection: $store.selectedOrderId) {
                TableColumn("日期") { order in
                    Text(order.day).monospacedDigit()
                }
                .width(min: 80, ideal: 88)
                TableColumn("证券") { order in
                    Text(order.security)
                }
                .width(min: 76, ideal: 84)
                TableColumn("方向") { order in
                    StatusBadge(Formatters.stateLabel(order.side), tone: order.side == "buy" ? .blue : .orange)
                }
                .width(54)
                TableColumn("限价") { order in
                    Text(order.limitPrice).monospacedDigit()
                }
                .width(64)
                TableColumn("委托 / 剩余") { order in
                    Text("\(order.qty) / \(order.remaining)").monospacedDigit()
                }
                .width(96)
                TableColumn("冻结资金") { order in
                    Text(Formatters.yuan(cents: order.frozenCents)).monospacedDigit()
                }
                .width(88)
                TableColumn("状态") { order in
                    if order.pendingCancel {
                        StatusBadge("撤单提交中", tone: .orange, symbol: "clock")
                    } else {
                        StatusBadge(state: order.state)
                    }
                }
                .width(90)
                TableColumn("操作") { order in
                    if (order.state == "pending" || order.state == "partial") && !order.pendingCancel {
                        Button("撤销余单") {
                            store.selectedOrderId = order.id
                            cancelCandidate = order
                        }
                        .liquidGlassButton(.regular, tint: .red)
                        .controlSize(.small)
                    } else {
                        Text("—").foregroundStyle(.secondary)
                    }
                }
                .width(86)
            }
            .frame(minHeight: 300, maxHeight: 460)
        }
    }

    @ViewBuilder
    private func positionsView(_ positions: [PaperPositionRow]) -> some View {
        if positions.isEmpty {
            Text("该账户当前空仓，无持仓批次。")
                .font(.callout)
                .foregroundStyle(.secondary)
                .padding(16)
        } else {
            Table(positions) {
                TableColumn("证券") { pos in
                    Text(Formatters.securityName(pos.security))
                }
                .width(min: 160, ideal: 190)
                TableColumn("建仓日") { pos in
                    Text(pos.acquiredDay).monospacedDigit()
                }
                .width(96)
                TableColumn("持有份额") { pos in
                    Text(Formatters.shares(pos.qty)).monospacedDigit()
                }
                .width(90)
                TableColumn("卖单冻结") { pos in
                    Text(Formatters.shares(pos.frozenQty)).monospacedDigit()
                }
                .width(90)
                TableColumn("今日可卖") { pos in
                    Text(pos.sellableQty.map { Formatters.shares($0) } ?? "未配置规则")
                        .monospacedDigit()
                        .foregroundStyle(pos.sellableQty == nil ? .orange : .primary)
                }
                .width(96)
                TableColumn("成本（元）") { pos in
                    Text(Formatters.yuan(cents: pos.costCents)).monospacedDigit()
                }
                .width(105)
                TableColumn("规则说明") { pos in
                    Text(pos.sellableNote)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                .width(min: 150, ideal: 200)
            }
            .frame(minHeight: 240, maxHeight: 420)
        }
    }

    @ViewBuilder
    private func fillsView(_ fills: [PaperFillRow]) -> some View {
        if fills.isEmpty {
            Text("该账户暂无成交记录。")
                .font(.callout)
                .foregroundStyle(.secondary)
                .padding(16)
        } else {
            Table(fills) {
                TableColumn("成交处理时间") { fill in
                    Text(fill.processed).monospacedDigit()
                }
                .width(155)
                TableColumn("证券") { fill in
                    Text(fill.security)
                }
                .width(88)
                TableColumn("方向") { fill in
                    StatusBadge(Formatters.stateLabel(fill.side), tone: fill.side == "buy" ? .blue : .orange)
                }
                .width(56)
                TableColumn("份额") { fill in
                    Text(Formatters.shares(fill.qty)).monospacedDigit()
                }
                .width(84)
                TableColumn("成交价") { fill in
                    Text(fill.price).monospacedDigit()
                }
                .width(74)
                TableColumn("成交金额") { fill in
                    Text(Formatters.yuan(cents: fill.grossCents)).monospacedDigit()
                }
                .width(100)
                TableColumn("费用") { fill in
                    Text(Formatters.yuan(cents: fill.feeCents)).monospacedDigit()
                }
                .width(76)
                TableColumn("行情修订") { fill in
                    Text(fill.revision).foregroundStyle(.secondary)
                }
                .width(100)
            }
            .frame(minHeight: 260, maxHeight: 420)
        }
    }

    private func signalsAndCashflowsView(_ paper: PaperAccountResponse) -> some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("策略信号记录")
                .font(.headline)
            if paper.signals.isEmpty {
                Text("暂无信号记录。").font(.callout).foregroundStyle(.secondary)
            } else {
                Table(paper.signals) {
                    TableColumn("日期") { s in Text(s.day).monospacedDigit() }.width(96)
                    TableColumn("触发原因") { s in Text(s.reason ?? "—") }.width(min: 180, ideal: 240)
                    TableColumn("目标权重 / 预算") { s in
                        if let budget = s.budgetCents {
                            Text("预算 \(Formatters.yuan(cents: budget))").monospacedDigit()
                        } else {
                            Text(s.weights.sorted(by: { $0.key < $1.key }).map { "\($0.key): \($0.value)" }.joined(separator: "，"))
                                .monospacedDigit()
                        }
                    }
                    .width(min: 180, ideal: 240)
                    TableColumn("策略版本") { s in Text(s.version).foregroundStyle(.secondary) }.width(110)
                }
                .frame(height: 190)
            }

            Text("资金流水")
                .font(.headline)
            if paper.cashflows.isEmpty {
                Text("暂无资金流水。").font(.callout).foregroundStyle(.secondary)
            } else {
                Table(paper.cashflows) {
                    TableColumn("流水事件") { cf in Text(cf.event) }.width(min: 180, ideal: 240)
                    TableColumn("发生金额") { cf in
                        Text(Formatters.signedYuan(cents: cf.amountCents))
                            .monospacedDigit()
                            .foregroundStyle(Formatters.pnlColor(Double(cf.amountCents)))
                    }
                    .width(140)
                }
                .frame(height: 190)
            }
        }
    }

    @ViewBuilder
    private var orderInspector: some View {
        if let order = selectedOrder {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    HStack {
                        Text("委托溯源")
                            .font(.headline)
                        Spacer()
                        if order.pendingCancel {
                            StatusBadge("撤单提交中", tone: .orange, prominentGlass: true)
                        } else {
                            StatusBadge(state: order.state, prominentGlass: true)
                        }
                    }

                    if (order.state == "pending" || order.state == "partial") && !order.pendingCancel {
                        Button("撤销剩余未成交委托") {
                            cancelCandidate = order
                        }
                        .liquidGlassButton(.destructive)
                        .disabled(isCancelling)
                    }

                    Divider()

                    inspectorField("委托编号", order.id)
                    inspectorField("证券与方向", "\(Formatters.securityName(order.security)) · \(Formatters.stateLabel(order.side))")
                    inspectorField("限价 / 委托 / 剩余", "\(order.limitPrice) · \(order.qty) 份 · 剩余 \(order.remaining) 份")
                    inspectorField("冻结资金 / 累计费用", "\(Formatters.yuan(cents: order.frozenCents)) / \(Formatters.yuan(cents: order.feeCents))")
                    inspectorField("交易窗口", "\(order.windowStart) ~ \(order.windowEnd)")
                    if let reason = order.reason, !reason.isEmpty {
                        inspectorField("关闭/拒绝原因", reason)
                    }

                    Divider()
                    Text("策略与信号溯源")
                        .font(.subheadline.weight(.semibold))
                    inspectorField("关联信号编号", order.signalId)
                    inspectorField("策略版本", order.signalVersion ?? "—")
                    inspectorField("信号触发原因", order.signalReason ?? "—")
                    inspectorField("规则版本", order.rule)
                    if let bps = order.commissionRateBps, let minCents = order.commissionMinCents {
                        inspectorField("佣金费率快照", "\(bps) bps · 最低 \(Formatters.yuan(cents: minCents))")
                    }

                    Divider()
                    Text("逐笔成交明细（\(order.fills.count) 笔）")
                        .font(.subheadline.weight(.semibold))
                    if order.fills.isEmpty {
                        Text("该委托尚无成交记录。")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    } else {
                        ForEach(order.fills) { fill in
                            VStack(alignment: .leading, spacing: 3) {
                                HStack {
                                    Text("\(Formatters.shares(fill.qty)) × \(fill.price)")
                                        .font(.caption.weight(.semibold))
                                        .monospacedDigit()
                                    Spacer()
                                    Text("费 \(Formatters.yuan(cents: fill.feeCents))")
                                        .font(.caption2)
                                        .monospacedDigit()
                                }
                                Text("处理：\(fill.processed)")
                                    .font(.caption2)
                                    .foregroundStyle(.secondary)
                                Text("修订：\(fill.revision)")
                                    .font(.caption2)
                                    .foregroundStyle(.secondary)
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .surfaceCard(cornerRadius: GlassTokens.innerRadius, padding: 10)
                        }
                    }
                }
                .padding(16)
            }
            .liquidScrollEdgeEffect()
        } else {
            EmptyStateView(
                title: "未选中委托",
                systemImage: "doc.plaintext",
                description: "在「委托管理」列表中点击任意委托，即可查看关联信号原因、规则版本、费率快照与逐笔成交明细。"
            )
        }
    }

    private func inspectorField(_ label: String, _ value: String) -> some View {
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

    private func performCancel(_ order: PaperOrderRow) {
        guard let accountId = store.selectedAccountId else { return }
        cancelCandidate = nil
        isCancelling = true
        Task {
            defer { isCancelling = false }
            do {
                let res = try await store.submitCommandAndAwaitResult(
                    CommandSubmitRequest(action: "cancel", account: accountId, strategy: nil, capitalCents: nil, orderId: order.id)
                )
                if res.status == "done" {
                    store.showBanner("委托 \(order.security) 已成功撤销余单并解冻资金/份额", isError: false)
                } else if res.status == "failed" {
                    store.showBanner("撤单失败：\(res.result ?? "未知错误")", isError: true)
                } else {
                    store.showBanner("撤单指令已提交，等待调度处理", isError: false)
                }
            } catch {
                store.showBanner("撤单提交失败：\(error.localizedDescription)", isError: true)
            }
        }
    }
}
