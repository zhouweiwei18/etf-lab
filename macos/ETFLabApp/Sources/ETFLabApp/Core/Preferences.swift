import SwiftUI
import Observation

@MainActor
@Observable
final class Preferences {
    static let shared = Preferences()

    var useChinaMarketColors: Bool {
        didSet { UserDefaults.standard.set(useChinaMarketColors, forKey: "useChinaMarketColors") }
    }
    var keepRunningWhenWindowClosed: Bool {
        didSet { UserDefaults.standard.set(keepRunningWhenWindowClosed, forKey: "keepRunningWhenWindowClosed") }
    }
    var notificationsEnabled: Bool {
        didSet { UserDefaults.standard.set(notificationsEnabled, forKey: "notificationsEnabled") }
    }
    var appearanceMode: AppearanceMode {
        didSet { UserDefaults.standard.set(appearanceMode.rawValue, forKey: "appearanceMode") }
    }
    var marketAutoRefresh: Bool {
        didSet { UserDefaults.standard.set(marketAutoRefresh, forKey: "marketAutoRefresh") }
    }
    var deepseekBaseURL: String {
        didSet { UserDefaults.standard.set(deepseekBaseURL, forKey: "deepseekBaseURL") }
    }
    var deepseekModel: String {
        didSet { UserDefaults.standard.set(deepseekModel, forKey: "deepseekModel") }
    }
    var hasDeepSeekKey: Bool = false

    func readDeepSeekKey() -> String {
        KeychainStore.loadDeepSeekKey()
    }

    @discardableResult
    func saveDeepSeekKey(_ key: String) -> Bool {
        let ok = KeychainStore.saveDeepSeekKey(key)
        hasDeepSeekKey = !KeychainStore.loadDeepSeekKey().isEmpty
        return ok
    }

    enum AppearanceMode: String, CaseIterable, Identifiable {
        case system
        case light
        case dark

        var id: String { rawValue }
        var label: String {
            switch self {
            case .system: "跟随系统"
            case .light: "浅色模式"
            case .dark: "深色模式"
            }
        }

        var nsAppearance: NSAppearance? {
            switch self {
            case .system: nil
            case .light: NSAppearance(named: .aqua)
            case .dark: NSAppearance(named: .darkAqua)
            }
        }
    }

    private init() {
        let defaults = UserDefaults.standard
        if defaults.object(forKey: "useChinaMarketColors") == nil {
            defaults.set(true, forKey: "useChinaMarketColors")
        }
        if defaults.object(forKey: "keepRunningWhenWindowClosed") == nil {
            defaults.set(true, forKey: "keepRunningWhenWindowClosed")
        }
        if defaults.object(forKey: "notificationsEnabled") == nil {
            defaults.set(true, forKey: "notificationsEnabled")
        }
        if defaults.object(forKey: "marketAutoRefresh") == nil {
            defaults.set(true, forKey: "marketAutoRefresh")
        }
        self.useChinaMarketColors = defaults.bool(forKey: "useChinaMarketColors")
        self.keepRunningWhenWindowClosed = defaults.bool(forKey: "keepRunningWhenWindowClosed")
        self.notificationsEnabled = defaults.bool(forKey: "notificationsEnabled")
        self.marketAutoRefresh = defaults.bool(forKey: "marketAutoRefresh")
        self.deepseekBaseURL = defaults.string(forKey: "deepseekBaseURL") ?? "https://api.deepseek.com/v1"
        self.deepseekModel = defaults.string(forKey: "deepseekModel") ?? "deepseek-chat"
        let rawMode = defaults.string(forKey: "appearanceMode") ?? AppearanceMode.system.rawValue
        self.appearanceMode = AppearanceMode(rawValue: rawMode) ?? .system
        self.hasDeepSeekKey = !KeychainStore.loadDeepSeekKey().isEmpty
    }
}
