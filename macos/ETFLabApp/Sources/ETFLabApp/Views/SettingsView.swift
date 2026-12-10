import AppKit
import SwiftUI

struct SettingsView: View {
    @Bindable var store: AppStore
    @State private var prefs = Preferences.shared
    @State private var deepseekKeyInput = ""
    @State private var keyStatusMessage: String?
    @State private var keyStatusIsError = false
    @State private var isTestingKey = false

    var body: some View {
        TabView {
            generalTab
                .tabItem { Label("通用", systemImage: "gearshape") }
            aiTab
                .tabItem { Label("AI 模型 (DeepSeek)", systemImage: "sparkles") }
            displayTab
                .tabItem { Label("显示与配色", systemImage: "paintpalette") }
            storageTab
                .tabItem { Label("数据目录", systemImage: "externaldrive") }
        }
        .frame(width: 540, height: 350)
        .padding(16)
        .onAppear {
            deepseekKeyInput = prefs.readDeepSeekKey()
        }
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

    private var aiTab: some View {
        Form {
            SecureField("DeepSeek API Key", text: $deepseekKeyInput, prompt: Text("sk-..."))
            Text("API Key 仅加密保存在本机 macOS Keychain（钥匙串），绝不写入数据库或日志文件。")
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
                        keyStatusMessage = prefs.hasDeepSeekKey ? "已安全保存至 macOS Keychain" : "已从 Keychain 清除密钥"
                        keyStatusIsError = false
                    } else {
                        keyStatusMessage = "保存 Keychain 失败"
                        keyStatusIsError = true
                    }
                }
                .buttonStyle(.borderedProminent)

                Button(isTestingKey ? "正在测试…" : "测试连通性") {
                    testDeepSeek()
                }
                .disabled(isTestingKey || deepseekKeyInput.trimmingCharacters(in: .whitespaces).isEmpty)

                if prefs.hasDeepSeekKey {
                    Button("清除密钥", role: .destructive) {
                        deepseekKeyInput = ""
                        prefs.saveDeepSeekKey("")
                        keyStatusMessage = "已清除密钥"
                        keyStatusIsError = false
                    }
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

    private func testDeepSeek() {
        guard let client = store.client else {
            keyStatusMessage = "请等待本地引擎启动后再测试"
            keyStatusIsError = true
            return
        }
        prefs.saveDeepSeekKey(deepseekKeyInput)
        isTestingKey = true
        keyStatusMessage = nil
        Task {
            defer { isTestingKey = false }
            do {
                let res = try await client.testDeepSeekConnection(
                    apiKey: deepseekKeyInput,
                    baseURL: prefs.deepseekBaseURL,
                    model: prefs.deepseekModel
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
