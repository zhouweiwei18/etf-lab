import SwiftUI

struct NewStudySheet: View {
    @Bindable var store: AppStore
    @Environment(\.dismiss) private var dismiss

    @State private var snapshot: String = ""
    @State private var mode: String = "daily"
    @State private var strategy: String = "momentum"
    @State private var firstDate = Date()
    @State private var lastDate = Date()
    @State private var capitalYuan: String = "100000"
    @State private var slippageBps: Int = 5
    @State private var clientRequestId = UUID().uuidString

    @State private var isSubmitting = false
    @State private var generalError: String?
    @State private var fieldErrors: [String: String] = [:]

    private static let isoFormatter: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "yyyy-MM-dd"
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = TimeZone(identifier: "Asia/Shanghai")
        return f
    }()

    private var validSnapshots: [SnapshotInfo] {
        store.snapshots.filter(\.valid)
    }

    private var selectedMeta: SnapshotInfo? {
        store.snapshots.first { $0.filename == snapshot }
    }

    private var selectedStrategyMeta: StrategyCatalogItem? {
        store.strategiesData?.catalog.first { $0.id == strategy }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("新建历史回测")
                        .font(.title3.weight(.semibold))
                    Text("在独立的沙箱断网子进程中运行，绝不修改或污染在线账户账本")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Button("导入快照…") {
                    store.openSnapshotImporterPanel()
                }
                .liquidGlassButton(.regular)
            }
            .padding(18)

            Divider()

            Form {
                Section("数据快照") {
                    if validSnapshots.isEmpty {
                        HStack {
                            Text("当前没有可用的有效快照，请先导入。")
                                .foregroundStyle(Color(nsColor: .systemRed))
                            Spacer()
                            Button("选择 JSON 文件…") {
                                store.openSnapshotImporterPanel()
                            }
                            .liquidGlassButton(.regular)
                        }
                    } else {
                        Picker("数据快照", selection: $snapshot) {
                            ForEach(validSnapshots) { snap in
                                Text("\(snap.filename)（\(snap.firstDay ?? "") ~ \(snap.lastDay ?? "") · \(snap.hasMinutes ? "日线+分钟" : "日线")）")
                                    .tag(snap.filename)
                            }
                        }
                        .onChange(of: snapshot) { _, newValue in
                            applySnapshotBounds(filename: newValue)
                        }
                    }
                    fieldErrorLabel("snapshot")

                    if let meta = selectedMeta {
                        HStack(spacing: 12) {
                            Label("\(meta.sessionCount) 个交易日", systemImage: "calendar")
                            Label(meta.listed.keys.sorted().joined(separator: "、"), systemImage: "tag")
                            if meta.hasMinutes {
                                Label("含 \(meta.minuteDaysCount) 天分钟 Bar", systemImage: "clock")
                            }
                        }
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    }
                }

                Section("模式与策略") {
                    LabeledContent("回测模式") {
                        GlassSegmentedControl(
                            title: "回测模式",
                            selection: $mode,
                            options: ["daily", "replay"],
                            label: { $0 == "daily" ? "日线近似（开盘执行）" : "分钟回放（5 分钟逐 Bar）" }
                        )
                        .frame(width: 340)
                    }
                    fieldErrorLabel("mode")

                    Picker("策略模型", selection: $strategy) {
                        Text("动量轮动 (momentum-v1)").tag("momentum")
                        Text("趋势跟踪 (trend-v1)").tag("trend")
                        Text("固定周期定投 (monthly-v1)").tag("monthly")
                    }
                    fieldErrorLabel("strategy")

                    if let info = selectedStrategyMeta {
                        Text(info.summary)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }

                Section("区间与交易参数") {
                    HStack(spacing: 16) {
                        DatePicker("起始交易日", selection: $firstDate, displayedComponents: .date)
                        DatePicker("结束交易日", selection: $lastDate, displayedComponents: .date)
                    }
                    fieldErrorLabel("first")
                    fieldErrorLabel("last")

                    HStack(spacing: 16) {
                        HStack {
                            Text("初始本金（元）")
                            TextField("100000", text: $capitalYuan)
                                .textFieldStyle(.roundedBorder)
                                .monospacedDigit()
                                .frame(width: 140)
                        }
                        Stepper("滑点：\(slippageBps) 基点 (bps)", value: $slippageBps, in: 0...100)
                    }
                    fieldErrorLabel("capital_cents")
                    fieldErrorLabel("slippage_bps")
                }
            }
            .formStyle(.grouped)

            if let generalError {
                HStack(spacing: 8) {
                    Image(systemName: "exclamationmark.triangle.fill")
                        .foregroundStyle(Color(nsColor: .systemRed))
                    Text(generalError)
                        .font(.callout)
                        .foregroundStyle(Color(nsColor: .systemRed))
                }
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
                    Button(isSubmitting ? "正在提交…" : "提交回测") {
                        submit()
                    }
                    .liquidGlassButton(.prominent)
                    .keyboardShortcut(.defaultAction)
                    .disabled(isSubmitting || validSnapshots.isEmpty)
                }
            }
            .padding(16)
        }
        .frame(width: 620, height: 560)
        .onAppear {
            loadFromDraft()
        }
    }

    @ViewBuilder
    private func fieldErrorLabel(_ key: String) -> some View {
        if let msg = fieldErrors[key] {
            Text(msg)
                .font(.caption)
                .foregroundStyle(Color(nsColor: .systemRed))
        }
    }

    private func loadFromDraft() {
        let draft = store.newStudyDraft
        snapshot = draft.snapshot.isEmpty ? (validSnapshots.first?.filename ?? "") : draft.snapshot
        mode = draft.mode
        strategy = draft.strategy
        capitalYuan = draft.capitalYuan
        slippageBps = draft.slippageBps
        if let f = Self.isoFormatter.date(from: draft.first),
           let l = Self.isoFormatter.date(from: draft.last) {
            firstDate = f
            lastDate = l
        } else {
            applySnapshotBounds(filename: snapshot)
        }
    }

    private func applySnapshotBounds(filename: String) {
        guard let meta = store.snapshots.first(where: { $0.filename == filename }) else { return }
        if let fStr = meta.firstDay, let f = Self.isoFormatter.date(from: fStr) {
            firstDate = f
        }
        if let lStr = meta.lastDay, let l = Self.isoFormatter.date(from: lStr) {
            lastDate = l
        }
        if mode == "replay" && !meta.hasMinutes {
            mode = "daily"
        }
    }

    private func submit() {
        fieldErrors = [:]
        generalError = nil

        guard let capitalCents = Formatters.parseYuanToCents(capitalYuan), capitalCents > 0 else {
            fieldErrors["capital_cents"] = "请输入有效的正数金额（单位：元）"
            generalError = "请检查标注字段"
            return
        }
        guard let client = store.client else {
            generalError = "本地引擎尚未就绪"
            return
        }

        let payload = StudySubmitRequest(
            snapshot: snapshot,
            mode: mode,
            strategy: strategy,
            first: Self.isoFormatter.string(from: firstDate),
            last: Self.isoFormatter.string(from: lastDate),
            capitalCents: capitalCents,
            slippageBps: slippageBps,
            clientRequestId: clientRequestId
        )

        isSubmitting = true
        Task {
            defer { isSubmitting = false }
            do {
                let res = try await client.submitStudy(payload)
                store.selectedStudyId = res.jobId
                await store.refreshStudies()
                await store.refreshDashboard()
                dismiss()
            } catch let err as APIClientError {
                fieldErrors = err.fieldErrors
                generalError = err.localizedDescription
            } catch {
                generalError = error.localizedDescription
            }
        }
    }
}
