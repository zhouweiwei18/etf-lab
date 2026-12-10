import AppKit
import SwiftUI

struct SettingsView: View {
    @Bindable var store: AppStore
    @State private var prefs = Preferences.shared
    @State private var selectedTab: SettingsTab = .general
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    enum SettingsTab: String, CaseIterable, Identifiable {
        case general = "通用"
        case ai = "AI 模型 (DeepSeek)"
        case display = "显示与配色"
        case storage = "数据目录"

        var id: String { rawValue }

        var symbol: String {
            switch self {
            case .general: "gearshape"
            case .ai: "sparkles"
            case .display: "paintpalette"
            case .storage: "externaldrive"
            }
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            GlassSegmentedControl(
                title: "设置分类",
                selection: $selectedTab,
                options: SettingsTab.allCases,
                label: { $0.rawValue },
                symbol: { $0.symbol }
            )
            .frame(maxWidth: 520)
            .padding(.horizontal, 18)
            .padding(.top, 14)
            .padding(.bottom, 10)

            Divider()

            Group {
                switch selectedTab {
                case .general:
                    generalTab
                case .ai:
                    DeepSeekSettingsForm(store: store)
                case .display:
                    displayTab
                case .storage:
                    storageTab
                }
            }
            .transition(reduceMotion ? .identity : .opacity)
            .animation(GlassTokens.animation(GlassTokens.smoothSpring, reduceMotion: reduceMotion), value: selectedTab)
        }
        .frame(width: 600, height: 400)
    }

    private var generalTab: some View {
        Form {
            Toggle("关闭主窗口后保持本地引擎后台运行", isOn: $prefs.keepRunningWhenWindowClosed)
            Text("开启后，点击红叉关闭窗口不会中断正在执行的沙箱回测或调度心跳，可从菜单栏图标随时唤回。")
                .font(.caption)
                .foregroundStyle(.secondary)

            Toggle("回测完成或账本异常时发送 macOS 通知", isOn: $prefs.notificationsEnabled)
                .onChange(of: prefs.notificationsEnabled) { _, enabled in
                    if enabled { store.requestNotificationPermissionIfAppropriate() }
                }
        }
        .formStyle(.grouped)
    }

    private var displayTab: some View {
        Form {
            LabeledContent("外观主题") {
                GlassSegmentedControl(
                    title: "外观主题",
                    selection: $prefs.appearanceMode,
                    options: Preferences.AppearanceMode.allCases,
                    label: { $0.label }
                )
                .frame(width: 260)
            }
            .onChange(of: prefs.appearanceMode) { _, mode in
                NSApp.appearance = mode.nsAppearance
            }

            Toggle("使用 A 股习惯（红涨绿跌）", isOn: $prefs.useChinaMarketColors)
            Text("关闭后将切换为国际习惯（绿涨红跌），所有收益率同时保留正负号标识。")
                .font(.caption)
                .foregroundStyle(.secondary)
        }
        .formStyle(.grouped)
    }

    private var storageTab: some View {
        Form {
            LabeledContent("运行数据目录") {
                Text(store.supervisor.dataDirectory.path)
                    .font(.caption)
                    .textSelection(.enabled)
            }
            GlassContainer(spacing: 8) {
                HStack(spacing: 8) {
                    Button("打开数据目录") { store.openDataFolder() }
                        .liquidGlassButton(.regular)
                    Button("打开日志目录") { store.openLogsFolder() }
                        .liquidGlassButton(.regular)
                }
            }
        }
        .formStyle(.grouped)
    }
}

struct DeepSeekSettingsForm: View {
    @Bindable var store: AppStore
    @State private var prefs = Preferences.shared
    @State private var deepseekKeyInput = ""
    @State private var keyStatusMessage: String?
    @State private var keyStatusIsError = false
    @State private var isTestingKey = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private var trimmedKey: String {
        deepseekKeyInput.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    var body: some View {
        Form {
            SecureField("DeepSeek API Key", text: $deepseekKeyInput, prompt: Text("sk-..."))
            Text(prefs.hasDeepSeekKey ? "已配置密钥。留空可测试已保存的密钥，输入新密钥可替换。" : "粘贴密钥后点击「保存密钥」，保存位置为本机 macOS 钥匙串。")
                .font(.caption)
                .foregroundStyle(.secondary)

            Picker("推理模型", selection: $prefs.deepseekModel) {
                Text("deepseek-chat（标准极速）").tag("deepseek-chat")
                Text("deepseek-reasoner（深度推理 R1）").tag("deepseek-reasoner")
            }

            TextField("API Base URL", text: $prefs.deepseekBaseURL)

            GlassContainer(spacing: 8) {
                HStack(spacing: 8) {
                    Button("保存密钥") {
                        if prefs.saveDeepSeekKey(deepseekKeyInput) {
                            deepseekKeyInput = ""
                            keyStatusMessage = "已保存至 macOS 钥匙串"
                            keyStatusIsError = false
                        } else {
                            keyStatusMessage = "无法保存到 macOS 钥匙串，请检查登录钥匙串是否已解锁"
                            keyStatusIsError = true
                        }
                    }
                    .liquidGlassButton(.prominent)
                    .disabled(isTestingKey || trimmedKey.isEmpty)

                    Button(isTestingKey ? "正在测试…" : "测试连通性") {
                        testDeepSeek()
                    }
                    .liquidGlassButton(.regular)
                    .disabled(isTestingKey || (trimmedKey.isEmpty && !prefs.hasDeepSeekKey))

                    if prefs.hasDeepSeekKey {
                        Button("清除密钥", role: .destructive) {
                            if prefs.saveDeepSeekKey("") {
                                deepseekKeyInput = ""
                                keyStatusMessage = "已清除钥匙串中的密钥"
                                keyStatusIsError = false
                            } else {
                                keyStatusMessage = "无法清除密钥，请检查 macOS 钥匙串访问权限"
                                keyStatusIsError = true
                            }
                        }
                        .liquidGlassButton(.destructive)
                        .disabled(isTestingKey)
                    }
                }
            }

            if let keyStatusMessage {
                Text(keyStatusMessage)
                    .font(.caption)
                    .foregroundStyle(keyStatusIsError ? Color(nsColor: .systemRed) : Color(nsColor: .systemGreen))
                    .transition(reduceMotion ? .identity : .opacity)
            }
        }
        .animation(GlassTokens.animation(GlassTokens.snappySpring, reduceMotion: reduceMotion), value: keyStatusMessage)
        .formStyle(.grouped)
    }

    private func testDeepSeek() {
        guard let client = store.client else {
            keyStatusMessage = "请等待本地引擎启动后再测试"
            keyStatusIsError = true
            return
        }
        let key = trimmedKey.isEmpty ? prefs.readDeepSeekKey() : trimmedKey
        guard !key.isEmpty else {
            keyStatusMessage = "无法读取已保存的密钥，请检查钥匙串权限或重新输入"
            keyStatusIsError = true
            return
        }
        let model = prefs.deepseekModel
        let baseURL = prefs.deepseekBaseURL
        isTestingKey = true
        keyStatusMessage = nil
        Task {
            defer { isTestingKey = false }
            do {
                let res = try await client.testDeepSeekConnection(
                    apiKey: key,
                    baseURL: baseURL,
                    model: model
                )
                keyStatusMessage = "连接成功（\(res.model)）"
                keyStatusIsError = false
            } catch {
                keyStatusMessage = error.localizedDescription
                keyStatusIsError = true
            }
        }
    }
}
