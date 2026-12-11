"""shared_analysis/market 계산 테스트: 무신사 리뷰 언급률·불만 비율, 소구점 (가짜 데이터)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "test_agents"))
from market_fixtures import musinsa_frames  # noqa: E402
from shared_analysis.market import review_analysis, selling_points  # noqa: E402


def test_competitor_reviews():
    products, reviews = musinsa_frames()
    r = review_analysis.analyze_reviews(products, reviews, ["하프집업 니트"])
    assert r["similar_products"] == 3 and r["reviews"] == 5          # '반집업'·'캐시미어' 상품 제외
    size = next(x for x in r["rows"] if x["aspect"] == "사이즈")
    assert size["answered_reviews"] == 4 and size["complaint_rate"] == 0.5          # 만족도 선택 항목 기준
    assert size["mention_reviews"] == 1 and size["mention_rate"] == 0.2              # 리뷰 본문 언급 기준
    assert "top_values" in size and size["top_values"]["정사이즈"] == 2
    terms = {t["term"]: t for t in r["complaint_terms"]}
    assert terms["보풀"]["reviews"] == 1                              # "보풀 없고"는 불만에서 제외
    assert [p["name"] for p in r["top_similar_products"]][0] == "하프집업 울 니트 네이비"   # 랭킹 순


def test_selling_points():
    products, reviews = musinsa_frames()
    r = selling_points.analyze_selling_points(products, reviews, ["하프집업 니트"])
    terms = {(x["group"], x["term"]): x for x in r["rows"]}
    assert terms[("디자인·넥", "하프집업")]["product_share"] == 1.0
    assert terms[("소재", "울")]["product_names"] == 1               # '겨울'은 세지 않음
    assert terms[("관리", "따뜻함")]["reviews"] == 2


def test_parse_satisfaction():
    assert review_analysis.parse_satisfaction("화면 대비 색감 비슷해요 · 사이즈 커요") == {"색감": "비슷해요", "사이즈": "커요"}
