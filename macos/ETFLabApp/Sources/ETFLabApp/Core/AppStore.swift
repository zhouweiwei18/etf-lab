import AppKit
import Foundation
import Observation
import UserNotifications

struct NewStudyDraft: Equatable {
    var snapshot: String = ""
    var mode: String = "daily"
    var strategy: String = "momentum"
    var first: String = ""
    var last: String = ""
    var capitalYuan: String = "100000"
    var slippageBps: Int = 5
}

@MainActor
@Observable
final class AppStore {
    let supervisor: EngineSupervisor
    private(set) var client: APIClient?

    var selectedSection: NavigationSection = .dashboard
    var showInspector: Bool = true
    var showNewStudySheet: Bool = false
    var newAccountStrategy: String?
    var newStudyDraft = NewStudyDraft()

    var selectedSnapshotFilename: String?
    var selectedStudyId: Int?
    var selectedAccountId: String? {
        didSet {
            if oldValue != selectedAccountId {
                paperAccount = nil
                selectedOrderId = nil
            }
        }
    }
    var selectedOrderId: String?
    var selectedMarketSymbol: String? = "SH.510300" {
        didSet {
            if oldValue != selectedMarketSymbol {
                marketDetailRequest = nil
                marketDetailError = nil
            }
        }
    }
    var compareJobIds: [Int] = []
    var showCompareSheet: Bool = false

    private(set) var dashboard: DashboardResponse?
    private(set) var watchlist: [WatchlistItem] = []
    private(set) var marketQuoteError: String?
    private(set) var marketDetailError: String?
    private(set) var marketDetail: MarketDetailResponse?
    private(set) var isSyncingSnapshot = false
    private(set) var snapshots: [SnapshotInfo] = []
    private(set) var studies: [StudySummaryRow] = []
    private(set) var strategiesData: StrategiesResponse?
    private(set) var accounts: [AccountOverview] = []
    private(set) var paperAccount: PaperAccountResponse?
    private(set) var systemStatus: SystemStatusResponse?
    private(set) var logsData: LogsResponse?

    var isLoading = false
    var bannerMessage: String?
    var bannerIsError = false

    private var marketDetailRequest: UUID?
    private var sseTask: Task<Void, Never>?
    private var previousStudyStates: [Int: String] = [:]
    private var previousIssueCount: Int = 0
    var openReportWindowAction: ((Int) -> Void)?

    init(supervisor: EngineSupervisor) {
        self.supervisor = supervisor
        supervisor.onReady = { [weak self] port, token in
            Task { @MainActor in
                self?.handleEngineReady(port: port, token: token)
            }
        }
        supervisor.onStopped = { [weak self] in
            Task { @MainActor in
                self?.handleEngineStopped()
            }
        }
    }

    func requestNotificationPermissionIfAppropriate() {
        guard Preferences.shared.notificationsEnabled else { return }
        guard Bundle.main.bundleURL.pathExtension == "app" else { return }
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { _, _ in }
    }

    private func handleEngineReady(port: UInt16, token: String) {
        client?.invalidate()
        client = APIClient(port: port, token: token)
        startSSELoop()
        Task {
            await refreshAll()
        }
    }

    private func handleEngineStopped() {
        sseTask?.cancel()
        sseTask = nil
        client?.invalidate()
        client = nil
        marketDetail = nil
        marketDetailError = nil
    }

    private func startSSELoop() {
        sseTask?.cancel()
        guard let client else { return }
        sseTask = Task { [weak self] in
            while !Task.isCancelled {
                do {
                    for try await event in client.eventStream() {
                        if Task.isCancelled { break }
                        await self?.handleSSEEvent(event)
                    }
                } catch {
                    if Task.isCancelled { break }
                }
                try? await Task.sleep(for: .seconds(1))
            }
        }
    }

    private func handleSSEEvent(_ event: SSEEvent) async {
        switch event.type {
        case "study_updated":
            await refreshStudies()
            await refreshDashboard()
            notifyStudyTransitions()
        case "snapshot_imported", "snapshot_deleted":
            await refreshSnapshots()
            await refreshDashboard()
        case "watchlist_updated":
            await refreshWatchlist()
        case "command_queued", "command_updated", "accounts_updated":
            await refreshAccountsAndPaper()
            await refreshStrategies()
            await refreshDashboard()
            if selectedSection == .system {
                await refreshSystem()
            }
        case "reconcile_issue":
            await refreshDashboard()
            await refreshSystem()
            await refreshAccountsAndPaper()
            if let count = dashboard?.health.reconcileIssueCount, count > previousIssueCount {
                previousIssueCount = count
                postNotification(title: "账本对账异常", body: "系统检测到账本差额并已自动冻结相关账户，请立即核对。")
            }
        case "backup_created":
            await refreshSystem()
        case "heartbeat":
            if selectedSection == .dashboard || selectedSection == .system {
                await refreshDashboard()
            } else if selectedSection == .paper {
                await refreshAccountsAndPaper()
            }
        default:
            break
        }
    }

    private func notifyStudyTransitions() {
        for item in studies {
            let old = previousStudyStates[item.id]
            previousStudyStates[item.id] = item.state
            if let old, old != item.state {
                if item.state == "done" {
                    let ret = Formatters.percent(item.strategyReturn)
                    postNotification(
                        title: "回测任务 #\(item.id) 已完成",
                        body: "\(Formatters.strategyName(item.strategy))（\(Formatters.modeName(item.mode))）累计收益 \(ret)"
                    )
                } else if item.state == "failed" {
                    postNotification(
                        title: "回测任务 #\(item.id) 执行失败",
                        body: item.error ?? "请前往回测实验室查看错误日志。"
                    )
                }
            }
        }
    }

    private func postNotification(title: String, body: String) {
        guard Preferences.shared.notificationsEnabled else { return }
        guard Bundle.main.bundleURL.pathExtension == "app" else { return }
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        content.sound = .default
        let request = UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil)
        UNUserNotificationCenter.current().add(request)
    }

    func refreshAll() async {
        guard client != nil else { return }
        isLoading = true
        defer { isLoading = false }
        async let d: () = refreshDashboard()
        async let w: () = refreshWatchlist()
        async let s: () = refreshSnapshots()
        async let st: () = refreshStudies()
        async let str: () = refreshStrategies()
        async let acc: () = refreshAccountsAndPaper()
        async let sys: () = refreshSystem()
        _ = await (d, w, s, st, str, acc, sys)
        for item in studies {
            previousStudyStates[item.id] = item.state
        }
        previousIssueCount = dashboard?.health.reconcileIssueCount ?? 0
    }

    func refreshCurrentSection() async {
        switch selectedSection {
        case .dashboard: await refreshDashboard()
        case .market:
            await refreshWatchlist()
            if let sym = selectedMarketSymbol {
                await refreshMarketDetail(sym)
            }
        case .research:
            await refreshStudies()
            await refreshSnapshots()
        case .snapshots: await refreshSnapshots()
        case .paper: await refreshAccountsAndPaper()
        case .strategies: await refreshStrategies()
        case .system:
            await refreshSystem()
            await refreshLogs()
        }
    }

    func refreshWatchlist() async {
        guard let client else { return }
        do {
            let res = try await client.fetchWatchlist()
            guard !Task.isCancelled, self.client === client else { return }
            watchlist = res.items
            marketQuoteError = res.quoteError
            if selectedMarketSymbol == nil || !res.items.contains(where: { $0.symbol == selectedMarketSymbol }) {
                selectedMarketSymbol = res.items.first?.symbol
            }
        } catch {
            showRequestError(error)
        }
    }

    func refreshMarketDetail(_ symbol: String) async {
        guard let client, selectedMarketSymbol == symbol else { return }
        let request = UUID()
        marketDetailRequest = request
        do {
            let detail = try await client.fetchMarketDetail(symbol: symbol)
            guard !Task.isCancelled, self.client === client,
                  selectedMarketSymbol == symbol, marketDetailRequest == request else { return }
            marketDetail = detail
            marketDetailError = nil
        } catch {
            guard !Task.isCancelled, !APIClientError.isCancellation(error),
                  self.client === client, selectedMarketSymbol == symbol,
                  marketDetailRequest == request else { return }
            marketDetailError = error.localizedDescription
        }
    }

    func syncPublicSnapshotNow() async {
        guard let client else {
            showBanner("请先等待本地引擎启动完成", isError: true)
            return
        }
        isSyncingSnapshot = true
        defer { isSyncingSnapshot = false }
        do {
            let snap = try await client.syncPublicSnapshot()
            selectedSnapshotFilename = snap.filename
            await refreshSnapshots()
            await refreshDashboard()
            showBanner("已同步公开历史快照：\(snap.filename)（\(snap.firstDay ?? "") 至 \(snap.lastDay ?? "")）", isError: false)
        } catch {
            showRequestError(error)
        }
    }

    func refreshDashboard() async {
        guard let client else { return }
        do {
            dashboard = try await client.fetchDashboard()
        } catch {
            showRequestError(error)
        }
    }

    func refreshSnapshots() async {
        guard let client else { return }
        do {
            snapshots = try await client.fetchSnapshots()
            if let current = selectedSnapshotFilename,
               !snapshots.contains(where: { $0.filename == current }) {
                selectedSnapshotFilename = snapshots.first?.filename
            } else if selectedSnapshotFilename == nil {
                selectedSnapshotFilename = snapshots.first?.filename
            }
        } catch {
            showRequestError(error)
        }
    }

    func refreshStudies(state: String? = nil, strategy: String? = nil, mode: String? = nil) async {
        guard let client else { return }
        do {
            studies = try await client.fetchStudies(state: state, strategy: strategy, mode: mode)
            if selectedStudyId == nil {
                selectedStudyId = studies.first?.id
            }
        } catch {
            showRequestError(error)
        }
    }

    func refreshStrategies() async {
        guard let client else { return }
        do {
            strategiesData = try await client.fetchStrategies()
        } catch {
            showRequestError(error)
        }
    }

    func refreshAccountsAndPaper() async {
        guard let client else { return }
        do {
            let list = try await client.fetchAccounts()
            guard !Task.isCancelled, self.client === client else { return }
            accounts = list
            if selectedAccountId == nil || !list.contains(where: { $0.id == selectedAccountId }) {
                selectedAccountId = list.first?.id
            }
            if let accountId = selectedAccountId {
                await refreshPaperAccount(accountId, using: client)
            }
        } catch {
            showRequestError(error)
        }
    }

    func selectPaperAccount(_ accountId: String) async {
        selectedAccountId = accountId
        guard let client else { return }
        await refreshPaperAccount(accountId, using: client)
    }

    private func refreshPaperAccount(_ accountId: String, using client: APIClient) async {
        do {
            let detail = try await client.fetchPaperAccount(accountId: accountId)
            guard !Task.isCancelled, self.client === client, selectedAccountId == accountId else { return }
            paperAccount = detail
        } catch {
            guard self.client === client, selectedAccountId == accountId else { return }
            showRequestError(error)
        }
    }

    func refreshSystem() async {
        guard let client else { return }
        do {
            systemStatus = try await client.fetchSystemStatus()
        } catch {
            showRequestError(error)
        }
    }

    func refreshLogs(source: String = "engine", tail: Int = 400) async {
        guard let client else { return }
        do {
            logsData = try await client.fetchLogs(source: source, tail: tail)
        } catch {
            showRequestError(error)
        }
    }

    func importSnapshotFiles(_ urls: [URL]) async {
        guard let client else {
            showBanner("请先等待本地引擎启动完成", isError: true)
            return
        }
        var importedNames: [String] = []
        for url in urls where url.pathExtension.lowercased() == "json" {
            do {
                let info = try await client.importSnapshot(fileURL: url)
                importedNames.append(info.filename)
                selectedSnapshotFilename = info.filename
            } catch {
                showBanner("导入 \(url.lastPathComponent) 失败：\(error.localizedDescription)", isError: true)
                return
            }
        }
        if !importedNames.isEmpty {
            await refreshSnapshots()
            await refreshDashboard()
            showBanner("已安全导入快照：\(importedNames.joined(separator: "、"))", isError: false)
        }
    }

    func openSnapshotImporterPanel() {
        let panel = NSOpenPanel()
        panel.title = "选择 ETF 历史数据快照（JSON）"
        panel.allowedContentTypes = [.json]
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = false
        if panel.runModal() == .OK {
            let urls = panel.urls
            Task {
                await importSnapshotFiles(urls)
                if selectedSection != .snapshots && selectedSection != .research {
                    selectedSection = .snapshots
                }
            }
        }
    }

    func openNewStudy(prefillSnapshot: String? = nil, prefillStrategy: String? = nil, copyFrom: StudySummaryRow? = nil) {
        if let copyFrom {
            newStudyDraft = NewStudyDraft(
                snapshot: copyFrom.snapshot,
                mode: copyFrom.mode,
                strategy: copyFrom.strategy,
                first: copyFrom.first,
                last: copyFrom.last,
                capitalYuan: String(format: "%.0f", Double(copyFrom.capitalCents) / 100.0),
                slippageBps: copyFrom.slippageBps
            )
        } else {
            let chosenSnap = prefillSnapshot ?? selectedSnapshotFilename ?? snapshots.first(where: { $0.valid })?.filename ?? ""
            let snapMeta = snapshots.first(where: { $0.filename == chosenSnap })
            newStudyDraft = NewStudyDraft(
                snapshot: chosenSnap,
                mode: (snapMeta?.hasMinutes == true && newStudyDraft.mode == "replay") ? "replay" : "daily",
                strategy: prefillStrategy ?? "momentum",
                first: snapMeta?.firstDay ?? "",
                last: snapMeta?.lastDay ?? "",
                capitalYuan: "100000",
                slippageBps: 5
            )
        }
        showNewStudySheet = true
    }

    func submitCommandAndAwaitResult(_ request: CommandSubmitRequest) async throws -> CommandStatusResponse {
        guard let client else { throw APIClientError.notConnected }
        let submitted = try await client.submitCommand(request)
        for _ in 0..<40 {
            let status = try await client.fetchCommandStatus(commandId: submitted.commandId)
            if status.status != "queued" {
                await refreshAccountsAndPaper()
                await refreshStrategies()
                await refreshDashboard()
                return status
            }
            try? await Task.sleep(for: .milliseconds(80))
        }
        return CommandStatusResponse(
            id: submitted.commandId,
            account: request.account,
            action: request.action,
            recorded: "",
            status: "queued",
            result: nil
        )
    }

    func openNewAccount(strategy: String = "momentum") {
        newAccountStrategy = strategy
    }

    func showRequestError(_ error: Error) {
        guard !Task.isCancelled, !APIClientError.isCancellation(error) else { return }
        showBanner(error.localizedDescription, isError: true)
    }

    func showBanner(_ message: String, isError: Bool) {
        bannerMessage = message
        bannerIsError = isError
    }

    func dismissBanner() {
        bannerMessage = nil
    }

    func openDataFolder() {
        NSWorkspace.shared.open(supervisor.dataDirectory)
    }

    func openLogsFolder() {
        NSWorkspace.shared.open(supervisor.logsDirectory)
    }
}
