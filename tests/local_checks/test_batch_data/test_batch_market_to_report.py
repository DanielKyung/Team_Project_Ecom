"""배치 데이터(database/ 폴더의 무신사·네이버·유튜브 CSV)로 공통 분석 → Agent → 보고서까지 확인.

배치 DB(PostgreSQL external)가 완성되기 전 임시로 database/에 둔 실제 수집 파일을 씁니다.
    database/musinsa/{카테고리}_ranking.csv · _review.csv · _add_info.csv
    database/naver/shopping_daily.csv        (날짜, 키워드 열 — 일 단위)
    database/youtube/keyword_candidates_*.csv (키워드 후보: 등장 채널 수, 영상별 조회수 없음)
파일이 없으면 해당 테스트는 '건너뜀' (이유 표시). API 키·백엔드·실제 LLM 불필요 (가짜 LLM).

확인 기준 (「데이터 및 시나리오 안내」 단계 · 아키텍처 [0][3])
    6단계   네이버: 최근 4구간 vs 직전 4구간 증가율, 카테고리 대표어 대비, 지속 근거(작년 같은 시기)
            → 일 단위 데이터는 주 단위(월~일, 7일 찬 주만)로 묶어 4주 vs 4주
            유튜브: 보조 근거. 영상별 조회수가 없으므로 하루 평균 조회수는 계산하지 않고 등장 채널 수만
    11단계  무신사: 주력 키워드가 상품명에 든 상품 = 유사 상품, 그 전체 리뷰로 언급률·불만 비율, 판매 포인트 빈도
    공통    숫자는 계산 결과만 (데이터 없으면 '미연결/데이터 없음', 숫자 없음), 근거 source_type,
            JSON으로 보낼 수 있는 결과, 기대값은 이 테스트가 pandas로 따로 계산해 대조
    보고서  Agent 결과 → 분석 기록 → "보고서 만들어줘" → Reporting Agent Word 초안 (→ LibreOffice가 있으면 PDF)

실행: python -m pytest tests/local_checks/test_batch_data -v   (전체 점검: python tests/local_checks/run_all_checks.py)
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
import unicodedata
from pathlib import Path

import pandas as pd
import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "local_checks" / "test_kyung_market" / "test_agents"))

from agent_system.common_tools.external_data import musinsa_sample, trend_files  # noqa: E402
from agent_system.tools import market_tools as T  # noqa: E402
from shared_analysis.market import review_analysis, selling_points, trend_analysis  # noqa: E402

DB = ROOT / "database"
BACKEND_ENV = ("CART_SIGNAL_BACKEND_URL", "CART_SIGNAL_BACKEND_API_KEY", "CART_SIGNAL_BACKEND_TOKEN")
SDS_SOURCE_TYPES = {"hm_product", "hm_sales", "external_review", "trend", "youtube", "fashion_media", "past_campaign"}


def _nfc(text) -> str:
    return unicodedata.normalize("NFC", str(text))


def _files(folder: str, pattern: str = "*.csv") -> list[Path]:
    """현재 배치 데이터 저장 구조에 맞춰 파일 존재 여부를 확인한다."""
    path = DB / folder

    if not path.is_dir():
        return []

    # 무신사: 날짜별 수집 폴더
    # 유튜브: 키워드 후보 및 조회수별 폴더
    if folder in {"musinsa", "youtube"}:
        return sorted(p for p in path.rglob(pattern) if p.is_file())

    # 네이버는 기존 탐색 방식 유지
    return sorted(p for p in path.glob(pattern) if p.is_file())


HAS_MUSINSA = any(_nfc(p.stem).endswith("_ranking") or p.stem == "ranking" for p in _files("musinsa"))
HAS_NAVER = bool(_files("naver"))
HAS_YOUTUBE = bool(_files("youtube"))
need_musinsa = pytest.mark.skipif(not HAS_MUSINSA, reason="database/musinsa/에 무신사 CSV 없음")
need_naver = pytest.mark.skipif(not HAS_NAVER, reason="database/naver/에 네이버 CSV 없음")
need_youtube = pytest.mark.skipif(not HAS_YOUTUBE, reason="database/youtube/에 유튜브 CSV 없음")


@pytest.fixture(autouse=True)
def local_batch(monkeypatch):
    """백엔드 없이(로컬 모드) 실제 database/ 폴더를 읽게 고정."""
    for key in BACKEND_ENV:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CART_SIGNAL_EXTERNAL_SOURCE", "csv")
    monkeypatch.setenv("CART_SIGNAL_MUSINSA_DIR", str(DB / "musinsa"))
    monkeypatch.setenv("CART_SIGNAL_NAVER_DIR", str(DB / "naver"))
    monkeypatch.setenv("CART_SIGNAL_YOUTUBE_DIR", str(DB / "youtube"))


def _json_ok(result: dict) -> None:
    json.dumps(result, ensure_ascii=False)          # default=str 없이도 보낼 수 있어야 함 (Slack·백엔드 응답)


def _row(result: dict, keyword: str) -> dict:
    return next(r for r in result["data"]["rows"] if r.get("keyword") == keyword)


def _first_naver_keyword() -> str:
    return trend_files.naver_keywords()[0]


# =====================================================================
# 0. 배치 파일 읽기 (형식 변환)
# =====================================================================
@need_musinsa
def test_musinsa_category_files_are_combined():
    """카테고리별 상품·리뷰 복합키 및 원본 데이터 보존 검증."""
    data = musinsa_sample.load()
    products, reviews = data["products"], data["reviews"]
    raw_sets = musinsa_sample.file_sets()

    assert raw_sets
    assert set(data["categories"]) == {c for c in raw_sets if c}

    product_key = ["category", "item_id"]

    raw_products = []
    raw_reviews = []

    for category, files in raw_sets.items():
        for kind, target in (
            ("ranking", raw_products),
            ("review", raw_reviews),
        ):
            if kind not in files:
                continue

            frame = pd.read_csv(
                files[kind],
                dtype={"item_id": str, "review_id": str}
            )
            frame = musinsa_sample.normalize_columns(frame)

            if category:
                frame["category"] = category

            target.append(frame)

    raw_products = pd.concat(raw_products, ignore_index=True)
    raw_reviews = pd.concat(raw_reviews, ignore_index=True)

    # 리뷰 ID가 다른 상품에서 재사용될 수 있으므로 복합키 적용
    if "review_id" in raw_reviews and raw_reviews["review_id"].notna().all():
        review_key = ["category", "item_id", "review_id"]
    else:
        review_key = ["category", "item_id", "review"]

    def key_set(frame, columns):
        keys = frame[columns].astype("string").fillna("<MISSING>")
        return set(keys.itertuples(index=False, name=None))

    # 중복 제거 및 원본 데이터 누락 여부 검증
    for loaded, raw, key in (
        (products, raw_products, product_key),
        (reviews, raw_reviews, review_key),
    ):
        assert not loaded.duplicated(key).any()
        assert len(loaded) == len(raw.drop_duplicates(key))
        assert key_set(loaded, key) == key_set(raw, key)

    assert {"category", "name", "ranking"} <= set(products.columns)
    assert {"category", "item_id", "review", "satisfaction"} <= set(reviews.columns)

    assert musinsa_sample.status()["available"]
    assert "카테고리" in musinsa_sample.status()["status"]



@need_naver
def test_naver_wide_file_to_long_series():
    series = trend_files.load_naver()
    assert {"keyword", "period", "ratio", "request_id", "collected_at"} <= set(series.columns)
    raw = pd.read_csv(_files("naver")[0])
    value_columns = [c for c in raw.columns if _nfc(c) not in trend_files.DATE_COLUMNS]
    assert len(series[series["request_id"] == _nfc(_files("naver")[0].stem)]) == len(raw) * len(value_columns)
    assert series["ratio"].between(0, 100).all()


@need_youtube
def test_youtube_candidate_file_read():
    data = trend_files.load_youtube()
    if data["candidates"].empty:
        pytest.skip("유튜브 파일이 키워드 후보 형식이 아님 (영상 지표 형식)")
    c = data["candidates"]
    assert {"category", "keyword", "channel_count", "links", "collected_at"} <= set(c.columns)
    assert c["collected_at"].str.match(r"\d{4}-\d{2}-\d{2}").all()


def test_status_lists_all_sources():
    """시장 데이터 출처 등록 및 연결 상태 반환 규격 검증."""
    status = T.data_status()

    assert set(status) == {"naver", "youtube", "musinsa"}

    for key, message in status.items():
        assert isinstance(message, str), key
        assert message.strip(), key

        # 연결 성공 또는 데이터 미확보 상태를 명시해야 함
        assert message.startswith((
            "연결됨",
            "미연결",
            "데이터 없음",
        )), (key, message)

        # 연결된 경우 구체적인 데이터 근거가 있어야 함
        if message.startswith("연결됨"):
            assert len(message) > len("연결됨"), (key, message)

        # 유튜브 키워드 후보는 영상별 조회수와 구분
        if key == "youtube" and "키워드 후보" in message:
            assert "영상별 조회수 없음" in message



# =====================================================================
# 1. 네이버 (시나리오 2·6단계)
# =====================================================================
def _expected_weekly(keyword: str) -> pd.DataFrame:
    s = trend_files.load_naver()
    s = s[s["keyword"] == keyword].copy()
    s["period"] = pd.to_datetime(s["period"])
    s = s.sort_values("period").drop_duplicates("period", keep="last")
    s["week"] = s["period"].dt.to_period("W-SUN").dt.start_time
    w = s.groupby("week")["ratio"].agg(["mean", "size"])
    return w[w["size"] >= 7]["mean"]


@need_naver
def test_naver_sustainability_matches_independent_calc():
    keyword = _first_naver_keyword()
    r = T.analyze_trend_sustainability([keyword], base_keyword=None, campaign_start="2026-12-08",
                                       campaign_end="2027-01-05")
    assert r["available"] and r["data"]["period_unit"].startswith("일 단위 → 주 단위")
    row = _row(r, keyword)
    weekly = _expected_weekly(keyword)
    if len(weekly) < 8:
        assert row["judgement"].startswith("근거 부족")
        return
    recent, prior = weekly.iloc[-4:].mean(), weekly.iloc[-8:-4].mean()
    growth = recent / prior - 1
    assert row["recent_growth"] == pytest.approx(growth, abs=1e-4)
    assert row["recent_mean"] == pytest.approx(recent, abs=0.01) and row["prior_mean"] == pytest.approx(prior, abs=0.01)
    assert row["latest_period"] == str(weekly.index[-1].date())             # 7일 안 찬 마지막 주는 제외
    if growth >= trend_analysis.GROWTH_UP:
        assert row["judgement"].startswith("상승")
    elif growth <= trend_analysis.GROWTH_DOWN:
        assert row["judgement"] == "하락"
    else:
        assert row["judgement"] == "정체"
    # 작년 같은 시기 데이터가 없으면 지속 근거를 만들지 않음
    first = pd.to_datetime(trend_files.load_naver()["period"]).min()
    if first > pd.Timestamp("2025-12-08"):
        assert row["last_year_campaign_change"] is None and "데이터 없음" in row["last_year_basis"]
        assert "지속 근거 있음" not in row["judgement"]
    assert r["evidence"] and {e["source_type"] for e in r["evidence"]} == {"trend"}
    _json_ok(r)


@need_naver
def test_naver_base_keyword_missing_and_unknown_keyword():
    keyword = _first_naver_keyword()
    r = T.analyze_trend_sustainability([keyword, "없는키워드xyz"], base_keyword="없는기준어xyz")
    assert r["data"]["base_recent_growth"] is None and _row(r, keyword)["growth_vs_base_pp"] is None
    assert _row(r, "없는키워드xyz")["judgement"] == "데이터 없음" and "recent_growth" not in _row(r, "없는키워드xyz")
    none = T.analyze_trend_sustainability(["없는키워드xyz"])
    assert none["available"] is False and "데이터 없음" in none["status"] and "rows" not in none["data"]
    assert none["data"]["available_keywords"]                               # 무엇이 있는지 안내


@need_naver
def test_naver_shopping_trends_summary():
    keyword = _first_naver_keyword()
    r = T.get_shopping_trends([keyword])
    row = _row(r, keyword)
    weekly = _expected_weekly(keyword)
    assert row["periods"] == len(weekly) and row["max_ratio"] == pytest.approx(weekly.max(), abs=0.01)
    assert len(row["recent_values"]) == min(12, len(weekly))
    _json_ok(r)


def test_weekly_only_for_daily_series():
    weekly = pd.DataFrame({"keyword": "k", "period": pd.date_range("2026-01-05", periods=10, freq="7D"),
                           "ratio": range(10, 20)})
    out, unit = trend_analysis.weekly_if_daily(weekly)
    assert unit == "원래 간격" and len(out) == 10                              # 이미 주 단위면 그대로
    daily = pd.DataFrame({"keyword": "k", "period": pd.date_range("2026-01-01", "2026-01-20"), "ratio": 1.0})
    out, unit = trend_analysis.weekly_if_daily(daily)
    assert list(out["period"].dt.date.astype(str)) == ["2026-01-05", "2026-01-12"]   # 1/1~4, 1/19~20 일부 주 제외


# =====================================================================
# 2. 유튜브 (6단계 보조 근거)
# =====================================================================
@need_youtube
def test_youtube_candidates_channel_counts():
    data = trend_files.load_youtube()
    if data["candidates"].empty:
        pytest.skip("키워드 후보 형식 아님")
    c = data["candidates"]
    top = c.sort_values("channel_count", ascending=False).iloc[0]
    base = str(top["keyword"])
    second = str(c.sort_values("channel_count", ascending=False).iloc[1]["keyword"])
    r = T.analyze_youtube_trends([second, "없는키워드xyz"], base_keyword=base)
    assert r["available"] and "키워드 후보" in r["source"]
    row = _row(r, second)
    expected = int(c[c["keyword"] == second]["channel_count"].iloc[0])
    assert row["channel_count"] == expected and row["rank"] >= 1
    assert row["vs_base_ratio"] == pytest.approx(expected / int(top["channel_count"]), abs=1e-3)
    assert _row(r, "없는키워드xyz")["channel_count"] is None
    assert "median_daily_views" not in row                                   # 조회수가 없으니 만들지 않음
    assert any("하루 평균 조회수" in n for n in r["data"]["notes"])
    assert {e["source_type"] for e in r["evidence"]} == {"youtube"}
    _json_ok(r)


@need_youtube
def test_youtube_keyword_spacing_and_label_ignored():
    data = trend_files.load_youtube()
    if data["candidates"].empty:
        pytest.skip("키워드 후보 형식 아님")
    spaced = next((k for k in data["candidates"]["keyword"] if " " in k and "(" not in k), None)
    if spaced is None:
        pytest.skip("띄어 쓴 키워드 후보 없음")
    r = T.analyze_youtube_trends([spaced.replace(" ", "")])                 # '경량 패딩' ↔ '경량패딩'
    assert r["data"]["rows"][0]["channel_count"] is not None


# =====================================================================
# 3. 무신사 (11단계, 서브 ③)
# =====================================================================
def _phrase(name: str, keyword: str) -> bool:
    text = str(name).lower().replace(" ", "")
    return all(w in text for w in keyword.lower().split())


@need_musinsa
@pytest.mark.parametrize("keyword", ["니트", "하프집업 니트", "셔츠"])
def test_competitor_reviews_follow_definition(keyword):
    data = musinsa_sample.load()
    products, reviews = data["products"], data["reviews"]
    similar = products[products["name"].fillna("").map(lambda n: _phrase(n, keyword))]
    expected_reviews = reviews[reviews["item_id"].astype(str).isin(set(similar["item_id"].astype(str)))]
    r = T.analyze_competitor_reviews([keyword])
    d = r["data"]
    assert d["similar_products"] == len(similar) and d["reviews"] == len(expected_reviews)
    if not len(expected_reviews):
        assert d["rows"] == []
        return
    texts = expected_reviews["review"].fillna("").astype(str).str.replace(r"\s+", " ", regex=True)
    for row in d["rows"]:
        terms = review_analysis.ASPECT_TEXT_TERMS[row["aspect"]]
        mentioned = int(texts.map(lambda t: any(term in t for term in terms)).sum())
        assert row["mention_reviews"] == mentioned                          # 분모 = 유사 상품 전체 리뷰
        assert row["mention_rate"] == pytest.approx(mentioned / len(expected_reviews), abs=1e-4)
        for key in ("satisfied_rate", "complaint_rate", "other_rate"):
            if key in row:
                assert 0 <= row[key] <= 1
        if "satisfied_rate" in row:
            assert row["satisfied_rate"] + row["complaint_rate"] + row["other_rate"] == pytest.approx(1, abs=1e-3)
    assert {e["source_type"] for e in r["evidence"]} == {"external_review"}
    _json_ok(r)


@need_musinsa
def test_size_complaint_uses_real_answer_values():
    """실제 선택지: 정사이즈 / 조금 큼·많이 큼 / 조금 작음·매우 작음 → 정사이즈만 만족, 나머지는 불만."""
    reviews = musinsa_sample.load()["reviews"]
    values = [review_analysis.parse_satisfaction(s).get("사이즈") for s in reviews["satisfaction"]]
    values = [v for v in values if v]
    if not values:
        pytest.skip("사이즈 응답 없음")
    labels = {v: review_analysis.classify_value("사이즈", v) for v in set(values)}
    for value, label in labels.items():
        if value == "정사이즈":
            assert label == "만족"
        elif re.search(r"큼|작음|커|작아", value):
            assert label == "불만", value
    assert review_analysis.classify_value("퀄리티", "매우 나쁨") == "불만"
    assert review_analysis.classify_value("두께감", "두꺼움") == "불만"
    assert review_analysis.parse_satisfaction("비침 정도 전혀 없음 · 보온성 좋음") == {"비침": "전혀 없음", "보온성": "좋음"}


@need_musinsa
def test_selling_points_counts_and_wool_rule():
    data = musinsa_sample.load()
    r = T.analyze_selling_points(["니트"])
    d = r["data"]
    similar = data["products"][data["products"]["name"].fillna("").map(lambda n: _phrase(n, "니트"))]
    assert d["similar_products"] == len(similar)
    names = similar["name"].fillna("").str.lower()
    for row in d["rows"]:
        pattern = re.compile(selling_points.SELLING_POINT_TERMS[row["group"]][row["term"]], re.IGNORECASE)
        assert row["product_names"] == int(names.map(lambda t: bool(pattern.search(t))).sum())
    wool = re.compile(selling_points.SELLING_POINT_TERMS["소재"]["울"], re.IGNORECASE)
    assert not wool.search("겨울 니트") and wool.search("울 니트")
    _json_ok(r)


# =====================================================================
# 4. 데이터 없는 출처는 숫자 없이 '미연결'
# =====================================================================
def test_retired_fashion_media_not_registered():
    assert "search_fashion_trends" not in T.MARKET_TOOLS
    assert "fashion_media" not in T.TOOL_SOURCE.values()
    assert "fashion_media" not in T.data_status()


def test_evidence_source_types_follow_backend_spec():
    results = []
    if HAS_NAVER:
        results.append(T.analyze_trend_sustainability([_first_naver_keyword()]))
    if HAS_YOUTUBE:
        results.append(T.analyze_youtube_trends(["니트"]))
    if HAS_MUSINSA:
        results += [T.analyze_competitor_reviews(["니트"]), T.analyze_selling_points(["니트"])]
    if not results:
        pytest.skip("배치 데이터 없음")
    for r in results:
        assert {e["source_type"] for e in r["evidence"]} <= SDS_SOURCE_TYPES


# =====================================================================
# 5. Agent → 분석 기록 → 보고서 (가짜 LLM)
# =====================================================================
class FakeToolModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def _fake(*messages):
    return lambda cfg=None: FakeToolModel(messages=iter(list(messages)))


def _market_calls() -> list[dict]:
    calls = []
    if HAS_NAVER:
        calls.append({"name": "analyze_trend_sustainability", "id": "c1",
                      "args": {"keywords": [_first_naver_keyword()], "campaign_start": "2026-12-08",
                               "campaign_end": "2027-01-05"}})
    if HAS_YOUTUBE:
        calls.append({"name": "analyze_youtube_trends", "id": "c2", "args": {"keywords": ["니트"]}})
    if HAS_MUSINSA:
        calls += [{"name": "analyze_competitor_reviews", "id": "c3", "args": {"keywords": ["니트"]}},
                  {"name": "analyze_selling_points", "id": "c4", "args": {"keywords": ["니트"]}}]
    return calls


@pytest.mark.skipif(not (HAS_NAVER or HAS_YOUTUBE or HAS_MUSINSA), reason="배치 데이터 없음")
def test_market_agent_uses_batch_data(monkeypatch, capsys):
    from agent_system.agents import market_analysis_agent as market_agent
    from agent_system.orchestrator.registry import AgentRequest
    monkeypatch.setattr(market_agent, "get_market_model", _fake(
        AIMessage(content="", tool_calls=_market_calls()), AIMessage(content="배치 데이터 기준 시장 분석 결과입니다.")))
    q = "니트 기획전 시장 근거 정리해줘"
    result = market_agent.run(AgentRequest(question=q, user_question=q, llm_config={"provider": "stub"}))
    assert not result.get("error")
    tools = {t["name"]: t["available"] for t in result["market_result"]["tools"]}
    assert "search_fashion_trends" not in tools
    assert set(tools) == {call["name"] for call in _market_calls()}
    for name, has in (("analyze_trend_sustainability", HAS_NAVER), ("analyze_youtube_trends", HAS_YOUTUBE),
                      ("analyze_competitor_reviews", HAS_MUSINSA)):
        if has:
            assert tools[name] is True, name
    assert "근거 출처·데이터 상태" in result["final_answer"]
    assert "fashion_media" not in result["data_sources"]
    assert isinstance(result.get("dataframe"), pd.DataFrame) and not result["dataframe"].empty
    out = capsys.readouterr().out
    assert "[Tool 호출] market_analysis" in out and "[Tool 요약] market_analysis" in out   # 팀 로그 규칙


@pytest.fixture
def report_env(monkeypatch, tmp_path):
    """Orchestrator 대화 → 분석 기록 → 보고서. 의도·라우팅·Agent LLM은 가짜, 데이터는 실제 배치 파일."""
    from langgraph.checkpoint.sqlite import SqliteSaver
    from product_fixtures import write_hm_db
    from agent_system.agents import market_analysis_agent as market_agent
    from agent_system.agents import product_analysis_agent as product_agent
    from agent_system.common_tools.local_data import hm_images
    from agent_system.tools.reporting import analysis_log
    from agent_system.orchestrator.graph import build_graph, run_turn
    from agent_system.orchestrator.tools import intent, report, routing
    from agent_system.orchestrator.tools.intent import IntentDecision
    from agent_system.orchestrator.tools.routing import RouteDecision

    monkeypatch.setattr(analysis_log, "DATA_DIR", tmp_path / "report_data")
    monkeypatch.setattr(report, "REPORT_DIR", tmp_path / "reports")
    # ② 상품 분석은 가짜 H&M DB (실제 H&M DB는 test_kyung_market에서 따로 확인)
    monkeypatch.setenv("CART_SIGNAL_HM_DB", write_hm_db(tmp_path / "hm_data.duckdb"))
    monkeypatch.delenv(hm_images.ENV_DIR, raising=False)
    monkeypatch.setattr(hm_images, "DEFAULT_DIR", tmp_path / "no_images")

    class Queue:
        def __init__(self):
            self.items = []

        def invoke(self, *a, **k):
            return {"structured_response": self.items.pop(0)}

    intents, routes = Queue(), Queue()
    monkeypatch.setattr(intent, "get_intent_agent", lambda cfg=None: intents)
    monkeypatch.setattr(routing, "get_routing_agent", lambda cfg=None: routes)
    graph = build_graph(SqliteSaver(sqlite3.connect(str(tmp_path / "m.sqlite"), check_same_thread=False)))

    def ask(text, route=None, agent_messages=None):
        if route:
            intents.items.append(IntentDecision(intent="analysis", standalone_question=text, reason="stub"))
            routes.items.append(RouteDecision(route=route))
            module = market_agent if route == "market_analysis" else product_agent
            getter = "get_market_model" if route == "market_analysis" else "get_product_model"
            monkeypatch.setattr(module, getter, _fake(*agent_messages))
        return run_turn(text, "dm:U_BATCH", {"provider": "stub", "model": "stub"}, graph=graph)

    return ask, graph


@pytest.mark.skipif(not (HAS_NAVER or HAS_YOUTUBE or HAS_MUSINSA), reason="배치 데이터 없음")
def test_conversation_to_analysis_report(report_env):
    ask, graph = report_env
    market = ask("니트 기획전 시장 근거 정리해줘", "market_analysis", [
        AIMessage(content="", tool_calls=_market_calls()), AIMessage(content="니트 시장 근거 요약입니다.")])
    assert "니트 시장 근거 요약입니다." in market["final_answer"]
    product = ask("브라운 하프집업 니트 후보 비교해줘", "product_analysis", [
        AIMessage(content="", tool_calls=[{"name": "compare_product_candidates", "id": "p1",
                                           "args": {"article_ids": ["0100000001", "0100000002"],
                                                    "keywords": ["브라운 하프집업 니트"]}}]),
        AIMessage(content="브라운 하프집업 후보 비교 결과입니다.")])
    assert "후보 비교 결과" in product["final_answer"]
    state = graph.get_state({"configurable": {"thread_id": "dm:U_BATCH"}}).values
    log = state["analysis_log"]
    assert [e["route"] for e in log] == ["market_analysis", "product_analysis"]
    assert log[0]["table_rows"] > 0 and Path(log[0]["table_path"]).is_file()

    made = ask("지금까지 분석 보고서로 만들어줘")
    assert made["turn_type"] == "report" and len(made["attachments"]) == 1, made["final_answer"]
    docx = Path(made["attachments"][0])
    assert docx.suffix == ".docx" and docx.stat().st_size > 0 and "분석 2건" in made["final_answer"]

    from docx import Document
    word = Document(str(docx))
    text = "\n".join(p.text for p in word.paragraphs)
    cells = " ".join(c.text for t in word.tables for row in t.rows for c in row.cells)
    assert "니트 시장 근거 요약입니다." in text and "브라운 하프집업 후보 비교 결과입니다." in text
    first_table = pd.read_csv(log[0]["table_path"], dtype=str, keep_default_na=False)
    sample = next(v for v in first_table.iloc[0].tolist() if v and len(v) < 30)
    assert sample in cells                                                    # 분석 표 값이 그대로 보고서에
    # 시장 분석은 Tool별 표를 함께 넣음 (대표 표 + 추가 표: 리뷰 항목·소구점·유튜브)
    extra = log[0]["extra_tables"]
    assert len(extra) == min(3, sum([HAS_NAVER, HAS_YOUTUBE, HAS_MUSINSA, HAS_MUSINSA]) - 1)
    for item in extra:
        assert Path(item["path"]).is_file() and f"{item['title']}" in text
    if HAS_MUSINSA:
        assert "무신사 유사 상품 리뷰 항목 (언급률·불만 비율)" in text and "사이즈" in cells

    # Word → PDF (마케터 수정본을 올렸을 때와 같은 경로). LibreOffice가 없으면 건너뜀
    from agent_system.agents import reporting_agent
    from agent_system.tools.reporting import pdf_convert
    try:
        pdf_convert._office_executable()
    except RuntimeError as exc:
        pytest.skip(f"PDF 변환 확인 건너뜀: {exc}")
    pdf = reporting_agent.export_uploaded_docx(docx, docx.parent / "pdf")
    assert pdf.suffix == ".pdf" and pdf.stat().st_size > 0
    assert pdf_convert.has_korean_font(pdf_convert.pdf_font_names(pdf))      # 한글 글꼴이 들어간 PDF
