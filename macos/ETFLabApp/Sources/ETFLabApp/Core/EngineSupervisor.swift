import AppKit
import Darwin
import Foundation
import Observation
import Security

@MainActor
@Observable
final class EngineSupervisor {
    enum EngineState: Equatable {
        case stopped
        case starting(String)
        case running(port: UInt16, pid: Int32)
        case stopping
        case failed(String)
        case lockedByAnotherInstance

        var isRunning: Bool {
            if case .running = self { return true }
            return false
        }

        var label: String {
            switch self {
            case .stopped: "引擎已停止"
            case .starting(let msg): msg
            case .running(let port, _): "引擎运行中 · 127.0.0.1:\(port)"
            case .stopping: "正在安全停机…"
            case .failed(let msg): "启动异常：\(msg)"
            case .lockedByAnotherInstance: "数据目录已被另一份应用打开"
            }
        }
    }

    private(set) var state: EngineState = .stopped
    private(set) var token: String = ""
    private(set) var port: UInt16?
    let dataDirectory: URL

    var logsDirectory: URL {
        dataDirectory.appendingPathComponent("Logs", isDirectory: true)
    }

    var snapshotsDirectory: URL {
        dataDirectory.appendingPathComponent("snapshots", isDirectory: true)
    }

    private var process: Process?
    private var leasePipe: Pipe?
    private var runDirectory: URL?
    private var monitorTask: Task<Void, Never>?
    private var lockFD: Int32 = -1
    private var isStopping = false
    private let overridePython: URL?
    private let overrideAppDir: URL?
    var onReady: ((UInt16, String) -> Void)?
    var onStopped: (() -> Void)?

    init(dataDirectory: URL, overridePython: URL? = nil, overrideAppDir: URL? = nil) {
        self.dataDirectory = dataDirectory
        self.overridePython = overridePython
        self.overrideAppDir = overrideAppDir
    }

    func acquireDirectoryLock() -> Bool {
        if lockFD >= 0 { return true }
        do {
            try FileManager.default.createDirectory(at: dataDirectory, withIntermediateDirectories: true)
            let fd = Darwin.open(
                dataDirectory.appendingPathComponent("desktop.lock").path,
                O_CREAT | O_RDWR | O_CLOEXEC,
                0o600
            )
            guard fd >= 0 else {
                state = .failed("无法打开数据目录锁文件")
                return false
            }
            guard flock(fd, LOCK_EX | LOCK_NB) == 0 else {
                Darwin.close(fd)
                state = .lockedByAnotherInstance
                return false
            }
            lockFD = fd
            try FileManager.default.createDirectory(at: logsDirectory, withIntermediateDirectories: true)
            try FileManager.default.createDirectory(at: snapshotsDirectory, withIntermediateDirectories: true)
            return true
        } catch {
            state = .failed("初始化数据目录失败：\(error.localizedDescription)")
            return false
        }
    }

    func start() {
        guard !isStopping else { return }
        if case .running = state { return }
        if case .starting = state { return }
        guard acquireDirectoryLock() else { return }

        guard let runtime = resolveRuntime() else {
            state = .failed("未找到 Python 3.12 运行时或 etflab 应用模块")
            return
        }

        do {
            let runDir = FileManager.default.temporaryDirectory
                .appendingPathComponent("etflab-engine-\(UUID().uuidString)", isDirectory: true)
            try FileManager.default.createDirectory(at: runDir, withIntermediateDirectories: false)
            self.runDirectory = runDir

            let logFile = logsDirectory.appendingPathComponent("engine.log")
            if !FileManager.default.fileExists(atPath: logFile.path) {
                FileManager.default.createFile(atPath: logFile.path, contents: nil)
            }
            let logHandle = try FileHandle(forWritingTo: logFile)
            defer { try? logHandle.close() }
            try logHandle.seekToEnd()

            let generatedToken = Self.generateToken()
            self.token = generatedToken

            let proc = Process()
            let lease = Pipe()
            let readyFile = runDir.appendingPathComponent("engine.ready")

            proc.executableURL = runtime.python
            proc.currentDirectoryURL = runtime.appDir
            proc.environment = [
                "PATH": "/usr/bin:/bin",
                "PYTHONNOUSERSITE": "1",
                "PYTHONUNBUFFERED": "1",
                "ETFLAB_API_TOKEN": generatedToken,
            ]
            proc.arguments = [
                "-B", "-m", "etflab.desktop", "engine",
                dataDirectory.path, readyFile.path,
            ]
            proc.standardInput = lease
            proc.standardOutput = logHandle
            proc.standardError = logHandle

            try proc.run()
            self.process = proc
            self.leasePipe = lease
            self.port = nil
            self.state = .starting("正在启动账本调度与本地引擎…")

            monitorTask?.cancel()
            monitorTask = Task { [weak self] in
                await self?.monitorStartupAndProcess(readyFile: readyFile, token: generatedToken)
            }
        } catch {
            cleanupRunDir()
            state = .failed(error.localizedDescription)
        }
    }

    func stop() async {
        guard !isStopping else { return }
        guard let proc = process else {
            state = .stopped
            port = nil
            onStopped?()
            return
        }
        isStopping = true
        state = .stopping
        monitorTask?.cancel()
        monitorTask = nil

        if proc.isRunning {
            proc.terminate()
        }
        try? leasePipe?.fileHandleForWriting.close()

        let deadline = Date().addingTimeInterval(8)
        while proc.isRunning && Date() < deadline {
            try? await Task.sleep(for: .milliseconds(100))
        }
        if proc.isRunning {
            kill(proc.processIdentifier, SIGKILL)
            proc.waitUntilExit()
        }

        self.process = nil
        self.leasePipe = nil
        self.port = nil
        cleanupRunDir()
        self.isStopping = false
        self.state = .stopped
        onStopped?()
    }

    func stopSynchronouslyOnQuit() {
        monitorTask?.cancel()
        monitorTask = nil
        if let proc = process {
            if proc.isRunning {
                proc.terminate()
            }
            try? leasePipe?.fileHandleForWriting.close()
            let deadline = Date().addingTimeInterval(8)
            while proc.isRunning && Date() < deadline {
                Thread.sleep(forTimeInterval: 0.05)
            }
            if proc.isRunning {
                kill(proc.processIdentifier, SIGKILL)
            }
        }
        process = nil
        leasePipe = nil
        port = nil
        cleanupRunDir()
        if lockFD >= 0 {
            flock(lockFD, LOCK_UN)
            Darwin.close(lockFD)
            lockFD = -1
        }
        state = .stopped
    }

    private func monitorStartupAndProcess(readyFile: URL, token: String) async {
        let deadline = Date().addingTimeInterval(20)
        var published = false

        while !Task.isCancelled {
            guard let proc = process else { return }
            if !proc.isRunning {
                let code = proc.terminationStatus
                self.process = nil
                self.leasePipe = nil
                self.port = nil
                cleanupRunDir()
                if !isStopping {
                    state = .failed("引擎意外退出（退出码 \(code)），请检查日志")
                    onStopped?()
                }
                return
            }

            if !published {
                if let data = try? Data(contentsOf: readyFile),
                   let info = try? JSONDecoder().decode(EngineReadyInfo.self, from: data) {
                    published = true
                    self.port = info.port
                    self.state = .running(port: info.port, pid: info.pid)
                    onReady?(info.port, token)
                } else if Date() > deadline {
                    await stop()
                    state = .failed("引擎启动超时（20 秒内未就绪），请检查日志")
                    return
                }
            }

            try? await Task.sleep(for: .milliseconds(150))
        }
    }

    private func cleanupRunDir() {
        if let dir = runDirectory {
            try? FileManager.default.removeItem(at: dir)
            runDirectory = nil
        }
    }

    private struct EngineReadyInfo: Codable {
        let port: UInt16
        let pid: Int32
    }

    private struct RuntimePaths {
        let python: URL
        let appDir: URL
    }

    private func resolveRuntime() -> RuntimePaths? {
        let fm = FileManager.default
        if let py = overridePython, let app = overrideAppDir,
           fm.isExecutableFile(atPath: py.path),
           fm.fileExists(atPath: app.appendingPathComponent("etflab/api.py").path) {
            return RuntimePaths(python: py, appDir: app)
        }

        if let res = Bundle.main.resourceURL {
            let bundledPython = res.appendingPathComponent("Python/bin/python3.12")
            let bundledApp = res.appendingPathComponent("App")
            if fm.isExecutableFile(atPath: bundledPython.path),
               fm.fileExists(atPath: bundledApp.appendingPathComponent("etflab/api.py").path) {
                return RuntimePaths(python: bundledPython, appDir: bundledApp)
            }
        }

        if let envPy = ProcessInfo.processInfo.environment["ETFLAB_PYTHON"],
           let envApp = ProcessInfo.processInfo.environment["ETFLAB_APP_DIR"] {
            let pyURL = URL(fileURLWithPath: envPy)
            let appURL = URL(fileURLWithPath: envApp)
            if fm.isExecutableFile(atPath: pyURL.path),
               fm.fileExists(atPath: appURL.appendingPathComponent("etflab/api.py").path) {
                return RuntimePaths(python: pyURL, appDir: appURL)
            }
        }

        // 开发模式：从当前目录或可执行文件向上查找 .venv 与 etflab
        var candidates: [URL] = [
            URL(fileURLWithPath: fm.currentDirectoryPath),
            Bundle.main.bundleURL,
        ]
        if let exe = Bundle.main.executableURL {
            candidates.append(exe.deletingLastPathComponent())
        }
        for start in candidates {
            var dir = start.standardizedFileURL
            for _ in 0..<8 {
                let venvPy = dir.appendingPathComponent(".venv/bin/python")
                let mod = dir.appendingPathComponent("etflab/api.py")
                if fm.isExecutableFile(atPath: venvPy.path), fm.fileExists(atPath: mod.path) {
                    return RuntimePaths(python: venvPy, appDir: dir)
                }
                let parent = dir.deletingLastPathComponent()
                if parent.path == dir.path { break }
                dir = parent
            }
        }
        return nil
    }

    private static func generateToken() -> String {
        var bytes = [UInt8](repeating: 0, count: 32)
        let status = SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes)
        if status == errSecSuccess {
            return bytes.map { String(format: "%02x", $0) }.joined()
        }
        return UUID().uuidString.replacingOccurrences(of: "-", with: "") + UUID().uuidString.replacingOccurrences(of: "-", with: "")
    }
}
