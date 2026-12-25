# 文档中心

[项目首页](../README.md) · [更新日志](../CHANGELOG.md) · [协作约定](../AGENTS.md)

## 核心文档

[看板使用说明](../README.md#看懂三个结果) · 走势图支持切换预测周期及查看参考区间。

- [v1.0.0 实证研究与波动风险预警](research/v2-vol-risk.md)

- [v0.9.0 周期正则、下跌感知与年度软集成测试](research/annual-selection.md)

- [预测可信度、候选门槛与离线复现](research/forecast-trust.md)

- [指数与基金自动预测台账](research/index-fund-forecast-hub.md)：跨市场指数与场内外基金的数据口径、无未来函数对齐规则、多年盲测底牌与 GitHub 定时更新流程。

## 运行维护

- 使用 `--refresh` 时，按交易所时区检查最近应有日期及三本台账的冻结日期。沪深收盘后 15:05、场外净值 22:30、美股 16:10（半日市指数 13:10）开始检查。宏观序列按美股常规收盘时间检查，遇不同市场单独休市时可能保守暂停。半日市提前采纳指数须有收盘后时间戳。
- 行情缺失、无效或滞后时重试。Yahoo 从 query1 切到同一供应商的 query2，国内沿用原数据源重试。两次均异常时，Actions 日志列出失败序列和受影响标的，正常标的继续冻结与结算。全量不可用时停止。部分更新先保存正常台账，再标记任务失败，不发布残缺看板。
- 在 Actions 查看最近的 Forecast Hub Daily Update。等下一轮补偿或在数据恢复后手动运行该工作流。按实际生成时间判迟发，已冻结预测不重写。补偿仅处理最新行情，不追补已跳过的交易日。看板时间以最后一次完整发布为准。
- [交易日历](../forecast_hub/sessions.py) 覆盖 2026、2027 年，依据[上交所 2026](https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20251222_10802510.shtml)、[上交所 2027](https://www.sse.com.cn/disclosure/announcement/general/c/c_20261223_10841920.shtml)及 [Nasdaq](https://www.nasdaq.com/market-activity/stock-market-holiday-schedule) 公告。每年 12 月按公告维护下一年休市和提前收盘日期。未覆盖年份按周末推算并在实时更新中告警。
