"""用现存 510300、159934 日线验证 RQAlpha 6.4.0 的时点与 ETF 佣金。"""
import argparse
import csv
import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from rqalpha import api, run_func
from rqalpha.const import EXIT_CODE, TRADING_CALENDAR_TYPE
from rqalpha.core.events import EVENT
from rqalpha.interface import AbstractDataSource, AbstractMod
from rqalpha.model.instrument import Instrument

IDS = ("510300.XSHG", "159934.XSHE")
DAYS = tuple(date(2026, 12, day) for day in (4, 7, 8, 9))
SIGNAL_DAY = DAYS[2]


class SampleSource(AbstractDataSource):
    def __init__(self, directory):
        self.instruments = {}
        self.bars = {}
        for key, prefix, listed, tplus in (
                (IDS[0], "sh510300", "2012-05-28", 1),
                (IDS[1], "sz159934", "2013-12-16", 0)):
            code, exchange = key.split(".")
            self.instruments[key] = Instrument({
                "order_book_id": key, "symbol": code, "type": "ETF", "fund_type": "stock" if tplus else "gold",
                "listed_date": listed, "de_listed_date": "0000-00-00", "exchange": exchange,
                "round_lot": 100, "market_tplus": tplus,
            })
            with (directory / f"{prefix}-sina-day.csv").open() as csv_file:
                rows = {date.fromisoformat(row["date"]): row for row in csv.DictReader(csv_file)}
            bars = {}
            for index, day in enumerate(DAYS):
                row = rows[day]
                previous = float(rows[DAYS[max(index - 1, 0)]]["close"])
                bars[day] = {
                    "datetime": int(day.strftime("%Y%m%d")) * 1_000_000,
                    **{name: float(row[name]) for name in ("open", "close", "high", "low", "volume")},
                    "total_turnover": float(row["amount"]), "limit_up": round(previous * 1.1, 3),
                    "limit_down": round(previous * 0.9, 3),
                }
            self.bars[key] = bars

    def get_instruments(self, id_or_syms=None, types=None):
        filters = None if id_or_syms is None else set(id_or_syms)
        return [ins for key, ins in self.instruments.items()
                if (filters is None and (types is None or ins.type in types))
                or (filters is not None and (key in filters or ins.symbol in filters))]

    def get_trading_calendars(self):
        return {TRADING_CALENDAR_TYPE.CN_STOCK: pd.DatetimeIndex(DAYS)}

    def available_data_range(self, frequency):
        if frequency != "1d":
            raise ValueError("该验收数据仅提供日线")
        return DAYS[0], DAYS[-1]

    def get_bar(self, instrument, dt, frequency):
        return self.bars[instrument.order_book_id].get(pd.Timestamp(dt).date())

    def get_open_auction_bar(self, instrument, dt):
        bar = self.get_bar(instrument, dt, "1d")
        return {key: bar[key] for key in ("datetime", "open", "limit_up", "limit_down")} | {
            "volume": 0, "total_turnover": 0,
        }

    def history_bars(self, instrument, bar_count, frequency, fields, dt, **kwargs):
        values = [row for day, row in self.bars[instrument.order_book_id].items()
                  if day <= pd.Timestamp(dt).date()]
        selected = values[-bar_count:] if bar_count is not None else values
        if isinstance(fields, str):
            return np.asarray([row[fields] for row in selected])
        names = fields or list(next(iter(self.bars[instrument.order_book_id].values())))
        return np.array([tuple(row[name] for name in names) for row in selected],
                        dtype=[(name, np.int64 if name == "datetime" else np.float64) for name in names])

    def is_suspended(self, order_book_id, dates):
        bars = self.bars[order_book_id]
        return [pd.Timestamp(day).date() not in bars or bars[pd.Timestamp(day).date()]["volume"] == 0 for day in dates]

    def get_dividend(self, instrument):
        return None

    def get_split(self, instrument):
        return None

    def get_share_transformation(self, order_book_id):
        return None


class ProbeMod(AbstractMod):
    def start_up(self, env, mod_config):
        self.trades = []
        self.env = env
        env.set_data_source(SampleSource(Path(mod_config.samples)))
        env.event_bus.add_listener(EVENT.TRADE, self._collect)

    def _collect(self, event):
        trade = event.trade
        self.trades.append({"symbol": trade.order_book_id, "day": trade.trading_datetime.date().isoformat(),
                            "quantity": trade.last_quantity, "price": trade.last_price,
                            "commission": trade.commission, "tax": trade.tax})

    def tear_down(self, code, exception=None):
        return {"success": code == EXIT_CODE.EXIT_SUCCESS, "trades": self.trades,
                "actual_matching": str(self.env.config.mod.sys_simulation.matching_type),
                "trading_sessions": [str(day.date()) for day in self.env.config.base.trading_calendar]}


def load_mod():
    return ProbeMod()


def handle_bar(context, bar_dict):
    if context.now.date() == SIGNAL_DAY:
        for key in IDS:
            api.order_shares(key, 3000)


def run_probe(samples):
    config = {
        "base": {"start_date": str(SIGNAL_DAY), "end_date": str(DAYS[-1]), "accounts": {"stock": 100000},
                 "frequency": "1d", "capital_gain_tax_rate": 0},
        "mod": {
            "local_sample": {"lib": "scripts.rqalpha_probe", "enabled": True, "samples": str(samples.resolve())},
            "sys_simulation": {"matching_type": "next_bar"},
            "sys_analyser": {"enabled": False},
            "sys_transaction_cost": {"etf_commission": {"default": {"commission_rate": 0.0003, "min_commission": 5}}},
        },
    }
    result = run_func(config=config, handle_bar=handle_bar)["local_sample"]
    if not result["success"] or len(result["trades"]) != 2 or {row["symbol"] for row in result["trades"]} != set(IDS):
        raise RuntimeError(f"RQAlpha 真实样本试算未完成：{result}")
    source = SampleSource(samples)
    comparison = {}
    for trade in result["trades"]:
        symbol = trade["symbol"]
        current = source.bars[symbol][SIGNAL_DAY]
        later = source.bars[symbol][DAYS[-1]]
        expected_fee = max(5, current["close"] * 3000 * 0.0003)
        if (trade["day"] != str(SIGNAL_DAY) or trade["quantity"] != 3000
                or trade["price"] != current["close"] or abs(trade["commission"] - expected_fee) > 1e-9):
            raise RuntimeError(f"RQAlpha 撮合时点、价格或佣金与固定验收值不符：{trade}")
        comparison[symbol] = {"day": str(DAYS[-1]), "price": later["open"]}
    result["required_next_open"] = comparison
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("samples", type=Path)
    args = parser.parse_args()
    print(json.dumps(run_probe(args.samples), ensure_ascii=False, default=float, indent=2))
