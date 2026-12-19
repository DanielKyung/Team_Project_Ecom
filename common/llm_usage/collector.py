"""원문·인증정보를 저장하지 않고 실제 응답 사용량만 정규화합니다."""
import logging
import os
from collections.abc import Mapping
from uuid import uuid4

LOGGER = logging.getLogger("agent_system")


def enabled():
    return os.getenv("CART_SIGNAL_LLM_USAGE", "0").lower() in {"1", "true", "yes"}


def as_dict(value):
    if isinstance(value, Mapping):
        return value
    if hasattr(value, "model_dump"):
        return value.model_dump()
    return {}


def normalize(value):
    u = as_dict(value)
    def count(v):
        return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None
    i = count(u.get("input_tokens", u.get("prompt_tokens")))
    o = count(u.get("output_tokens", u.get("completion_tokens")))
    t = count(u.get("total_tokens"))
    c = count(as_dict(u.get("input_token_details", u.get("prompt_tokens_details"))).get("cache_read", as_dict(u.get("prompt_tokens_details")).get("cached_tokens")))
    r = count(as_dict(u.get("output_token_details", u.get("completion_tokens_details"))).get("reasoning", as_dict(u.get("completion_tokens_details")).get("reasoning_tokens")))
    if i is not None and c is not None and c > i: c = None
    if o is not None and r is not None and r > o: r = None
    if t is None and i is not None and o is not None: t = i + o
    return dict(input_tokens=i, output_tokens=o, total_tokens=t, cached_tokens=c, reasoning_tokens=r)


def request_id():
    from env.logger import get_run_id
    value = get_run_id()
    return value if value and value != "-" else None


def record(provider, model, agent_name, usage=None, *, status="success", latency_ms=0, call_id=None, run_id=None):
    if not enabled():
        return
    try:
        from common.llm_usage.pricing import estimate
        from database.operations.llm_usage_repository import insert_usage
        u = normalize(usage)
        source = "api" if all(u[k] is not None for k in ("input_tokens", "output_tokens")) else "partial" if any(v is not None for v in u.values()) else "missing"
        if provider == "local" and source == "api":
            source = "local"
        insert_usage(dict(call_id=str(call_id or uuid4()), request_id=run_id,
                          provider=provider, model=model, agent_name=agent_name,
                          **u, estimated_cost_usd=estimate(provider, model, u),
                          latency_ms=max(0, int(latency_ms)), status=status, usage_source=source))
    except Exception as exc:
        # 모니터링 장애로 기존 응답이 실패하지 않도록 하며 원문 오류는 노출하지 않는다.
        LOGGER.warning("LLM_USAGE_WRITE_FAILED | %s", type(exc).__name__)
