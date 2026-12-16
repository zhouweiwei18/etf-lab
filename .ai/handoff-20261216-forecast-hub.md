# 指数与基金自动预测台账首个干净基线交接（2026-12-16）

## 目标与授权
- **目标**：彻底清除早期 Mac 桌面端、旧回测源码、旧文档、本地安装包及冗长历史提交，以纯粹的「中美核心指数与场内外基金走势预测及准确率核验台账」作为 `v0.1.0` 唯一初始基线（Single Initial Commit）。
- **授权**：用户明确授权彻底瘦身代码库、精简 `README.md`、删除 GitHub 历史 Releases 与标签、清理远端旧分支并强推重置 `main`。

## 基线与保留结构
- **本地离线备份**：重置前已完整打包全库历史至忽略目录 `data/backup-before-reset-20261216.bundle`。
- **解耦与保留模块**：`forecast_hub/backtest.py` 已内联实现同口径 8 因子对比，零依赖旧模块；核心代码包括 `forecast_hub/`、`site/index.html`、`scripts/{update_forecast_hub.py,run_blind_backtest.py,check_doc_links.py}`、`tests/test_forecast_hub.py`、`.github/workflows/forecast-hub.yml`。
- **在线服务**：仓库为 `PUBLIC`，GitHub Pages（`GitHub Actions` 模式，HTTPS）已部署至 `https://zhouweiwei18.github.io/etf-lab/`。

## 验证结果
- `.venv/bin/python -B -m unittest discover -s tests -v`：全部通过（8 项，含无未来函数金丝雀测试、跨时区对齐、复权还原、台账幂等冻结与独立盲测验证）。
- `python3 scripts/check_doc_links.py`：0 断链与锚点错误。
- `README.md` 精简至 40 行以内，信息简洁清晰。

## 后续迭代路线（待办）
1. **在线自校准**：按市场状态路由三专家权重；按滚动样本外净胜率自动收紧或熔断单标的高把握门槛。
2. **新维度特征与冠军挑战者赛马**：引入宽基估值分位/ERP、ETF 份额申赎流、黄金实际利率作为 `forecasthub-v2` 候选，经盲测与 `forecasts.jsonl` 影子实盘对比胜出后晋升。
3. **可选接入**：在仓库 Secrets 配置 `FORECAST_LLM_API_KEY` 开启大模型每日同台对比；可选增加收盘消息推送。
