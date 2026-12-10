# ETF Lab · 个人 ETF 量化投资实验室

<p align="center">
  <strong>专为 Apple Silicon Mac 打造的本地化 ETF 日线回测、5 分钟回放、模拟账本与 AI 辅助研判桌面应用</strong>
</p>

<p align="center">
  <a href="https://github.com/zhouweiwei18/agent-demo/releases/latest">
    <img src="https://img.shields.io/github/v/release/zhouweiwei18/agent-demo?display_name=tag&label=Release&color=0A7EA4" alt="Latest Release" />
  </a>
  <img src="https://img.shields.io/badge/Platform-macOS%2014.0%2B%20(Apple%20Silicon)-1D1D1F" alt="macOS Apple Silicon" />
  <img src="https://img.shields.io/badge/Backend-Python%203.12%20%2B%20FastAPI-3776AB" alt="Python 3.12" />
  <img src="https://img.shields.io/badge/UI-SwiftUI%20Native-F05138" alt="SwiftUI" />
  <img src="https://img.shields.io/badge/Tests-50%20Passed-2EA44F" alt="Tests 50 Passed" />
</p>

---

## 简介

**ETF Lab（ETF 量化实验室）** 是一套面向个人研究与模拟验证的本地量化系统：前端采用 **原生 SwiftUI** 桌面应用，内嵌受本地 Bearer 鉴权与 SSE 实时事件流驱动的 **Python 3.12 + SQLite** 引擎，提供从公开行情快照同步、沙箱隔离历史回测，到严格时点控制的模拟交易与分红对账全流程能力。

> **定位说明**：系统按《MVP 开发与验收规格 v1.0》推进，内置数据隔离、沙箱权限限制与账本自动对账冻结机制，适用于工程验证、历史研究与合规接入后的在线模拟演练。

---

## 下载与安装（macOS Apple Silicon）

### 方式一：直接下载安装包（推荐）

前往 [GitHub Releases 最新版本](https://github.com/zhouweiwei18/agent-demo/releases/latest) 下载 `ETF-Lab-v0.1.0-arm64.dmg`（或直链：[ETF-Lab-v0.1.0-arm64.dmg](https://github.com/zhouweiwei18/agent-demo/releases/download/v0.1.0/ETF-Lab-v0.1.0-arm64.dmg)）。

1. 可选：下载同页发布的 `SHA256SUMS.txt` 并校验镜像完整性：
   ```sh
   shasum -a 256 -c SHA256SUMS.txt
   ```
2. 双击打开 `.dmg`，将 **「ETF 量化实验室」** 拖入 **「应用程序」**（`/Applications`）。
3. **首次打开说明（Ad-hoc 本地签名）**：本镜像使用本机 ad-hoc 签名打包，未经过 Apple 开发者公证；若 macOS 提示“无法验证开发者”，可执行以下命令移除隔离属性后打开，或在 **「系统设置 → 隐私与安全性」** 中点击「仍要打开」：
   ```sh
   xattr -cr "/Applications/ETF 量化实验室.app"
   ```
4. **本地数据目录**：所有快照、SQLite 在线账本与研究报告均持久化于 `~/Library/Application Support/ETF Lab/`，升级或重装应用不会丢失既有账户与实验记录。

### 系统要求

- **硬件与系统**：Apple Silicon Mac（M1/M2/M3/M4 系列），`macOS 14.0+`
- **应用内即开即用**：`.dmg` 已内置锁定版本的 Python 3.12 运行时与全部依赖，无需单独安装 Python 环境。

---

## 核心特性

- **原生 SwiftUI 桌面工作台（7 大视图）**
  - **工作台**：引擎健康状态、账户净值曲线、告警聚合与近期回测概览（含缺失日与实际估值截止日提示）。
  - **行情与 AI 预测**：自选标的实时行情、分时与日线交互、无未来函数滚动定量预测与命中率复盘。
  - **回测实验室**：支持日线近似（`daily`）与 5 分钟逐 Bar 回放（`replay`），提供完整净值图表、逐笔成交导出与同模式同区间多任务横向对比。
  - **数据快照库**：支持拖放导入与字段级校验（内容哈希防并发覆盖、任务级 SHA-256 校验），并支持一键同步公开研究快照。
  - **模拟交易 / 策略中心 / 系统与健康**：按账户启停策略、查看持仓/冻结/现金流水/分红权益、实时日志流、对账异常冻结告警与每日自动备份校验。
- **严谨的账本与防未来函数设计**
  - **单事务 ACID 账本**：模拟成交、佣金、现金流水、持仓批次（`lot`）、资金/份额冻结与 Bar 消费在同一 SQLite 事务内提交，启动与盘后自动对账，发现差额自动冻结相关账户。
  - **分红与资金时点控制**：支持登记（`registered`）、除息应收（`receivable`）、到账（`paid`）三阶段权益会计，并严格校验 `effective` 到账时间，防止未到账分红提前进入早盘买力；支持登记日停机后的历史持仓幂等补记。
  - **独立买入持有基准**：策略与基准各自独立建仓、独立计费，并在报告中披露基准实际建仓日（`entry_day`）与仓位投入比例（`invested_ratio`）。
  - **macOS 进程沙箱隔离**：研究子进程通过 `/usr/bin/sandbox-exec` 禁用网络访问，且只允许读写当次实验目录，无法访问在线账本与密钥。
- **本地定量模型 + DeepSeek 研判（密钥不落盘）**
  - 纯 Python 滚动 Walk-Forward 定量模型（严格仅使用历史复权序列，不引入未来函数，并与到期复权收益同口径核验）。
  - 可选配置 DeepSeek API，Key 仅保存在 macOS **Keychain**，不写入 SQLite 或日志；对模型返回执行结构化校验，缺依据时不给出虚高评级。
- **在线准入与审计门禁**
  - 区分历史研究与在线实盘模拟：在线撮合只消费 `inferred=false` 且经三日行情质量门禁的观测数据，要求买卖双窗口心跳、盘后对账与完整窗口覆盖。

---

## 系统架构

```mermaid
flowchart LR
    UI["macOS SwiftUI App<br/>(macos/ETFLabApp)"] -->|"Bearer Auth + JSON / SSE"| API["FastAPI Local Engine<br/>(etflab/api.py + desktop.py)"]
    API -->|"enqueue commands / jobs"| DB[("SQLite WAL Ledger<br/>(online.db)")]
    API -->|"SSE EventBus"| UI
    SCH["Scheduler & Worker<br/>(__main__.py + service.py + worker.py)"] -->|"process_day / reconcile / backup"| DB
    SCH -->|"spawn sandbox-exec<br/>(no network, scoped IO)"| SUB["Isolated Study Runner<br/>(etflab/study.py -> book.db)"]
    FEED["Market Feed & Snapshots<br/>(online-feed.json / snapshots/)"] --> SCH
    FEED --> SUB
```

| 目录 / 模块 | 职责说明 |
| --- | --- |
| `etflab/domain.py`, `ledger.py`, `schema.sql` | 交易时段、规则校验、撮合、三阶段分红、估值与 SQLite 事务账本 |
| `etflab/market.py`, `admission.py`, `online.py`, `audit.py` | 观测版本存储、三日/二十日准入质量评估、在线调度执行与审计 |
| `etflab/strategies.py`, `study.py`, `performance.py`, `snapshot.py` | 策略评估、日线/分钟回放引擎、绩效指标与在线清单冻结 |
| `etflab/public_market.py`, `ai_predictor.py`, `deepseek_client.py` | 公开行情适配、研究快照同步、滚动定量预测与 DeepSeek 研判 |
| `etflab/api.py`, `desktop.py`, `events.py`, `service.py`, `worker.py`, `snapshots_service.py` | 受鉴权 HTTP/SSE 服务、引擎宿主、任务队列与沙箱子进程管理 |
| `macos/ETFLabApp/` | 原生 macOS SwiftUI 客户端（macOS 14.0+） |
| `scripts/` | 样本探针、历史冻结、分红核对、在线审计与 DMG 打包脚本 |
| `tests/` | 覆盖账本、隔离沙箱、准入审计、API 与 AI 模块的自动化测试（50 项） |

---

## 内置策略与标的范围

### 首批支持标的与模拟费率

| 证券代码 | 名称 | 回转规则 | 申报与价步 | 模拟费率口径 |
| --- | --- | --- | --- | --- |
| `SH.510300` | 华泰柏瑞沪深 300 ETF | T+1（当日买入次日可卖） | 100 份整数倍，最小变动 0.001 元，±10% 涨跌幅 | 全包佣金 3 bps，最低 ¥5/单，默认滑点 5 bps |
| `SZ.159934` | 易方达黄金 ETF | T+0（当日竞价买入确认后可卖） | 100 份整数倍，最小变动 0.001 元，±10% 涨跌幅 | 全包佣金 3 bps，最低 ¥5/单，默认滑点 5 bps |

> 注意：`SZ.159934` 于 `2025-09-19` 发生份额合并（比例 `0.948126035`），当前公开研究同步默认从该事件之后起算。完整规则与公告来源见 [MARKET_RULES.md](MARKET_RULES.md)。

### 内置研究策略

- **`momentum-v1`（ETF 动量轮动）**：每周最后一个交易日基于 120 日均线趋势过滤与 60 日动量排序，最高 80% 仓位配置领先标的。
- **`trend-v1`（ETF 趋势跟踪）**：基于 `SH.510300` 收盘相对 120 日均线位置，带 5% 仓位偏离容忍带以减少无效换手。
- **`monthly-v1`（固定周期定投）**：每月初首个交易日对 `SH.510300` 执行固定上限（¥5,000）买入。

---

## 开发者指南

### 1. 环境准备

```sh
uv sync --locked --python 3.12 --extra market --extra rq
```

### 2. 运行自动化测试

```sh
PYTHONDONTWRITEBYTECODE=1 ETFLAB_TEST_MAC_ISOLATION=1 .venv/bin/python -m unittest discover -s tests -v
```

### 3. 命令行回测、调度与备份

```sh
# 冻结行情快照并运行日线近似研究（分钟回放将 daily 替换为 replay）
uv run --no-sync python -m etflab daily data/snapshot.json data/study.db monthly 2026-11-02 2026-12-09

# 由已审核的在线清单冻结历史快照（包含预热区间）
uv run --no-sync python -m scripts.freeze_history <预热开始日> <结束日> <带时区截止时刻> <新快照路径> --root data

# 启动独立调度进程（Ctrl+C 停止，再次运行自动恢复）
uv run --no-sync python -m etflab schedule --root data

# 生成并校验在线账本一致性备份（需提前创建目标目录）
uv run --no-sync python -m etflab backup data/online.db data/backup-20261209.db
```

### 4. 从源码构建 macOS 客户端与 DMG 镜像

```sh
# 编译 SwiftUI 客户端
swift build --package-path macos/ETFLabApp

# 打包为独立 Apple Silicon 安装镜像（输出至 versions/ 目录）
.venv/bin/python scripts/build_macos_app.py
```

---

## 盘中验收与合规说明

- **数据合规边界**：东方财富公开服务协议对行情复制与留存列出许可要求；在取得覆盖本项目标的的原始数据留存许可前，仅可运行离线研究与公开样本演练。
- 取得授权后，可在已核实交易日 `09:20–10:15:30` 运行盘中采集、质量汇总与三日/二十日闭环审计：
  - `python -m scripts.observe_eastmoney <交易日> <原始证据文件> --retention-evidence <授权出处>`
  - `python -m scripts.market_quality <连续交易日> --root data`
  - `python -m etflab arm-trial <未来交易日> --root data`（单次 1 手 `SH.510300` 试单）
  - `python -m scripts.audit_online <连续交易日> --root data --account <账户> --raw <原始响应文件>`

---

## 延伸文档

- [应用架构说明](ARCHITECTURE.md)
- [首批 ETF 交易规则核对](MARKET_RULES.md)
- [策略研究与核对记录](STRATEGY_RESEARCH.md)
- [实施与验收进度](TASKS.md)

## 免责声明

本项目仅用于量化工程架构验证、历史回测方法研究与模拟交易演练。历史回测及定量模型预测结果不代表未来表现，不构成任何投资建议。
