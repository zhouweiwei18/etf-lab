from math import sqrt
from statistics import mean, stdev


def performance(marks, expected_sessions, initial_cash, fills, accepted_qty):
    """净值及流水金额均为分，调用方提供报告区间应有的交易日。"""
    final = {row["day"]: row["cash"] + row["holdings"] + row["receivable"]
             for row in marks if row["final"]}
    expected = [str(day) for day in expected_sessions]
    missing = [day for day in expected if day not in final]
    final_dates = [day for day in expected if day in final]
    ordered = [final[day] for day in final_dates]
    nav = [initial_cash, *ordered]
    peak = initial_cash
    drawdown = 0
    for amount in nav:
        peak = max(peak, amount)
        drawdown = max(drawdown, 1 - amount / peak)
    ratios = [after / before - 1 for before, after in zip(nav, nav[1:]) if before]
    enough = len(ratios) >= 2 and len(ratios) == len(ordered) and not missing
    annual = (nav[-1] / initial_cash) ** (252 / len(ratios)) - 1 if enough else None
    variation = stdev(ratios) if enough else 0
    profits = [entry["pnl"] for entry in fills if entry["pnl"] is not None]
    wins = [amount for amount in profits if amount > 0]
    losses = [amount for amount in profits if amount < 0]
    return {
        "start": expected[0] if expected else None,
        "end": expected[-1] if expected else None,
        "last_final_date": final_dates[-1] if final_dates else None,
        "final_days": len(ordered),
        "missing": missing,
        "cumulative_return": nav[-1] / initial_cash - 1 if ordered else None,
        "maximum_drawdown": drawdown if ordered else None,
        "annualized_return": annual,
        "sharpe": sqrt(252) * mean(ratios) / variation if variation else None,
        "calmar": annual / drawdown if annual is not None and drawdown else None,
        "win_rate": len(wins) / len(profits) if profits else None,
        "profit_loss_ratio": mean(wins) / -mean(losses) if wins and losses else None,
        "fill_rate": sum(entry["qty"] for entry in fills) / accepted_qty if accepted_qty else None,
        "fees_cents": sum(entry["fee"] for entry in fills),
        "turnover": sum(entry["gross"] for entry in fills) / mean(ordered)
        if ordered and mean(ordered) else None,
    }
