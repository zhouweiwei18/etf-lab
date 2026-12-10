import Charts
import SwiftUI

struct StudyCompareView: View {
    @Bindable var store: AppStore
    @Environment(\.dismiss) private var dismiss

    @State private var comparison: StudyCompareResponse?
    @State private var isLoading = false
    @State private var errorMessage: String?

    private let palette: [Color] = [
        Color(nsColor: .systemTeal),
        .orange,
        Color(nsColor: .systemBlue),
        Color(nsColor: .systemPurple),
    ]

    private struct MultiSeriesPoint: Identifiable {
        let id: String
        let label: String
        let colorIndex: Int
        let index: Int
        let day: String
        let pctReturn: Double
    }

    private var chartPoints: [MultiSeriesPoint] {
        guard let comparison else { return [] }
        var points: [MultiSeriesPoint] = []
        for (idx, item) in comparison.items.enumerated() {
            let key = String(item.id)
            let label = "#\(item.id) \(Formatters.strategyName(item.strategy))"
            for (dayIdx, row) in comparison.series.enumerated() {
                if let val = row.returns[key] ?? nil {
                    points.append(MultiSeriesPoint(
                        id: "\(key)-\(row.day)",
                        label: label,
                        colorIndex: idx % palette.count,
                        index: dayIdx,
                        day: row.day,
                        pctReturn: val * 100.0
                    ))
                }
            }
        }
        return points
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("同区间策略横向对比")
                        .font(.title3.weight(.semibold))
                    if let comparison {
                        Text("\(Formatters.modeName(comparison.mode)) · \(comparison.first) 至 \(comparison.last) · 共 \(comparison.items.count) 项任务")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
                Spacer()
                Button("关闭") { dismiss() }
                    .liquidGlassButton(.regular)
                    .keyboardShortcut(.cancelAction)
            }
            .padding(18)

            Divider()

            if isLoading {
                ProgressView("正在校验区间一致性并加载对比曲线…")
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if let errorMessage {
                EmptyStateView(
                    title: "无法对比所选研究任务",
                    systemImage: "exclamationmark.triangle.fill",
                    description: errorMessage
                )
            } else if let comparison {
                ScrollView {
                    VStack(alignment: .leading, spacing: 18) {
                        let tickIndices = ChartAxisHelper.tickIndices(count: comparison.series.count, maxTicks: 5)
                        Chart(chartPoints) { pt in
                            LineMark(
                                x: .value("序号", pt.index),
                                y: .value("收益率", pt.pctReturn),
                                series: .value("任务", pt.label)
                            )
                            .foregroundStyle(palette[pt.colorIndex])
                            .lineStyle(StrokeStyle(lineWidth: 2))
                        }
                        .chartXScale(domain: 0...max(comparison.series.count - 1, 1))
                        .chartXAxis {
                            AxisMarks(values: tickIndices) { val in
                                AxisGridLine()
                                AxisTick()
                                AxisValueLabel(
                                    anchor: ChartAxisHelper.labelAnchor(index: val.as(Int.self), count: comparison.series.count),
                                    collisionResolution: .greedy
                                ) {
                                    if let idx = val.as(Int.self), comparison.series.indices.contains(idx) {
                                        Text(comparison.series[idx].day)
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
                                    if let num = val.as(Double.self) {
                                        Text(String(format: "%.1f%%", num))
                                            .font(.caption2)
                                            .monospacedDigit()
                                    }
                                }
                            }
                        }
                        .frame(height: 250)
                        .surfaceCard(cornerRadius: GlassTokens.cardRadius, padding: 14)

                        HStack(spacing: 14) {
                            ForEach(Array(comparison.items.enumerated()), id: \.element.id) { idx, item in
                                HStack(spacing: 6) {
                                    Circle()
                                        .fill(palette[idx % palette.count])
                                        .frame(width: 8, height: 8)
                                    Text("#\(item.id) \(Formatters.strategyName(item.strategy))")
                                        .font(.caption)
                                }
                            }
                        }

                        Table(comparison.items) {
                            TableColumn("#") { item in Text("\(item.id)").monospacedDigit() }.width(36)
                            TableColumn("策略") { item in Text(Formatters.strategyName(item.strategy)) }.width(95)
                            TableColumn("累计收益") { item in
                                Text(Formatters.percent(item.cumulativeReturn))
                                    .monospacedDigit()
                                    .foregroundStyle(Formatters.pnlColor(item.cumulativeReturn))
                            }.width(82)
                            TableColumn("超额收益") { item in
                                Text(Formatters.percent(item.excessReturn))
                                    .monospacedDigit()
                                    .foregroundStyle(Formatters.pnlColor(item.excessReturn))
                            }.width(82)
                            TableColumn("最大回撤") { item in
                                Text(Formatters.percent(item.maximumDrawdown, signed: false)).monospacedDigit()
                            }.width(78)
                            TableColumn("夏普") { item in Text(Formatters.ratio(item.sharpe)).monospacedDigit() }.width(56)
                            TableColumn("胜率") { item in
                                Text(Formatters.percent(item.winRate, signed: false)).monospacedDigit()
                            }.width(64)
                            TableColumn("初始本金") { item in
                                Text(Formatters.yuan(cents: item.capitalCents)).monospacedDigit()
                            }.width(105)
                            TableColumn("滑点") { item in
                                Text("\(item.slippageBps) bps").monospacedDigit()
                            }.width(64)
                            TableColumn("快照") { item in
                                Text(item.snapshot).font(.caption)
                            }.width(min: 110, ideal: 140)
                        }
                        .frame(height: 210)
                    }
                    .padding(18)
                }
                .liquidScrollEdgeEffect()
            }
        }
        .frame(width: 920, height: 640)
        .task {
            await loadComparison()
        }
    }

    private func loadComparison() async {
        guard let client = store.client else { return }
        isLoading = true
        errorMessage = nil
        defer { isLoading = false }
        do {
            comparison = try await client.compareStudies(jobIds: store.compareJobIds)
        } catch {
            errorMessage = error.localizedDescription
        }
    }
}
