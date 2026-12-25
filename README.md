# ETF Lab · 指数与基金走势预测台账

自动预测中美核心指数与场内外基金未来 **5 / 10 / 20** 个交易日走势，每天收盘冻结预测结果，并在到期后统计真实准确率。

- **在线看板**：[https://zhouweiwei18.github.io/etf-lab/](https://zhouweiwei18.github.io/etf-lab/)
- **自动更新**：工作流 [forecast-hub.yml](.github/workflows/forecast-hub.yml) 每个工作日北京时间 `16:15`（A 股/ETF）、`22:30`（场外基金）、次日 `06:30`（美股）自动拉取收盘数据、结算到期准确率、冻结新预测并更新网页。另在北京时间 19:45、次日 03:45 和 08:15 补偿，实际启动时间受 GitHub 排队影响。
- **行情异常**：实时更新先重试，再隔离异常标的和依赖。正常标的继续记账，部分失败时保留上一版完整看板，详见[运行维护](docs/README.md#运行维护)。

## 看懂三个结果

- **查看走势**　点图上方的 T+5、T+10 或 T+20 可切换周期。百分比是预期收益，图下可看参考价与历史误差区间。
- **预测涨跌**　看各标的最新收盘日和 T+5 / 10 / 20 方向。强信号不保证命中，收益方向冲突时观望。
- **到期对错**　默认展示每日预测与结果。迟发单列，按时冻结、已到期的正式模型才计分。
- **能力变化**　展开预测能力对照，看同日基准和概率误差。按标的比较前后各 20 个非重叠窗口，证据不足时不判进步。可下载滚动复盘。

应用版本 v1.0.0。新增 **未来 10/20 日波动风险预警 (`volrisk-v1`)** 与并行校准方向 **`forecasthub-v2`**（A 股宽基与黄金按实证收缩校准，美股与科创50 诚实观望）。详见[实证与波动风险报告](docs/research/v2-vol-risk.md)、[年度选模测试](docs/research/annual-selection.md)与[评估与复现](docs/research/forecast-trust.md)。正式方向台账仍保留 `forecasthub-v1` 不变。

## 默认跟踪标的

在 [watchlist.json](forecast_hub/watchlist.json) 中维护，可随时增删：

- **美股指数**：纳斯达克100 (`US.NDX`)、标普500 (`US.SPX`)
- **A 股指数**：上证100 (`CN.000132`)、沪深300 (`CN.000300`)、创业板指 (`CN.399006`)、科创50 (`CN.000688`)
- **黄金基金**：华安黄金ETF (`SH.518880`)、华安黄金ETF联接A (`FUND.000216`)

## 常用命令

```sh
# 1. 拉取最新行情、结算台账并生成离线看板（输出至 data/forecast_hub_site/index.html）
.venv/bin/python -B scripts/update_forecast_hub.py --refresh

# 2. 重放当前自选池，保存行情快照、逐日结果和摘要
.venv/bin/python -B scripts/run_watchlist_audit.py

# 可选，扩展 14 标的研究池
.venv/bin/python -B scripts/run_blind_backtest.py

# 3. 运行单元测试（含防未来函数校验）
.venv/bin/python -B -m unittest discover -s tests -v
```

- **可选大模型对比**：在仓库 Secrets 配置 `FORECAST_LLM_API_KEY`（可选 `FORECAST_LLM_BASE_URL`、`FORECAST_LLM_MODEL`），即可每日独立研判并同台统计命中率。
- **更多说明**：[方法与数据源](docs/research/index-fund-forecast-hub.md) · [文档中心](docs/README.md) · [更新日志](CHANGELOG.md)

> 仅用于个人量化研究与历史准确率核验，不构成任何投资建议。
