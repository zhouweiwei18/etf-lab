# v0.9.0 美股行情修复与 T+10/T+20 下跌感知交接

## 目标与基线

- 基线：`main` `9c0987a`，开发分支 `codex/v090-horizon-downside`，仅保留本地 `.idea/` 未跟踪配置。
- 已完成两项任务：
  1. 修复 Yahoo Finance 盘后对账窗口 `quote.close=None` 导致的美股日期回退问题，并在写入台账前增加日期回退硬拦截。
  2. 完成 `v0.9.0`，重点增强 `T+10`/`T+20` 正则约束、下跌行情识别能力与 `adaptive-v2` 年度软加权集成，完成开发/验证/密封测试三段隔离对照，未修改既有冻结台账，正式模型保留 `forecasthub-v1`。

## 核心改动

- [market_data.py](../forecast_hub/market_data.py)：`parse_yahoo_chart_json` 增加收盘后从 `meta.regularMarketPrice` 恢复缺失收盘价的逻辑（校验非 24h、同日、当地收盘后且 `regularMarketTime >= 13:00`）。
- [tracker.py](../forecast_hub/tracker.py)：`update_and_export` 在结算/冻结前校验 `latest_day >= max(frozen_days)`，阻断行情回退触发迟发补录；适配 `-v2` 候选资格过滤。
- [regime.py](../forecast_hub/regime.py) / [predictor.py](../forecast_hub/predictor.py) / [evaluation.py](../forecast_hub/evaluation.py) / [selection.py](../forecast_hub/selection.py)：新增 6 维紧凑核心特征与 `N/H` 有效样本加权的 `regime-v2`、`downside-v2`、`horizon-v2`，`score()` 增加 `downside_recall`，多重比较校正更新为 `0.05/288`，升级 `adaptive-v2` 下跌感知 Softmax 集成。
- [audit.py](../forecast_hub/audit.py) / [annual.py](../forecast_hub/annual.py) / [review.py](../forecast_hub/review.py) / [site/index.html](../site/index.html)：同步签名、中文复盘与折叠对照区。

## 验证与真实对比结果

- 单元测试：24 项全部通过（新增 Yahoo meta 恢复单测、日期回退拦截单测、`-v2` 未来函数金丝雀校验）。
- 线上刷新：`US.NDX`（`25728.479`）、`US.SPX`（`6893.46`）及全部 8 个自选标的均稳定拉取至 `2026-12-15`，`forecasts.jsonl` 原有 30 条记录逐行未改。
- 严格三段对比（同快照 `0e8e8e6e`）：
  - `2023–2025` 滚动（17,324 条）：`forecasthub-v1` → `adaptive-v2` 命中率 `60.00% → 60.12%`（T+10 `+0.38`pp、T+20 `+0.71`pp），平衡 `48.02% → 49.83%`，下跌识别 `34.63% → 39.45%`，看跌命中 `40.59% → 49.99%`。
  - `2025` 密封固定训练（5,594 条）：命中 `50.80% → 52.20%`（T+20 `52.12% → 54.53%`），Brier `0.27359 → 0.25449`。
  - `2026` 密封未见（5,300 条）：`downside-v2` 滚动命中 `47.47%`、下跌识别 `26.38%`、Brier `0.26012`（均优于 `forecasthub-v1` 的 `46.93%` / `24.47%` / `0.27957`）；`adaptive-v2` 固定训练 `48.07%` 优于 `adaptive-v1` 的 `47.15%`。
  - 24 组均未通过并行门槛，正式模型保留 `forecasthub-v1`。
