# 应用架构

原生 macOS 桌面应用（`macos/ETFLabApp/`）通过本地受鉴权 API（`api.py` + `events.py`）向 SQLite 写账户操作及研究任务。调度进程使用本地文件锁，按入队顺序提交账户变更，并通过事件总线即时唤醒与推送 SSE。模拟成交、佣金、现金流水、持仓、冻结与 Bar 消费在同一事务提交。触发重试时依照稳定订单键及消费键判断已提交状态。回测与回放在独立目录使用单独数据库。

委托保存提交时的佣金参数，后续部分成交继续使用该参数。恢复对账比较资金与流水、成交与订单余量、费用、冻结款和份额、按成交推算的持仓，以及对应 Bar 修订的已消费份额。发现差额则冻结账户，系统页保存账面值与应有值。没有佣金参数记录的旧委托保留原冻结金额，无法精确复算该笔历史冻结款。

| 模块 | 用途 |
| --- | --- |
| `domain.py`、`ledger.py`、`schema.sql` | 时刻、规则、撮合、权益、估值与事务账本 |
| `market.py`、`admission.py`、`online.py` | 采集版本存储、在线门槛和调度状态判断 |
| `strategies.py`、`study.py`、`performance.py` | 策略、两种历史模式、同期基准与报告 |
| `service.py`、`worker.py`、`api.py`、`events.py`、`snapshots_service.py`、`desktop.py` | 账户操作、研究子进程、受鉴权 JSON/SSE 引擎接口与桌面宿主 |

在线输入文件位于运行目录的 `online-feed.json`。包含连续交易日历 `calendar` 及来源 `calendar_source`、获准的行情 `source`、三天 `admission_sessions`、逐 Bar 实测 `admission`、带生效期的 `rules`、上市日 `listed` 和按日期组织的 `days`。规则的证据用 `verified` 和 `source` 记录。每个观测包括 `security`、`source`、`start`、`end`、`received`、`available`、价格、成交量、修订号及各项核验状态，必须明确 `inferred=false`。接入方须逐标的数据核验盘前参考价、全天权益和盘后行情。

缺少清单、证据不足或与当前规则冲突时，调度停止相关撮合并留下操作记录。行情清单使用原子文件替换发布。采集端先保存原始响应，再将合格观测追加到 `observations/<交易日>.jsonl`，并在对应的 `.rejected.jsonl` 记录未通过原因。调度可直接读取这些观测，交易日清单须包含当天停复牌与盘前参考价。原始响应与标准化记录通过响应哈希、证券代码、实际接收时间及 Bar 修订哈希关联，盘中证据检查会按该关联核实成交。分钟回放推定的到达时刻只能用于历史实验。

东财核验文件包含 `source`、`timestamp`（`start` 或 `end`）、`shares_per_unit`（根据实测确认 1 或 100）、`completed_after_end`、`verified_at`、`first_day`、`last_day` 和 `timing_evidence`、`volume_evidence`、`retention_evidence`、`completion_evidence`。每天的 `bar_status` 按带时区的 Bar 起点和标的键记录、包含 `verified`、`available`、`source` 和 `halted`。在原始响应收到和状态确认后使用本机实际校验时刻。用历史补录文件跑后续检查无法重建盘中可用时刻。

在线、分钟回放和在线成交审计共用交易窗口的 5 分钟起点。时间或价限无效的记录不会占用首次合格版本。同一可用时刻出现相冲突的首次合格记录时，系统拒绝该时段的 Bar。后续修订保留证据，不改变已撮合结果。分钟报告按标的列明可执行窗口覆盖、缺失或不可用时段及推定到达的输入数量。

研究任务只接受运行目录快照文件名。调度复制并散列输入，macOS 子进程禁用联网，对在线目录中的研究输出以外数据拒绝读取，对结果目录以外拒绝写入。子进程报告落库后可由页面查看。
