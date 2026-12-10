import Charts
import SwiftUI

struct MarketAIView: View {
    @Bindable var store: AppStore
    @State private var prefs = Preferences.shared
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    @State private var chartMode: ChartMode = .intraday
    @State private var showDeepSeekSettings = false
    @State private var showAddSymbolSheet = false
    @State private var newSymbolInput = ""
    @State private var addSymbolError: String?
    @State private var isAddingSymbol = false

    @State private var hoveredIntradayIndex: Int?
    @State private var hoveredKlineIndex: Int?

    @State private var isAnalyzingDeepSeek = false
    @State private var deepSeekAnalysis: DeepSeekSymbolAnalysis?
    @State private var deepSeekBaseDay: String?
    @State private var deepSeekError: String?
    @State private var showReasoning = false

    private struct DetailTaskID: Equatable {
        let client: ObjectIdentifier?
        let symbol: String?
    }

    enum ChartMode: String, CaseIterable, Identifiable {
        case intraday = "当日分时"
        case daily = "日线与均线"
        var id: String { rawValue }
    }

    var body: some View {
        HSplitView {
            watchlistPane
                .frame(minWidth: 265, idealWidth: 295, maxWidth: 340)
            detailPane
                .frame(minWidth: 560)
        }
        .sheet(isPresented: $showAddSymbolSheet) {
            addSymbolSheet
        }
        .sheet(isPresented: $showDeepSeekSettings) {
            VStack(alignment: .leading, spacing: 12) {
                Text("配置 DeepSeek").font(.headline)
                DeepSeekSettingsForm(store: store)
                HStack {
                    Spacer()
                    Button("完成") { showDeepSeekSettings = false }
                        .liquidGlassButton(.prominent)
                }
            }
            .padding(18)
            .frame(width: 540, height: 390)
        }
        .task(id: DetailTaskID(client: store.client.map(ObjectIdentifier.init), symbol: store.selectedMarketSymbol)) {
            deepSeekAnalysis = nil
            deepSeekError = nil
            deepSeekBaseDay = nil
            hoveredIntradayIndex = nil
            hoveredKlineIndex = nil
            if let symbol = store.selectedMarketSymbol {
                await store.refreshMarketDetail(symbol)
            }
        }
        .task(id: store.client.map(ObjectIdentifier.init)) {
            guard store.client != nil else { return }
            await store.refreshWatchlist()
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(15))
                if Task.isCancelled { break }
                if prefs.marketAutoRefresh && store.selectedSection == .market {
                    await store.refreshCurrentSection()
                }
            }
        }
    }

    private var watchlistPane: some View {
        VStack(spacing: 0) {
            HStack(spacing: 6) {
                Text("自选 ETF")
                    .font(.headline)
                    .lineLimit(1)
                Spacer(minLength: 4)
                GlassContainer(spacing: 6) {
                    HStack(spacing: 6) {
                        Button {
                            showDeepSeekSettings = true
                        } label: {
                            Image(systemName: "key")
                                .font(.caption)
                        }
                        .liquidGlassButton(.regular)
                        .controlSize(.small)
                        .help("配置 DeepSeek API Key")
                        .accessibilityLabel("配置 DeepSeek API Key")

                        GlassChipToggle(title: "自动", isOn: $prefs.marketAutoRefresh)
                            .help("每 15 秒自动刷新行情")

                        Button {
                            newSymbolInput = ""
                            addSymbolError = nil
                            showAddSymbolSheet = true
                        } label: {
                            Image(systemName: "plus")
                                .font(.caption.weight(.semibold))
                        }
                        .liquidGlassButton(.prominent)
                        .controlSize(.small)
                        .help("添加自选 ETF")
                        .accessibilityLabel("添加自选 ETF")
                    }
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 9)
            .background(.bar)

            Divider()

            if let err = store.marketQuoteError {
                HStack(spacing: 6) {
                    Image(systemName: "wifi.exclamationmark")
                        .foregroundStyle(.orange)
                    Text(err)
                        .font(.caption2)
                        .lineLimit(2)
                }
                .padding(8)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Color.orange.opacity(0.12))
            }

            List(selection: $store.selectedMarketSymbol) {
                ForEach(store.watchlist) { item in
                    watchlistRow(item)
                        .tag(item.symbol)
                        .contextMenu {
                            Button("移除自选", role: .destructive) {
                                Task {
                                    guard let client = store.client else {
                                        store.showRequestError(APIClientError.notConnected)
                                        return
                                    }
                                    do {
                                        try await client.removeWatchlistSymbol(item.symbol)
                                        await store.refreshWatchlist()
                                    } catch {
                                        store.showRequestError(error)
                                    }
                                }
                            }
                        }
                }
            }
            .listStyle(.inset)
        }
    }

    private func watchlistRow(_ item: WatchlistItem) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(item.name)
                    .font(.callout.weight(.semibold))
                    .lineLimit(1)
                Spacer()
                if let q = item.quote {
                    Text(String(format: "%.3f", q.price))
                        .font(.callout.weight(.semibold))
                        .monospacedDigit()
                        .foregroundStyle(Formatters.pnlColor(q.change))
                } else {
                    Text("—").foregroundStyle(.secondary)
                }
            }
            HStack {
                Text(item.symbol)
                    .font(.caption2.monospacedDigit())
                    .foregroundStyle(.secondary)
                if let lq = item.latestQuant, let prob = lq.upProbability {
                    StatusBadge(
                        "\(directionLabel(lq.direction)) \(Int(round(prob * 100)))%",
                        tone: directionTone(lq.direction)
                    )
                }
                Spacer()
                if let q = item.quote {
                    let sign = q.changePct > 0 ? "+" : ""
                    Text(String(format: "%@%.2f%%", sign, q.changePct))
                        .font(.caption.weight(.medium))
                        .monospacedDigit()
                        .foregroundStyle(Formatters.pnlColor(q.changePct))
                }
            }
        }
        .padding(.vertical, 3)
    }

    @ViewBuilder
    private var detailPane: some View {
        if store.client == nil {
            EmptyStateView(
                title: "本地引擎尚未就绪", systemImage: "bolt.slash",
                description: "可在工具栏的引擎状态菜单中启动引擎。"
            )
        } else if store.selectedMarketSymbol == nil {
            EmptyStateView(
                title: "请添加或选择自选 ETF", systemImage: "chart.line.uptrend.xyaxis",
                description: "点击自选列表中的加号添加标的。"
            )
        } else if let detail = store.marketDetail, detail.symbol == store.selectedMarketSymbol {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let error = store.marketDetailError {
                        Label(error, systemImage: "exclamationmark.triangle")
                            .foregroundStyle(.orange)
                    }
                    quoteHeaderCard(detail)
                    chartCard(detail)
                    quantForecastCard(detail)
                    deepSeekCard(detail)
                    forecastHistoryCard(detail)
                }
                .padding(18)
            }
            .liquidScrollEdgeEffect()
        } else if let error = store.marketDetailError {
            EmptyStateView(
                title: "行情加载失败", systemImage: "exclamationmark.triangle",
                description: error, actionTitle: "重试",
                action: { Task { await store.refreshCurrentSection() } }
            )
        } else {
            ProgressView("正在加载实时行情与定量 AI 预测…")
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    private func quoteHeaderCard(_ detail: MarketDetailResponse) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 8) {
                        Text(detail.quote?.name ?? detail.symbol)
                            .font(.title2.weight(.semibold))
                        Text(detail.symbol)
                            .font(.caption.monospaced())
                            .padding(.horizontal, 8)
                            .padding(.vertical, 2)
                            .background(Color.primary.opacity(0.06), in: Capsule())
                        StatusBadge("公开免费行情 · 仅个人研究", tone: .blue, prominentGlass: true)
                    }
                    if let q = detail.quote {
                        Text("更新时间：\(q.quoteTime)")
                            .font(.caption)
                            .monospacedDigit()
                            .foregroundStyle(.secondary)
                    }
                }
                Spacer()
                if let q = detail.quote {
                    VStack(alignment: .trailing, spacing: 2) {
                        Text(String(format: "%.3f", q.price))
                            .font(.system(size: 28, weight: .bold))
                            .monospacedDigit()
                            .foregroundStyle(Formatters.pnlColor(q.change))
                        let sign = q.change > 0 ? "+" : ""
                        Text(String(format: "%@%.3f (%@%.2f%%)", sign, q.change, sign, q.changePct))
                            .font(.callout.weight(.semibold))
                            .monospacedDigit()
                            .foregroundStyle(Formatters.pnlColor(q.change))
                    }
                }
            }

            if let q = detail.quote {
                Divider()
                HStack(spacing: 22) {
                    quoteStat("今开", String(format: "%.3f", q.open))
                    quoteStat("昨收", String(format: "%.3f", q.prevClose))
                    quoteStat("最高", String(format: "%.3f", q.high))
                    quoteStat("最低", String(format: "%.3f", q.low))
                    quoteStat("成交额", String(format: "%.1f 万元", q.amountWan))
                    if let up = q.upperLimit, let lo = q.lowerLimit {
                        quoteStat("涨跌停", String(format: "%.3f / %.3f", up, lo))
                    }
                    Spacer()
                    Button(store.isSyncingSnapshot ? "正在同步快照…" : "一键同步回测快照") {
                        Task { await store.syncPublicSnapshotNow() }
                    }
                    .liquidGlassButton(.prominent)
                    .controlSize(.small)
                    .disabled(store.isSyncingSnapshot)
                }
            }
        }
        .surfaceCard(cornerRadius: GlassTokens.cardRadius, padding: 14)
    }

    private func quoteStat(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label).font(.caption2).foregroundStyle(.secondary)
            Text(value).font(.caption.weight(.medium)).monospacedDigit()
        }
    }

    private func chartCard(_ detail: MarketDetailResponse) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text(chartMode == .intraday ? "当日分时走势 (\(detail.intraday.date))" : "近一年日线与均线（前复权）")
                    .font(.headline)
                Spacer()
                GlassSegmentedControl(title: "图表模式", selection: $chartMode, options: ChartMode.allCases, label: { $0.rawValue })
                    .frame(width: 220)
            }

            Group {
                if chartMode == .intraday {
                    intradayChart(detail)
                        .transition(reduceMotion ? .identity : .opacity)
                } else {
                    dailyKlineChart(detail)
                        .transition(reduceMotion ? .identity : .opacity)
                }
            }
            .animation(GlassTokens.animation(GlassTokens.smoothSpring, reduceMotion: reduceMotion), value: chartMode)
        }
        .surfaceCard(cornerRadius: GlassTokens.cardRadius, padding: 14)
    }

    @ViewBuilder
    private func intradayChart(_ detail: MarketDetailResponse) -> some View {
        let points = detail.intraday.points
        if points.isEmpty {
            Text((detail.errors["intraday"] ?? nil) ?? "暂无当日分时数据（非交易时段或等待开盘）。")
                .font(.callout)
                .foregroundStyle(.secondary)
                .frame(height: 180)
        } else {
            let hovered = hoveredIntradayIndex.flatMap { idx in points.indices.contains(idx) ? points[idx] : nil }
            if let hovered {
                HStack(spacing: 16) {
                    Text("时刻 \(hovered.time)").font(.caption.weight(.semibold))
                    Text(String(format: "价格 %.3f", hovered.price)).font(.caption)
                    Text("分钟成交 \(hovered.volumeLots) 手").font(.caption).foregroundStyle(.secondary)
                }
                .monospacedDigit()
                .padding(.horizontal, 10)
                .padding(.vertical, 5)
                .liquidGlass(in: RoundedRectangle(cornerRadius: GlassTokens.smallRadius, style: .continuous))
            }

            let tickIndices = ChartAxisHelper.tickIndices(count: points.count, maxTicks: 5)
            Chart {
                if let prev = detail.quote?.prevClose {
                    RuleMark(y: .value("昨收", prev))
                        .foregroundStyle(Color.gray.opacity(0.6))
                        .lineStyle(StrokeStyle(lineWidth: 1, dash: [4, 4]))
                }
                ForEach(Array(points.enumerated()), id: \.offset) { idx, pt in
                    LineMark(
                        x: .value("时刻", idx),
                        y: .value("价格", pt.price)
                    )
                    .foregroundStyle(Color(nsColor: .systemBlue))
                    .lineStyle(StrokeStyle(lineWidth: 1.8))
                }
                if let hoveredIntradayIndex {
                    RuleMark(x: .value("当前", hoveredIntradayIndex))
                        .foregroundStyle(Color.primary.opacity(0.3))
                }
            }
            .chartXScale(domain: 0...max(points.count - 1, 1))
            .chartYScale(domain: .automatic(includesZero: false))
            .chartXAxis {
                AxisMarks(values: tickIndices) { val in
                    AxisGridLine()
                    AxisTick()
                    AxisValueLabel(
                        anchor: ChartAxisHelper.labelAnchor(index: val.as(Int.self), count: points.count),
                        collisionResolution: .greedy
                    ) {
                        if let idx = val.as(Int.self), points.indices.contains(idx) {
                            Text(points[idx].time)
                                .font(.caption2)
                                .monospacedDigit()
                        }
                    }
                }
            }
            .chartYAxis {
                AxisMarks(position: .leading) { val in
                    AxisGridLine()
                    AxisValueLabel {
                        if let p = val.as(Double.self) {
                            Text(String(format: "%.3f", p)).font(.caption2).monospacedDigit()
                        }
                    }
                }
            }
            .chartOverlay { proxy in
                GeometryReader { geo in
                    Rectangle().fill(.clear).contentShape(Rectangle())
                        .onContinuousHover { phase in
                            switch phase {
                            case .active(let loc):
                                if let frame = proxy.plotFrame {
                                    let x = loc.x - geo[frame].origin.x
                                    hoveredIntradayIndex = ChartAxisHelper.nearestIndex(atX: x, proxy: proxy, count: points.count)
                                }
                            case .ended:
                                hoveredIntradayIndex = nil
                            }
                        }
                }
            }
            .frame(height: 220)
        }
    }

    @ViewBuilder
    private func dailyKlineChart(_ detail: MarketDetailResponse) -> some View {
        let rows = detail.klines
        if rows.isEmpty {
            Text((detail.errors["klines"] ?? nil) ?? "暂无历史日线数据。")
                .font(.callout)
                .foregroundStyle(.secondary)
                .frame(height: 180)
        } else {
            let hovered = hoveredKlineIndex.flatMap { idx in rows.indices.contains(idx) ? rows[idx] : nil }
            if let hovered {
                HStack(spacing: 14) {
                    Text(hovered.day).font(.caption.weight(.semibold))
                    Text(String(format: "收盘 %.3f", hovered.adjustedClose)).font(.caption)
                    if let m20 = hovered.ma20 { Text(String(format: "MA20 %.3f", m20)).font(.caption).foregroundStyle(.orange) }
                    if let m60 = hovered.ma60 { Text(String(format: "MA60 %.3f", m60)).font(.caption).foregroundStyle(.purple) }
                    if let m120 = hovered.ma120 { Text(String(format: "MA120 %.3f", m120)).font(.caption).foregroundStyle(.gray) }
                }
                .monospacedDigit()
                .padding(.horizontal, 10)
                .padding(.vertical, 5)
                .liquidGlass(in: RoundedRectangle(cornerRadius: GlassTokens.smallRadius, style: .continuous))
            }

            let tickIndices = ChartAxisHelper.tickIndices(count: rows.count, maxTicks: 5)
            Chart {
                ForEach(Array(rows.enumerated()), id: \.offset) { idx, row in
                    LineMark(
                        x: .value("日期", idx),
                        y: .value("前复权收盘", row.adjustedClose),
                        series: .value("线", "收盘")
                    )
                    .foregroundStyle(Color(nsColor: .systemTeal))
                    .lineStyle(StrokeStyle(lineWidth: 2))

                    if let m20 = row.ma20 {
                        LineMark(
                            x: .value("日期", idx),
                            y: .value("MA20", m20),
                            series: .value("线", "MA20")
                        )
                        .foregroundStyle(.orange)
                        .lineStyle(StrokeStyle(lineWidth: 1.2))
                    }
                    if let m60 = row.ma60 {
                        LineMark(
                            x: .value("日期", idx),
                            y: .value("MA60", m60),
                            series: .value("线", "MA60")
                        )
                        .foregroundStyle(.purple)
                        .lineStyle(StrokeStyle(lineWidth: 1.2))
                    }
                    if let m120 = row.ma120 {
                        LineMark(
                            x: .value("日期", idx),
                            y: .value("MA120", m120),
                            series: .value("线", "MA120")
                        )
                        .foregroundStyle(.gray)
                        .lineStyle(StrokeStyle(lineWidth: 1.2, dash: [4, 3]))
                    }
                }
                if let hoveredKlineIndex {
                    RuleMark(x: .value("当前", hoveredKlineIndex))
                        .foregroundStyle(Color.primary.opacity(0.3))
                }
            }
            .chartXScale(domain: 0...max(rows.count - 1, 1))
            .chartYScale(domain: .automatic(includesZero: false))
            .chartXAxis {
                AxisMarks(values: tickIndices) { val in
                    AxisGridLine()
                    AxisTick()
                    AxisValueLabel(
                        anchor: ChartAxisHelper.labelAnchor(index: val.as(Int.self), count: rows.count),
                        collisionResolution: .greedy
                    ) {
                        if let idx = val.as(Int.self), rows.indices.contains(idx) {
                            Text(rows[idx].day)
                                .font(.caption2)
                                .monospacedDigit()
                        }
                    }
                }
            }
            .chartYAxis {
                AxisMarks(position: .leading) { val in
                    AxisGridLine()
                    AxisValueLabel {
                        if let p = val.as(Double.self) {
                            Text(String(format: "%.3f", p)).font(.caption2).monospacedDigit()
                        }
                    }
                }
            }
            .chartOverlay { proxy in
                GeometryReader { geo in
                    Rectangle().fill(.clear).contentShape(Rectangle())
                        .onContinuousHover { phase in
                            switch phase {
                            case .active(let loc):
                                if let frame = proxy.plotFrame {
                                    let x = loc.x - geo[frame].origin.x
                                    hoveredKlineIndex = ChartAxisHelper.nearestIndex(atX: x, proxy: proxy, count: rows.count)
                                }
                            case .ended:
                                hoveredKlineIndex = nil
                            }
                        }
                }
            }
            .frame(height: 220)

            HStack(spacing: 14) {
                Label("前复权收盘", systemImage: "line.diagonal").foregroundStyle(Color(nsColor: .systemTeal))
                Label("MA20", systemImage: "line.diagonal").foregroundStyle(.orange)
                Label("MA60", systemImage: "line.diagonal").foregroundStyle(.purple)
                Label("MA120", systemImage: "line.diagonal").foregroundStyle(.gray)
            }
            .font(.caption)
        }
    }

    @ViewBuilder
    private func quantForecastCard(_ detail: MarketDetailResponse) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label("本地定量 AI 预测（未来 5 交易日 · 无未来函数滚动训练）", systemImage: "cpu.fill")
                    .font(.headline)
                Spacer()
                if let qf = detail.quantForecast {
                    StatusBadge(directionLabel(qf.direction), tone: directionTone(qf.direction))
                }
            }

            if let qf = detail.quantForecast {
                Text(qf.summary)
                    .font(.callout)
                    .foregroundStyle(.secondary)

                LazyVGrid(columns: [GridItem(.adaptive(minimum: 150), spacing: 10)], spacing: 10) {
                    MetricCard(
                        title: "5 日上涨概率",
                        value: Formatters.percent(qf.upProbability, signed: false),
                        subtitle: "综合评分 \(qf.compositeScore) / 100",
                        valueColor: directionColor(qf.direction)
                    )
                    MetricCard(
                        title: "预期 5 日收益",
                        value: Formatters.percent(qf.expectedReturn),
                        subtitle: "基于岭回归估值",
                        valueColor: Formatters.pnlColor(qf.expectedReturn)
                    )
                    MetricCard(
                        title: "样本外历史胜率",
                        value: Formatters.percent(qf.oosAccuracy, signed: false),
                        subtitle: "滚动验证 \(qf.oosSamples) 次"
                    )
                    MetricCard(
                        title: "20 日年化波动",
                        value: Formatters.percent(qf.volatility20d, signed: false),
                        subtitle: "风险等级：\(riskLabel(qf.riskLevel))"
                    )
                }

                ProgressView(value: qf.upProbability, total: 1.0)
                    .tint(directionColor(qf.direction))

                Text("量价因子贡献拆解（基准日 \(qf.baseDay)）")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.secondary)

                LazyVGrid(columns: [GridItem(.adaptive(minimum: 185), spacing: 8)], spacing: 8) {
                    ForEach(qf.factors) { factor in
                        HStack {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(factor.name).font(.caption.weight(.medium))
                                Text("当前 \(factor.valueDisplay)")
                                    .font(.caption2.monospacedDigit())
                                    .foregroundStyle(.secondary)
                            }
                            Spacer()
                            StatusBadge(directionLabel(factor.impact), tone: directionTone(factor.impact))
                        }
                        .padding(8)
                        .background(Color.primary.opacity(0.03), in: RoundedRectangle(cornerRadius: 8))
                    }
                }
            } else {
                Text((detail.errors["quant"] ?? nil) ?? "历史样本不足，暂无法生成定量模型预测。")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }
        }
        .surfaceCard(cornerRadius: GlassTokens.cardRadius, padding: 14)
    }

    private func deepSeekCard(_ detail: MarketDetailResponse) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label("DeepSeek 实时深度研判（\(prefs.deepseekModel)）", systemImage: "sparkles")
                    .font(.headline)
                Spacer()
                if prefs.hasDeepSeekKey {
                    Button(isAnalyzingDeepSeek ? "DeepSeek 分析中…" : "立即研判当前标的") {
                        runDeepSeekAnalysis(symbol: detail.symbol)
                    }
                    .liquidGlassButton(.prominent)
                    .controlSize(.small)
                    .disabled(isAnalyzingDeepSeek || detail.quote == nil)
                } else {
                    Button("配置 DeepSeek API Key…") {
                        showDeepSeekSettings = true
                    }
                    .liquidGlassButton(.regular)
                    .controlSize(.small)
                }
            }

            if !prefs.hasDeepSeekKey {
                Text("配置存于本机 macOS Keychain 的 DeepSeek API Key 后，可结合当前实时盘口、均线趋势、定量 AI 概率及模拟持仓生成结构化研判报告。")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }

            if let deepSeekError {
                Text(deepSeekError)
                    .font(.callout)
                    .foregroundStyle(Color(nsColor: .systemRed))
                    .padding(10)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Color.red.opacity(0.1), in: RoundedRectangle(cornerRadius: 8))
            }

            if let analysis = deepSeekAnalysis {
                VStack(alignment: .leading, spacing: 10) {
                    HStack(spacing: 10) {
                        StatusBadge(directionLabel(analysis.stance), tone: directionTone(analysis.stance))
                        Text("置信度 \(analysis.confidence)%")
                            .font(.caption.weight(.semibold))
                            .monospacedDigit()
                        if let deepSeekBaseDay {
                            Text("基准日 \(deepSeekBaseDay) · 模型 \(analysis.model)")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                    }
                    Text(analysis.headline)
                        .font(.title3.weight(.semibold))

                    VStack(alignment: .leading, spacing: 6) {
                        Text("技术面与均线解读").font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                        Text(analysis.technicalSummary).font(.callout)
                        Text("定量模型交叉印证").font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                        Text(analysis.quantAlignment).font(.callout)
                        Text("纪律观察建议（仅供研究参考）").font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                        Text(analysis.actionSuggestion).font(.callout)
                    }

                    if !analysis.risks.isEmpty {
                        Text("主要风险提示").font(.caption.weight(.semibold)).foregroundStyle(.orange)
                        ForEach(analysis.risks, id: \.self) { risk in
                            Text("• \(risk)").font(.caption)
                        }
                    }

                    if let reasoning = analysis.reasoningSummary, !reasoning.isEmpty {
                        DisclosureGroup("推理过程摘要", isExpanded: $showReasoning) {
                            Text(reasoning)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                                .padding(.top, 4)
                        }
                        .font(.caption)
                        .animation(GlassTokens.animation(GlassTokens.smoothSpring, reduceMotion: reduceMotion), value: showReasoning)
                    }
                }
                .padding(12)
                .background(Color.primary.opacity(0.03), in: RoundedRectangle(cornerRadius: GlassTokens.innerRadius, style: .continuous))
                .transition(reduceMotion ? .identity : .opacity.combined(with: .scale(scale: 0.985)))
            }
        }
        .animation(GlassTokens.animation(GlassTokens.smoothSpring, reduceMotion: reduceMotion), value: deepSeekAnalysis != nil)
        .surfaceCard(cornerRadius: GlassTokens.cardRadius, padding: 14)
    }

    private func forecastHistoryCard(_ detail: MarketDetailResponse) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("AI 预测追踪与命中率复盘")
                    .font(.headline)
                Spacer()
                let st = detail.forecastStats
                Text("累计 \(st.total) 条 · 已到期校验 \(st.evaluated) 条 · 命中率 \(Formatters.percent(st.hitRate, signed: false))")
                    .font(.caption.monospacedDigit())
                    .foregroundStyle(.secondary)
            }

            if detail.forecasts.isEmpty {
                Text("暂无历史预测记录，浏览标的或调用 DeepSeek 研判后将自动记录并在 T+5 到期回填真实收益。")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            } else {
                Table(detail.forecasts) {
                    TableColumn("基准日") { f in Text(f.baseDay).monospacedDigit() }.width(88)
                    TableColumn("来源") { f in
                        Text(f.source == "deepseek" ? "DeepSeek" : "定量模型")
                            .font(.caption)
                    }.width(72)
                    TableColumn("方向") { f in
                        StatusBadge(directionLabel(f.direction), tone: directionTone(f.direction))
                    }.width(68)
                    TableColumn("概率/置信") { f in
                        if let p = f.upProbability {
                            Text(Formatters.percent(p, signed: false)).monospacedDigit()
                        } else if let c = f.confidence {
                            Text("\(c)%").monospacedDigit()
                        } else {
                            Text("—")
                        }
                    }.width(72)
                    TableColumn("到期日") { f in Text(f.targetDay ?? "待到期").monospacedDigit() }.width(88)
                    TableColumn("实际涨跌") { f in
                        Text(f.actualReturn.map { Formatters.percent($0) } ?? "—")
                            .monospacedDigit()
                            .foregroundStyle(Formatters.pnlColor(f.actualReturn))
                    }.width(78)
                    TableColumn("校验") { f in
                        if let hit = f.hit {
                            StatusBadge(hit == 1 ? "命中" : "未中", tone: hit == 1 ? .green : .red)
                        } else {
                            StatusBadge("待校验", tone: .gray)
                        }
                    }.width(72)
                }
                .frame(height: 190)
            }
        }
        .surfaceCard(cornerRadius: GlassTokens.cardRadius, padding: 14)
    }

    private var addSymbolSheet: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("添加自选 ETF")
                .font(.headline)
            Text("输入 6 位场内 ETF 代码（例如 510300、159934、512880 或 SH.510500），将自动验证实时行情名称。")
                .font(.caption)
                .foregroundStyle(.secondary)
            TextField("ETF 代码", text: $newSymbolInput, prompt: Text("例如：512880"))
                .textFieldStyle(.roundedBorder)
            if let addSymbolError {
                Text(addSymbolError)
                    .font(.caption)
                    .foregroundStyle(Color(nsColor: .systemRed))
                    .transition(reduceMotion ? .identity : .opacity)
            }
            GlassContainer(spacing: 8) {
                HStack {
                    Button("取消") { showAddSymbolSheet = false }
                        .liquidGlassButton(.regular)
                        .keyboardShortcut(.cancelAction)
                    Spacer()
                    Button(isAddingSymbol ? "正在查询…" : "添加") {
                        submitAddSymbol()
                    }
                    .liquidGlassButton(.prominent)
                    .keyboardShortcut(.defaultAction)
                    .disabled(isAddingSymbol || newSymbolInput.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
        }
        .animation(GlassTokens.animation(GlassTokens.snappySpring, reduceMotion: reduceMotion), value: addSymbolError)
        .padding(18)
        .frame(width: 390)
    }

    private func submitAddSymbol() {
        guard let client = store.client else {
            addSymbolError = APIClientError.notConnected.localizedDescription
            return
        }
        addSymbolError = nil
        isAddingSymbol = true
        let raw = newSymbolInput
        Task {
            defer { isAddingSymbol = false }
            do {
                try await client.addWatchlistSymbol(raw)
                await store.refreshWatchlist()
                showAddSymbolSheet = false
            } catch {
                addSymbolError = error.localizedDescription
            }
        }
    }

    private func runDeepSeekAnalysis(symbol: String) {
        guard let client = store.client else { return }
        let key = prefs.readDeepSeekKey()
        guard !key.isEmpty else {
            deepSeekError = "无法读取 DeepSeek 密钥，请检查钥匙串或重新配置"
            return
        }
        deepSeekError = nil
        deepSeekAnalysis = nil
        deepSeekBaseDay = nil
        isAnalyzingDeepSeek = true
        Task {
            defer { isAnalyzingDeepSeek = false }
            do {
                let res = try await client.analyzeSymbolWithDeepSeek(
                    symbol: symbol,
                    apiKey: key,
                    baseURL: prefs.deepseekBaseURL,
                    model: prefs.deepseekModel
                )
                guard store.selectedMarketSymbol == symbol, store.client === client else { return }
                deepSeekAnalysis = res.analysis
                deepSeekBaseDay = res.baseDay
                await store.refreshMarketDetail(symbol)
            } catch {
                guard store.selectedMarketSymbol == symbol, store.client === client,
                      !APIClientError.isCancellation(error) else { return }
                deepSeekError = error.localizedDescription
            }
        }
    }

    private func directionLabel(_ d: String) -> String {
        switch d {
        case "bullish": "偏多"
        case "bearish": "偏空"
        default: "中性"
        }
    }

    private func directionTone(_ d: String) -> StatusBadge.Tone {
        switch d {
        case "bullish": .red
        case "bearish": .green
        default: .gray
        }
    }

    private func directionColor(_ d: String) -> Color {
        switch d {
        case "bullish": Formatters.pnlColor(1.0)
        case "bearish": Formatters.pnlColor(-1.0)
        default: .secondary
        }
    }

    private func riskLabel(_ r: String) -> String {
        switch r {
        case "high": "高波动"
        case "medium": "中等"
        default: "低波动"
        }
    }
}
