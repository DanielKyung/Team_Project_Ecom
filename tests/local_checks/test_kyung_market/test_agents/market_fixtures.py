"""시장 분석 테스트용 가짜 데이터 (실제 데이터·API 사용 안 함). 값은 손으로 검산할 수 있게 단순하게 만듦.

    하프집업 니트: 직전 4주 10 → 최근 4주 20 (+100%), 12월~1/10은 15  /  니트(기준어): 50 → 55 (+10%)
    퍼플 니트: 30 → 24 (-20%)
    유튜브: 니트 하루 평균 조회수 100·200·300 (중앙값 200), 하프집업 니트 600·500·400 (중앙값 500)
    무신사 '하프집업 니트': 유사 상품 3개(1·3·6번), 리뷰 5개, 사이즈 응답 4개 중 불만 2개, 본문에서 사이즈 언급 1개
"""

from pathlib import Path

import pandas as pd

AS_OF = pd.Timestamp("2026-11-16 12:00:00")
CAMPAIGN = ("2026-12-08", "2027-01-05")


def naver_series() -> pd.DataFrame:
    periods = list(pd.date_range("2024-11-04", "2026-11-16", freq="7D"))   # 월요일, 주 단위
    recent = set(periods[-4:])

    def value(keyword, p):
        in_dec = (p.month == 12) or (p.month == 1 and p.day <= 10)
        if keyword == "하프집업 니트":
            return 20.0 if p in recent else (15.0 if in_dec else 10.0)
        if keyword == "니트":
            return 55.0 if p in recent else 50.0
        return 24.0 if p in recent else 30.0   # 퍼플 니트

    rows = []
    for request_id, collected, keywords, scale in (
        ("r1", "2026-10-01 09:00", ["하프집업 니트"], 3.0),        # 오래된 요청 (쓰면 안 됨)
        ("r2", "2026-11-16 09:00", ["니트", "하프집업 니트"], 1.0),
        ("r3", "2026-11-16 09:00", ["퍼플 니트"], 1.0),
    ):
        for keyword in keywords:
            for p in periods:
                rows.append((request_id, pd.Timestamp(collected), keyword, p, value(keyword, p) * scale))
    return pd.DataFrame(rows, columns=["request_id", "collected_at", "keyword", "period", "ratio"])


def youtube_videos() -> pd.DataFrame:
    def video(keyword, vid, days_ago, views, collected=AS_OF):
        return (keyword, vid, f"{keyword} 영상 {vid}", f"채널{vid}", AS_OF - pd.Timedelta(days=days_ago), collected, views)
    rows = [
        video("니트", "n1", 10, 1000), video("니트", "n2", 20, 4000), video("니트", "n3", 5, 1500),
        video("니트", "n4", 100, 999999),                                          # 30일 밖
        video("하프집업 니트", "h1", 2, 1200), video("하프집업 니트", "h2", 10, 4000), video("하프집업 니트", "h3", 4, 2000),
        video("하프집업 니트", "h1", 2, 10, collected=AS_OF - pd.Timedelta(days=1)),  # 이전 수집 (쓰면 안 됨)
        video("퍼플 니트", "p1", 3, 300),
    ]
    return pd.DataFrame(rows, columns=["keyword", "video_id", "title", "channel_title", "published_at",
                                       "collected_at", "view_count"])


def musinsa_frames() -> tuple[pd.DataFrame, pd.DataFrame]:
    products = pd.DataFrame([
        ("1", 1, "브랜드A", "하프집업 울 니트 네이비"), ("2", 5, "브랜드B", "반집업 케이블 니트"),
        ("3", 3, "브랜드C", "오버핏 하프집업 니트 퍼플"), ("4", 2, "브랜드D", "라운드 캐시미어 니트"),
        ("5", 4, "브랜드E", "겨울 패딩"), ("6", 6, "브랜드F", "하프 집업 니트 크롭"),
    ], columns=["item_id", "ranking", "brand", "name"])
    reviews = pd.DataFrame([
        ("1", "r1", "사이즈 정사이즈 · 두께감 적당함 · 색감 화면과 같아요", "따뜻하고 부드러워요"),
        ("1", "r2", "사이즈 작아요 · 두께감 얇아요", "사이즈가 작고 보풀이 좀 생겨요"),
        ("3", "r3", "사이즈 커요 · 색감 화면보다 어두워요", "보풀 없고 좋아요 오버핏"),
        ("3", "r4", "", "따가워요"),
        ("6", "r5", "사이즈 정사이즈 · 신축성 적당함", "울 소재라 따뜻"),
        ("4", "r6", "사이즈 정사이즈", "캐시미어 최고"),
    ], columns=["item_id", "review_id", "satisfaction", "review"])
    return products, reviews


def write_musinsa_csv(folder: Path) -> Path:
    """로컬 모드 샘플 CSV (ranking.csv · review.csv)."""
    folder.mkdir(parents=True, exist_ok=True)
    products, reviews = musinsa_frames()
    products.to_csv(folder / "ranking.csv", index=False)
    reviews.to_csv(folder / "review.csv", index=False)
    return folder
