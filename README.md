# 个人 ETF 量化投资实验室

本地日线研究、分钟回放与在线模拟。开发按桌面《MVP 开发与验收规格 v1.0》推进。当前完成到账本、策略计算、日线近似研究和一笔真实历史分钟回放的验证。

## 本地测试

```sh
uv sync --locked --python 3.12 --extra market --extra rq
uv run --no-sync python -m unittest discover -s tests -v
```

## 历史行情烟测

仅在允许采集和留存的目录运行。新浪分钟是近期样本，历史烟测脚本限定在已取得的 2026-12-08 和 2026-12-09 样本。所用分钟到达时刻为推定值。

```sh
uv run --no-sync python -m scripts.probe_market data/probe
uv run --no-sync python -m scripts.replay_sample data/probe/sh510300-sina-day.csv data/probe/sh510300-sina-5m.jsonp data/replay.db 2026-12-08
```

## 日线近似研究

```sh
uv run --no-sync python -m etflab daily data/snapshot.json data/study.db monthly 2026-11-02 2026-12-09
```

研究接受单独冻结的 JSON 快照。包含 `listed` 白名单和上市日、`rules` 带有效期的标的规则、`unsupported_actions` 仍未支持的权益事件日期，以及按交易日递增的 `sessions`。会话的 `market` 为标的键到日线的映射，按 `available` 时刻使用；价格使用十进制字符串，`close` 为未复权收盘，`adjusted` 为该时点可用的收益序列。开盘委托还需 `open`、`open_verified`、`reference`、`lower`、`upper` 与 `tradable`。完整最小输入可参考集成测试。研究输出到独立的新数据库。

已有审核后的行情清单时，可用 `python -m scripts.freeze_history <预热开始日> <结束日> <带时区的截止时点> <新快照路径> --root data` 生成快照。快照包含预热交易日，报告区间仍由回测参数指定。

## 本地管理与调度

Apple Silicon Mac（macOS 14.0+）可从安装镜像将「ETF 量化实验室」拖入「应用程序」。打开原生桌面应用后会在本地托管调度与受鉴权引擎，在同一窗口内直接完成工作台监控、数据快照拖放导入与校验、历史回测与交互式净值图表分析、多任务横向对比、按账户模拟交易、策略管理、内置实时日志查看与手动备份。默认数据目录位于 `~/Library/Application Support/ETF Lab/`，更换或升级应用版本时继续读取原有账户、快照与研究报告。

在现有锁定的 Python 3.12 环境与 Xcode Swift 工具链下运行打包命令，默认输出到项目 `versions/` 目录（也可额外传入自定义 `.dmg` 路径）。

```sh
.venv/bin/python scripts/build_macos_app.py
```

### 命令行运行与回测

可通过命令行独立启动调度进程或运行离线研究。使用 Ctrl+C 停止，再运行同一命令即可恢复。

```sh
uv run --no-sync python -m etflab schedule --root data
```

将已确认的研究快照放到 `data/snapshots/`，可通过桌面端「数据快照库」直接拖入导入并提交回测；调度串行启动隔离研究进程，实验结果存放在 `data/studies/<任务号>/`。命令行分钟回放使用 `replay`。每个标的当日记录增加 `reference_verified`、`minutes`，分钟事件包含 `end`、`low`、`high`、`close`、`volume`、`status_known`、`complete` 和可选的 `available`。

在原生桌面端或命令行完成回测后可查看净值、基准指标、超额收益与成交明细；已完成任务支持同模式同区间横向对比。

备份至新文件，再用独立目录检查恢复状态。恢复到现有生产目录应在桌面应用和调度进程均已停止后进行。

```sh
uv run --no-sync python -m etflab backup data/online.db data/backup-20261209.db
uv run --no-sync python -m etflab backup data/backup-20261209.db data/restore-check/online.db
```

第二条命令需要先创建 `data/restore-check`。调度每个运行日 18:00 后生成一次经过完整性校验的备份，在系统页留下结果。

## 盘中验收

东方财富公开服务协议限制复制行情，当前尚无覆盖本项目的原始数据留存许可。收到确认后，方可在已核实交易日 09:20–10:15:30 运行 `python -m scripts.observe_eastmoney <已核实交易日> <新证据文件> --retention-evidence <授权出处>`。加上 `--root data --contract <核验文件>` 可在保存原始响应后即时规范化。缺少停复牌状态、盘前参考价、完整性证明或超时的响应拒绝进入撮合。 [东方财富服务协议](https://about.eastmoney.com/home/protocol)

使用 `python -m scripts.market_quality <连续交易日> --root data` 汇总覆盖率、P95 和修订。需在在线验收中主动生成小额试单时，可用 `python -m etflab arm-trial <未来交易日> --root data` 登记独立模拟账户。这只登记计划，前一交易日仍须生成有效信号，并通过行情和时点检查。计划只针对指定交易日，最多买入一手 510300，模拟资本为 2,000 元。

使用 `python -m scripts.audit_online <连续交易日> --root data --account <验收账户> --raw <原始响应文件>` 对账。多个账户或文件可重复传入相关选项。连续 20 日观察使用 `--stable`，同时逐日传入之前三天的 `--launch-session`，并指定 `--launch-account`，审计会重核这段三日闭环。当前真实盘中验收仍待执行。
