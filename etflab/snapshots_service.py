"""研究快照的校验、元数据解析、安全导入与列表管理。"""
import hashlib
import json
import os
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tempfile import NamedTemporaryFile

from .domain import SHANGHAI, SUPPORTED
from .worker import SNAPSHOT_NAME

MAX_SNAPSHOT_BYTES = 120_000_000
_METADATA_CACHE: dict[tuple[str, int, int], dict] = {}


class SnapshotValidationError(ValueError):
    """快照文件格式或内容校验失败。"""


def _parse_iso_date(value, field_name: str) -> date:
    if not isinstance(value, str):
        raise SnapshotValidationError(f"{field_name} 必须是 YYYY-MM-DD 日期字符串")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise SnapshotValidationError(f"{field_name} 日期格式无效: {value}") from exc


def _parse_aware_datetime(value, field_name: str) -> datetime:
    if not isinstance(value, str):
        raise SnapshotValidationError(f"{field_name} 必须是带时区的 ISO 时间字符串")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise SnapshotValidationError(f"{field_name} 时间格式无效: {value}") from exc
    if parsed.utcoffset() is None:
        raise SnapshotValidationError(f"{field_name} 缺少时区信息")
    return parsed


def _parse_positive_decimal(value, field_name: str) -> Decimal:
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise SnapshotValidationError(f"{field_name} 数值无效") from exc
    if not dec.is_finite() or dec < 0:
        raise SnapshotValidationError(f"{field_name} 必须为非负有限数值")
    return dec


def inspect_snapshot_payload(raw: bytes, filename: str, size_bytes: int, modified_at: str | None = None) -> dict:
    sha256 = hashlib.sha256(raw).hexdigest()
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise SnapshotValidationError(f"JSON 解析失败: {exc}") from exc
    if not isinstance(payload, dict):
        raise SnapshotValidationError("快照顶层必须是 JSON 对象")

    for required in ("sessions", "listed", "rules", "unsupported_actions"):
        if required not in payload:
            raise SnapshotValidationError(f"缺少必填字段: {required}")

    raw_sessions = payload["sessions"]
    if not isinstance(raw_sessions, list) or not raw_sessions:
        raise SnapshotValidationError("sessions 必须是非空数组")

    sessions: list[str] = []
    parsed_sessions: list[date] = []
    has_minutes = False
    minute_days_count = 0
    cash_event_count = 0
    verified_days_count = 0

    for idx, entry in enumerate(raw_sessions):
        if not isinstance(entry, dict):
            raise SnapshotValidationError(f"sessions[{idx}] 必须是对象")
        day_str = entry.get("day")
        day_val = _parse_iso_date(day_str, f"sessions[{idx}].day")
        parsed_sessions.append(day_val)
        sessions.append(day_str)
        if not isinstance(entry.get("verified"), bool):
            raise SnapshotValidationError(f"{day_str} 缺少有效的 verified 布尔标志")
        if entry.get("verified") is True:
            verified_days_count += 1
        market = entry.get("market")
        if not isinstance(market, dict):
            raise SnapshotValidationError(f"sessions[{idx}].market 必须是对象")
        day_has_minutes = False
        for symbol, row in market.items():
            if not isinstance(row, dict):
                raise SnapshotValidationError(f"{day_str} 的 {symbol} 行情必须是对象")
            if not isinstance(row.get("verified"), bool):
                raise SnapshotValidationError(f"{day_str} 的 {symbol} 缺少有效的 verified 布尔标志")
            if "available" not in row:
                raise SnapshotValidationError(f"{day_str} 的 {symbol} 缺少 available 字段")
            _parse_aware_datetime(row["available"], f"{day_str}.{symbol}.available")
            if "adjusted" not in row:
                raise SnapshotValidationError(f"{day_str} 的 {symbol} 缺少 adjusted 字段")
            _parse_positive_decimal(row["adjusted"], f"{day_str}.{symbol}.adjusted")
            if "close" not in row:
                raise SnapshotValidationError(f"{day_str} 的 {symbol} 缺少 close 字段")
            _parse_positive_decimal(row["close"], f"{day_str}.{symbol}.close")
            open_verified = row.get("open_verified") is True
            ref_verified = row.get("reference_verified") is True
            if open_verified or ref_verified:
                for req_key in ("reference", "lower", "upper"):
                    if req_key not in row:
                        raise SnapshotValidationError(f"{day_str} 的 {symbol} 缺少 {req_key} 字段")
                ref_val = _parse_positive_decimal(row["reference"], f"{day_str}.{symbol}.reference")
                low_val = _parse_positive_decimal(row["lower"], f"{day_str}.{symbol}.lower")
                high_val = _parse_positive_decimal(row["upper"], f"{day_str}.{symbol}.upper")
                if not (Decimal("0") < low_val <= ref_val <= high_val):
                    raise SnapshotValidationError(f"{day_str} 的 {symbol} 参考价与涨跌停价限关系无效")
                if not isinstance(row.get("tradable"), bool):
                    raise SnapshotValidationError(f"{day_str} 的 {symbol} 缺少有效的 tradable 布尔标志")
            if open_verified:
                if "open" not in row:
                    raise SnapshotValidationError(f"{day_str} 的 {symbol} 缺少 open 字段")
                _parse_positive_decimal(row["open"], f"{day_str}.{symbol}.open")
                if "open_available" in row:
                    _parse_aware_datetime(row["open_available"], f"{day_str}.{symbol}.open_available")
                elif "cutoff" in payload:
                    raise SnapshotValidationError(f"{day_str} 的 {symbol} 冻结快照缺少 open_available 字段")
                if "open_tradable" in row and not isinstance(row["open_tradable"], bool):
                    raise SnapshotValidationError(f"{day_str} 的 {symbol}.open_tradable 必须是布尔值")
            minutes = row.get("minutes")
            if minutes:
                if not isinstance(minutes, list):
                    raise SnapshotValidationError(f"{day_str} 的 {symbol}.minutes 必须是数组")
                for m_idx, bar in enumerate(minutes):
                    if not isinstance(bar, dict):
                        raise SnapshotValidationError(f"{day_str} 的 {symbol}.minutes[{m_idx}] 必须是对象")
                    if "end" not in bar:
                        raise SnapshotValidationError(f"{day_str} 的 {symbol}.minutes[{m_idx}] 缺少 end 字段")
                    end_dt = _parse_aware_datetime(bar["end"], f"{day_str}.{symbol}.minutes[{m_idx}].end")
                    if end_dt.astimezone(SHANGHAI).date() != day_val:
                        raise SnapshotValidationError(f"{day_str} 的 {symbol}.minutes[{m_idx}].end 日期与交易日不一致")
                    if "available" in bar:
                        _parse_aware_datetime(bar["available"], f"{day_str}.{symbol}.minutes[{m_idx}].available")
                    for p_key in ("low", "high", "close"):
                        if p_key not in bar:
                            raise SnapshotValidationError(f"{day_str} 的 {symbol}.minutes[{m_idx}] 缺少 {p_key} 字段")
                        _parse_positive_decimal(bar[p_key], f"{day_str}.{symbol}.minutes[{m_idx}].{p_key}")
                    if type(bar.get("volume")) is not int or bar["volume"] < 0:
                        raise SnapshotValidationError(f"{day_str} 的 {symbol}.minutes[{m_idx}].volume 必须是非负整数")
                    if not isinstance(bar.get("status_known"), bool) or not isinstance(bar.get("complete"), bool):
                        raise SnapshotValidationError(f"{day_str} 的 {symbol}.minutes[{m_idx}] 缺少状态布尔标志")
                    if "halted" in bar and not isinstance(bar["halted"], bool):
                        raise SnapshotValidationError(f"{day_str} 的 {symbol}.minutes[{m_idx}].halted 必须是布尔值")
                has_minutes = True
                day_has_minutes = True
        if day_has_minutes:
            minute_days_count += 1
        cash_events = entry.get("cash_events", [])
        if not isinstance(cash_events, list):
            raise SnapshotValidationError(f"sessions[{idx}].cash_events 必须是数组")
        for ev_idx, ev in enumerate(cash_events):
            if not isinstance(ev, dict):
                raise SnapshotValidationError(f"{day_str}.cash_events[{ev_idx}] 必须是对象")
            if not isinstance(ev.get("id"), str) or not ev["id"]:
                raise SnapshotValidationError(f"{day_str}.cash_events[{ev_idx}] 缺少有效 id")
            if ev.get("security") not in SUPPORTED:
                raise SnapshotValidationError(f"{day_str}.cash_events[{ev_idx}] 标的无效")
            if ev.get("stage") not in ("registered", "receivable", "paid"):
                raise SnapshotValidationError(f"{day_str}.cash_events[{ev_idx}] stage 无效")
            if "per_share" not in ev:
                raise SnapshotValidationError(f"{day_str}.cash_events[{ev_idx}] 缺少 per_share")
            _parse_positive_decimal(ev["per_share"], f"{day_str}.cash_events[{ev_idx}].per_share")
            if "effective" in ev:
                _parse_aware_datetime(ev["effective"], f"{day_str}.cash_events[{ev_idx}].effective")
        cash_event_count += len(cash_events)

    if sorted(set(parsed_sessions)) != parsed_sessions:
        raise SnapshotValidationError("sessions 交易日历存在重复或未按升序排列")

    listed_raw = payload["listed"]
    if not isinstance(listed_raw, dict) or not listed_raw:
        raise SnapshotValidationError("listed 必须是非空标的映射")
    listed: dict[str, str] = {}
    for symbol, day_val in listed_raw.items():
        if symbol not in SUPPORTED:
            raise SnapshotValidationError(f"标的 {symbol} 超出允许白名单 {SUPPORTED}")
        _parse_iso_date(day_val, f"listed[{symbol}]")
        listed[symbol] = day_val
    if "SH.510300" not in listed:
        raise SnapshotValidationError("listed 缺少基准标的 SH.510300")

    for entry in raw_sessions:
        unknown = set(entry["market"]) - set(listed)
        if unknown:
            raise SnapshotValidationError(f"{entry['day']} 的行情包含未在 listed 中的标的: {', '.join(sorted(unknown))}")

    rules_raw = payload["rules"]
    if not isinstance(rules_raw, dict):
        raise SnapshotValidationError("rules 必须是对象")
    for symbol, ranges in rules_raw.items():
        if not isinstance(ranges, list):
            raise SnapshotValidationError(f"rules[{symbol}] 必须是数组")
        for r_idx, item in enumerate(ranges):
            if not isinstance(item, dict):
                raise SnapshotValidationError(f"rules[{symbol}][{r_idx}] 必须是对象")
            if not isinstance(item.get("version"), str) or not item["version"]:
                raise SnapshotValidationError(f"rules[{symbol}][{r_idx}] 缺少 version")
            if not isinstance(item.get("source"), str) or not item["source"]:
                raise SnapshotValidationError(f"rules[{symbol}][{r_idx}] 缺少 source")
            if not isinstance(item.get("same_day_sell"), bool):
                raise SnapshotValidationError(f"rules[{symbol}][{r_idx}].same_day_sell 必须是布尔值")
            if type(item.get("lot")) is not int or item["lot"] <= 0:
                raise SnapshotValidationError(f"rules[{symbol}][{r_idx}].lot 必须是正整数")
            tick_val = _parse_positive_decimal(item.get("tick"), f"rules[{symbol}][{r_idx}].tick")
            if tick_val <= 0:
                raise SnapshotValidationError(f"rules[{symbol}][{r_idx}].tick 必须大于 0")
            if type(item.get("fee_bps")) is not int or item["fee_bps"] < 0:
                raise SnapshotValidationError(f"rules[{symbol}][{r_idx}].fee_bps 必须是非负整数")
            if type(item.get("min_fee")) is not int or item["min_fee"] < 0:
                raise SnapshotValidationError(f"rules[{symbol}][{r_idx}].min_fee 必须是非负整数")
        starts = [_parse_iso_date(item.get("start"), f"rules[{symbol}].start") for item in ranges]
        ends = [_parse_iso_date(item.get("end"), f"rules[{symbol}].end") for item in ranges]
        if any(s > e for s, e in zip(starts, ends)) or any(a >= b for a, b in zip(ends, starts[1:])):
            raise SnapshotValidationError(f"rules[{symbol}] 规则有效期重叠或顺序错误")

    unsupported_raw = payload["unsupported_actions"]
    if not isinstance(unsupported_raw, list):
        raise SnapshotValidationError("unsupported_actions 必须是数组")
    unsupported_actions = [str(_parse_iso_date(day_val, "unsupported_actions")) for day_val in unsupported_raw]

    return {
        "filename": filename,
        "size_bytes": size_bytes,
        "sha256": sha256,
        "valid": True,
        "error": None,
        "listed": listed,
        "first_day": sessions[0],
        "last_day": sessions[-1],
        "session_count": len(sessions),
        "verified_days_count": verified_days_count,
        "sessions": sessions,
        "has_minutes": has_minutes,
        "minute_days_count": minute_days_count,
        "cash_event_count": cash_event_count,
        "unsupported_actions": unsupported_actions,
        "cutoff": payload.get("cutoff"),
        "source": payload.get("source"),
        "calendar_source": payload.get("calendar_source"),
        "modified_at": modified_at,
    }


def validate_and_inspect_snapshot(path: Path) -> dict:
    name = path.name
    if not path.is_file() or path.is_symlink():
        return {
            "filename": name, "size_bytes": 0, "sha256": None, "valid": False,
            "error": "快照不存在或为软链接", "listed": {}, "first_day": None,
            "last_day": None, "session_count": 0, "verified_days_count": 0,
            "sessions": [], "has_minutes": False, "minute_days_count": 0,
            "cash_event_count": 0, "unsupported_actions": [], "cutoff": None,
            "source": None, "calendar_source": None, "modified_at": None,
        }
    stat = path.stat()
    modified_at = datetime.fromtimestamp(stat.st_mtime, tz=SHANGHAI).isoformat(timespec="seconds")
    cache_key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
    if cache_key in _METADATA_CACHE:
        return _METADATA_CACHE[cache_key]

    if stat.st_size > MAX_SNAPSHOT_BYTES:
        info = {
            "filename": name, "size_bytes": stat.st_size, "sha256": None, "valid": False,
            "error": f"文件大小超出 {MAX_SNAPSHOT_BYTES // 1_000_000}MB 限制", "listed": {},
            "first_day": None, "last_day": None, "session_count": 0, "verified_days_count": 0,
            "sessions": [], "has_minutes": False, "minute_days_count": 0,
            "cash_event_count": 0, "unsupported_actions": [], "cutoff": None,
            "source": None, "calendar_source": None, "modified_at": modified_at,
        }
        _METADATA_CACHE[cache_key] = info
        return info

    try:
        raw = path.read_bytes()
        info = inspect_snapshot_payload(raw, name, stat.st_size, modified_at)
        if not SNAPSHOT_NAME.fullmatch(name):
            info["valid"] = False
            info["error"] = "文件名不符合规范（仅允许字母数字、下划线和短横线，且以 .json 结尾）"
    except (SnapshotValidationError, OSError) as exc:
        info = {
            "filename": name, "size_bytes": stat.st_size, "sha256": None, "valid": False,
            "error": str(exc), "listed": {}, "first_day": None, "last_day": None,
            "session_count": 0, "verified_days_count": 0, "sessions": [],
            "has_minutes": False, "minute_days_count": 0, "cash_event_count": 0,
            "unsupported_actions": [], "cutoff": None, "source": None,
            "calendar_source": None, "modified_at": modified_at,
        }
    if len(_METADATA_CACHE) > 256:
        _METADATA_CACHE.clear()
    _METADATA_CACHE[cache_key] = info
    return info


def _sanitize_stem(original_name: str) -> str:
    base = Path(original_name).name
    stem = Path(base).stem
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", stem).strip("-_")
    if not cleaned:
        cleaned = "snapshot"
    if not cleaned[0].isalnum():
        cleaned = "s-" + cleaned
    return cleaned[:58]


def sanitize_snapshot_name(original_name: str, snapshots_dir: Path) -> str:
    stem_part = _sanitize_stem(original_name)
    candidate = f"{stem_part}.json"
    suffix = 2
    while (snapshots_dir / candidate).exists():
        tag = f"-{suffix}"
        candidate = f"{stem_part[:59 - len(tag)]}{tag}.json"
        suffix += 1
    return candidate


def import_snapshot_bytes(snapshots_dir: Path, original_name: str, raw: bytes) -> dict:
    if not raw:
        raise SnapshotValidationError("导入的文件内容为空")
    if len(raw) > MAX_SNAPSHOT_BYTES:
        raise SnapshotValidationError(f"快照文件超出 {MAX_SNAPSHOT_BYTES // 1_000_000}MB 大小限制")
    snapshots_dir.mkdir(parents=True, exist_ok=True)
    stem_part = _sanitize_stem(original_name)
    # 先校验完整内容，校验不通过直接抛错且不污染快照目录。
    inspect_snapshot_payload(raw, f"{stem_part}.json", len(raw))
    temp_path = None
    target_path = None
    try:
        with NamedTemporaryFile(mode="wb", dir=snapshots_dir, prefix=".import-", suffix=".tmp", delete=False) as tmp:
            tmp.write(raw)
            tmp.flush()
            os.fsync(tmp.fileno())
            temp_path = Path(tmp.name)
        suffix = 1
        while True:
            if suffix == 1:
                candidate = f"{stem_part}.json"
            else:
                tag = f"-{suffix}"
                candidate = f"{stem_part[:59 - len(tag)]}{tag}.json"
            candidate_path = snapshots_dir / candidate
            try:
                os.link(temp_path, candidate_path)
                target_path = candidate_path
                break
            except FileExistsError:
                suffix += 1
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink(missing_ok=True)
    return validate_and_inspect_snapshot(target_path)


def list_snapshots(snapshots_dir: Path) -> list[dict]:
    if not snapshots_dir.is_dir():
        return []
    files = sorted(
        (p for p in snapshots_dir.iterdir() if p.suffix.lower() == ".json" and not p.name.startswith(".")),
        key=lambda p: p.stat().st_mtime if p.exists() else 0,
        reverse=True,
    )
    return [validate_and_inspect_snapshot(path) for path in files]
