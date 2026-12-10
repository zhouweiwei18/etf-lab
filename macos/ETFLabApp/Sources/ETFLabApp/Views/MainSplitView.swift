import SwiftUI
import UniformTypeIdentifiers

struct MainSplitView: View {
    @Bindable var store: AppStore
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var showEnginePopover = false

    var body: some View {
        NavigationSplitView {
            List(selection: $store.selectedSection) {
                Section("总览与实时行情") {
                    sidebarRow(.dashboard)
                    sidebarRow(.market, badge: store.watchlist.isEmpty ? nil : "\(store.watchlist.count)")
                }
                Section("量化研究") {
                    sidebarRow(.research, badge: runningStudyBadge)
                    sidebarRow(.snapshots, badge: store.snapshots.isEmpty ? nil : "\(store.snapshots.count)")
                }
                Section("模拟运行") {
                    sidebarRow(.paper, badge: openOrdersBadge)
                    sidebarRow(.strategies)
                }
                Section("运维与账本") {
                    sidebarRow(.system, badge: issueBadge, badgeColor: .red)
                }
            }
            .listStyle(.sidebar)
            .navigationSplitViewColumnWidth(min: 195, ideal: 215, max: 260)
        } detail: {
            VStack(spacing: 0) {
                if let banner = store.bannerMessage {
                    HStack(spacing: 10) {
                        Image(systemName: store.bannerIsError ? "exclamationmark.triangle.fill" : "checkmark.circle.fill")
                            .foregroundStyle(store.bannerIsError ? Color(nsColor: .systemRed) : Color(nsColor: .systemGreen))
                        Text(banner)
                            .font(.callout)
                            .lineLimit(2)
                        Spacer()
                        Button {
                            store.dismissBanner()
                        } label: {
                            Image(systemName: "xmark")
                                .font(.caption)
                        }
                        .buttonStyle(.plain)
                    }
                    .padding(.horizontal, 16)
                    .padding(.vertical, 8)
                    .background((store.bannerIsError ? Color.red : Color.green).opacity(0.12))
                    .transition(reduceMotion ? .identity : .opacity)
                }

                detailContent
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
            .animation(reduceMotion ? nil : .easeOut(duration: 0.18), value: store.bannerMessage != nil)
            .navigationTitle(store.selectedSection.title)
            .toolbar {
                ToolbarItemGroup(placement: .primaryAction) {
                    Button {
                        showEnginePopover.toggle()
                    } label: {
                        HStack(spacing: 6) {
                            Circle()
                                .fill(engineStatusColor)
                                .frame(width: 8, height: 8)
                            Text(enginePillText)
                                .font(.caption.weight(.medium))
                        }
                        .padding(.horizontal, 8)
                        .padding(.vertical, 5)
                        .modifier(GlassSurface(interactive: true))
                    }
                    .buttonStyle(GlassControlButtonStyle())
                    .popover(isPresented: $showEnginePopover, arrowEdge: .bottom) {
                        EnginePopoverContent(store: store)
                    }

                    Button {
                        Task { await store.refreshCurrentSection() }
                    } label: {
                        Label("刷新", systemImage: "arrow.clockwise")
                    }
                    .help("刷新当前页面数据 (⌘R)")

                    if store.selectedSection == .market {
                        Button {
                            Task { await store.syncPublicSnapshotNow() }
                        } label: {
                            Label(store.isSyncingSnapshot ? "正在同步…" : "同步回测快照", systemImage: "arrow.triangle.2.circlepath")
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(store.isSyncingSnapshot)
                    } else if store.selectedSection == .research {
                        Button {
                            store.openNewStudy()
                        } label: {
                            Label("新建回测", systemImage: "plus")
                        }
                        .buttonStyle(.borderedProminent)
                    } else if store.selectedSection == .snapshots {
                        Button {
                            store.openSnapshotImporterPanel()
                        } label: {
                            Label("导入快照", systemImage: "square.and.arrow.down")
                        }
                        .buttonStyle(.borderedProminent)
                    } else if store.selectedSection == .strategies {
                        Button {
                            store.openNewAccount()
                        } label: {
                            Label("新建账户", systemImage: "person.badge.plus")
                        }
                        .buttonStyle(.borderedProminent)
                    }
                }
            }
        }
        .sheet(isPresented: Binding(
            get: { store.newAccountStrategy != nil },
            set: { if !$0 { store.newAccountStrategy = nil } }
        )) {
            NewAccountSheet(store: store, initialStrategy: store.newAccountStrategy ?? "momentum")
        }
        .sheet(isPresented: $store.showNewStudySheet) {
            NewStudySheet(store: store)
        }
        .sheet(isPresented: $store.showCompareSheet) {
            StudyCompareView(store: store)
        }
        .onDrop(of: [.fileURL], isTargeted: nil) { providers in
            handleDrop(providers: providers)
        }
    }

    @ViewBuilder
    private var detailContent: some View {
        switch store.selectedSection {
        case .dashboard:
            DashboardView(store: store)
        case .market:
            MarketAIView(store: store)
        case .research:
            ResearchLabView(store: store)
        case .snapshots:
            SnapshotsView(store: store)
        case .paper:
            PaperTradingView(store: store)
        case .strategies:
            StrategiesView(store: store)
        case .system:
            SystemView(store: store)
        }
    }

    private func sidebarRow(_ section: NavigationSection, badge: String? = nil, badgeColor: Color = .secondary) -> some View {
        HStack {
            Label(section.title, systemImage: section.symbol)
            Spacer()
            if let badge {
                Text(badge)
                    .font(.caption2.weight(.semibold))
                    .monospacedDigit()
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .foregroundStyle(badgeColor == .red ? .white : .secondary)
                    .background(badgeColor == .red ? Color.red : Color.primary.opacity(0.08), in: Capsule())
            }
        }
        .tag(section)
    }

    private var runningStudyBadge: String? {
        let active = store.studies.filter { $0.state == "running" || $0.state == "queued" }.count
        return active > 0 ? "\(active)" : nil
    }

    private var openOrdersBadge: String? {
        let openCount = store.accounts.reduce(0) { $0 + $1.openOrdersCount }
        return openCount > 0 ? "\(openCount)" : nil
    }

    private var issueBadge: String? {
        let count = store.dashboard?.health.reconcileIssueCount ?? 0
        return count > 0 ? "\(count)" : nil
    }

    private var engineStatusColor: Color {
        switch store.supervisor.state {
        case .running: Color(nsColor: .systemGreen)
        case .starting, .stopping: Color(nsColor: .systemOrange)
        case .failed, .lockedByAnotherInstance: Color(nsColor: .systemRed)
        case .stopped: .gray
        }
    }

    private var enginePillText: String {
        switch store.supervisor.state {
        case .running: "引擎就绪"
        case .starting: "启动中…"
        case .stopping: "停机中…"
        case .stopped: "已停止"
        case .failed: "引擎异常"
        case .lockedByAnotherInstance: "目录已锁定"
        }
    }

    private func handleDrop(providers: [NSItemProvider]) -> Bool {
        var matched = false
        for provider in providers where provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
            matched = true
            provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
                guard let data = item as? Data,
                      let url = URL(dataRepresentation: data, relativeTo: nil),
                      url.pathExtension.lowercased() == "json" else {
                    return
                }
                Task { @MainActor in
                    await store.importSnapshotFiles([url])
                }
            }
        }
        return matched
    }
}

private struct EnginePopoverContent: View {
    @Bindable var store: AppStore

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("本地量化引擎")
                    .font(.headline)
                Spacer()
                StatusBadge(
                    store.supervisor.state.isRunning ? "运行中" : "未运行",
                    tone: store.supervisor.state.isRunning ? .green : .gray
                )
            }
            Text(store.supervisor.state.label)
                .font(.caption)
                .foregroundStyle(.secondary)
            if let hb = store.dashboard?.health.schedulerHeartbeat {
                Text("最近调度心跳：\(hb)")
                    .font(.caption2)
                    .monospacedDigit()
                    .foregroundStyle(.secondary)
            }
            Text("数据目录：\(store.supervisor.dataDirectory.path)")
                .font(.caption2)
                .foregroundStyle(.secondary)
                .lineLimit(2)

            Divider()

            HStack {
                if store.supervisor.state.isRunning {
                    Button("停止引擎") {
                        Task { await store.supervisor.stop() }
                    }
                } else {
                    Button("启动引擎") {
                        store.supervisor.start()
                    }
                    .buttonStyle(.borderedProminent)
                }
                Spacer()
                Button("系统页") {
                    store.selectedSection = .system
                }
                Button("数据目录") {
                    store.openDataFolder()
                }
            }
            .controlSize(.small)
        }
        .padding(14)
        .frame(width: 330)
    }
}
