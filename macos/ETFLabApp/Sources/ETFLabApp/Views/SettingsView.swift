import AppKit
import SwiftUI

struct SettingsView: View {
    @Bindable var store: AppStore
    @State private var prefs = Preferences.shared
    var body: some View {
        TabView {
            generalTab
                .tabItem { Label("通用", systemImage: "gearshape") }
            DeepSeekSettingsForm(store: store)
                .tabItem { Label("AI 模型 (DeepSeek)", systemImage: "sparkles") }
            displayTab
                .tabItem { Label("显示与配色", systemImage: "paintpalette") }
            storageTab
                .tabItem { Label("数据目录", systemImage: "externaldrive") }
        }
        .frame(width: 540, height: 350)
        .padding(16)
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
            Picker("外观主题", selection: $prefs.appearanceMode) {
                ForEach(Preferences.AppearanceMode.allCases) { mode in
                    Text(mode.label).tag(mode)
                }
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
            HStack {
                Button("打开数据目录") { store.openDataFolder() }
                Button("打开日志目录") { store.openLogsFolder() }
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

            HStack {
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
                .buttonStyle(.borderedProminent)
                .disabled(isTestingKey || trimmedKey.isEmpty)

                Button(isTestingKey ? "正在测试…" : "测试连通性") {
                    testDeepSeek()
                }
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
                    .disabled(isTestingKey)
                }
            }

            if let keyStatusMessage {
                Text(keyStatusMessage)
                    .font(.caption)
                    .foregroundStyle(keyStatusIsError ? Color(nsColor: .systemRed) : Color(nsColor: .systemGreen))
            }
        }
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
