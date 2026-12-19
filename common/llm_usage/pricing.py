"""OpenAI 표준 텍스트 요금 추정 (USD/백만 토큰, 2026-12-12)."""
from decimal import Decimal

RATES = {
    "gpt-6-luna": ("0.10", "0.01", "0.50"),
    "gpt-4o-mini": ("0.15", "0.075", "0.60"),
}


def estimate(provider, model, usage):
    if provider == "local" and model == "intfloat/multilingual-e5-small":
        # 외부 API 청구 비용만 0; 전력 및 장비 비용은 산정하지 않음
        return Decimal("0")
    if provider == "openai" and model == "text-embedding-3-small":
        i = usage.get("input_tokens")
        return Decimal(i) * Decimal("0.02") / Decimal(1000000) if i is not None else None
    # 다른 제공사 또는 캐시 내역 미수집은 임의로 무료라고 가정하지 않는다.
    if provider not in {"openai", "openai_luna"} or model not in RATES:
        return None
    i, o, c = (usage[k] for k in ("input_tokens", "output_tokens", "cached_tokens"))
    if i is None or o is None or c is None or c > i:
        return None
    normal, cached, output = map(Decimal, RATES[model])
    return ((i-c)*normal + c*cached + o*output) / Decimal(1000000)
