# 仓库协作约定

仅适用于个人仓库 `zhouweiwei18/etf-lab`。默认使用中文沟通和撰写文档。

## 开发与合入

- 开始前检查当前分支、工作区、暂存区和未跟踪文件，保留用户和其他任务的改动。
- 小改动可直接在 `main` 完成；较大改动从最新 `main` 建 `codex/<任务名>` 本地分支，验证通过后合入 `main` 并推送到 `origin/main`，确认合入后再删除临时分支。

## 预测口径与数据安全

- **严禁未来函数**：特征与训练集必须严格满足可观测时点约束；A 股及国内基金当日收盘预测只能读取严格早于当日的美股及全球指标。
- **台账不可篡改**：已冻结在 `forecast_hub/records/forecasts.jsonl` 中的历史预测值严禁事后修改或覆盖，只允许在到期后补充结算字段。
- 新版本模型须通过多年样本外盲测后再并行上线或升级，不修改 `model_version` 口径混算不同版本成绩。

## 文档、验证与交接

- 提交前执行 `python3 scripts/check_doc_links.py` 校验暂存区 Markdown 相对链接与锚点，并执行 `.venv/bin/python -B -m unittest discover -s tests -v` 与 `git diff --cached --check`。
- 功能变更同步维护简洁的 [README](README.md)、[文档中心](docs/README.md) 与 [更新日志](CHANGELOG.md)。
- 交接记录保留在 `.ai/handoff-YYYYMMDD-任务名.md`（脱敏后仅对本次交接文件 `git add -f -- <具体文件>`）。
