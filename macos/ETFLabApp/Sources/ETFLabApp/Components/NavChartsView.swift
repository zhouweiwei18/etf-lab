import Charts
import SwiftUI

struct NavChartsView: View {
    let navSeries: [StudyNavPoint]
    let initialCapitalCents: Int
    let trades: [StudyTradeRow]

    @State private var displayAsReturn = false
    @State private var showTradeMarkers = false
    @State private var hoveredIndex: Int?

    private struct SeriesSegmentPoint: Identifiable {
        let id: String
        let seriesName: String
        let segmentIndex: Int
        let index: Int
        let day: String
        let value: Double
    }

    private struct MissingPoint: Identifiable {
        let index: Int
        let day: String
        let id: String
    }

    private var tradeDays: Set<String> {
        Set(trades.filter { $0.account == "strategy" }.map(\.day))
    }

    private var hoveredPoint: StudyNavPoint? {
        guard let hoveredIndex, navSeries.indices.contains(hoveredIndex) else { return nil }
        return navSeries[hoveredIndex]
    }

    private func formatValue(_ cents: Int?) -> Double? {
        guard let cents else { return nil }
        if displayAsReturn {
            guard initialCapitalCents > 0 else { return nil }
            return (Double(cents) / Double(initialCapitalCents) - 1.0) * 100.0
        }
        return Double(cents) / 100.0
    }

    private func buildPoints(for keyPath: KeyPath<StudyNavPoint, Int?>, name: String) -> [SeriesSegmentPoint] {
        var result: [SeriesSegmentPoint] = []
        var segment = 0
        var inSegment = false
        for (idx, item) in navSeries.enumerated() {
            if let val = formatValue(item[keyPath: keyPath]) {
                if !inSegment {
                    segment += 1
                    inSegment = true
                }
                result.append(SeriesSegmentPoint(
                    id: "\(name)-\(segment)-\(item.day)",
                    seriesName: name,
                    segmentIndex: segment,
                    index: idx,
                    day: item.day,
                    value: val
                ))
            } else {
                inSegment = false
            }
        }
        return result
    }

    private var strategyPoints: [SeriesSegmentPoint] {
        buildPoints(for: \.strategyNavCents, name: "策略")
    }

    private var benchmarkPoints: [SeriesSegmentPoint] {
        buildPoints(for: \.benchmarkNavCents, name: "基准")
    }

    private var missingDays: [MissingPoint] {
        navSeries.enumerated().compactMap { idx, pt in
            (pt.strategyFinal && pt.benchmarkFinal) ? nil : MissingPoint(index: idx, day: pt.day, id: pt.day)
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("净值与回撤走势")
                        .font(.headline)
                    Text("缺失正式估值的交易日将断开连线并标灰提醒")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                HStack(spacing: 8) {
                    GlassChipToggle(title: "买卖日标记", systemImage: "mappin.and.ellipse", isOn: $showTradeMarkers)
                    GlassSegmentedControl(title: "视图模式", selection: $displayAsReturn, options: [false, true], label: { $0 ? "累计收益率（%）" : "净值（元）" })
                        .frame(width: 230)
                }
            }

            if let hovered = hoveredPoint {
                HStack(spacing: 16) {
                    Text("日期：\(hovered.day)")
                        .font(.caption.weight(.semibold))
                        .monospacedDigit()
                    Text("策略：\(hovered.strategyFinal ? Formatters.yuan(cents: hovered.strategyNavCents) : "缺正式估值")")
                        .font(.caption)
                        .monospacedDigit()
                        .foregroundStyle(Color(nsColor: .systemTeal))
                    Text("基准：\(hovered.benchmarkFinal ? Formatters.yuan(cents: hovered.benchmarkNavCents) : "缺正式估值")")
                        .font(.caption)
                        .monospacedDigit()
                        .foregroundStyle(.orange)
                    if let s = hovered.strategyNavCents, let b = hovered.benchmarkNavCents, initialCapitalCents > 0 {
                        let excess = Double(s - b) / Double(initialCapitalCents)
                        Text("超额：\(Formatters.percent(excess))")
                            .font(.caption.weight(.medium))
                            .monospacedDigit()
                            .foregroundStyle(Formatters.pnlColor(excess))
                    }
                    if let dd = hovered.strategyDrawdown {
                        Text("策略回撤：\(Formatters.percent(dd))")
                            .font(.caption)
                            .monospacedDigit()
                            .foregroundStyle(.secondary)
                    }
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 7)
                .liquidGlass(in: RoundedRectangle(cornerRadius: GlassTokens.innerRadius, style: .continuous))
            }

            if navSeries.isEmpty {
                EmptyStateView(
                    title: "暂无净值序列",
                    systemImage: "chart.line.uptrend.xyaxis",
                    description: "此回测尚未产生可供绘图的日终估值记录。"
                )
                .frame(height: 240)
            } else {
                // 主净值图
                let tickIndices = ChartAxisHelper.tickIndices(count: navSeries.count, maxTicks: 6)
                Chart {
                    ForEach(missingDays) { gap in
                        RuleMark(x: .value("缺失日", gap.index))
                            .foregroundStyle(Color.gray.opacity(0.22))
                            .lineStyle(StrokeStyle(lineWidth: 6))
                    }
                    ForEach(strategyPoints) { pt in
                        LineMark(
                            x: .value("序号", pt.index),
                            y: .value("数值", pt.value),
                            series: .value("系列", "策略-\(pt.segmentIndex)")
                        )
                        .foregroundStyle(Color(nsColor: .systemTeal))
                        .lineStyle(StrokeStyle(lineWidth: 2.2))

                        if showTradeMarkers && tradeDays.contains(pt.day) {
                            PointMark(
                                x: .value("序号", pt.index),
                                y: .value("数值", pt.value)
                            )
                            .foregroundStyle(Color(nsColor: .systemBlue))
                            .symbolSize(45)
                        }
                    }
                    ForEach(benchmarkPoints) { pt in
                        LineMark(
                            x: .value("序号", pt.index),
                            y: .value("数值", pt.value),
                            series: .value("系列", "基准-\(pt.segmentIndex)")
                        )
                        .foregroundStyle(.orange)
                        .lineStyle(StrokeStyle(lineWidth: 1.8, dash: [5, 3]))
                    }
                    if let hoveredIndex {
                        RuleMark(x: .value("当前", hoveredIndex))
                            .foregroundStyle(Color.primary.opacity(0.35))
                            .lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 3]))
                    }
                }
                .chartXScale(domain: 0...max(navSeries.count - 1, 1))
                .chartXAxis {
                    AxisMarks(values: tickIndices) { value in
                        AxisGridLine()
                        AxisTick()
                        AxisValueLabel(
                            anchor: ChartAxisHelper.labelAnchor(index: value.as(Int.self), count: navSeries.count),
                            collisionResolution: .greedy
                        ) {
                            if let idx = value.as(Int.self), navSeries.indices.contains(idx) {
                                Text(navSeries[idx].day)
                                    .font(.caption2)
                                    .monospacedDigit()
                            }
                        }
                    }
                }
                .chartYAxis {
                    AxisMarks(position: .leading) { value in
                        AxisGridLine()
                        AxisValueLabel {
                            if let num = value.as(Double.self) {
                                Text(displayAsReturn ? String(format: "%.1f%%", num) : String(format: "%.0f", num))
                                    .font(.caption2)
                                    .monospacedDigit()
                            }
                        }
                    }
                }
                .chartYScale(domain: .automatic(includesZero: false))
                .chartOverlay { proxy in
                    GeometryReader { geo in
                        Rectangle()
                            .fill(.clear)
                            .contentShape(Rectangle())
                            .onContinuousHover { phase in
                                switch phase {
                                case .active(let location):
                                    if let plotFrame = proxy.plotFrame {
                                        let origin = geo[plotFrame].origin
                                        let xPos = location.x - origin.x
                                        hoveredIndex = ChartAxisHelper.nearestIndex(atX: xPos, proxy: proxy, count: navSeries.count)
                                    }
                                case .ended:
                                    hoveredIndex = nil
                                }
                            }
                    }
                }
                .frame(height: 230)

                // 水下回撤子图
                Text("动态回撤（Underwater）")
                    .font(.caption.weight(.medium))
                    .foregroundStyle(.secondary)
                Chart {
                    ForEach(Array(navSeries.enumerated()), id: \.offset) { idx, pt in
                        if let dd = pt.strategyDrawdown {
                            AreaMark(
                                x: .value("序号", idx),
                                y: .value("回撤", dd * 100.0)
                            )
                            .foregroundStyle(Color(nsColor: .systemRed).opacity(0.18))
                            LineMark(
                                x: .value("序号", idx),
                                y: .value("回撤", dd * 100.0)
                            )
                            .foregroundStyle(Color(nsColor: .systemRed).opacity(0.85))
                            .lineStyle(StrokeStyle(lineWidth: 1.5))
                        }
                    }
                    if let hoveredIndex {
                        RuleMark(x: .value("当前", hoveredIndex))
                            .foregroundStyle(Color.primary.opacity(0.35))
                            .lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 3]))
                    }
                }
                .chartXScale(domain: 0...max(navSeries.count - 1, 1))
                .chartXAxis {
                    AxisMarks(values: tickIndices) { value in
                        AxisGridLine()
                        AxisTick()
                        AxisValueLabel(
                            anchor: ChartAxisHelper.labelAnchor(index: value.as(Int.self), count: navSeries.count),
                            collisionResolution: .greedy
                        ) {
                            if let idx = value.as(Int.self), navSeries.indices.contains(idx) {
                                Text(navSeries[idx].day)
                                    .font(.caption2)
                                    .monospacedDigit()
                            }
                        }
                    }
                }
                .chartYAxis {
                    AxisMarks(position: .leading) { value in
                        AxisGridLine()
                        AxisValueLabel {
                            if let num = value.as(Double.self) {
                                Text(String(format: "%.1f%%", num))
                                    .font(.caption2)
                                    .monospacedDigit()
                            }
                        }
                    }
                }
                .frame(height: 110)

                HStack(spacing: 16) {
                    Label("策略净值", systemImage: "line.diagonal")
                        .foregroundStyle(Color(nsColor: .systemTeal))
                    Label("买入持有基准 (SH.510300)", systemImage: "line.diagonal")
                        .foregroundStyle(.orange)
                    if !missingDays.isEmpty {
                        Label("含 \(missingDays.count) 个缺失估值日", systemImage: "exclamationmark.circle")
                            .foregroundStyle(.secondary)
                    }
                }
                .font(.caption)
            }
        }
        .surfaceCard(cornerRadius: GlassTokens.cardRadius, padding: 14)
    }
}
