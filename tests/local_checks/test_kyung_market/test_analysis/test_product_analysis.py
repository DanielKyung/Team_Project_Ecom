"""shared_analysis/product 계산 테스트 (DB 없이 DataFrame만)."""

import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "test_agents"))
from product_fixtures import articles_frame  # noqa: E402
from shared_analysis.product import keyword_matching as KM  # noqa: E402
from shared_analysis.product import product_analysis as PA  # noqa: E402


# ------------------------------------------------------------------ 스타일 태그 · 키워드 해석
def test_style_tags_from_real_hm_phrasing():
    tags = KM.extract_style_tags("Hakan half zip", "Jumper in a soft cotton knit with a high, ribbed stand-up "
                                 "collar and zip at the top. Long raglan sleeves.")
    assert {"하프집업", "스탠드칼라", "래글런", "코튼"} <= set(tags)
    assert "풀집업" not in tags
    assert KM.extract_style_tags("x", "Cardigan with a zip down the front.") == ["풀집업"]
    assert "스트라이프" in KM.extract_style_tags("x", "Jumper", "Stripe")


@pytest.mark.parametrize("keyword, category, colors, tags, unmatched", [
    ("하프집업 니트", ["니트"], [], ["하프집업"], []),
    ("하프집업니트", ["니트"], [], ["하프집업"], []),
    ("반집업 니트", ["니트"], [], ["하프집업"], []),          # 같은 뜻 표현
    ("네이비 케이블 가디건", ["가디건"], ["네이비"], ["케이블"], []),
    ("오버핏 후드티", ["후드티"], [], ["오버사이즈"], []),      # 후드티(카테고리)가 후드(태그)보다 먼저
    ("요즘 뜨는 니트", ["니트"], [], [], ["뜨는"]),
])
def test_parse_keyword(keyword, category, colors, tags, unmatched):
    parsed = KM.parse_keyword(keyword)
    assert (parsed["category"], parsed["colors"], parsed["tags"], parsed["unmatched_terms"]) == \
        (category, colors, tags, unmatched)


def test_match_keywords_counts_and_notes():
    products = KM.add_style_tags(articles_frame())
    result = KM.match_keywords(products, ["하프집업 니트", "네이비 니트", "트렌디"], top_n=3)
    by = {k["keyword"]: k for k in result["keywords"]}
    assert by["하프집업 니트"]["full_match_articles"] == 3 and by["하프집업 니트"]["full_match_products"] == 2
    assert by["네이비 니트"]["full_match_articles"] == 2
    assert any("Dark Blue" in n and "Navy" in n for n in by["네이비 니트"]["mapping_notes"])
    assert by["트렌디"]["full_match_articles"] == 0 and by["트렌디"]["unmatched_terms"] == ["트렌디"]
    top = [r for r in result["rows"] if r["keyword"] == "하프집업 니트"]
    assert top[0]["match_rate"] == 1.0 and top[0]["article_id"] == "0100000001"


# ------------------------------------------------------------------ 기간 · 판매 비교
def test_make_period_uses_data_last_day():
    p = PA.make_period(date(2020, 9, 22), 4)
    assert (p["start"], p["end"], p["previous_start"], p["previous_end"]) == \
        ("2020-08-26", "2020-09-22", "2020-07-29", "2020-08-25")
    late = PA.make_period(date(2020, 9, 22), 2, date(2026, 11, 18))
    assert late["end"] == "2020-09-22" and "이후라" in late["note"]


def test_summarize_sales():
    totals = pd.DataFrame([
        {"article_id": "a", "period": "current", "purchases": 30, "customers": 20, "price_index": 0.03},
        {"article_id": "a", "period": "previous", "purchases": 15, "customers": 15, "price_index": 0.03},
        {"article_id": "b", "period": "current", "purchases": 10, "customers": 10, "price_index": 0.02},
    ])
    weekly = pd.DataFrame([{"article_id": "a", "week_start": "2020-08-26", "purchases": 30}])
    info = pd.DataFrame([{"article_id": "b", "prod_name": "B"}, {"article_id": "a", "prod_name": "A"},
                         {"article_id": "c", "prod_name": "C"}])
    out = PA.summarize_sales(totals, weekly, info)
    rows = {r["article_id"]: r for r in out["rows"]}
    assert out["total_purchases"] == 40 and [r["article_id"] for r in out["rows"]] == ["a", "b", "c"]
    assert rows["a"]["share"] == 0.75 and rows["a"]["growth_rate"] == 1.0 and rows["a"]["purchases_per_customer"] == 1.5
    assert rows["b"]["growth_rate"] is None and rows["c"]["purchases"] == 0
    assert set(out["small_sample"]) == {"b", "c"}


def test_compare_candidates_sort_rule():
    details = [{"article_id": "x", "prod_name": "X"}, {"article_id": "y", "prod_name": "Y"}]
    kw = [{"article_id": "x", "keyword": "k1", "match_rate": 0.5}, {"article_id": "y", "keyword": "k1", "match_rate": 1.0}]
    sales = [{"article_id": "x", "purchases": 100, "growth_rate": 0.5}, {"article_id": "y", "purchases": 10}]
    out = PA.compare_candidates(details, kw, sales, ["k1"])
    assert [r["article_id"] for r in out["rows"]] == ["y", "x"]          # 키워드 완전 일치가 판매보다 먼저
    assert out["best_by"] == {"keyword_match": "y", "purchases": "x", "growth_rate": "x"}
