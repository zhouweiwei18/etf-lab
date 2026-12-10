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
            ZStack {
                detailContent
                    .id(store.selectedSection)
                    .transition(reduceMotion ? .identity : .opacity.combined(with: .scale(scale: 0.992)))
            }
            .animation(GlassTokens.animation(GlassTokens.smoothSpring, reduceMotion: reduceMotion), value: store.selectedSection)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .overlay(alignment: .top) {
                if let banner = store.bannerMessage {
                    GlassFloatingBanner(
                        message: banner,
                        isError: store.bannerIsError,
                        onDismiss: { store.dismissBanner() }
                    )
                    .transition(reduceMotion ? .identity : .move(edge: .top).combined(with: .opacity).combined(with: .scale(scale: 0.96)))
                    .zIndex(10)
                }
            }
            .animation(GlassTokens.animation(GlassTokens.morphSpring, reduceMotion: reduceMotion), value: store.bannerMessage != nil)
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
                                .contentTransition(.numericText())
                        }
                        .padding(.horizontal, 10)
                        .padding(.vertical, 5)
                        .liquidGlass(in: Capsule(), interactive: true, tint: engineStatusColor.opacity(0.16))
                    }
                    .buttonStyle(.plain)
                    .popover(isPresented: $showEnginePopover, arrowEdge: .bottom) {
                        EnginePopoverContent(store: store)
                    }

                    Button {
                        Task { await store.refreshCurrentSection() }
                    } label: {
                        Label("刷新", systemImage: "arrow.clockwise")
                    }
                    .help("刷新当前页面数据 (⌘R)")
                }

                if hasPrimaryContextToolbarAction {
                    #if compiler(>=6.2)
                    if #available(macOS 26.0, *) {
                        ToolbarSpacer(.fixed, placement: .primaryAction)
                    }
                    #endif

                    ToolbarItemGroup(placement: .primaryAction) {
                        primaryContextToolbarButton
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

    private var hasPrimaryContextToolbarAction: Bool {
        switch store.selectedSection {
        case .market, .research, .snapshots, .strategies:
            return true
        case .dashboard, .paper, .system:
            return false
        }
    }

    @ViewBuilder
    private var primaryContextToolbarButton: some View {
        if store.selectedSection == .market {
            Button {
                Task { await store.syncPublicSnapshotNow() }
            } label: {
                Label(store.isSyncingSnapshot ? "正在同步…" : "同步回测快照", systemImage: "arrow.triangle.2.circlepath")
            }
            .liquidGlassButton(.prominent)
            .disabled(store.isSyncingSnapshot)
        } else if store.selectedSection == .research {
            Button {
                store.openNewStudy()
            } label: {
                Label("新建回测", systemImage: "plus")
            }
            .liquidGlassButton(.prominent)
        } else if store.selectedSection == .snapshots {
            Button {
                store.openSnapshotImporterPanel()
            } label: {
                Label("导入快照", systemImage: "square.and.arrow.down")
            }
            .liquidGlassButton(.prominent)
        } else if store.selectedSection == .strategies {
            Button {
                store.openNewAccount()
            } label: {
                Label("新建账户", systemImage: "person.badge.plus")
            }
            .liquidGlassButton(.prominent)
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
                    .contentTransition(.numericText())
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .foregroundStyle(badgeColor == .red ? .white : .secondary)
                    .background(badgeColor == .red ? Color.red : Color.primary.opacity(0.08), in: Capsule())
                    .overlay {
                        Capsule()
                            .strokeBorder((badgeColor == .red ? Color.red : Color.primary).opacity(0.14), lineWidth: 0.6)
                            .allowsHitTesting(false)
                    }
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
                    tone: store.supervisor.state.isRunning ? .green : .gray,
                    prominentGlass: true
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

            GlassContainer(spacing: 8) {
                HStack(spacing: 8) {
                    if store.supervisor.state.isRunning {
                        Button("停止引擎") {
                            Task { await store.supervisor.stop() }
                        }
                        .liquidGlassButton(.regular)
                    } else {
                        Button("启动引擎") {
                            store.supervisor.start()
                        }
                        .liquidGlassButton(.prominent)
                    }
                    Spacer()
                    Button("系统页") {
                        store.selectedSection = .system
                    }
                    .liquidGlassButton(.regular)
                    Button("数据目录") {
                        store.openDataFolder()
                    }
                    .liquidGlassButton(.regular)
                }
            }
            .controlSize(.small)
        }
        .padding(14)
        .frame(width: 330)
    }
}
