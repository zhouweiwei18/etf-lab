import Foundation

enum APIClientError: LocalizedError {
    static func isCancellation(_ error: Error) -> Bool {
        error is CancellationError || (error as? URLError)?.code == .cancelled
    }

    case notConnected
    case invalidURL
    case unauthorized
    case validation(message: String, fieldErrors: [String: String])
    case serverError(statusCode: Int, message: String)
    case decodingError(String)

    var errorDescription: String? {
        switch self {
        case .notConnected: "本地引擎尚未就绪"
        case .invalidURL: "无效的本地请求地址"
        case .unauthorized: "本地引擎鉴权失败，请重启引擎"
        case .validation(let message, _): message
        case .serverError(let code, let message): "请求失败（HTTP \(code)）：\(message)"
        case .decodingError(let msg): "响应解析失败：\(msg)"
        }
    }

    var fieldErrors: [String: String] {
        if case .validation(_, let map) = self { return map }
        return [:]
    }
}

struct SSEEvent: Sendable {
    let type: String
    let data: Data
}

final class APIClient: @unchecked Sendable {
    private let baseURL: URL
    private let token: String
    private let session: URLSession
    private let sseSession: URLSession

    init(port: UInt16, token: String) {
        self.baseURL = URL(string: "http://127.0.0.1:\(port)")!
        self.token = token
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 60
        cfg.timeoutIntervalForResource = 90
        self.session = URLSession(configuration: cfg)

        let sseCfg = URLSessionConfiguration.ephemeral
        sseCfg.timeoutIntervalForRequest = 3600
        sseCfg.timeoutIntervalForResource = 86400
        self.sseSession = URLSession(configuration: sseCfg)
    }

    func invalidate() {
        session.invalidateAndCancel()
        sseSession.invalidateAndCancel()
    }

    func fetchHealth() async throws -> EngineHealth {
        try await request("GET", path: "/api/v1/health")
    }

    func fetchDashboard() async throws -> DashboardResponse {
        try await request("GET", path: "/api/v1/dashboard")
    }

    func fetchSnapshots() async throws -> [SnapshotInfo] {
        let resp: SnapshotsListResponse = try await request("GET", path: "/api/v1/snapshots")
        return resp.snapshots
    }

    func importSnapshot(fileURL: URL) async throws -> SnapshotInfo {
        let raw = try Data(contentsOf: fileURL)
        let encodedName = fileURL.lastPathComponent.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? "snapshot.json"
        var req = try makeRequest("POST", path: "/api/v1/snapshots/import", body: raw)
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue(encodedName, forHTTPHeaderField: "X-Filename")
        let resp: SnapshotImportResponse = try await execute(req)
        return resp.snapshot
    }

    func deleteSnapshot(filename: String) async throws {
        let encoded = filename.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? filename
        let _: [String: String] = try await request("DELETE", path: "/api/v1/snapshots/\(encoded)")
    }

    func fetchStudies(state: String? = nil, strategy: String? = nil, mode: String? = nil) async throws -> [StudySummaryRow] {
        var queryItems: [URLQueryItem] = []
        if let state, !state.isEmpty { queryItems.append(URLQueryItem(name: "state", value: state)) }
        if let strategy, !strategy.isEmpty { queryItems.append(URLQueryItem(name: "strategy", value: strategy)) }
        if let mode, !mode.isEmpty { queryItems.append(URLQueryItem(name: "mode", value: mode)) }
        let resp: StudiesListResponse = try await request("GET", path: "/api/v1/studies", queryItems: queryItems)
        return resp.studies
    }

    func submitStudy(_ payload: StudySubmitRequest) async throws -> StudySubmitResponse {
        try await requestJSON("POST", path: "/api/v1/studies", body: payload)
    }

    func fetchStudyDetail(jobId: Int) async throws -> StudyDetailResponse {
        try await request("GET", path: "/api/v1/studies/\(jobId)")
    }

    func fetchStudyTrades(jobId: Int, offset: Int, limit: Int = 1000) async throws -> StudyTradesPage {
        try await request("GET", path: "/api/v1/studies/\(jobId)/trades", queryItems: [
            URLQueryItem(name: "offset", value: String(offset)),
            URLQueryItem(name: "limit", value: String(limit)),
        ])
    }

    func compareStudies(jobIds: [Int]) async throws -> StudyCompareResponse {
        try await requestJSON("POST", path: "/api/v1/studies/compare", body: ["job_ids": jobIds])
    }

    func fetchStrategies() async throws -> StrategiesResponse {
        try await request("GET", path: "/api/v1/strategies")
    }

    func fetchAccounts() async throws -> [AccountOverview] {
        let resp: AccountsListResponse = try await request("GET", path: "/api/v1/accounts")
        return resp.accounts
    }

    func fetchPaperAccount(accountId: String) async throws -> PaperAccountResponse {
        let encoded = accountId.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? accountId
        return try await request("GET", path: "/api/v1/accounts/\(encoded)/paper")
    }

    func submitCommand(_ payload: CommandSubmitRequest) async throws -> CommandSubmitResponse {
        try await requestJSON("POST", path: "/api/v1/commands", body: payload)
    }

    func fetchCommandStatus(commandId: Int) async throws -> CommandStatusResponse {
        try await request("GET", path: "/api/v1/commands/\(commandId)")
    }

    func fetchSystemStatus() async throws -> SystemStatusResponse {
        try await request("GET", path: "/api/v1/system")
    }

    func createManualBackup(destinationPath: String? = nil) async throws -> BackupCreateResponse {
        let body: [String: String?] = ["destination_path": destinationPath]
        return try await requestJSON("POST", path: "/api/v1/system/backup", body: body)
    }

    func fetchLogs(source: String = "engine", tail: Int = 400) async throws -> LogsResponse {
        let query = [
            URLQueryItem(name: "source", value: source),
            URLQueryItem(name: "tail", value: String(tail)),
        ]
        return try await request("GET", path: "/api/v1/system/logs", queryItems: query)
    }

    func fetchWatchlist() async throws -> WatchlistResponse {
        try await request("GET", path: "/api/v1/market/watchlist")
    }

    func addWatchlistSymbol(_ symbol: String) async throws {
        let _: [String: [String: String]] = try await requestJSON("POST", path: "/api/v1/market/watchlist", body: ["symbol": symbol])
    }

    func removeWatchlistSymbol(_ symbol: String) async throws {
        let encoded = symbol.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? symbol
        let _: [String: String] = try await request("DELETE", path: "/api/v1/market/watchlist/\(encoded)")
    }

    func fetchMarketDetail(symbol: String, horizonDays: Int = 5) async throws -> MarketDetailResponse {
        let encoded = symbol.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? symbol
        return try await request(
            "GET",
            path: "/api/v1/market/detail/\(encoded)",
            queryItems: [URLQueryItem(name: "horizon_days", value: String(horizonDays))]
        )
    }

    func syncPublicSnapshot(days: Int = 260, includeMinutes: Bool = true) async throws -> SnapshotInfo {
        struct Body: Encodable {
            let days: Int
            let include_minutes: Bool
        }
        let resp: SnapshotImportResponse = try await requestJSON(
            "POST",
            path: "/api/v1/market/sync-snapshot",
            body: Body(days: days, include_minutes: includeMinutes)
        )
        return resp.snapshot
    }

    func testDeepSeekConnection(apiKey: String, baseURL: String, model: String) async throws -> DeepSeekTestResponse {
        try await requestJSONWithHeaders(
            "POST",
            path: "/api/v1/ai/test-connection",
            body: [String: String](),
            headers: llmHeaders(apiKey: apiKey, baseURL: baseURL, model: model)
        )
    }

    func analyzeSymbolWithDeepSeek(symbol: String, horizonDays: Int = 5, apiKey: String, baseURL: String, model: String) async throws -> DeepSeekSymbolAnalysisResponse {
        struct Body: Encodable {
            let symbol: String
            let horizon_days: Int
        }
        return try await requestJSONWithHeaders(
            "POST",
            path: "/api/v1/ai/analyze-symbol",
            body: Body(symbol: symbol, horizon_days: horizonDays),
            headers: llmHeaders(apiKey: apiKey, baseURL: baseURL, model: model)
        )
    }

    func diagnoseStudyWithDeepSeek(jobId: Int, apiKey: String, baseURL: String, model: String) async throws -> DeepSeekStudyDiagnosisResponse {
        try await requestJSONWithHeaders(
            "POST",
            path: "/api/v1/ai/diagnose-study/\(jobId)",
            body: [String: String](),
            headers: llmHeaders(apiKey: apiKey, baseURL: baseURL, model: model)
        )
    }

    private func llmHeaders(apiKey: String, baseURL: String, model: String) -> [String: String] {
        [
            "X-LLM-API-Key": apiKey,
            "X-LLM-Base-URL": baseURL,
            "X-LLM-Model": model,
        ]
    }

    private func requestJSONWithHeaders<T: Decodable, B: Encodable>(_ method: String, path: String, body: B, headers: [String: String]) async throws -> T {
        let encoded = try JSONEncoder().encode(body)
        var req = try makeRequest(method, path: path, body: encoded)
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        for (k, v) in headers {
            req.setValue(v, forHTTPHeaderField: k)
        }
        return try await execute(req)
    }

    func eventStream() -> AsyncThrowingStream<SSEEvent, Error> {
        AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    var req = try makeRequest("GET", path: "/api/v1/events", body: nil)
                    req.setValue("text/event-stream", forHTTPHeaderField: "Accept")
                    let (bytes, response) = try await sseSession.bytes(for: req)
                    guard let http = response as? HTTPURLResponse, http.statusCode == 200 else {
                        continuation.finish(throwing: APIClientError.serverError(statusCode: 500, message: "事件流连接失败"))
                        return
                    }
                    var currentEvent = "message"
                    var currentData: [String] = []
                    // bytes.lines 会吞掉空行，而 SSE 以空行分隔帧，因此按字节自行切行并保留空行
                    var lineBuffer = Data()
                    var lines: [String] = []
                    for try await byte in bytes {
                        if Task.isCancelled { break }
                        guard byte == 0x0A else {
                            lineBuffer.append(byte)
                            continue
                        }
                        if lineBuffer.last == 0x0D { lineBuffer.removeLast() }
                        lines = [String(decoding: lineBuffer, as: UTF8.self)]
                        lineBuffer.removeAll(keepingCapacity: true)
                        let line = lines[0]
                        if line.hasPrefix(":") { continue }
                        if line.isEmpty {
                            if !currentData.isEmpty {
                                let joined = currentData.joined(separator: "\n")
                                if let data = joined.data(using: .utf8) {
                                    continuation.yield(SSEEvent(type: currentEvent, data: data))
                                }
                                currentEvent = "message"
                                currentData.removeAll(keepingCapacity: true)
                            }
                            continue
                        }
                        if line.hasPrefix("event:") {
                            currentEvent = line.dropFirst(6).trimmingCharacters(in: .whitespaces)
                        } else if line.hasPrefix("data:") {
                            currentData.append(line.dropFirst(5).trimmingCharacters(in: .whitespaces))
                        }
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    private func makeRequest(_ method: String, path: String, queryItems: [URLQueryItem] = [], body: Data? = nil) throws -> URLRequest {
        guard var components = URLComponents(url: baseURL.appendingPathComponent(path), resolvingAgainstBaseURL: false) else {
            throw APIClientError.invalidURL
        }
        if !queryItems.isEmpty {
            components.queryItems = queryItems
        }
        guard let url = components.url else { throw APIClientError.invalidURL }
        var req = URLRequest(url: url)
        req.httpMethod = method
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        req.httpBody = body
        return req
    }

    private func request<T: Decodable>(_ method: String, path: String, queryItems: [URLQueryItem] = []) async throws -> T {
        let req = try makeRequest(method, path: path, queryItems: queryItems)
        return try await execute(req)
    }

    private func requestJSON<T: Decodable, B: Encodable>(_ method: String, path: String, body: B) async throws -> T {
        let encoded = try JSONEncoder().encode(body)
        var req = try makeRequest(method, path: path, body: encoded)
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        return try await execute(req)
    }

    private func execute<T: Decodable>(_ req: URLRequest) async throws -> T {
        let (data, response) = try await session.data(for: req)
        guard let http = response as? HTTPURLResponse else {
            throw APIClientError.serverError(statusCode: 0, message: "无效响应")
        }
        if http.statusCode == 401 {
            throw APIClientError.unauthorized
        }
        if http.statusCode == 422 {
            if let payload = try? JSONDecoder().decode(APIValidationErrorPayload.self, from: data) {
                throw APIClientError.validation(message: payload.message, fieldErrors: payload.fieldErrors)
            }
        }
        guard (200..<300).contains(http.statusCode) else {
            if let detail = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["detail"] as? String {
                throw APIClientError.serverError(statusCode: http.statusCode, message: detail)
            }
            if let msg = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["message"] as? String {
                throw APIClientError.serverError(statusCode: http.statusCode, message: msg)
            }
            throw APIClientError.serverError(statusCode: http.statusCode, message: HTTPURLResponse.localizedString(forStatusCode: http.statusCode))
        }
        do {
            return try JSONDecoder().decode(T.self, from: data)
        } catch {
            throw APIClientError.decodingError(error.localizedDescription)
        }
    }
}
