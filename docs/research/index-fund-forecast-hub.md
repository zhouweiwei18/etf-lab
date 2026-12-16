# 指数与基金自动预测台账

`forecast_hub` 是一套面向 **A 股指数、美股指数、场内 ETF 与场外公募基金** 的轻量级走势预测与准确率核验引擎，支持本地运行生成离线看板，也可由 GitHub Actions 每日定时更新并冻结台账。

## 跟踪清单与跨市场数据源

默认跟踪清单位于 [watchlist.json](../../forecast_hub/watchlist.json)，当前包含 8 只关注标的：

| 类别 | 标的与代码 | 历史数据源 | 复权与时间口径 |
| --- | --- | --- | --- |
| 美股指数 | 纳斯达克100 (`US.NDX`)、标普500 (`US.SPX`) | Yahoo Finance (`^NDX`, `^GSPC`) | 交易所本地日期，美东 16:10 后纳入当日收盘 |
| A 股指数 | 上证100 (`CN.000132`)、沪深300 (`CN.000300`)、创业板指 (`CN.399006`)、科创50 (`CN.000688`) | 腾讯日线接口（主备自动切换） | 上海日期，15:05 后纳入当日收盘 |
| 场内 ETF | 华安黄金ETF (`SH.518880`) | 腾讯日线与前复权分页 | 自动将腾讯等差前复权还原为等比全收益 |
| 场外基金 | 华安黄金ETF联接A (`FUND.000216`) | 天天基金 `pingzhongdata` | 按上海时区解析时间戳，按 `equityReturn` 重构复权净值 |

后台辅助序列同步拉取上证指数 (`CN.000001`) 与 `MACRO.VIX`、`MACRO.TNX`、`MACRO.USDCNY`、`MACRO.GOLD`。A 股与国内基金在 `D` 日收盘预测时，仅允许读取**严格早于 `D`** 的美股与全球指标。

## 预测引擎与防作弊台账

- **三专家集成**：[predictor.py](../../forecast_hub/predictor.py) 结合正则化线性专家、去重叠历史相似状态近邻与浅层梯度提升树桩，输出 `T+5 / T+10 / T+20` 上涨概率、预期收益率及 `high / medium / abstain` 把握等级；若概率方向与预期收益符号冲突则自动降为观望。
- **冻结与结算**：[tracker.py](../../forecast_hub/tracker.py) 将每日预测幂等写入 [forecasts.jsonl](../../forecast_hub/records/forecasts.jsonl)，已有记录绝不覆盖，越过下一交易日 `09:30` 补记的预测标记 `late: true`；到期后自动按实际复权收益结算命中状态。
- **盲测底牌**：[blind_audit_summary.json](../../forecast_hub/records/blind_audit_summary.json) 保存各标的多年样本外对照结果与可靠性评级，看板严格区分「实盘冻结台账」与「历史样本外回放」。

## 本地预览与 GitHub 自动运行

```sh
# 刷新最新行情、结算到期预测并生成静态看板至 data/forecast_hub_site/
.venv/bin/python -B scripts/update_forecast_hub.py --refresh

# 运行全量 14 只中美指数/基金多年对比盲测
.venv/bin/python -B scripts/run_blind_backtest.py
```

云端工作流 [forecast-hub.yml](../../.github/workflows/forecast-hub.yml) 在每个工作日北京时间 `16:15`、`22:30` 与次日 `06:30` 自动执行上述更新，将静态看板自动部署至 [https://zhouweiwei18.github.io/etf-lab/](https://zhouweiwei18.github.io/etf-lab/) 并同步保留 `forecast-hub-dashboard` 离线产物。可选在仓库 Secrets 中配置 `FORECAST_LLM_API_KEY`（及 `FORECAST_LLM_BASE_URL`、`FORECAST_LLM_MODEL`）以启用独立大模型研判同台对比。
