import AppKit
import SwiftUI

struct ResearchLabView: View {
    @Bindable var store: AppStore

    @State private var searchText = ""
    @State private var filterState = "all"
    @State private var filterMode = "all"
    @State private var selection = Set<Int>()

    private var filteredStudies: [StudySummaryRow] {
        store.studies.filter { item in
            if filterState != "all" && item.state != filterState { return false }
            if filterMode != "all" && item.mode != filterMode { return false }
            if !searchText.isEmpty {
                let q = searchText.lowercased()
                let hit = item.snapshot.lowercased().contains(q)
                    || Formatters.strategyName(item.strategy).lowercased().contains(q)
                    || "#\(item.id)".contains(q)
                if !hit { return false }
            }
            return true
        }
    }

    private var activeStudyId: Int? {
        if selection.count == 1, let only = selection.first {
            return only
        }
        return store.selectedStudyId
    }

    var body: some View {
        HSplitView {
            leftListPane
                .frame(minWidth: 380, idealWidth: 460)
            rightReportPane
                .frame(minWidth: 480)
        }
        .onChange(of: selection) { _, newValue in
            if newValue.count == 1, let first = newValue.first {
                store.selectedStudyId = first
            }
        }
        .onChange(of: store.selectedStudyId) { _, newValue in
            if let newValue, selection.count <= 1 && !selection.contains(newValue) {
                selection = [newValue]
            }
        }
        .onAppear {
            if let id = store.selectedStudyId, selection.isEmpty {
                selection = [id]
            }
        }
    }

    private var leftListPane: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                Picker("状态", selection: $filterState) {
                    Text("全部状态").tag("all")
                    Text("已完成").tag("done")
                    Text("执行中").tag("running")
                    Text("排队中").tag("queued")
                    Text("失败").tag("failed")
                }
                .labelsHidden()
                .frame(width: 105)

                Picker("模式", selection: $filterMode) {
                    Text("全部模式").tag("all")
                    Text("日线近似").tag("daily")
                    Text("分钟回放").tag("replay")
                }
                .labelsHidden()
                .frame(width: 105)

                Spacer()

                if selection.count >= 2 {
                    Button("对比选中 (\(selection.count))") {
                        store.compareJobIds = Array(selection).sorted()
                        store.showCompareSheet = true
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)
                }
            }
            .padding(10)
            .background(Color(nsColor: .controlBackgroundColor))

            Divider()

            if filteredStudies.isEmpty {
                EmptyStateView(
                    title: "暂无匹配的回测任务",
                    systemImage: "chart.xyaxis.line",
                    description: "导入有效历史快照后，点击右上角「新建回测」即可在沙箱中隔离运行策略。",
                    actionTitle: "新建回测…",
                    action: { store.openNewStudy() }
                )
            } else {
                Table(filteredStudies, selection: $selection) {
                    TableColumn("#") { job in
                        Text("\(job.id)")
                            .monospacedDigit()
                            .foregroundStyle(.secondary)
                    }
                    .width(38)

                    TableColumn("策略与区间") { job in
                        VStack(alignment: .leading, spacing: 2) {
                            Text("\(Formatters.strategyName(job.strategy)) · \(Formatters.modeName(job.mode))")
                                .fontWeight(.medium)
                            Text("\(job.snapshot) · \(job.first) ~ \(job.last)")
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                                .lineLimit(1)
                        }
                    }
                    .width(min: 190, ideal: 230)

                    TableColumn("累计收益") { job in
                        Text(job.state == "done" ? Formatters.percent(job.strategyReturn) : "—")
                            .monospacedDigit()
                            .foregroundStyle(job.state == "done" ? Formatters.pnlColor(job.strategyReturn) : .secondary)
                    }
                    .width(76)

                    TableColumn("状态") { job in
                        StatusBadge(state: job.state)
                    }
                    .width(82)
                }
                .searchable(text: $searchText, prompt: "搜索编号、策略或快照")
                .contextMenu(forSelectionType: Int.self) { items in
                    if items.count >= 2 {
                        Button("对比选中的 \(items.count) 项研究") {
                            store.compareJobIds = Array(items).sorted()
                            store.showCompareSheet = true
                        }
                    } else if let jobId = items.first,
                              let job = store.studies.first(where: { $0.id == jobId }) {
                        Button("查看报告") {
                            store.selectedStudyId = jobId
                            selection = [jobId]
                        }
                        Button("在新窗口打开报告") {
                            store.openReportWindowAction?(jobId)
                        }
                        Button("复用参数重跑…") {
                            store.openNewStudy(copyFrom: job)
                        }
                    }
                }
            }
        }
    }

    @ViewBuilder
    private var rightReportPane: some View {
        if let jobId = activeStudyId {
            StudyReportView(store: store, jobId: jobId)
                .id(jobId)
        } else {
            EmptyStateView(
                title: "选择一项回测查看报告",
                systemImage: "doc.text.magnifyingglass",
                description: "点击左侧任务查看净值曲线、指标卡片、成交明细与信号原因；按住 Command 可多选任务并排对比。"
            )
        }
    }
}
