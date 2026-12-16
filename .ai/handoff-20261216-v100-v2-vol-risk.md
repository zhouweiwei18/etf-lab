# v1.0.0 实证落地：forecasthub-v2 校准方向与 volrisk-v1 波动风险预警交接

## 目标与基线

- 基线：`main` `7449345`，开发分支 `codex/v100-v2-vol-risk`。
- 基于 `<= 2024` 开发 / `2025–2026` 密封盲测的离线实证结论，落地 `v1.0.0` 并行层：舍弃无效的外生特征硬猜方向、暴跌阈值预警和跨资产排序，保留实证过关的 **未来 10/20 日高波动风险预警 (`volrisk-v1`)** 与 **分级诚实校准方向 (`forecasthub-v2`)**。

## 核心改动

- [market_data.py](../forecast_hub/market_data.py)：`DEFAULT_MACRO_SPECS` 新增 `MACRO.HYG`、`MACRO.IEF`、`MACRO.VIX3M`。
- [v2.py](../forecast_hub/v2.py)：实现 `make_v2_direction`、`build_vol_risk_bundle`、`predict_vol_risk_series`、`evaluate_vol_risk_symbol` 及 `vol_risk.jsonl` / `vol_risk_audit.json` 不可篡改读写与结算。
- [tracker.py](../forecast_hub/tracker.py) / [audit.py](../forecast_hub/audit.py) / [review.py](../forecast_hub/review.py)：并行维护 `forecasts_v2.jsonl`（24 条）与 `vol_risk.jsonl`（16 条），`forecasts.jsonl`（30 条 `forecasthub-v1`）保持逐行未改；`review.md` 增加波动风险与 v2 对照表。
- [site/index.html](../site/index.html) / [forecast-hub.yml](../.github/workflows/forecast-hub.yml) / [pyproject.toml](../pyproject.toml)：看板增加波动风险徽章、风控对比卡片与「波动风险台账」标签页；Actions 自动提交新台账与底牌；版本升至 `1.0.0`。

## 验证结果

- 单元测试：29 项全部通过（含 [test_v2_vol_risk.py](../tests/test_v2_vol_risk.py) 的 5 项新测试）。
- 幂等性校验：连续两次运行 `scripts/update_forecast_hub.py` 新冻结均为 0，`forecasts.jsonl`（30 行）、`forecasts_v2.jsonl`（24 行）、`vol_risk.jsonl`（16 行）均完整锁定。
- 盲测底牌（`vol_risk_audit.json` 2018–2026）：16/16 组 BSS 全正（`+0.0217 ~ +0.2998`），非重叠 AUC `0.604 ~ 0.840`，高波警戒命中率 `74.9% ~ 87.8%`。
- 文档校验：`python3 scripts/check_doc_links.py` 与 `git diff --cached --check` 通过。
