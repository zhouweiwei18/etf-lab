import Foundation

enum NavigationSection: String, CaseIterable, Identifiable, Hashable {
    case dashboard
    case market
    case research
    case snapshots
    case paper
    case strategies
    case system

    var id: String { rawValue }

    var title: String {
        switch self {
        case .dashboard: "工作台"
        case .market: "行情与 AI 预测"
        case .research: "回测实验室"
        case .snapshots: "数据快照库"
        case .paper: "模拟交易"
        case .strategies: "策略中心"
        case .system: "系统与健康"
        }
    }

    var symbol: String {
        switch self {
        case .dashboard: "square.grid.2x2"
        case .market: "chart.line.uptrend.xyaxis"
        case .research: "flask"
        case .snapshots: "archivebox"
        case .paper: "briefcase"
        case .strategies: "cpu"
        case .system: "waveform.path.ecg"
        }
    }
}

struct APIValidationErrorPayload: Codable {
    let message: String
    let fieldErrors: [String: String]

    enum CodingKeys: String, CodingKey {
        case message
        case fieldErrors = "field_errors"
    }
}

struct EngineHealth: Codable, Hashable {
    let status: String
    let pid: Int
    let root: String
    let ledgerInitialized: Bool
    let schedulerHeartbeat: String?
    let heartbeatAgeSeconds: Double?
    var schedulerAlive: Bool? = nil
    var schedulerError: String? = nil
    let admissionStatus: String
    let reconcileIssueCount: Int
    let queuedStudiesCount: Int
    let runningStudiesCount: Int

    enum CodingKeys: String, CodingKey {
        case status, pid, root
        case ledgerInitialized = "ledger_initialized"
        case schedulerHeartbeat = "scheduler_heartbeat"
        case heartbeatAgeSeconds = "heartbeat_age_seconds"
        case schedulerAlive = "scheduler_alive"
        case schedulerError = "scheduler_error"
        case admissionStatus = "admission_status"
        case reconcileIssueCount = "reconcile_issue_count"
        case queuedStudiesCount = "queued_studies_count"
        case runningStudiesCount = "running_studies_count"
    }
}

struct NavSparkPoint: Codable, Hashable, Identifiable {
    let day: String
    let navCents: Int

    var id: String { day }

    enum CodingKeys: String, CodingKey {
        case day
        case navCents = "nav_cents"
    }
}

struct AccountOverview: Codable, Hashable, Identifiable {
    let id: String
    let strategy: String?
    let state: String
    let initialCashCents: Int
    let cashCents: Int
    let frozenCents: Int
    let availableCents: Int
    let holdingsCents: Int
    let receivableCents: Int
    let navCents: Int
    let lastMarkDay: String?
    let dailyReturn: Double?
    let cumulativeReturn: Double?
    let maxDrawdown: Double?
    let benchmarkReturn: Double?
    let openOrdersCount: Int
    let reconcileIssueCount: Int
    let navSparkline: [NavSparkPoint]
    var benchmarkId: String? = nil

    enum CodingKeys: String, CodingKey {
        case id, strategy, state
        case initialCashCents = "initial_cash_cents"
        case cashCents = "cash_cents"
        case frozenCents = "frozen_cents"
        case availableCents = "available_cents"
        case holdingsCents = "holdings_cents"
        case receivableCents = "receivable_cents"
        case navCents = "nav_cents"
        case lastMarkDay = "last_mark_day"
        case dailyReturn = "daily_return"
        case cumulativeReturn = "cumulative_return"
        case maxDrawdown = "max_drawdown"
        case benchmarkReturn = "benchmark_return"
        case openOrdersCount = "open_orders_count"
        case reconcileIssueCount = "reconcile_issue_count"
        case navSparkline = "nav_sparkline"
        case benchmarkId = "benchmark_id"
    }
}

struct StudySummaryRow: Codable, Hashable, Identifiable {
    let id: Int
    let snapshot: String
    let mode: String
    let strategy: String
    let first: String
    let last: String
    let capitalCents: Int
    let slippageBps: Int
    let state: String
    let error: String?
    let strategyReturn: Double?
    let benchmarkReturn: Double?
    let excessReturn: Double?
    let maxDrawdown: Double?
    let sharpe: Double?
    let missingDaysCount: Int
    var lastFinalDate: String? = nil

    enum CodingKeys: String, CodingKey {
        case id, snapshot, mode, strategy, first, last, state, error, sharpe
        case capitalCents = "capital_cents"
        case slippageBps = "slippage_bps"
        case strategyReturn = "strategy_return"
        case benchmarkReturn = "benchmark_return"
        case excessReturn = "excess_return"
        case maxDrawdown = "max_drawdown"
        case missingDaysCount = "missing_days_count"
        case lastFinalDate = "last_final_date"
    }
}

struct DashboardAlert: Codable, Hashable, Identifiable {
    let id: String
    let severity: String
    let title: String
    let detail: String
    let route: String
    let targetId: String?

    enum CodingKeys: String, CodingKey {
        case id, severity, title, detail, route
        case targetId = "target_id"
    }
}

struct LatestCaptureInfo: Codable, Hashable {
    let security: String
    let received: String
    let source: String
}

struct DashboardResponse: Codable {
    let health: EngineHealth
    let accounts: [AccountOverview]
    let recentStudies: [StudySummaryRow]
    let alerts: [DashboardAlert]
    let latestCapture: LatestCaptureInfo?
    let latestFillProcessed: String?
    let snapshotCount: Int

    enum CodingKeys: String, CodingKey {
        case health, accounts, alerts
        case recentStudies = "recent_studies"
        case latestCapture = "latest_capture"
        case latestFillProcessed = "latest_fill_processed"
        case snapshotCount = "snapshot_count"
    }
}

struct SnapshotInfo: Codable, Hashable, Identifiable {
    let filename: String
    let sizeBytes: Int
    let sha256: String?
    let valid: Bool
    let error: String?
    let listed: [String: String]
    let firstDay: String?
    let lastDay: String?
    let sessionCount: Int
    let verifiedDaysCount: Int
    let sessions: [String]
    let hasMinutes: Bool
    let minuteDaysCount: Int
    let cashEventCount: Int
    let unsupportedActions: [String]
    let cutoff: String?
    let source: String?
    let calendarSource: String?
    let modifiedAt: String?

    var id: String { filename }

    enum CodingKeys: String, CodingKey {
        case filename, sha256, valid, error, listed, sessions, cutoff, source
        case sizeBytes = "size_bytes"
        case firstDay = "first_day"
        case lastDay = "last_day"
        case sessionCount = "session_count"
        case verifiedDaysCount = "verified_days_count"
        case hasMinutes = "has_minutes"
        case minuteDaysCount = "minute_days_count"
        case cashEventCount = "cash_event_count"
        case unsupportedActions = "unsupported_actions"
        case calendarSource = "calendar_source"
        case modifiedAt = "modified_at"
    }
}

struct SnapshotsListResponse: Codable {
    let snapshots: [SnapshotInfo]
}

struct SnapshotImportResponse: Codable {
    let snapshot: SnapshotInfo
}

struct StudiesListResponse: Codable {
    let studies: [StudySummaryRow]
}

struct StudySubmitRequest: Codable {
    let snapshot: String
    let mode: String
    let strategy: String
    let first: String
    let last: String
    let capitalCents: Int
    let slippageBps: Int
    let clientRequestId: String

    enum CodingKeys: String, CodingKey {
        case snapshot, mode, strategy, first, last
        case capitalCents = "capital_cents"
        case slippageBps = "slippage_bps"
        case clientRequestId = "client_request_id"
    }
}

struct StudySubmitResponse: Codable {
    let jobId: Int
    let state: String
    let deduplicated: Bool

    enum CodingKeys: String, CodingKey {
        case jobId = "job_id"
        case state, deduplicated
    }
}

struct PerformanceReport: Codable, Hashable {
    let start: String?
    let end: String?
    let lastFinalDate: String?
    let finalDays: Int
    let missing: [String]
    let cumulativeReturn: Double?
    let maximumDrawdown: Double?
    let annualizedReturn: Double?
    let sharpe: Double?
    let calmar: Double?
    let winRate: Double?
    let profitLossRatio: Double?
    let fillRate: Double?
    let feesCents: Int
    let turnover: Double?

    enum CodingKeys: String, CodingKey {
        case start, end, missing, sharpe, calmar, turnover
        case lastFinalDate = "last_final_date"
        case finalDays = "final_days"
        case cumulativeReturn = "cumulative_return"
        case maximumDrawdown = "maximum_drawdown"
        case annualizedReturn = "annualized_return"
        case winRate = "win_rate"
        case profitLossRatio = "profit_loss_ratio"
        case fillRate = "fill_rate"
        case feesCents = "fees_cents"
    }
}

struct MinuteCoverageItem: Codable, Hashable {
    let expected: Int
    let qualified: Int
    let inferredInput: Int
    let missingOrUnusable: [String]

    enum CodingKeys: String, CodingKey {
        case expected, qualified
        case inferredInput = "inferred_input"
        case missingOrUnusable = "missing_or_unusable"
    }
}

struct StudyReportSummary: Codable {
    let mode: String
    let snapshot: String
    let version: String
    let arrival: String?
    let excessReturn: Double?
    let strategy: PerformanceReport
    let benchmark: PerformanceReport
    let minuteCoverage: [String: MinuteCoverageItem]?

    enum CodingKeys: String, CodingKey {
        case mode, snapshot, version, arrival, strategy, benchmark
        case excessReturn = "excess_return"
        case minuteCoverage = "minute_coverage"
    }
}

struct StudyNavPoint: Codable, Hashable, Identifiable {
    let day: String
    let strategyNavCents: Int?
    let benchmarkNavCents: Int?
    let strategyFinal: Bool
    let benchmarkFinal: Bool
    let strategyDrawdown: Double?
    let benchmarkDrawdown: Double?

    var id: String { day }

    enum CodingKeys: String, CodingKey {
        case day
        case strategyNavCents = "strategy_nav_cents"
        case benchmarkNavCents = "benchmark_nav_cents"
        case strategyFinal = "strategy_final"
        case benchmarkFinal = "benchmark_final"
        case strategyDrawdown = "strategy_drawdown"
        case benchmarkDrawdown = "benchmark_drawdown"
    }
}

struct StudyTradesPage: Codable {
    let trades: [StudyTradeRow]
    let total: Int
    let offset: Int
}

struct StudyTradeRow: Codable, Hashable, Identifiable {
    let account: String
    let day: String
    let security: String
    let side: String
    let bar: String
    let qty: Int
    let price: String
    let grossCents: Int
    let feeCents: Int
    let pnlCents: Int?
    let revision: String

    var id: String { "\(account)-\(bar)-\(security)-\(side)-\(qty)" }

    enum CodingKeys: String, CodingKey {
        case account, day, security, side, bar, qty, price, revision
        case grossCents = "gross_cents"
        case feeCents = "fee_cents"
        case pnlCents = "pnl_cents"
    }
}

struct StudySignalRow: Codable, Hashable, Identifiable {
    let id: String
    let account: String
    let day: String
    let version: String
    let reason: String?
    let weights: [String: String]
    let budgetCents: Int?

    enum CodingKeys: String, CodingKey {
        case id, account, day, version, reason, weights
        case budgetCents = "budget_cents"
    }
}

struct StudyDetailResponse: Codable {
    let id: Int
    let snapshot: String
    let mode: String
    let strategy: String
    let first: String
    let last: String
    let capitalCents: Int
    let slippageBps: Int
    let state: String
    let error: String?
    let strategyReturn: Double?
    let benchmarkReturn: Double?
    let excessReturn: Double?
    let maxDrawdown: Double?
    let sharpe: Double?
    let missingDaysCount: Int
    let studyDir: String
    let summary: StudyReportSummary?
    let errorLog: String?
    let navSeries: [StudyNavPoint]
    let trades: [StudyTradeRow]
    let tradeTotal: Int?
    let signals: [StudySignalRow]

    enum CodingKeys: String, CodingKey {
        case id, snapshot, mode, strategy, first, last, state, error, sharpe, summary, trades, signals
        case tradeTotal = "trade_total"
        case capitalCents = "capital_cents"
        case slippageBps = "slippage_bps"
        case strategyReturn = "strategy_return"
        case benchmarkReturn = "benchmark_return"
        case excessReturn = "excess_return"
        case maxDrawdown = "max_drawdown"
        case missingDaysCount = "missing_days_count"
        case studyDir = "study_dir"
        case errorLog = "error_log"
        case navSeries = "nav_series"
    }
}

struct StudyCompareItem: Codable, Hashable, Identifiable {
    let id: Int
    let snapshot: String
    let snapshotSha: String?
    let strategy: String
    let version: String?
    let capitalCents: Int
    let slippageBps: Int
    let cumulativeReturn: Double?
    let benchmarkReturn: Double?
    let excessReturn: Double?
    let annualizedReturn: Double?
    let maximumDrawdown: Double?
    let sharpe: Double?
    let calmar: Double?
    let winRate: Double?
    let profitLossRatio: Double?
    let feesCents: Int?
    let fillRate: Double?
    let turnover: Double?

    enum CodingKeys: String, CodingKey {
        case id, snapshot, strategy, version, sharpe, calmar, turnover
        case snapshotSha = "snapshot_sha"
        case capitalCents = "capital_cents"
        case slippageBps = "slippage_bps"
        case cumulativeReturn = "cumulative_return"
        case benchmarkReturn = "benchmark_return"
        case excessReturn = "excess_return"
        case annualizedReturn = "annualized_return"
        case maximumDrawdown = "maximum_drawdown"
        case winRate = "win_rate"
        case profitLossRatio = "profit_loss_ratio"
        case feesCents = "fees_cents"
        case fillRate = "fill_rate"
    }
}

struct StudyCompareSeriesPoint: Codable, Hashable {
    let day: String
    let returns: [String: Double?]
}

struct StudyCompareResponse: Codable {
    let mode: String
    let first: String
    let last: String
    let items: [StudyCompareItem]
    let series: [StudyCompareSeriesPoint]
}

struct StrategyCatalogItem: Codable, Hashable, Identifiable {
    let id: String
    let name: String
    let version: String
    let universe: [String]
    let rebalanceSchedule: String
    let targetWeight: Double?
    let summary: String
    let rulesDetail: [String]

    enum CodingKeys: String, CodingKey {
        case id, name, version, universe, summary
        case rebalanceSchedule = "rebalance_schedule"
        case targetWeight = "target_weight"
        case rulesDetail = "rules_detail"
    }
}

struct StrategyAccountRow: Codable, Hashable, Identifiable {
    let id: String
    let strategy: String
    let state: String
    let initialCashCents: Int
    let cashCents: Int
    let navCents: Int
    let cumulativeReturn: Double?
    let openOrdersCount: Int
    let reconcileIssueCount: Int
    let allowedActions: [String]

    enum CodingKeys: String, CodingKey {
        case id, strategy, state
        case initialCashCents = "initial_cash_cents"
        case cashCents = "cash_cents"
        case navCents = "nav_cents"
        case cumulativeReturn = "cumulative_return"
        case openOrdersCount = "open_orders_count"
        case reconcileIssueCount = "reconcile_issue_count"
        case allowedActions = "allowed_actions"
    }
}

struct StrategiesResponse: Codable {
    let catalog: [StrategyCatalogItem]
    let accounts: [StrategyAccountRow]
}

struct AccountsListResponse: Codable {
    let accounts: [AccountOverview]
}

struct PaperPositionRow: Codable, Hashable, Identifiable {
    let lotId: Int
    let security: String
    let acquiredDay: String
    let qty: Int
    let frozenQty: Int
    let freeQty: Int
    let costCents: Int
    let sellableQty: Int?
    let sameDaySell: Bool?
    let ruleAvailable: Bool
    let sellableNote: String

    var id: Int { lotId }

    enum CodingKeys: String, CodingKey {
        case security, qty
        case lotId = "lot_id"
        case acquiredDay = "acquired_day"
        case frozenQty = "frozen_qty"
        case freeQty = "free_qty"
        case costCents = "cost_cents"
        case sellableQty = "sellable_qty"
        case sameDaySell = "same_day_sell"
        case ruleAvailable = "rule_available"
        case sellableNote = "sellable_note"
    }
}

struct PaperFillRow: Codable, Hashable, Identifiable {
    let orderId: String
    let security: String
    let side: String
    let bar: String
    let processed: String
    let revision: String
    let qty: Int
    let price: String
    let grossCents: Int
    let feeCents: Int
    let pnlCents: Int?

    var id: String { "\(orderId)-\(bar)-\(revision)" }

    enum CodingKeys: String, CodingKey {
        case security, side, bar, processed, revision, qty, price
        case orderId = "order_id"
        case grossCents = "gross_cents"
        case feeCents = "fee_cents"
        case pnlCents = "pnl_cents"
    }
}

struct PaperOrderRow: Codable, Hashable, Identifiable {
    let id: String
    let day: String
    let security: String
    let side: String
    let qty: Int
    let remaining: Int
    let limitPrice: String
    let effective: String
    let windowStart: String
    let windowEnd: String
    let rule: String
    let gross: String
    let feeCents: Int
    let frozenCents: Int
    let state: String
    let reason: String?
    let signalId: String
    let signalVersion: String?
    let signalReason: String?
    let signalWeights: [String: String]?
    let commissionRateBps: Int?
    let commissionMinCents: Int?
    let pendingCancel: Bool
    let fills: [PaperFillRow]

    enum CodingKeys: String, CodingKey {
        case id, day, security, side, qty, remaining, effective, rule, gross, state, reason, fills
        case limitPrice = "limit_price"
        case windowStart = "window_start"
        case windowEnd = "window_end"
        case feeCents = "fee_cents"
        case frozenCents = "frozen_cents"
        case signalId = "signal_id"
        case signalVersion = "signal_version"
        case signalReason = "signal_reason"
        case signalWeights = "signal_weights"
        case commissionRateBps = "commission_rate_bps"
        case commissionMinCents = "commission_min_cents"
        case pendingCancel = "pending_cancel"
    }
}

struct PaperSignalRow: Codable, Hashable, Identifiable {
    let id: String
    let day: String
    let version: String
    let reason: String?
    let weights: [String: String]
    let budgetCents: Int?

    enum CodingKeys: String, CodingKey {
        case id, day, version, reason, weights
        case budgetCents = "budget_cents"
    }
}

struct PaperCashflowRow: Codable, Hashable, Identifiable {
    let event: String
    let amountCents: Int
    var id: String { event }

    enum CodingKeys: String, CodingKey {
        case event
        case amountCents = "amount_cents"
    }
}

struct PaperAccountResponse: Codable {
    let account: AccountOverview
    let positions: [PaperPositionRow]
    let orders: [PaperOrderRow]
    let fills: [PaperFillRow]
    let signals: [PaperSignalRow]
    let cashflows: [PaperCashflowRow]
}

struct CommandSubmitRequest: Codable {
    let action: String
    let account: String
    let strategy: String?
    let capitalCents: Int?
    let orderId: String?

    enum CodingKeys: String, CodingKey {
        case action, account, strategy
        case capitalCents = "capital_cents"
        case orderId = "order_id"
    }
}

struct CommandSubmitResponse: Codable {
    let commandId: Int
    let status: String

    enum CodingKeys: String, CodingKey {
        case commandId = "command_id"
        case status
    }
}

struct CommandStatusResponse: Codable {
    let id: Int
    let account: String
    let action: String
    let recorded: String
    let status: String
    let result: String?
}

struct MarketSymbolQuality: Codable, Hashable {
    let expected: Int
    let qualified: Int
    let p95Seconds: Double?
    let pass: Bool
    let unqualifiedStarts: [String]

    enum CodingKeys: String, CodingKey {
        case expected, qualified, pass
        case p95Seconds = "p95_seconds"
        case unqualifiedStarts = "unqualified_starts"
    }
}

struct MarketAdmissionStatus: Codable {
    let status: String
    let requiredDays: Int
    let source: String?
    let sessions: [String]
    let symbols: [String: MarketSymbolQuality]
    let message: String

    enum CodingKeys: String, CodingKey {
        case status, source, sessions, symbols, message
        case requiredDays = "required_days"
    }
}

struct ReconcileIssueRow: Codable, Hashable, Identifiable {
    let id: Int
    let account: String
    let recorded: String
    let differences: [[String: AnyCodableValue]]
}

enum AnyCodableValue: Codable, Hashable {
    case string(String)
    case int(Int)
    case double(Double)
    case bool(Bool)
    case null

    init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if container.decodeNil() {
            self = .null
        } else if let b = try? container.decode(Bool.self) {
            self = .bool(b)
        } else if let i = try? container.decode(Int.self) {
            self = .int(i)
        } else if let d = try? container.decode(Double.self) {
            self = .double(d)
        } else if let s = try? container.decode(String.self) {
            self = .string(s)
        } else {
            self = .null
        }
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        switch self {
        case .string(let s): try container.encode(s)
        case .int(let i): try container.encode(i)
        case .double(let d): try container.encode(d)
        case .bool(let b): try container.encode(b)
        case .null: try container.encodeNil()
        }
    }

    var displayText: String {
        switch self {
        case .string(let s): s
        case .int(let i): String(i)
        case .double(let d): String(format: "%.2f", d)
        case .bool(let b): b ? "是" : "否"
        case .null: "—"
        }
    }
}

struct OperationsReportRow: Codable, Hashable, Identifiable {
    let account: String
    let isBenchmark: Bool
    let benchmarkFor: String?
    let initialCents: Int
    let finalCents: Int?
    let pnlCents: Int?
    let periodReturn: Double?
    let maxDrawdown: Double?
    let ordersCount: Int
    let fillsCount: Int
    let feesCents: Int
    let missingDays: [String]

    var id: String { account }

    enum CodingKeys: String, CodingKey {
        case account
        case isBenchmark = "is_benchmark"
        case benchmarkFor = "benchmark_for"
        case initialCents = "initial_cents"
        case finalCents = "final_cents"
        case pnlCents = "pnl_cents"
        case periodReturn = "period_return"
        case maxDrawdown = "max_drawdown"
        case ordersCount = "orders_count"
        case fillsCount = "fills_count"
        case feesCents = "fees_cents"
        case missingDays = "missing_days"
    }
}

struct OperationLogRow: Codable, Hashable, Identifiable {
    let kind: String
    let instance: String
    let day: String
    let slot: String
    let result: String

    var id: String { "\(kind)-\(instance)-\(day)-\(slot)" }
}

struct CommandLogRow: Codable, Hashable, Identifiable {
    let id: Int
    let account: String
    let action: String
    let payload: String
    let recorded: String
    let result: String?
}

struct BackupFileRow: Codable, Hashable, Identifiable {
    let filename: String
    let path: String
    let sizeBytes: Int
    let modifiedAt: String

    var id: String { path }

    enum CodingKeys: String, CodingKey {
        case filename, path
        case sizeBytes = "size_bytes"
        case modifiedAt = "modified_at"
    }
}

struct SystemStatusResponse: Codable {
    let health: EngineHealth
    let marketAdmission: MarketAdmissionStatus
    let reconcileIssues: [ReconcileIssueRow]
    let dailySession: String?
    let dailyReport: [OperationsReportRow]
    let weeklyRange: String?
    let weeklyReport: [OperationsReportRow]
    let operations: [OperationLogRow]
    let commands: [CommandLogRow]
    let backups: [BackupFileRow]

    enum CodingKeys: String, CodingKey {
        case health, operations, commands, backups
        case marketAdmission = "market_admission"
        case reconcileIssues = "reconcile_issues"
        case dailySession = "daily_session"
        case dailyReport = "daily_report"
        case weeklyRange = "weekly_range"
        case weeklyReport = "weekly_report"
    }
}

struct BackupCreateResponse: Codable {
    let filename: String
    let path: String
    let sizeBytes: Int
    let verified: Bool
    let createdAt: String

    enum CodingKeys: String, CodingKey {
        case filename, path, verified
        case sizeBytes = "size_bytes"
        case createdAt = "created_at"
    }
}

struct LogsResponse: Codable {
    let source: String
    let availableSources: [String]
    let lines: [String]
    let totalLines: Int

    enum CodingKeys: String, CodingKey {
        case source, lines
        case availableSources = "available_sources"
        case totalLines = "total_lines"
    }
}

struct RealtimeQuote: Codable, Hashable {
    let symbol: String
    let name: String
    let code: String
    let price: Double
    let prevClose: Double
    let open: Double
    let volumeLots: Int
    let quoteTime: String
    let change: Double
    let changePct: Double
    let high: Double
    let low: Double
    let amountWan: Double
    let upperLimit: Double?
    let lowerLimit: Double?
    let source: String

    enum CodingKeys: String, CodingKey {
        case symbol, name, code, price, open, change, high, low, source
        case prevClose = "prev_close"
        case volumeLots = "volume_lots"
        case quoteTime = "quote_time"
        case changePct = "change_pct"
        case amountWan = "amount_wan"
        case upperLimit = "upper_limit"
        case lowerLimit = "lower_limit"
    }
}

struct WatchlistQuantSnapshot: Codable, Hashable {
    let symbol: String
    let direction: String
    let upProbability: Double?
    let expectedReturn: Double?
    let confidence: Int?
    let baseDay: String

    enum CodingKeys: String, CodingKey {
        case symbol, direction, confidence
        case upProbability = "up_probability"
        case expectedReturn = "expected_return"
        case baseDay = "base_day"
    }
}

struct WatchlistItem: Codable, Hashable, Identifiable {
    let symbol: String
    let name: String
    let quote: RealtimeQuote?
    let latestQuant: WatchlistQuantSnapshot?

    var id: String { symbol }

    enum CodingKeys: String, CodingKey {
        case symbol, name, quote
        case latestQuant = "latest_quant"
    }
}

struct WatchlistResponse: Codable {
    let items: [WatchlistItem]
    let source: String
    let quoteError: String?

    enum CodingKeys: String, CodingKey {
        case items, source
        case quoteError = "quote_error"
    }
}

struct IntradayPoint: Codable, Hashable, Identifiable {
    let time: String
    let price: Double
    let volumeLots: Int
    let cumulativeVolumeLots: Int
    let amount: Double

    var id: String { time }

    enum CodingKeys: String, CodingKey {
        case time, price, amount
        case volumeLots = "volume_lots"
        case cumulativeVolumeLots = "cumulative_volume_lots"
    }
}

struct IntradaySeries: Codable {
    let symbol: String
    let date: String
    let points: [IntradayPoint]
}

struct DailyKlineRow: Codable, Hashable, Identifiable {
    let day: String
    let open: Double
    let close: Double
    let high: Double
    let low: Double
    let adjustedClose: Double
    let volume: Double
    let ma20: Double?
    let ma60: Double?
    let ma120: Double?

    var id: String { day }

    enum CodingKeys: String, CodingKey {
        case day, open, close, high, low, volume, ma20, ma60, ma120
        case adjustedClose = "adjusted_close"
    }
}

struct ForecastFactor: Codable, Hashable, Identifiable {
    let key: String
    let name: String
    let valueDisplay: String
    let contribution: Double
    let impact: String

    var id: String { key }

    enum CodingKeys: String, CodingKey {
        case key, name, contribution, impact
        case valueDisplay = "value_display"
    }
}

struct QuantForecast: Codable {
    let symbol: String
    let baseDay: String
    let basePrice: Double
    let horizonDays: Int
    let direction: String
    let upProbability: Double
    let expectedReturn: Double
    let compositeScore: Int
    let volatility20d: Double?
    let riskLevel: String
    let trainSamples: Int
    let oosSamples: Int
    let oosAccuracy: Double?
    let oosBullishSamples: Int
    let oosBullishPrecision: Double?
    let factors: [ForecastFactor]
    let summary: String

    enum CodingKeys: String, CodingKey {
        case symbol, direction, factors, summary
        case baseDay = "base_day"
        case basePrice = "base_price"
        case horizonDays = "horizon_days"
        case upProbability = "up_probability"
        case expectedReturn = "expected_return"
        case compositeScore = "composite_score"
        case volatility20d = "volatility_20d"
        case riskLevel = "risk_level"
        case trainSamples = "train_samples"
        case oosSamples = "oos_samples"
        case oosAccuracy = "oos_accuracy"
        case oosBullishSamples = "oos_bullish_samples"
        case oosBullishPrecision = "oos_bullish_precision"
    }
}

struct AIForecastRecord: Codable, Hashable, Identifiable {
    let id: Int
    let createdAt: String
    let symbol: String
    let baseDay: String
    let basePrice: Double
    let horizonDays: Int
    let source: String
    let direction: String
    let upProbability: Double?
    let expectedReturn: Double?
    let confidence: Int?
    let summary: String
    let targetDay: String?
    let actualPrice: Double?
    let actualReturn: Double?
    let hit: Int?

    enum CodingKeys: String, CodingKey {
        case id, symbol, source, direction, confidence, summary, hit
        case createdAt = "created_at"
        case baseDay = "base_day"
        case basePrice = "base_price"
        case horizonDays = "horizon_days"
        case upProbability = "up_probability"
        case expectedReturn = "expected_return"
        case targetDay = "target_day"
        case actualPrice = "actual_price"
        case actualReturn = "actual_return"
    }
}

struct AIForecastStats: Codable {
    let total: Int
    let evaluated: Int
    let hits: Int
    let hitRate: Double?

    enum CodingKeys: String, CodingKey {
        case total, evaluated, hits
        case hitRate = "hit_rate"
    }
}

struct MarketDetailResponse: Codable {
    let symbol: String
    let source: String
    let quote: RealtimeQuote?
    let intraday: IntradaySeries
    let klines: [DailyKlineRow]
    let quantForecast: QuantForecast?
    let forecasts: [AIForecastRecord]
    let forecastStats: AIForecastStats
    let errors: [String: String?]

    enum CodingKeys: String, CodingKey {
        case symbol, source, quote, intraday, klines, forecasts, errors
        case quantForecast = "quant_forecast"
        case forecastStats = "forecast_stats"
    }
}

struct DeepSeekSymbolAnalysis: Codable {
    let model: String
    let stance: String
    let confidence: Int
    let headline: String
    let technicalSummary: String
    let quantAlignment: String
    let risks: [String]
    let actionSuggestion: String
    let reasoningSummary: String?

    enum CodingKeys: String, CodingKey {
        case model, stance, confidence, headline, risks
        case technicalSummary = "technical_summary"
        case quantAlignment = "quant_alignment"
        case actionSuggestion = "action_suggestion"
        case reasoningSummary = "reasoning_summary"
    }
}

struct DeepSeekSymbolAnalysisResponse: Codable {
    let symbol: String
    let baseDay: String
    let analysis: DeepSeekSymbolAnalysis

    enum CodingKeys: String, CodingKey {
        case symbol, analysis
        case baseDay = "base_day"
    }
}

struct DeepSeekStudyDiagnosis: Codable {
    let model: String
    let rating: String
    let summary: String
    let strengths: [String]
    let weaknesses: [String]
    let costAndDrawdownAnalysis: String
    let improvements: [String]
    let reasoningSummary: String?

    enum CodingKeys: String, CodingKey {
        case model, rating, summary, strengths, weaknesses, improvements
        case costAndDrawdownAnalysis = "cost_and_drawdown_analysis"
        case reasoningSummary = "reasoning_summary"
    }
}

struct DeepSeekStudyDiagnosisResponse: Codable {
    let jobId: Int
    let diagnosis: DeepSeekStudyDiagnosis

    enum CodingKeys: String, CodingKey {
        case jobId = "job_id"
        case diagnosis
    }
}

struct DeepSeekTestResponse: Codable {
    let ok: Bool
    let model: String
    let reply: String
}
