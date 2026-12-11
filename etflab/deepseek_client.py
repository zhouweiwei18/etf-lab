"""DeepSeek OpenAI 兼容接口客户端（纯标准库，密钥不落盘不入日志）。"""
import json
import re
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_BASE_URL = "https://api.deepseek.com/v1"
DEFAULT_MODEL = "deepseek-chat"


class DeepSeekError(RuntimeError):
    """DeepSeek API 调用异常。"""


def _extract_json_object(text: str) -> dict:
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    if fence:
        cleaned = fence.group(1)
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except ValueError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(cleaned[start:end + 1])
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    raise DeepSeekError("DeepSeek 返回内容未能解析为结构化 JSON")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # 不跟随重定向，避免 Authorization 被转发到其他地址


_OPENER = urllib.request.build_opener(_NoRedirect)


def _open(req, timeout):
    return _OPENER.open(req, timeout=timeout)


def _chat_completion(
    *,
    api_key: str,
    base_url: str = DEFAULT_BASE_URL,
    model: str = DEFAULT_MODEL,
    messages: list[dict[str, str]],
    max_tokens: int = 1200,
    timeout: float = 45.0,
    require_json: bool = True,
) -> tuple[str, str | None]:
    token = api_key.strip()
    if not token:
        raise DeepSeekError("尚未配置 DeepSeek API Key，请先在「偏好设置 → AI 模型」中填写并保存")

    try:
        base = urllib.parse.urlsplit(base_url.strip() or DEFAULT_BASE_URL)
        if (base.scheme not in {"http", "https"} or not base.hostname or base.username is not None
                or base.query or base.fragment or base.port == 0
                or any(character.isspace() for character in base.geturl())):
            raise ValueError
    except ValueError as exc:
        raise DeepSeekError("API Base URL 无效，请填写接口根地址，例如 https://api.deepseek.com/v1") from exc
    if base.scheme == "http" and base.hostname.lower() not in {"localhost", "127.0.0.1", "::1"}:
        raise DeepSeekError("远端 API Base URL 必须使用 HTTPS；仅本机回环地址允许使用 HTTP")
    path = base.path.rstrip("/")
    if not path.endswith("/chat/completions"):
        path += "/chat/completions"
    endpoint = base._replace(path=path).geturl()
    body: dict = {
        "model": model.strip() or DEFAULT_MODEL,
        "messages": messages,
        "max_tokens": max_tokens,
    }
    if "reasoner" not in body["model"]:
        body["temperature"] = 0.2
        if require_json:
            body["response_format"] = {"type": "json_object"}

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "ETF-Lab-macOS/1.0",
        },
    )
    try:
        with _open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise DeepSeekError("DeepSeek API Key 无效或已过期（HTTP 401）") from exc
        if exc.code == 402:
            raise DeepSeekError("DeepSeek 账户余额不足（HTTP 402）") from exc
        if exc.code == 429:
            raise DeepSeekError("DeepSeek 接口请求过于频繁或配额受限（HTTP 429）") from exc
        raise DeepSeekError(f"DeepSeek 接口返回错误（HTTP {exc.code}）") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise DeepSeekError(f"连接 DeepSeek 超时或网络不可达：{exc}") from exc

    try:
        data = json.loads(raw)
        message = data["choices"][0]["message"]
        content = str(message.get("content") or "")
        reasoning = message.get("reasoning_content")
        return content, (str(reasoning) if reasoning else None)
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise DeepSeekError(f"DeepSeek 响应结构异常：{exc}") from exc


def test_connection(*, api_key: str, base_url: str = DEFAULT_BASE_URL, model: str = DEFAULT_MODEL) -> dict:
    content, _ = _chat_completion(
        api_key=api_key,
        base_url=base_url,
        model=model,
        messages=[
            {"role": "user", "content": "请只回复 JSON: {\"ok\": true, \"reply\": \"connected\"}"}
        ],
        max_tokens=512,
        timeout=30.0,
        require_json=False,
    )
    reply = content.strip()
    if not reply:
        raise DeepSeekError("DeepSeek 已响应，但未返回最终答复，请确认所选模型可用")
    return {"ok": True, "model": model.strip() or DEFAULT_MODEL, "reply": reply[:120]}


def analyze_symbol(
    *,
    api_key: str,
    base_url: str = DEFAULT_BASE_URL,
    model: str = DEFAULT_MODEL,
    symbol: str,
    quote: dict,
    recent_klines: list[dict],
    quant_forecast: dict | None,
    positions: list[dict],
) -> dict:
    system_prompt = (
        "你是一位严谨的中国 A 股 ETF 量化投研助理。你必须基于提供的真实实时行情、均线位置、定量模型概率和持仓上下文做客观分析，"
        "不得编造未提供的数据，也不得给出保证收益的承诺。请严格返回 JSON 对象，字段如下：\n"
        '{"stance": "bullish|neutral|bearish", "confidence": 0到100整数, '
        '"headline": "一句话核心结论（不超过35字）", '
        '"technical_summary": "技术面与均线结构解读（80-150字）", '
        '"quant_alignment": "与定量AI概率和因子的交叉印证（60-120字）", '
        '"risks": ["风险点1", "风险点2", "风险点3"], '
        '"action_suggestion": "纪律性观察与仓位应对建议（仅供研究参考，60-120字）"}'
    )
    tail_klines = [
        {
            "day": row["day"],
            "close": row["close"],
            "adjusted_close": row["adjusted_close"],
            "ma20": row.get("ma20"),
            "ma60": row.get("ma60"),
            "ma120": row.get("ma120"),
        }
        for row in recent_klines[-10:]
    ]
    context = {
        "symbol": symbol,
        "realtime_quote": quote,
        "recent_10_sessions": tail_klines,
        "quant_model_5d": quant_forecast,
        "paper_positions_for_symbol": positions,
    }
    content, reasoning = _chat_completion(
        api_key=api_key,
        base_url=base_url,
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
        ],
        max_tokens=1200,
        timeout=45.0,
        require_json=True,
    )
    parsed = _extract_json_object(content)
    stance = str(parsed.get("stance", "neutral")).lower()
    if stance not in ("bullish", "neutral", "bearish"):
        stance = "neutral"
    try:
        confidence = max(0, min(100, int(parsed.get("confidence", 50))))
    except (ValueError, TypeError):
        confidence = 50
    risks = parsed.get("risks")
    if not isinstance(risks, list):
        risks = []
    return {
        "model": (model or DEFAULT_MODEL).strip(),
        "stance": stance,
        "confidence": confidence,
        "headline": str(parsed.get("headline") or "已完成实时标的研判"),
        "technical_summary": str(parsed.get("technical_summary") or ""),
        "quant_alignment": str(parsed.get("quant_alignment") or ""),
        "risks": [str(item) for item in risks[:5]],
        "action_suggestion": str(parsed.get("action_suggestion") or ""),
        "reasoning_summary": reasoning[:800] if reasoning else None,
    }


def diagnose_study(
    *,
    api_key: str,
    base_url: str = DEFAULT_BASE_URL,
    model: str = DEFAULT_MODEL,
    study_detail: dict,
) -> dict:
    system_prompt = (
        "你是一位资深的 ETF 量化策略回测评审专家。请基于提供的回测绩效、基准对照、费用磨损、成交与信号样本做诊断，"
        "严禁编造未出现的数值。请严格返回 JSON 对象：\n"
        '{"rating": "优秀|良好|一般|偏弱", '
        '"summary": "一句话核心诊断结论", '
        '"strengths": ["优势1", "优势2"], '
        '"weaknesses": ["短板或隐患1", "短板或隐患2"], '
        '"cost_and_drawdown_analysis": "手续费磨损、换手与最大回撤分析", '
        '"improvements": ["可验证改进建议1", "可验证改进建议2"]}'
    )
    compact = {
        "id": study_detail["id"],
        "strategy": study_detail["strategy"],
        "mode": study_detail["mode"],
        "first": study_detail["first"],
        "last": study_detail["last"],
        "capital_cents": study_detail["capital_cents"],
        "slippage_bps": study_detail["slippage_bps"],
        "summary": study_detail.get("summary"),
        "trades_sample": study_detail.get("trades", [])[:40],
        "signals_sample": study_detail.get("signals", [])[:30],
    }
    content, reasoning = _chat_completion(
        api_key=api_key,
        base_url=base_url,
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(compact, ensure_ascii=False)},
        ],
        max_tokens=1300,
        timeout=45.0,
        require_json=True,
    )
    parsed = _extract_json_object(content)
    valid_ratings = {"优秀", "良好", "一般", "偏弱"}
    raw_rating = str(parsed.get("rating") or "").strip()
    summary = str(parsed.get("summary") or "").strip()
    strengths = [str(x).strip() for x in parsed.get("strengths", [])[:5] if str(x).strip()] if isinstance(parsed.get("strengths"), list) else []
    weaknesses = [str(x).strip() for x in parsed.get("weaknesses", [])[:5] if str(x).strip()] if isinstance(parsed.get("weaknesses"), list) else []
    cost_analysis = str(parsed.get("cost_and_drawdown_analysis") or "").strip()
    improvements = [str(x).strip() for x in parsed.get("improvements", [])[:5] if str(x).strip()] if isinstance(parsed.get("improvements"), list) else []
    has_evidence = bool(strengths or weaknesses or cost_analysis or improvements)
    if raw_rating not in valid_ratings or not summary or not has_evidence:
        rating = "无法评级"
        if not summary:
            summary = "模型未返回有效的结构化诊断依据，无法评级"
    else:
        rating = raw_rating
    return {
        "model": (model or DEFAULT_MODEL).strip(),
        "rating": rating,
        "summary": summary,
        "strengths": strengths,
        "weaknesses": weaknesses,
        "cost_and_drawdown_analysis": cost_analysis,
        "improvements": improvements,
        "reasoning_summary": reasoning[:800] if reasoning else None,
    }
