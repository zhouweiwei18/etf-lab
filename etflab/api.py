"""原生 macOS 客户端使用的本地受鉴权 JSON + SSE 引擎 API。"""
import asyncio
import hashlib
import hmac
import json
import os
import sqlite3
from datetime import date, datetime
from pathlib import Path
from urllib.parse import unquote

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .ai_predictor import (
    backfill_forecasts,
    list_forecasts,
    predict_symbol,
    record_llm_forecast,
    record_quant_forecast_if_needed,
)
from .deepseek_client import (
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    DeepSeekError,
    analyze_symbol as deepseek_analyze_symbol,
    diagnose_study as deepseek_diagnose_study,
    test_connection as deepseek_test_connection,
)
from .domain import SHANGHAI, SUPPORTED
from .events import EventBus
from .ledger import Ledger
from .online import _trading_rules, capture_rows, observe_market_quality
from .public_market import (
    PUBLIC_SOURCE_LABEL,
    PublicMarketError,
    add_watchlist_symbol,
    fetch_daily_klines,
    fetch_intraday_minute,
    fetch_realtime_quotes,
    list_watchlist,
    normalize_symbol,
    remove_watchlist_symbol,
    sync_public_snapshot,
)
from .reports import account_overview, operations_report
from .service import TRANSITIONS, enqueue
from .snapshots_service import (
    SnapshotValidationError,
    import_snapshot_bytes,
    list_snapshots,
    validate_and_inspect_snapshot,
)
from .strategies import VERSIONS
from .worker import SNAPSHOT_NAME, submit_study

MAX_CAPITAL_CENTS = 100_000_000_000

STRATEGY_CATALOG = [
    {
        "id": "momentum",
        "name": "动量轮动",
        "version": VERSIONS["momentum"],
        "universe": list(SUPPORTED),
        "rebalance_schedule": "每周最后一个交易日收盘后生成信号，次周首个交易日窗口执行",
        "target_weight": 0.80,
        "summary": "在双标的中筛选收盘价站上 120 日均线且近 60 日收益为正的标的，全额分配给动量最强者（80% 目标仓位）。",
        "rules_detail": [
            "标的池：SH.510300（沪深300ETF）、SZ.159934（黄金ETF）",
            "趋势门槛：当日复权收盘价严格高于过去 120 个已上市交易日均线",
            "动量门槛：近 60 个交易日累计涨跌幅 > 0%",
            "仓位与空仓：选出最强单一标的分配 80% 仓位，若均不达标则空仓保留现金",
        ],
    },
    {
        "id": "trend",
        "name": "趋势跟踪",
        "version": VERSIONS["trend"],
        "universe": ["SH.510300"],
        "rebalance_schedule": "每日收盘后评估 120 日均线状态，次一交易日窗口执行（含 5% 偏离容忍带）",
        "target_weight": 0.80,
        "summary": "围绕 SH.510300 的 120 日均线做趋势切换，持有期间若偏离目标仓位不超过 ±5% 则免调仓减少磨损。",
        "rules_detail": [
            "标的池：SH.510300（沪深300ETF）",
            "开仓/持仓：复权收盘价高于 120 日均线时目标仓位 80%",
            "清仓保护：复权收盘价低于或等于 120 日均线时目标仓位降至 0%",
            "防抖容忍：已处于 80% 目标状态且当前持仓占比在 75%–85% 内不重复调仓",
        ],
    },
    {
        "id": "monthly",
        "name": "固定周期定投",
        "version": VERSIONS["monthly"],
        "universe": ["SH.510300"],
        "rebalance_schedule": "每月末最后一个交易日收盘生成预算信号，次月首个交易日买入",
        "target_weight": None,
        "summary": "每月首个交易日使用固定定投预算买入 SH.510300，单次定投上限为 ¥5,000.00（受可用现金约束）。",
        "rules_detail": [
            "标的池：SH.510300（沪深300ETF）",
            "触发频率：每个自然月首个交易日（同一自然月不重复触发）",
            "单次预算：固定不超过 500,000 分（¥5,000.00）与账户可用资金中的较小值",
            "只买不卖：定投计划仅买入并长期持有累计份额",
        ],
    },
]

ALLOWED_ACTIONS_BY_STATE = {
    "active": ["pause", "stop"],
    "paused": ["resume", "stop"],
    "stopped": [],
    "frozen": [],
}


class ValidationAPIError(Exception):
    def __init__(self, message: str, field_errors: dict[str, str] | None = None):
        super().__init__(message)
        self.message = message
        self.field_errors = field_errors or {}


class CommandRequest(BaseModel):
    action: str
    account: str
    strategy: str | None = None
    capital_cents: int | None = None
    order_id: str | None = None


class StudyRequest(BaseModel):
    snapshot: str
    mode: str
    strategy: str
    first: str
    last: str
    capital_cents: int
    slippage_bps: int = Field(default=5)
    client_request_id: str | None = None


class StudyCompareRequest(BaseModel):
    job_ids: list[int]


class BackupRequest(BaseModel):
    destination_path: str | None = None


class WatchlistAddRequest(BaseModel):
    symbol: str
    name: str | None = None


class SyncSnapshotRequest(BaseModel):
    days: int = Field(default=260, ge=30, le=500)
    include_minutes: bool = True


class AIAnalyzeSymbolRequest(BaseModel):
    symbol: str
    horizon_days: int = Field(default=5, ge=1, le=20)


def _parse_json_safe(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except ValueError:
        return None


def _summarize_study_row(row: dict) -> dict:
    raw_result = row.get("result")
    summary = _parse_json_safe(raw_result) if row["state"] == "done" else None
    error = None
    if row["state"] == "failed":
        error = raw_result or "回测执行失败"
    strategy_metrics = summary.get("strategy") if summary else None
    benchmark_metrics = summary.get("benchmark") if summary else None
    excess = summary.get("excess_return") if summary else None
    if excess is None and strategy_metrics and benchmark_metrics:
        sr = strategy_metrics.get("cumulative_return")
        br = benchmark_metrics.get("cumulative_return")
        if sr is not None and br is not None and strategy_metrics.get("missing") == benchmark_metrics.get("missing"):
            excess = sr - br
    return {
        "id": row["id"],
        "snapshot": row["snapshot"],
        "mode": row["mode"],
        "strategy": row["strategy"],
        "first": row["first"],
        "last": row["last"],
        "capital_cents": row["capital"],
        "slippage_bps": row["slippage"],
        "state": row["state"],
        "error": error,
        "strategy_return": strategy_metrics.get("cumulative_return") if strategy_metrics else None,
        "benchmark_return": benchmark_metrics.get("cumulative_return") if benchmark_metrics else None,
        "excess_return": excess,
        "max_drawdown": strategy_metrics.get("maximum_drawdown") if strategy_metrics else None,
        "sharpe": strategy_metrics.get("sharpe") if strategy_metrics else None,
        "missing_days_count": len(strategy_metrics.get("missing", [])) if strategy_metrics else 0,
        "last_final_date": strategy_metrics.get("last_final_date") if strategy_metrics else None,
    }


def create_api_app(
    root: Path,
    *,
    token: str,
    bus: EventBus | None = None,
    stopped=None,
    scheduler_thread=None,
    scheduler_error: list[BaseException] | None = None,
) -> FastAPI:
    root = root.resolve()
    ledger = Ledger(root / "online.db")
    event_bus = bus or EventBus()

    app = FastAPI(title="ETF 量化实验室引擎 API", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"])

    @app.exception_handler(ValidationAPIError)
    async def validation_error_handler(_request: Request, exc: ValidationAPIError):
        return JSONResponse(
            status_code=422,
            content={"message": exc.message, "field_errors": exc.field_errors},
        )

    def require_auth(authorization: str | None = Header(default=None)):
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="缺少 Bearer 鉴权凭证")
        provided = authorization[7:]
        if not hmac.compare_digest(provided, token):
            raise HTTPException(status_code=401, detail="鉴权凭证无效")

    def view(query: str, params=()):
        return ledger.rows(query, params) if ledger.path.exists() else []

    def market_feed() -> dict:
        feed_path = root / "online-feed.json"
        if not feed_path.is_file():
            return {}
        try:
            data = json.loads(feed_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def compute_market_admission() -> dict:
        feed_path = root / "online-feed.json"
        if not feed_path.is_file():
            return {
                "status": "unconfigured",
                "required_days": 3,
                "source": None,
                "sessions": [],
                "symbols": {},
                "rejections": {},
                "revised_bars": {},
                "message": "尚未配置在线行情清单（online-feed.json），当前处于离线研究与本地回测模式。",
            }
        feed = market_feed()
        try:
            proof = [date.fromisoformat(day) for day in feed.get("admission_sessions", [])]
            quality = observe_market_quality(root, feed, proof)
            return {
                "status": quality["status"],
                "required_days": quality.get("required_days", 3),
                "source": quality.get("source") or feed.get("source"),
                "sessions": quality.get("sessions", []),
                "symbols": quality.get("symbols", {}),
                "rejections": quality.get("rejections", {}),
                "revised_bars": quality.get("revised_bars", {}),
                "message": {
                    "pass": "连续三日实测行情准入已通过",
                    "fail": "行情准入校验未通过，在线策略撮合已拦截",
                    "unverified": "已加载行情清单，等待满足连续三日准入验证",
                }.get(quality["status"], "行情准入待验证"),
            }
        except (KeyError, ValueError, TypeError, ArithmeticError, OSError) as exc:
            return {
                "status": "fail",
                "required_days": 3,
                "source": feed.get("source"),
                "sessions": [],
                "symbols": {},
                "rejections": {},
                "revised_bars": {},
                "message": f"在线行情清单格式异常：{exc}",
            }

    def build_health() -> dict:
        heartbeat_rows = view(
            "SELECT result FROM operation WHERE kind='heartbeat' AND instance='scheduler' AND slot='latest' ORDER BY day DESC LIMIT 1"
        )
        heartbeat = heartbeat_rows[0]["result"] if heartbeat_rows else None
        age_seconds = None
        if heartbeat:
            try:
                age_seconds = round(
                    max(0.0, (datetime.now(SHANGHAI) - datetime.fromisoformat(heartbeat)).total_seconds()),
                    2,
                )
            except ValueError:
                age_seconds = None
        admission = compute_market_admission()
        issue_count = view("SELECT COUNT(*) AS n FROM reconcile_issue")[0]["n"] if ledger.path.exists() else 0
        queued_studies = view("SELECT COUNT(*) AS n FROM study_job WHERE state='queued'")[0]["n"] if ledger.path.exists() else 0
        running_studies = view("SELECT COUNT(*) AS n FROM study_job WHERE state='running'")[0]["n"] if ledger.path.exists() else 0
        sched_err = str(scheduler_error[0]) if scheduler_error else None
        sched_alive = (
            scheduler_thread.is_alive() and not scheduler_error
            if scheduler_thread is not None
            else None
        )
        if stopped and stopped.is_set():
            status = "stopping"
        elif scheduler_error or (scheduler_thread is not None and not scheduler_thread.is_alive()):
            status = "degraded"
        else:
            status = "running"
        return {
            "status": status,
            "pid": os.getpid(),
            "root": str(root),
            "ledger_initialized": ledger.path.is_file(),
            "scheduler_heartbeat": heartbeat,
            "heartbeat_age_seconds": age_seconds,
            "scheduler_alive": sched_alive,
            "scheduler_error": sched_err,
            "admission_status": admission["status"],
            "reconcile_issue_count": issue_count,
            "queued_studies_count": queued_studies,
            "running_studies_count": running_studies,
        }

    @app.get("/api/v1/health", dependencies=[Depends(require_auth)])
    async def get_health():
        return build_health()

    @app.get("/api/v1/events", dependencies=[Depends(require_auth)])
    async def stream_events(request: Request):
        loop = asyncio.get_running_loop()
        queue = event_bus.subscribe(loop)

        async def generator():
            try:
                yield 'event: connected\ndata: {"status":"ok"}\n\n'
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15.0)
                        payload = json.dumps(event["data"], ensure_ascii=False)
                        yield f'event: {event["type"]}\ndata: {payload}\n\n'
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                event_bus.unsubscribe(loop, queue)

        return StreamingResponse(
            generator(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/v1/dashboard", dependencies=[Depends(require_auth)])
    async def get_dashboard():
        feed = market_feed()
        health = build_health()
        accounts = account_overview(ledger, feed.get("calendar", []))
        study_rows = view(
            "SELECT id,snapshot,mode,strategy,first,last,capital,slippage,state,result FROM study_job ORDER BY id DESC LIMIT 6"
        )
        recent_studies = [_summarize_study_row(row) for row in study_rows]
        alerts = []
        for issue in view("SELECT id,account,recorded,differences FROM reconcile_issue ORDER BY id DESC LIMIT 10"):
            alerts.append({
                "id": f"reconcile:{issue['id']}",
                "severity": "error",
                "title": f"账户 {issue['account']} 账本对账异常并已自动冻结",
                "detail": f"记录时间 {issue['recorded']}，请前往系统与健康核对账面与应有差额。",
                "route": "system",
                "target_id": str(issue["id"]),
            })
        for study in recent_studies:
            if study["state"] == "failed":
                alerts.append({
                    "id": f"study:{study['id']}",
                    "severity": "warning",
                    "title": f"回测任务 #{study['id']} 执行失败",
                    "detail": study["error"] or "请查看任务错误日志。",
                    "route": "research",
                    "target_id": str(study["id"]),
                })
        recent_fills = view("SELECT MAX(processed) AS processed FROM fill HAVING COUNT(*)>0")
        latest_fill_processed = recent_fills[0]["processed"] if recent_fills else None
        today = datetime.now(SHANGHAI).date()
        latest_capture = None
        try:
            raw = list(capture_rows(root, today))
            last = max(
                (row for row in raw if row.get("source") == feed.get("source")),
                key=lambda row: datetime.fromisoformat(row["received"]),
                default=None,
            )
            if last:
                latest_capture = {
                    "security": last["security"],
                    "received": last["received"],
                    "source": last["source"],
                }
        except (OSError, KeyError, ValueError, TypeError):
            latest_capture = None
        snapshots = list_snapshots(root / "snapshots")
        return {
            "health": health,
            "accounts": accounts,
            "recent_studies": recent_studies,
            "alerts": alerts,
            "latest_capture": latest_capture,
            "latest_fill_processed": latest_fill_processed,
            "snapshot_count": len(snapshots),
        }

    @app.get("/api/v1/strategies", dependencies=[Depends(require_auth)])
    async def get_strategies():
        feed = market_feed()
        overview_by_id = {
            item["id"]: item
            for item in account_overview(ledger, feed.get("calendar", []))
        }
        rows = view(
            "SELECT id,strategy,state,initial_cash,cash FROM account WHERE strategy IS NOT NULL ORDER BY id"
        )
        accounts = []
        for row in rows:
            ov = overview_by_id.get(row["id"], {})
            accounts.append({
                "id": row["id"],
                "strategy": row["strategy"],
                "state": row["state"],
                "initial_cash_cents": row["initial_cash"],
                "cash_cents": row["cash"],
                "nav_cents": ov.get("nav_cents", row["cash"]),
                "cumulative_return": ov.get("cumulative_return"),
                "open_orders_count": ov.get("open_orders_count", 0),
                "reconcile_issue_count": ov.get("reconcile_issue_count", 0),
                "allowed_actions": ALLOWED_ACTIONS_BY_STATE.get(row["state"], []),
            })
        return {"catalog": STRATEGY_CATALOG, "accounts": accounts}

    @app.get("/api/v1/accounts", dependencies=[Depends(require_auth)])
    async def get_accounts():
        feed = market_feed()
        return {"accounts": account_overview(ledger, feed.get("calendar", []))}

    @app.get("/api/v1/accounts/{account_id}/paper", dependencies=[Depends(require_auth)])
    async def get_account_paper(account_id: str):
        feed = market_feed()
        accounts = {
            item["id"]: item
            for item in account_overview(ledger, feed.get("calendar", []))
        }
        if account_id not in accounts:
            raise HTTPException(status_code=404, detail="模拟账户不存在")
        account_info = accounts[account_id]
        benchmark_rows = view("SELECT benchmark FROM online_benchmark WHERE account=?", (account_id,))
        account_info["benchmark_id"] = benchmark_rows[0]["benchmark"] if benchmark_rows else None

        today = datetime.now(SHANGHAI).date()
        try:
            rules = _trading_rules(feed.get("rules", {}), today)
        except (KeyError, ValueError, TypeError, ArithmeticError):
            rules = {}

        lot_rows = view("""
            SELECT lot.id AS lot_id, lot.security, lot.day AS acquired_day, lot.qty,
                   COALESCE(SUM(allocation.qty), 0) AS frozen_qty,
                   lot.qty - COALESCE(SUM(allocation.qty), 0) AS free_qty,
                   lot.cost AS cost_cents
            FROM lot LEFT JOIN allocation ON allocation.lot_id = lot.id
            WHERE lot.account=? AND lot.qty > 0
            GROUP BY lot.id
            ORDER BY lot.security, lot.day, lot.id
        """, (account_id,))
        positions = []
        for row in lot_rows:
            rule = rules.get(row["security"])
            acquired = date.fromisoformat(row["acquired_day"])
            if rule is None:
                sellable_qty = None
                same_day_sell = None
                rule_available = False
                note = "未配置当日有效交易规则，无法判定 T+0/T+1"
            else:
                rule_available = True
                same_day_sell = rule.same_day_sell
                if acquired < today or rule.same_day_sell:
                    sellable_qty = row["free_qty"]
                    note = "T+0 当日可卖" if rule.same_day_sell and acquired == today else "非当日仓位可卖"
                else:
                    sellable_qty = 0
                    note = "T+1 规则限制当日买入份额不可卖"
            positions.append({
                **row,
                "sellable_qty": sellable_qty,
                "same_day_sell": same_day_sell,
                "rule_available": rule_available,
                "sellable_note": note,
            })

        pending_cancels = {
            _parse_json_safe(cmd["payload"]).get("order")
            for cmd in view(
                "SELECT payload FROM command WHERE account=? AND action='cancel' AND result IS NULL",
                (account_id,),
            )
            if _parse_json_safe(cmd["payload"])
        }

        order_rows = view("""
            SELECT o.id, o.day, o.security, o.side, o.qty, o.remaining, o.price AS limit_price,
                   o.effective, o.window_start, o.window_end, o.rule, o.gross, o.fee AS fee_cents,
                   o.frozen AS frozen_cents, o.state, o.reason, o.signal AS signal_id,
                   s.version AS signal_version, s.data AS signal_data,
                   c.rate_bps AS commission_rate_bps, c.minimum_cents AS commission_min_cents
            FROM orders o
            LEFT JOIN signal s ON s.id = o.signal
            LEFT JOIN order_commission c ON c.order_id = o.id
            WHERE o.account=?
            ORDER BY o.effective DESC, o.id
            LIMIT 200
        """, (account_id,))

        all_fills = view("""
            SELECT f.order_id, o.security, o.side, f.bar, f.processed, f.revision,
                   f.qty, f.price, f.gross AS gross_cents, f.fee AS fee_cents, f.pnl AS pnl_cents
            FROM fill f JOIN orders o ON o.id = f.order_id
            WHERE o.account=?
            ORDER BY f.processed DESC
            LIMIT 300
        """, (account_id,))

        fills_by_order: dict[str, list[dict]] = {}
        for fill in all_fills:
            processed_str = fill["processed"]
            try:
                processed_str = datetime.fromisoformat(processed_str).astimezone(SHANGHAI).isoformat(timespec="seconds")
            except ValueError:
                pass
            normalized_fill = {**fill, "processed": processed_str}
            fills_by_order.setdefault(fill["order_id"], []).append(normalized_fill)

        orders = []
        for row in order_rows:
            sig_data = _parse_json_safe(row.pop("signal_data")) or {}
            weights = sig_data.get("weights")
            orders.append({
                **row,
                "signal_reason": sig_data.get("reason"),
                "signal_weights": {str(k): str(v) for k, v in weights.items()} if isinstance(weights, dict) else None,
                "pending_cancel": row["id"] in pending_cancels,
                "fills": sorted(fills_by_order.get(row["id"], []), key=lambda x: x["processed"]),
            })

        signals_raw = view(
            "SELECT id, day, version, data FROM signal WHERE account=? ORDER BY day DESC LIMIT 100",
            (account_id,),
        )
        signals = []
        for row in signals_raw:
            sig_data = _parse_json_safe(row["data"]) or {}
            signals.append({
                "id": row["id"],
                "day": row["day"],
                "version": row["version"],
                "reason": sig_data.get("reason"),
                "weights": {str(k): str(v) for k, v in sig_data.get("weights", {}).items()}
                if isinstance(sig_data.get("weights"), dict)
                else {},
                "budget_cents": sig_data.get("budget"),
            })

        cashflows = view(
            "SELECT event, amount AS amount_cents FROM cashflow WHERE account=? ORDER BY rowid DESC LIMIT 100",
            (account_id,),
        )
        return {
            "account": account_info,
            "positions": positions,
            "orders": orders,
            "fills": [
                fill
                for order_fills in fills_by_order.values()
                for fill in order_fills
            ],
            "signals": signals,
            "cashflows": cashflows,
        }

    @app.post("/api/v1/commands", dependencies=[Depends(require_auth)])
    async def post_command(body: CommandRequest):
        if not ledger.path.exists():
            raise ValidationAPIError("调度尚未初始化在线账本")
        action = body.action.strip()
        account = body.account.strip()
        field_errors: dict[str, str] = {}
        if action not in ("create", "pause", "resume", "stop", "cancel"):
            field_errors["action"] = "不支持的账户操作类型"
        if not 0 < len(account) <= 48:
            field_errors["account"] = "账户名称长度须在 1 至 48 个字符之间"
        if field_errors:
            raise ValidationAPIError("请求参数有误", field_errors)

        payload: dict = {}
        if action == "create":
            if account.startswith(("acceptance-", "benchmark:")):
                field_errors["account"] = "账户名称不能使用系统保留前缀 acceptance- 或 benchmark:"
            if view("SELECT 1 FROM account WHERE id=?", (account,)):
                field_errors["account"] = "该账户名称已存在"
            if body.strategy not in VERSIONS:
                field_errors["strategy"] = "请选择有效的策略"
            if body.capital_cents is None or not 0 < body.capital_cents <= MAX_CAPITAL_CENTS:
                field_errors["capital_cents"] = "初始本金须在 ¥0.01 至 ¥1,000,000,000.00 之间"
            if field_errors:
                raise ValidationAPIError("创建账户参数校验失败", field_errors)
            payload = {"strategy": body.strategy, "cash": body.capital_cents}
        else:
            existing = view("SELECT state FROM account WHERE id=?", (account,))
            if not existing:
                raise ValidationAPIError("目标账户不存在", {"account": "账户不存在"})
            current_state = existing[0]["state"]
            if action == "cancel":
                if not body.order_id:
                    raise ValidationAPIError("缺少待撤销委托编号", {"order_id": "缺少委托编号"})
                order = view(
                    "SELECT state FROM orders WHERE account=? AND id=?",
                    (account, body.order_id),
                )
                if not order or order[0]["state"] not in ("pending", "partial"):
                    raise ValidationAPIError("该委托当前状态不可撤销", {"order_id": "委托不存在或已完成/撤销"})
                payload = {"order": body.order_id}
            else:
                if TRANSITIONS.get(current_state, {}).get(action) is None:
                    raise ValidationAPIError(
                        f"账户当前处于「{current_state}」状态，不允许执行该操作",
                        {"action": "当前账户状态不允许此操作"},
                    )

        command_id = enqueue(ledger, account, action, payload)
        event_bus.publish("command_queued", {"id": command_id, "account": account, "action": action})
        event_bus.trigger_wakeup()
        return {"command_id": command_id, "status": "queued"}

    @app.get("/api/v1/commands/{command_id}", dependencies=[Depends(require_auth)])
    async def get_command_status(command_id: int):
        rows = view("SELECT id, account, action, recorded, result FROM command WHERE id=?", (command_id,))
        if not rows:
            raise HTTPException(status_code=404, detail="操作记录不存在")
        row = rows[0]
        res = row["result"]
        status = "queued" if res is None else ("done" if res == "完成" else "failed")
        return {
            "id": row["id"],
            "account": row["account"],
            "action": row["action"],
            "recorded": row["recorded"],
            "status": status,
            "result": res,
        }

    @app.get("/api/v1/snapshots", dependencies=[Depends(require_auth)])
    async def get_snapshots():
        return {"snapshots": list_snapshots(root / "snapshots")}

    @app.post("/api/v1/snapshots/import", dependencies=[Depends(require_auth)])
    async def post_import_snapshot(
        request: Request,
        x_filename: str | None = Header(default=None, alias="X-Filename"),
    ):
        raw = await request.body()
        filename = unquote(x_filename) if x_filename else "snapshot.json"
        try:
            info = import_snapshot_bytes(root / "snapshots", filename, raw)
        except SnapshotValidationError as exc:
            raise ValidationAPIError(f"快照校验失败：{exc}", {"file": str(exc)}) from exc
        event_bus.publish("snapshot_imported", {"filename": info["filename"]})
        return {"snapshot": info}

    @app.delete("/api/v1/snapshots/{filename}", dependencies=[Depends(require_auth)])
    async def delete_snapshot(filename: str):
        if not filename or "/" in filename or "\\" in filename or ".." in filename or not filename.endswith(".json"):
            raise HTTPException(status_code=400, detail="无效快照文件名")
        snapshots_dir = (root / "snapshots").resolve()
        target = (snapshots_dir / filename).resolve()
        if target.parent != snapshots_dir or not target.is_file() or target.is_symlink():
            raise HTTPException(status_code=404, detail="快照文件不存在")
        if ledger.path.exists() and view(
            "SELECT 1 FROM study_job WHERE snapshot=? AND state IN ('queued','running') LIMIT 1",
            (filename,),
        ):
            raise HTTPException(status_code=409, detail="该快照正被排队或运行中的回测使用，请待任务结束后再删除")
        target.unlink()
        event_bus.publish("snapshot_deleted", {"filename": filename})
        return {"deleted": filename}

    @app.get("/api/v1/studies", dependencies=[Depends(require_auth)])
    async def get_studies(
        state: str | None = Query(default=None),
        strategy: str | None = Query(default=None),
        mode: str | None = Query(default=None),
    ):
        clauses = []
        params = []
        if state:
            clauses.append("state=?")
            params.append(state)
        if strategy:
            clauses.append("strategy=?")
            params.append(strategy)
        if mode:
            clauses.append("mode=?")
            params.append(mode)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = view(
            f"SELECT id,snapshot,mode,strategy,first,last,capital,slippage,state,result FROM study_job {where} ORDER BY id DESC LIMIT 200",
            tuple(params),
        )
        return {"studies": [_summarize_study_row(row) for row in rows]}

    @app.post("/api/v1/studies", dependencies=[Depends(require_auth)])
    async def post_study(body: StudyRequest):
        if not ledger.path.exists():
            raise ValidationAPIError("调度尚未初始化在线账本")

        field_errors: dict[str, str] = {}
        if body.mode not in ("daily", "replay"):
            field_errors["mode"] = "回测模式必须为 daily 或 replay"
        if body.strategy not in VERSIONS:
            field_errors["strategy"] = "请选择有效的内置策略"
        if not 0 < body.capital_cents <= MAX_CAPITAL_CENTS:
            field_errors["capital_cents"] = "初始本金须在 ¥0.01 至 ¥1,000,000,000.00 之间"
        if not 0 <= body.slippage_bps <= 100:
            field_errors["slippage_bps"] = "滑点须在 0 至 100 基点（bps）之间"

        snap_info = None
        if not SNAPSHOT_NAME.fullmatch(body.snapshot):
            field_errors["snapshot"] = "快照文件名格式无效"
        else:
            snap_path = root / "snapshots" / body.snapshot
            snap_info = validate_and_inspect_snapshot(snap_path)
            if not snap_info["valid"]:
                field_errors["snapshot"] = snap_info["error"] or "快照不存在或格式无效"

        snap_sha256 = snap_info["sha256"] if (snap_info and snap_info["valid"]) else None

        def fingerprint_for(sha256):
            return hashlib.sha256(
                json.dumps([
                    body.snapshot,
                    sha256,
                    body.mode,
                    body.strategy,
                    body.first,
                    body.last,
                    body.capital_cents,
                    body.slippage_bps,
                ]).encode("utf-8")
            ).hexdigest()

        req_fingerprint = fingerprint_for(snap_sha256)

        if body.client_request_id:
            existing_rows = view(
                "SELECT id,state,request_fingerprint,snapshot_sha256 FROM study_job WHERE client_request_id=?",
                (body.client_request_id,),
            )
            if existing_rows:
                existing_fp = existing_rows[0]["request_fingerprint"]
                if snap_sha256 is None and existing_rows[0]["snapshot_sha256"]:
                    # 原快照已被删除时，用任务提交时保存的哈希判定是否同一请求
                    req_fingerprint = fingerprint_for(existing_rows[0]["snapshot_sha256"])
                if existing_fp is not None and existing_fp != req_fingerprint:
                    raise ValidationAPIError(
                        "相同的 client_request_id 已被用于不同参数的回测请求",
                        {"client_request_id": "请求标识与已有任务参数冲突"},
                    )
                return {
                    "job_id": existing_rows[0]["id"],
                    "state": existing_rows[0]["state"],
                    "deduplicated": True,
                }

        if snap_info and snap_info["valid"]:
            if body.mode == "replay" and not snap_info["has_minutes"]:
                field_errors["mode"] = "所选快照不包含分钟 Bar 数据，无法运行分钟回放"
            try:
                first_date = date.fromisoformat(body.first)
                last_date = date.fromisoformat(body.last)
            except ValueError:
                field_errors["first"] = "日期格式须为 YYYY-MM-DD"
            else:
                if first_date > last_date:
                    field_errors["last"] = "结束日期不能早于起始日期"
                else:
                    sessions_set = set(snap_info["sessions"])
                    if body.first not in sessions_set:
                        field_errors["first"] = (
                            f"起始日期 {body.first} 不在快照交易日内（有效范围 {snap_info['first_day']} 至 {snap_info['last_day']}）"
                        )
                    if body.last not in sessions_set:
                        field_errors["last"] = (
                            f"结束日期 {body.last} 不在快照交易日内（有效范围 {snap_info['first_day']} 至 {snap_info['last_day']}）"
                        )
                    unsupported_hit = [
                        day for day in snap_info["unsupported_actions"]
                        if date.fromisoformat(day) <= last_date
                    ]
                    if unsupported_hit:
                        field_errors["last"] = (
                            f"区间截止日前存在未支持的权益事件（{', '.join(unsupported_hit)}），请调整区间"
                        )
        else:
            try:
                if date.fromisoformat(body.first) > date.fromisoformat(body.last):
                    field_errors["last"] = "结束日期不能早于起始日期"
            except ValueError:
                field_errors["first"] = "日期格式须为 YYYY-MM-DD"

        if field_errors:
            raise ValidationAPIError("回测参数校验未通过，请检查标注字段", field_errors)

        try:
            job_id = submit_study(
                ledger,
                body.snapshot,
                body.mode,
                body.strategy,
                body.first,
                body.last,
                body.capital_cents,
                body.slippage_bps,
                snapshot_sha256=snap_sha256,
                client_request_id=body.client_request_id,
                request_fingerprint=req_fingerprint if body.client_request_id else None,
            )
        except sqlite3.IntegrityError:
            if body.client_request_id:
                existing_rows = view(
                    "SELECT id,state,request_fingerprint FROM study_job WHERE client_request_id=?",
                    (body.client_request_id,),
                )
                if existing_rows:
                    existing_fp = existing_rows[0]["request_fingerprint"]
                    if existing_fp is not None and existing_fp != req_fingerprint:
                        raise ValidationAPIError(
                            "相同的 client_request_id 已被用于不同参数的回测请求",
                            {"client_request_id": "请求标识与已有任务参数冲突"},
                        )
                    return {
                        "job_id": existing_rows[0]["id"],
                        "state": existing_rows[0]["state"],
                        "deduplicated": True,
                    }
            raise
        except ValueError as exc:
            raise ValidationAPIError(str(exc), {"snapshot": str(exc)}) from exc

        event_bus.publish("study_updated", {"studies": [{"id": job_id, "state": "queued"}]})
        event_bus.trigger_wakeup()
        return {"job_id": job_id, "state": "queued", "deduplicated": False}

    def _build_study_detail(job_id: int) -> dict:
        rows = view(
            "SELECT id,snapshot,mode,strategy,first,last,capital,slippage,state,result FROM study_job WHERE id=?",
            (job_id,),
        )
        if not rows:
            raise HTTPException(status_code=404, detail="研究任务不存在")
        row = rows[0]
        base = _summarize_study_row(row)
        study_dir = root / "studies" / str(job_id)

        error_log = None
        error_path = study_dir / "error.log"
        if error_path.is_file():
            try:
                error_log = error_path.read_bytes()[:65536].decode("utf-8", errors="replace")
            except OSError:
                error_log = None

        summary = _parse_json_safe(row.get("result")) if row["state"] == "done" else None
        nav_series = []
        trades = []
        trade_total = 0
        signals = []
        book_path = study_dir / "book.db"
        if book_path.is_file():
            book = Ledger(book_path)
            try:
                marks = book.rows("""
                    SELECT day, account, final, cash+holdings+receivable AS nav_cents
                    FROM mark ORDER BY day, account
                """)
                by_day: dict[str, dict] = {}
                for mark in marks:
                    entry = by_day.setdefault(mark["day"], {
                        "day": mark["day"],
                        "strategy_nav_cents": None,
                        "benchmark_nav_cents": None,
                        "strategy_final": False,
                        "benchmark_final": False,
                    })
                    is_final = bool(mark["final"])
                    nav_val = mark["nav_cents"] if is_final else None
                    if mark["account"] == "strategy":
                        entry["strategy_nav_cents"] = nav_val
                        entry["strategy_final"] = is_final
                    elif mark["account"] == "benchmark":
                        entry["benchmark_nav_cents"] = nav_val
                        entry["benchmark_final"] = is_final

                peak_s = float(row["capital"])
                peak_b = float(row["capital"])
                for day_key in sorted(by_day):
                    item = by_day[day_key]
                    s_dd = None
                    b_dd = None
                    if item["strategy_nav_cents"] is not None:
                        peak_s = max(peak_s, float(item["strategy_nav_cents"]))
                        s_dd = (float(item["strategy_nav_cents"]) / peak_s - 1.0) if peak_s else 0.0
                    if item["benchmark_nav_cents"] is not None:
                        peak_b = max(peak_b, float(item["benchmark_nav_cents"]))
                        b_dd = (float(item["benchmark_nav_cents"]) / peak_b - 1.0) if peak_b else 0.0
                    item["strategy_drawdown"] = s_dd
                    item["benchmark_drawdown"] = b_dd
                    nav_series.append(item)

                trade_rows = book.rows("""
                    SELECT o.account, o.day, o.security, o.side, f.bar, f.qty, f.price,
                           f.gross AS gross_cents, f.fee AS fee_cents, f.pnl AS pnl_cents, f.revision
                    FROM fill f JOIN orders o ON o.id=f.order_id
                    ORDER BY f.bar, o.account
                    LIMIT 500
                """)
                trades = trade_rows
                trade_total = book.rows("SELECT COUNT(*) AS n FROM fill")[0]["n"]

                signal_rows = book.rows(
                    "SELECT id, account, day, version, data FROM signal ORDER BY day, id LIMIT 500"
                )
                for sig in signal_rows:
                    parsed = _parse_json_safe(sig["data"]) or {}
                    signals.append({
                        "id": sig["id"],
                        "account": sig["account"],
                        "day": sig["day"],
                        "version": sig["version"],
                        "reason": parsed.get("reason"),
                        "weights": {str(k): str(v) for k, v in parsed.get("weights", {}).items()}
                        if isinstance(parsed.get("weights"), dict)
                        else {},
                        "budget_cents": parsed.get("budget"),
                    })
            except sqlite3.Error:
                pass

        return {
            **base,
            "study_dir": str(study_dir),
            "summary": summary,
            "error_log": error_log,
            "nav_series": nav_series,
            "trades": trades,
            "trade_total": trade_total,
            "trades_truncated": trade_total > len(trades),
            "signals": signals,
        }

    @app.get("/api/v1/studies/{job_id}/trades", dependencies=[Depends(require_auth)])
    async def get_study_trades(job_id: int, offset: int = Query(default=0, ge=0), limit: int = Query(default=1000, ge=1, le=5000)):
        book_path = root / "studies" / str(job_id) / "book.db"
        if not view("SELECT 1 FROM study_job WHERE id=?", (job_id,)):
            raise HTTPException(status_code=404, detail="研究任务不存在")
        if not book_path.is_file():
            return {"trades": [], "total": 0, "offset": offset}
        book = Ledger(book_path)
        try:
            rows = book.rows("""
                SELECT o.account, o.day, o.security, o.side, f.bar, f.qty, f.price,
                       f.gross AS gross_cents, f.fee AS fee_cents, f.pnl AS pnl_cents, f.revision
                FROM fill f JOIN orders o ON o.id=f.order_id
                ORDER BY f.bar, o.account, f.rowid
                LIMIT ? OFFSET ?
            """, (limit, offset))
            total = book.rows("SELECT COUNT(*) AS n FROM fill")[0]["n"]
        except sqlite3.Error:
            rows, total = [], 0
        return {"trades": rows, "total": total, "offset": offset}

    @app.get("/api/v1/studies/{job_id}", dependencies=[Depends(require_auth)])
    async def get_study_detail(job_id: int):
        return _build_study_detail(job_id)

    @app.post("/api/v1/studies/compare", dependencies=[Depends(require_auth)])
    async def compare_studies(body: StudyCompareRequest):
        unique_ids = list(dict.fromkeys(body.job_ids))
        if len(unique_ids) < 2 or len(unique_ids) > 4:
            raise ValidationAPIError(
                "请选择 2 至 4 项已完成的不同研究任务进行对比",
                {"job_ids": "须选择 2 至 4 项不同任务"},
            )
        placeholders = ",".join("?" for _ in unique_ids)
        rows_map = {
            row["id"]: row
            for row in view(
                f"SELECT id,snapshot,mode,strategy,first,last,capital,slippage,state,result FROM study_job WHERE id IN ({placeholders})",
                tuple(unique_ids),
            )
        }
        if any(jid not in rows_map for jid in unique_ids):
            raise ValidationAPIError("包含不存在的研究任务", {"job_ids": "部分任务不存在"})
        jobs = [rows_map[jid] for jid in unique_ids]
        if any(job["state"] != "done" for job in jobs):
            raise ValidationAPIError("仅支持对比已完成的研究任务", {"job_ids": "存在未完成或失败的任务"})
        first_job = jobs[0]
        if any(job[key] != first_job[key] for job in jobs[1:] for key in ("mode", "first", "last")):
            raise ValidationAPIError(
                "请比较相同行情模式和相同起止日期的研究任务",
                {"job_ids": "所选任务的模式或起止日期不一致"},
            )

        items = []
        series_by_day: dict[str, dict] = {}
        for job in jobs:
            summary = _parse_json_safe(job["result"])
            if not summary:
                raise ValidationAPIError(f"任务 #{job['id']} 报告数据无法解析", {"job_ids": "报告数据异常"})
            for role in ("strategy", "benchmark"):
                missing = set(summary[role].get("missing", []))
                if {job["first"], job["last"]}.intersection(missing):
                    raise ValidationAPIError(
                        f"任务 #{job['id']} 缺少起点或终点的最终估值，已拦截区间收益比较",
                        {"job_ids": "缺少起点或终点最终估值，无法比较"},
                    )
            sm = summary["strategy"]
            bm = summary["benchmark"]
            excess = summary.get("excess_return")
            if excess is None and sm.get("cumulative_return") is not None and bm.get("cumulative_return") is not None:
                excess = sm["cumulative_return"] - bm["cumulative_return"]
            items.append({
                "id": job["id"],
                "snapshot": job["snapshot"],
                "snapshot_sha": summary.get("snapshot"),
                "strategy": job["strategy"],
                "version": summary.get("version"),
                "capital_cents": job["capital"],
                "slippage_bps": job["slippage"],
                "cumulative_return": sm.get("cumulative_return"),
                "benchmark_return": bm.get("cumulative_return"),
                "excess_return": excess,
                "annualized_return": sm.get("annualized_return"),
                "maximum_drawdown": sm.get("maximum_drawdown"),
                "sharpe": sm.get("sharpe"),
                "calmar": sm.get("calmar"),
                "win_rate": sm.get("win_rate"),
                "profit_loss_ratio": sm.get("profit_loss_ratio"),
                "fees_cents": sm.get("fees_cents"),
                "fill_rate": sm.get("fill_rate"),
                "turnover": sm.get("turnover"),
            })
            book_path = root / "studies" / str(job["id"]) / "book.db"
            if book_path.is_file():
                book = Ledger(book_path)
                for mark in book.rows(
                    "SELECT day, final, cash+holdings+receivable AS nav FROM mark WHERE account='strategy' ORDER BY day"
                ):
                    day_entry = series_by_day.setdefault(mark["day"], {})
                    if mark["final"]:
                        day_entry[str(job["id"])] = mark["nav"] / job["capital"] - 1.0
                    else:
                        day_entry[str(job["id"])] = None

        series = [
            {"day": day, "returns": series_by_day[day]}
            for day in sorted(series_by_day)
        ]
        return {
            "mode": first_job["mode"],
            "first": first_job["first"],
            "last": first_job["last"],
            "items": items,
            "series": series,
        }

    @app.get("/api/v1/system", dependencies=[Depends(require_auth)])
    async def get_system():
        health = build_health()
        admission = compute_market_admission()
        feed = market_feed()
        today = datetime.now(SHANGHAI).date()
        daily_report = []
        weekly_report = []
        daily_session = None
        weekly_range = None
        try:
            calendar = [date.fromisoformat(day) for day in feed.get("calendar", [])]
            closed = [day for day in calendar if day <= today]
            if closed:
                session = max(closed)
                week = [day for day in closed if day.isocalendar()[:2] == session.isocalendar()[:2]]
                daily_session = str(session)
                weekly_range = f"{week[0]} 至 {week[-1]}"
                daily_report = operations_report(ledger, [session])
                weekly_report = operations_report(ledger, week)
        except (ValueError, TypeError, ArithmeticError):
            pass

        reconcile_issues = []
        for failure in view("SELECT id, account, recorded, differences FROM reconcile_issue ORDER BY id DESC LIMIT 50"):
            try:
                diffs = json.loads(failure["differences"])
            except ValueError:
                diffs = []
            reconcile_issues.append({
                "id": failure["id"],
                "account": failure["account"],
                "recorded": failure["recorded"],
                "differences": diffs,
            })

        operations = view(
            "SELECT kind, instance, day, slot, result FROM operation ORDER BY day DESC, slot DESC LIMIT 120"
        )
        commands = view(
            "SELECT id, account, action, payload, recorded, result FROM command ORDER BY id DESC LIMIT 120"
        )

        backups_dir = root / "backups"
        backup_files = []
        if backups_dir.is_dir():
            for path in sorted(backups_dir.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True):
                st = path.stat()
                backup_files.append({
                    "filename": path.name,
                    "path": str(path),
                    "size_bytes": st.st_size,
                    "modified_at": datetime.fromtimestamp(st.st_mtime, tz=SHANGHAI).isoformat(timespec="seconds"),
                })

        return {
            "health": health,
            "market_admission": admission,
            "reconcile_issues": reconcile_issues,
            "daily_session": daily_session,
            "daily_report": daily_report,
            "weekly_range": weekly_range,
            "weekly_report": weekly_report,
            "operations": operations,
            "commands": commands,
            "backups": backup_files,
        }

    @app.post("/api/v1/system/backup", dependencies=[Depends(require_auth)])
    async def post_backup(body: BackupRequest | None = None):
        if not ledger.path.is_file():
            raise ValidationAPIError("在线账本尚未初始化，无法备份")
        now = datetime.now(SHANGHAI)
        if body and body.destination_path:
            dest = Path(body.destination_path).expanduser()
            if not dest.is_absolute():
                raise ValidationAPIError("备份路径必须是绝对路径", {"destination_path": "必须为绝对路径"})
        else:
            backups_dir = root / "backups"
            backups_dir.mkdir(parents=True, exist_ok=True)
            dest = backups_dir / f"manual-{now:%Y%m%d-%H%M%S}.db"
            counter = 2
            while dest.exists():
                dest = backups_dir / f"manual-{now:%Y%m%d-%H%M%S}-{counter}.db"
                counter += 1
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            ledger.backup(dest)
            check = Ledger(dest)
            integrity = check.rows("PRAGMA integrity_check")
            fk = check.rows("PRAGMA foreign_key_check")
            if integrity != [{"integrity_check": "ok"}] or fk:
                raise RuntimeError("备份完整性或外键校验未通过")
        except FileExistsError as exc:
            raise ValidationAPIError("目标备份文件已存在，为防覆盖已拒绝", {"destination_path": "文件已存在"}) from exc
        except (OSError, RuntimeError, sqlite3.Error) as exc:
            raise ValidationAPIError(f"备份失败：{exc}") from exc

        event_bus.publish("backup_created", {"filename": dest.name, "path": str(dest)})
        return {
            "filename": dest.name,
            "path": str(dest),
            "size_bytes": dest.stat().st_size,
            "verified": True,
            "created_at": now.isoformat(timespec="seconds"),
        }

    @app.get("/api/v1/system/logs", dependencies=[Depends(require_auth)])
    async def get_logs(
        source: str = Query(default="engine"),
        tail: int = Query(default=400, ge=10, le=2000),
    ):
        logs_dir = root / "Logs"
        available_sources = []
        if logs_dir.is_dir():
            available_sources = sorted(p.stem for p in logs_dir.glob("*.log") if p.is_file())
        if source not in ("engine", "scheduler", "web") and source not in available_sources:
            raise HTTPException(status_code=400, detail="无效日志来源")
        log_path = logs_dir / f"{source}.log"
        if not log_path.is_file() and available_sources:
            source = available_sources[0]
            log_path = logs_dir / f"{source}.log"
        lines: list[str] = []
        total_lines = 0
        if log_path.is_file():
            try:
                content = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
                total_lines = len(content)
                lines = content[-tail:]
            except OSError:
                lines = []
        return {
            "source": source,
            "available_sources": available_sources,
            "lines": lines,
            "total_lines": total_lines,
        }

    @app.get("/api/v1/market/watchlist", dependencies=[Depends(require_auth)])
    async def get_market_watchlist():
        entries = list_watchlist(ledger)
        symbols = [item["symbol"] for item in entries]
        quotes: dict[str, dict] = {}
        quote_error: str | None = None
        try:
            quotes = await asyncio.to_thread(fetch_realtime_quotes, symbols)
        except (PublicMarketError, ValueError) as exc:
            quote_error = str(exc)

        latest_quant = {}
        if ledger.path.is_file():
            for row in view("""
                SELECT f.symbol, f.direction, f.up_probability, f.expected_return, f.confidence, f.base_day
                FROM ai_forecast f
                JOIN (SELECT symbol, MAX(id) AS max_id FROM ai_forecast WHERE source='quant' GROUP BY symbol) latest
                  ON latest.max_id = f.id
            """):
                latest_quant[row["symbol"]] = row

        items = []
        for entry in entries:
            sym = entry["symbol"]
            q = quotes.get(sym)
            lq = latest_quant.get(sym)
            items.append({
                "symbol": sym,
                "name": (q["name"] if q else None) or entry["name"],
                "quote": q,
                "latest_quant": lq,
            })
        return {
            "items": items,
            "source": PUBLIC_SOURCE_LABEL,
            "quote_error": quote_error,
        }

    @app.post("/api/v1/market/watchlist", dependencies=[Depends(require_auth)])
    async def post_market_watchlist(body: WatchlistAddRequest):
        if not ledger.path.is_file():
            raise ValidationAPIError("调度尚未初始化在线账本")
        try:
            added = await asyncio.to_thread(add_watchlist_symbol, ledger, body.symbol, body.name)
        except ValueError as exc:
            raise ValidationAPIError(str(exc), {"symbol": str(exc)}) from exc
        except PublicMarketError as exc:
            raise ValidationAPIError(str(exc), {"symbol": str(exc)}) from exc
        event_bus.publish("watchlist_updated", added)
        return {"item": added}

    @app.delete("/api/v1/market/watchlist/{symbol}", dependencies=[Depends(require_auth)])
    async def delete_market_watchlist(symbol: str):
        try:
            norm = normalize_symbol(symbol)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        removed = remove_watchlist_symbol(ledger, norm)
        if not removed:
            raise HTTPException(status_code=404, detail="该标的不在自选列表中")
        event_bus.publish("watchlist_updated", {"symbol": norm})
        return {"deleted": norm}

    @app.get("/api/v1/market/detail/{symbol}", dependencies=[Depends(require_auth)])
    async def get_market_detail(symbol: str, horizon_days: int = Query(default=5, ge=1, le=20)):
        try:
            norm = normalize_symbol(symbol)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        quotes_err: str | None = None
        quote: dict | None = None
        try:
            qmap = await asyncio.to_thread(fetch_realtime_quotes, [norm])
            quote = qmap.get(norm)
        except PublicMarketError as exc:
            quotes_err = str(exc)

        intraday: dict = {"symbol": norm, "date": "", "points": []}
        intraday_err: str | None = None
        try:
            intraday = await asyncio.to_thread(fetch_intraday_minute, norm)
        except PublicMarketError as exc:
            intraday_err = str(exc)

        klines: list[dict] = []
        kline_err: str | None = None
        try:
            klines = await asyncio.to_thread(fetch_daily_klines, norm, count=360)
        except PublicMarketError as exc:
            kline_err = str(exc)

        quant_forecast: dict | None = None
        quant_err: str | None = None
        if klines:
            try:
                quant_forecast = await asyncio.to_thread(predict_symbol, norm, klines, horizon_days=horizon_days)
                if ledger.path.is_file():
                    backfill_forecasts(ledger, norm, klines)
                    record_quant_forecast_if_needed(ledger, quant_forecast)
            except ValueError as exc:
                quant_err = str(exc)

        history = list_forecasts(ledger, symbol=norm, limit=20)
        return {
            "symbol": norm,
            "source": PUBLIC_SOURCE_LABEL,
            "quote": quote,
            "intraday": intraday,
            "klines": klines[-240:],
            "quant_forecast": quant_forecast,
            "forecasts": history["forecasts"],
            "forecast_stats": history["stats"],
            "errors": {
                "quote": quotes_err,
                "intraday": intraday_err,
                "klines": kline_err,
                "quant": quant_err,
            },
        }

    @app.post("/api/v1/market/sync-snapshot", dependencies=[Depends(require_auth)])
    async def post_sync_public_snapshot(body: SyncSnapshotRequest | None = None):
        req = body or SyncSnapshotRequest()
        try:
            info = await asyncio.to_thread(
                sync_public_snapshot,
                root / "snapshots",
                days=req.days,
                include_minutes=req.include_minutes,
            )
        except (PublicMarketError, SnapshotValidationError) as exc:
            raise ValidationAPIError(f"同步公开行情快照失败：{exc}") from exc
        event_bus.publish("snapshot_imported", {"filename": info["filename"], "source": "public_sync"})
        return {"snapshot": info}

    @app.post("/api/v1/ai/test-connection", dependencies=[Depends(require_auth)])
    async def post_ai_test_connection(
        x_llm_api_key: str | None = Header(default=None, alias="X-LLM-API-Key"),
        x_llm_base_url: str | None = Header(default=None, alias="X-LLM-Base-URL"),
        x_llm_model: str | None = Header(default=None, alias="X-LLM-Model"),
    ):
        try:
            res = await asyncio.to_thread(
                deepseek_test_connection,
                api_key=x_llm_api_key or "",
                base_url=x_llm_base_url or DEFAULT_BASE_URL,
                model=x_llm_model or DEFAULT_MODEL,
            )
        except DeepSeekError as exc:
            raise ValidationAPIError(str(exc), {"api_key": str(exc)}) from exc
        return res

    @app.post("/api/v1/ai/analyze-symbol", dependencies=[Depends(require_auth)])
    async def post_ai_analyze_symbol(
        body: AIAnalyzeSymbolRequest,
        x_llm_api_key: str | None = Header(default=None, alias="X-LLM-API-Key"),
        x_llm_base_url: str | None = Header(default=None, alias="X-LLM-Base-URL"),
        x_llm_model: str | None = Header(default=None, alias="X-LLM-Model"),
    ):
        try:
            norm = normalize_symbol(body.symbol)
        except ValueError as exc:
            raise ValidationAPIError(str(exc), {"symbol": str(exc)}) from exc

        try:
            quotes = await asyncio.to_thread(fetch_realtime_quotes, [norm])
            quote = quotes.get(norm)
            if not quote:
                raise ValidationAPIError(f"未能获取 {norm} 的实时报价，无法开展实时研判")
            klines = await asyncio.to_thread(fetch_daily_klines, norm, count=360)
        except PublicMarketError as exc:
            raise ValidationAPIError(str(exc)) from exc

        quant_forecast = None
        if len(klines) >= 110:
            try:
                quant_forecast = await asyncio.to_thread(predict_symbol, norm, klines, horizon_days=body.horizon_days)
            except ValueError:
                quant_forecast = None

        positions = view(
            """
            SELECT lot.account, lot.day, lot.qty, lot.cost
            FROM lot JOIN account a ON a.id=lot.account
            WHERE lot.security=? AND lot.qty>0 AND a.strategy IS NOT NULL
            """,
            (norm,),
        )

        try:
            analysis = await asyncio.to_thread(
                deepseek_analyze_symbol,
                api_key=x_llm_api_key or "",
                base_url=x_llm_base_url or DEFAULT_BASE_URL,
                model=x_llm_model or DEFAULT_MODEL,
                symbol=norm,
                quote=quote,
                recent_klines=klines,
                quant_forecast=quant_forecast,
                positions=positions,
            )
        except DeepSeekError as exc:
            raise ValidationAPIError(str(exc), {"api_key": str(exc)}) from exc

        base_day = klines[-1]["day"] if klines else datetime.now(SHANGHAI).date().isoformat()
        base_price = float(quote["price"])
        base_adjusted = float(klines[-1]["adjusted_close"]) if klines else base_price
        if ledger.path.is_file():
            record_llm_forecast(
                ledger,
                symbol=norm,
                base_day=base_day,
                base_price=base_price,
                base_adjusted_price=base_adjusted,
                horizon_days=body.horizon_days,
                analysis=analysis,
            )
        return {"symbol": norm, "base_day": base_day, "analysis": analysis}

    @app.post("/api/v1/ai/diagnose-study/{job_id}", dependencies=[Depends(require_auth)])
    async def post_ai_diagnose_study(
        job_id: int,
        x_llm_api_key: str | None = Header(default=None, alias="X-LLM-API-Key"),
        x_llm_base_url: str | None = Header(default=None, alias="X-LLM-Base-URL"),
        x_llm_model: str | None = Header(default=None, alias="X-LLM-Model"),
    ):
        detail = _build_study_detail(job_id)
        if detail["state"] != "done" or not detail.get("summary"):
            raise ValidationAPIError("仅支持对已完成的回测报告进行 AI 诊断")
        try:
            diagnosis = await asyncio.to_thread(
                deepseek_diagnose_study,
                api_key=x_llm_api_key or "",
                base_url=x_llm_base_url or DEFAULT_BASE_URL,
                model=x_llm_model or DEFAULT_MODEL,
                study_detail=detail,
            )
        except DeepSeekError as exc:
            raise ValidationAPIError(str(exc), {"api_key": str(exc)}) from exc
        return {"job_id": job_id, "diagnosis": diagnosis}

    @app.get("/api/v1/ai/forecasts", dependencies=[Depends(require_auth)])
    async def get_ai_forecasts(
        symbol: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
    ):
        norm = normalize_symbol(symbol) if symbol else None
        return list_forecasts(ledger, symbol=norm, limit=limit)

    return app
