import Charts
import SwiftUI

enum Formatters {
    private static let yuanFormatter: NumberFormatter = {
        let formatter = NumberFormatter()
        formatter.numberStyle = .currency
        formatter.currencySymbol = "¥"
        formatter.minimumFractionDigits = 2
        formatter.maximumFractionDigits = 2
        return formatter
    }()

    private static let integerFormatter: NumberFormatter = {
        let formatter = NumberFormatter()
        formatter.numberStyle = .decimal
        formatter.maximumFractionDigits = 0
        return formatter
    }()

    static func yuan(cents: Int?) -> String {
        guard let cents else { return "—" }
        let decimal = Decimal(cents) / 100
        return yuanFormatter.string(from: decimal as NSDecimalNumber) ?? "¥0.00"
    }

    static func signedYuan(cents: Int?) -> String {
        guard let cents else { return "—" }
        let prefix = cents > 0 ? "+" : (cents < 0 ? "-" : "")
        let absCents = abs(cents)
        let decimal = Decimal(absCents) / 100
        let formatted = yuanFormatter.string(from: decimal as NSDecimalNumber) ?? "¥0.00"
        return prefix + formatted
    }

    static func yuanDouble(cents: Int?) -> Double? {
        guard let cents else { return nil }
        return Double(cents) / 100.0
    }

    static func parseYuanToCents(_ raw: String) -> Int? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, let decimal = Decimal(string: trimmed) else { return nil }
        var scaled = decimal * 100
        var rounded = Decimal()
        NSDecimalRound(&rounded, &scaled, 0, .plain)
        let number = NSDecimalNumber(decimal: rounded)
        return number.intValue
    }

    static func percent(_ value: Double?, signed: Bool = true) -> String {
        guard let value else { return "不可用" }
        let pct = value * 100
        if signed {
            let sign = pct > 0 ? "+" : ""
            return String(format: "%@%.2f%%", sign, pct)
        }
        return String(format: "%.2f%%", pct)
    }

    static func ratio(_ value: Double?) -> String {
        guard let value else { return "—" }
        return String(format: "%.2f", value)
    }

    static func shares(_ qty: Int?) -> String {
        guard let qty else { return "—" }
        return (integerFormatter.string(from: NSNumber(value: qty)) ?? "\(qty)") + " 份"
    }

    static func bytes(_ size: Int) -> String {
        ByteCountFormatter.string(fromByteCount: Int64(size), countStyle: .file)
    }

    static func strategyName(_ id: String?) -> String {
        switch id {
        case "momentum": "动量轮动"
        case "trend": "趋势跟踪"
        case "monthly": "固定周期定投"
        case "online-acceptance-v1": "盘中验收试单"
        default: id ?? "未知策略"
        }
    }

    static func modeName(_ mode: String) -> String {
        switch mode {
        case "daily": "日线近似"
        case "replay": "分钟回放"
        default: mode
        }
    }

    static func stateLabel(_ state: String) -> String {
        switch state {
        case "active": "运行中"
        case "paused": "已暂停"
        case "stopped": "已停止"
        case "frozen": "已冻结"
        case "pending": "待成交"
        case "partial": "部分成交"
        case "filled": "已成交"
        case "expired": "已到期"
        case "cancelled": "已撤单"
        case "rejected": "已拒绝"
        case "queued": "排队中"
        case "running": "执行中"
        case "done": "已完成"
        case "failed": "失败"
        case "buy": "买入"
        case "sell": "卖出"
        default: state
        }
    }

    static func securityName(_ code: String) -> String {
        switch code {
        case "SH.510300": "SH.510300 · 沪深300ETF"
        case "SZ.159934": "SZ.159934 · 黄金ETF"
        default: code
        }
    }

    @MainActor
    static func pnlColor(_ value: Double?, chinaColors: Bool? = nil) -> Color {
        guard let value, value != 0 else { return .secondary }
        let useChina = chinaColors ?? Preferences.shared.useChinaMarketColors
        if value > 0 {
            return useChina ? Color(nsColor: .systemRed) : Color(nsColor: .systemGreen)
        } else {
            return useChina ? Color(nsColor: .systemGreen) : Color(nsColor: .systemRed)
        }
    }
}

enum ChartAxisHelper {
    static func tickIndices(count: Int, maxTicks: Int = 5) -> [Int] {
        guard count > 0 else { return [] }
        guard count > 1 else { return [0] }
        let target = min(count, max(2, maxTicks))
        var result: [Int] = []
        result.reserveCapacity(target)
        for i in 0..<target {
            let idx = i * (count - 1) / (target - 1)
            if result.last != idx {
                result.append(idx)
            }
        }
        return result
    }

    static func labelAnchor(index: Int?, count: Int) -> UnitPoint {
        guard let index, count > 1 else { return .top }
        if index <= 0 { return .topLeading }
        if index >= count - 1 { return .topTrailing }
        return .top
    }

    static func nearestIndex(atX x: CGFloat, proxy: ChartProxy, count: Int) -> Int? {
        guard count > 0,
              let raw: Double = proxy.value(atX: x) else { return nil }
        let rounded = Int(raw.rounded())
        return min(max(rounded, 0), count - 1)
    }
}
