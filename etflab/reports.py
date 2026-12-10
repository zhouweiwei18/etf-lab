"""从在线账本读取账户概览及指定交易日或交易周的净值、交易与异常。"""


def account_overview(ledger, sessions):
    if not ledger.path.is_file():
        return []
    consecutive = {str(day): str(previous) for previous, day in zip(sessions, sessions[1:])}
    summaries = []
    for account in ledger.rows("""
        SELECT a.id,a.strategy,a.state,a.initial_cash,a.cash,b.benchmark,
               COALESCE((SELECT SUM(frozen) FROM orders WHERE account=a.id),0) AS frozen_cents,
               (SELECT COUNT(*) FROM orders WHERE account=a.id AND state IN ('pending','partial')) AS open_orders_count,
               (SELECT COUNT(*) FROM reconcile_issue WHERE account=a.id) AS reconcile_issue_count
        FROM account a
        LEFT JOIN online_benchmark b ON b.account=a.id
        WHERE a.strategy IS NOT NULL ORDER BY a.id
    """):
        marks = ledger.rows("""
            SELECT day,cash,holdings,receivable,cash+holdings+receivable AS nav FROM mark
            WHERE account=? AND final=1 ORDER BY day
        """, (account["id"],))
        peak = account["initial_cash"]
        largest_decline = 0.0
        for mark in marks:
            peak = max(peak, mark["nav"])
            if peak:
                largest_decline = max(largest_decline, (peak - mark["nav"]) / peak)
        reference = None
        daily_return = None
        cumulative_return = None
        current = marks[-1] if marks else None
        if current:
            cumulative_return = current["nav"] / account["initial_cash"] - 1
            if len(marks) > 1 and marks[-2]["day"] == consecutive.get(current["day"]) and marks[-2]["nav"]:
                daily_return = current["nav"] / marks[-2]["nav"] - 1
            if account["benchmark"]:
                same_day = ledger.rows("""
                    SELECT cash+holdings+receivable AS nav FROM mark
                    WHERE account=? AND day=? AND final=1
                """, (account["benchmark"], current["day"]))
                if same_day:
                    reference = same_day[0]["nav"] / account["initial_cash"] - 1
        sparkline = [{"day": row["day"], "nav_cents": row["nav"]} for row in marks[-30:]]
        summaries.append({
            "id": account["id"],
            "strategy": account["strategy"],
            "state": account["state"],
            "initial_cash_cents": account["initial_cash"],
            "cash_cents": account["cash"],
            "frozen_cents": account["frozen_cents"],
            "available_cents": account["cash"] - account["frozen_cents"],
            "holdings_cents": current["holdings"] if current else 0,
            "receivable_cents": current["receivable"] if current else 0,
            "nav_cents": current["nav"] if current else account["cash"],
            "last_mark_day": current["day"] if current else None,
            "daily_return": daily_return,
            "cumulative_return": cumulative_return,
            "max_drawdown": largest_decline if current else None,
            "benchmark_return": reference,
            "open_orders_count": account["open_orders_count"],
            "reconcile_issue_count": account["reconcile_issue_count"],
            "nav_sparkline": sparkline,
        })
    return summaries


def operations_report(ledger, sessions):
    sessions = sorted(set(map(str, sessions)))
    if not sessions or not ledger.path.is_file():
        return []
    start, end = sessions[0], sessions[-1]
    result = []
    for account in ledger.rows("""
        SELECT a.id, a.initial_cash, b.account AS benchmark_for FROM account a
        LEFT JOIN online_benchmark b ON b.benchmark=a.id
        ORDER BY COALESCE(b.account,a.id), b.account IS NOT NULL
    """):
        name = account["id"]
        previous = ledger.rows("""
            SELECT cash+holdings+receivable AS nav FROM mark
            WHERE account=? AND day<? AND final=1 ORDER BY day DESC LIMIT 1
        """, (name, start))
        marks = {row["day"]: row["nav"] for row in ledger.rows("""
            SELECT day,cash+holdings+receivable AS nav FROM mark
            WHERE account=? AND day BETWEEN ? AND ? AND final=1
        """, (name, start, end))}
        summary = ledger.rows("""
            SELECT COUNT(DISTINCT o.id) AS orders, COALESCE(SUM(f.fee),0) AS fees,
                   COUNT(f.order_id) AS fills
            FROM orders o LEFT JOIN fill f ON o.id=f.order_id
            WHERE o.account=? AND o.day BETWEEN ? AND ?
        """, (name, start, end))[0]
        missing = [day for day in sessions if day not in marks]
        initial = previous[0]["nav"] if previous else account["initial_cash"]
        nav = [initial, *(marks[day] for day in sessions if day in marks)]
        peak, drawdown = initial, 0.0
        for value in nav:
            peak = max(peak, value)
            drawdown = max(drawdown, (peak - value) / peak if peak else 0.0)
        final = marks.get(end)
        is_benchmark = account["benchmark_for"] is not None
        label = ("基准 · " + account["benchmark_for"]) if is_benchmark else name
        result.append({
            "account": label,
            "is_benchmark": is_benchmark,
            "benchmark_for": account["benchmark_for"],
            "initial_cents": initial,
            "final_cents": final,
            "pnl_cents": final - initial if final is not None else None,
            "period_return": (final / initial - 1) if final is not None and initial and not missing else None,
            "max_drawdown": drawdown if marks else None,
            "orders_count": summary["orders"],
            "fills_count": summary["fills"],
            "fees_cents": summary["fees"],
            "missing_days": missing,
        })
    return result
