# 首批 ETF 规则核对

核对日期为 2026-12-09。表内竞价交易规则采用沪深交易所 2026 年 7 月 6 日生效版本。各模式只接受对应交易日有效的规则，旧区间仍需补充版本。

| 标的 | 当日回转 | 申报和价格 | 常规涨跌幅 |
| --- | --- | --- | --- |
| 510300 华泰柏瑞沪深 300 ETF | 当日买入下个交易日可卖 | 买入 100 份或其整数倍，价格步长 0.001 元 | 10% |
| 159934 易方达黄金 ETF | 当日竞价买入确认后可卖 | 买入 100 份或其整数倍，价格步长 0.001 元 | 10% |

竞价申报不足 100 份的尾数规则见交易所条文。首版策略只主动提交整手，尾数留在账本。正常限价以适用交易日的参考价与限制字段为准，遇除权除息需要采用当日口径。盘前参考价和停复牌状态的实际在线来源待核验。

- [沪市交易规则 2026](https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml) · [上交所 ETF 交易问答](https://etf.sse.com.cn/fund/quertion/) · [510300 基本信息](https://www.sse.com.cn/assortment/fund/list/etfinfo/basic/index.shtml?FUNDID=510300)
- [深市交易规则 2026](https://docs.static.szse.cn/www/lawrules/rule/stock/trade/W020260424690713155663.pdf) · [最小交易和申报单位](https://investor.szse.cn/knowledge/t20171113_538865.html) · [黄金 ETF 回转问答](https://investor.szse.cn/knowledge/fund/trade/t20191030_571642.html)

两市基金竞价交易经手费公布口径为成交额 0.004% 双向。此项为交易所公布的收费，模拟账户按设计使用假设的全包佣金 3 基点、每订单最低 5 元，暂不叠加交易所经手费。具体券商的佣金拆分、净卖出资金在实际账户何时可用于买入和取现、历史生效版本，仍待单独核实。实验模拟按已确认入账的卖出净额用于后续买单。
[上交所收费目录](https://english.sse.com.cn/start/taxes/) · [深交所收费标准](https://www.szse.cn/marketServices/deal/payFees/index.html)

510300 的 2026 年 1 月分红公告给出了登记、除息及到账三个日期。159934 的 2025 年 9 月份额合并超出当前自动权益账务范围，跨该日的数据不能直接用作完整研究输入。
[510300 现金分红公告](https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-01-12/510300_20260112_VTCZ.pdf#page=2) · [159934 合并公告](https://static.cninfo.com.cn/finalpage/2025-09-22/1224672814.PDF#page=1)

## 盘中来源状态

东方财富公开服务协议及法律声明对复制行情列出许可要求。尚未取得覆盖两只 ETF 自动采集和原始响应留存的许可，也没有验证同一来源能提供 Bar 完整性证明及足够及时的交易状态。上证和深证 Level-1 数据服务可用于核对替代来源类别，具体使用范围及留存权限以取得的授权为准。
[东方财富服务协议](https://about.eastmoney.com/home/protocol) · [东方财富法律声明](https://about.eastmoney.com/home/legal) · [上证 Level-1 服务](https://www.sseinfo.com/services/assortment/level1/) · [深交所数据服务](https://www.szse.cn/English/services/dataServices/)
