"""shared_analysis/market 계산 테스트: 네이버 추이·지속성, 유튜브 (가짜 데이터, 손 계산 기대값)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "test_agents"))
from market_fixtures import CAMPAIGN, naver_series, youtube_videos  # noqa: E402
from shared_analysis.market import trend_analysis, youtube_analysis  # noqa: E402


def row(result, keyword):
    return next(r for r in result["rows"] if r.get("keyword") == keyword)


def test_sustainability():
    r = trend_analysis.analyze_sustainability(naver_series(), ["하프집업 니트", "퍼플 니트", "없는키워드"], "니트", *CAMPAIGN)
    assert r["base_recent_growth"] == pytest.approx(0.1)
    h = row(r, "하프집업 니트")
    assert h["recent_growth"] == pytest.approx(1.0) and h["growth_vs_base_pp"] == pytest.approx(0.9)
    assert h["last_year_campaign_change"] == pytest.approx(0.5) and h["judgement"] == "상승 · 지속 근거 있음"
    assert row(r, "퍼플 니트")["judgement"] == "하락"
    assert r["missing_keywords"] == ["없는키워드"]


def test_sustainability_without_campaign():
    h = row(trend_analysis.analyze_sustainability(naver_series(), ["하프집업 니트"], "니트"), "하프집업 니트")
    assert h["judgement"] == "상승 (지속 근거 미확인)" and h["last_year_basis"] == "기획전 기간 미입력"


def test_shopping_trends_latest_request_only():
    r = trend_analysis.summarize_trends(naver_series(), ["하프집업 니트"])
    h = row(r, "하프집업 니트")
    assert h["request"]["request_id"] == "r2" and h["max_ratio"] == 20.0     # r1(3배 값) 제외
    assert {s["keyword"] for s in r["series"]} == {"하프집업 니트"}


def test_series_without_request_columns():
    """request_id 없는 테이블(PostgreSQL naver_keyword_trend 형태)도 계산"""
    series = naver_series()
    series = series[series["request_id"] != "r1"][["keyword", "period", "ratio"]]
    h = row(trend_analysis.analyze_sustainability(series, ["하프집업 니트"], "니트"), "하프집업 니트")
    assert h["recent_growth"] == pytest.approx(1.0)


def test_youtube():
    r = youtube_analysis.analyze_videos(youtube_videos(), ["하프집업 니트", "퍼플 니트"], "니트")
    assert r["base_median_daily_views"] == 200.0
    h = row(r, "하프집업 니트")
    assert h["median_daily_views"] == 500.0 and h["vs_base_ratio"] == 2.5 and h["recent_videos"] == 3
    assert row(r, "퍼플 니트")["sample_warning"] is True
