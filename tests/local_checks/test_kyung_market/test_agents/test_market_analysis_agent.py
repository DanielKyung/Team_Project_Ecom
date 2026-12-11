"""① Market Analysis Agent 테스트 (가짜 데이터·가짜 LLM, API 키·실제 DB 불필요).

- 로컬 모드: 무신사 샘플 CSV만 계산, 네이버·유튜브는 '미연결'
  (네이버·유튜브 배치 CSV가 database/에 있어도 이 파일은 빈 폴더로 고정. 실제 배치 데이터는 tests/local_checks/test_batch_data/)
- 로컬 CSV 샘플로 네이버·유튜브·무신사 수치와 미연결 처리 검증
- Agent: LLM이 Tool을 고르고, 답변 끝에 근거 출처가 붙는지 / Orchestrator 라우팅
"""

import sqlite3
import sys
from pathlib import Path

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

sys.path.insert(0, str(Path(__file__).resolve().parent))
from market_fixtures import CAMPAIGN, musinsa_frames, naver_series, write_musinsa_csv, youtube_videos  # noqa: E402
from agent_system.agents import market_analysis_agent as market_agent  # noqa: E402
from agent_system.orchestrator.registry import AgentRequest  # noqa: E402
from agent_system.tools import market_tools as T  # noqa: E402
from shared_analysis.market import review_analysis, selling_points, trend_analysis, youtube_analysis  # noqa: E402

BACKEND_ENV = ("CART_SIGNAL_BACKEND_URL", "CART_SIGNAL_BACKEND_API_KEY", "CART_SIGNAL_BACKEND_TOKEN")


@pytest.fixture
def local_mode(tmp_path, monkeypatch):
    for key in BACKEND_ENV:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CART_SIGNAL_EXTERNAL_SOURCE", "csv")
    folder = write_musinsa_csv(tmp_path / "musinsa")
    # 현재 CSV 로더는 카테고리별 복합 키로 중복을 제거한다.
    for filename in ("ranking.csv", "review.csv"):
        (folder / filename).rename(folder / f"니트_{filename}")
    monkeypatch.setenv("CART_SIGNAL_MUSINSA_DIR", str(folder))
    monkeypatch.setenv("CART_SIGNAL_NAVER_DIR", str(tmp_path / "no_naver"))
    monkeypatch.setenv("CART_SIGNAL_YOUTUBE_DIR", str(tmp_path / "no_youtube"))


# ------------------------------------------------------------------ Tool: 로컬 모드
def test_local_mode_musinsa_and_not_connected(local_mode):
    r = T.analyze_competitor_reviews(["하프집업 니트"])
    assert r["available"] and r["data"]["similar_products"] == 3 and r["data"]["collected_at"].startswith("미상")
    assert r["evidence"][0]["source_type"] == "external_review"
    assert T.analyze_selling_points(["하프집업 니트"])["available"]
    for result in (T.get_shopping_trends(["니트"]), T.analyze_trend_sustainability(["니트"]),
                   T.analyze_youtube_trends(["니트"])):
        assert result["available"] is False and "미연결" in result["status"] and "rows" not in result["data"]


def test_local_mode_without_sample(tmp_path, monkeypatch):
    for key in BACKEND_ENV:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CART_SIGNAL_MUSINSA_DIR", str(tmp_path / "none"))
    r = T.analyze_competitor_reviews(["니트"])
    assert r["available"] is False and "CSV 없음" in r["status"]


# ------------------------------------------------------------------ Tool: 백엔드 모드
@pytest.fixture
def populated_local_mode(local_mode, tmp_path, monkeypatch):
    naver = tmp_path / "naver"
    youtube = tmp_path / "youtube"
    naver.mkdir()
    youtube.mkdir()
    naver_series().to_csv(naver / "trend.csv", index=False)
    youtube_videos().to_csv(youtube / "videos.csv", index=False)
    monkeypatch.setenv("CART_SIGNAL_NAVER_DIR", str(naver))
    monkeypatch.setenv("CART_SIGNAL_YOUTUBE_DIR", str(youtube))


def test_local_csv_metrics(populated_local_mode):
    r = T.analyze_trend_sustainability(["하프집업 니트"], "니트", *CAMPAIGN)
    h = r["data"]["rows"][0]
    assert r["available"] and h["recent_growth"] == pytest.approx(1.0) and h["judgement"] == "상승 · 지속 근거 있음"
    assert r["evidence"][0]["source_id"].startswith("naver_local:하프집업 니트:")
    assert T.analyze_youtube_trends(["하프집업 니트"], "니트")["data"]["rows"][0]["vs_base_ratio"] == 2.5
    assert T.get_shopping_trends(["하프집업 니트"])["data"]["rows"][0]["max_ratio"] == 20.0
    assert T.analyze_competitor_reviews(["하프집업 니트"])["data"]["reviews"] == 5


def test_missing_local_keyword_has_no_fabricated_numbers(populated_local_mode):
    r = T.get_shopping_trends(["없는_테스트_키워드"])
    assert r["available"] is False
    assert "데이터 없음" in r["status"]
    assert r["evidence"] == [] and "rows" not in r["data"]


# ------------------------------------------------------------------ Agent (가짜 LLM)
class FakeToolModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def fake_model(*messages):
    return lambda cfg=None: FakeToolModel(messages=iter(list(messages)))


def request(question="하프집업 니트 기획전 근거 찾아줘"):
    return AgentRequest(question=question, user_question=question, llm_config={"provider": "stub"})


def test_agent_run_populated_local(populated_local_mode, monkeypatch):
    monkeypatch.setattr(market_agent, "get_market_model", fake_model(
        AIMessage(content="", tool_calls=[
            {"name": "analyze_trend_sustainability", "id": "c1",
             "args": {"keywords": ["하프집업 니트"], "base_keyword": "니트",
                      "campaign_start": CAMPAIGN[0], "campaign_end": CAMPAIGN[1]}},
            {"name": "analyze_competitor_reviews", "id": "c2", "args": {"keywords": ["하프집업 니트"]}},
            {"name": "get_shopping_trends", "id": "c3", "args": {"keywords": ["없는_테스트_키워드"]}},
        ]),
        AIMessage(content="하프집업 니트는 최근 4주 관심이 100% 늘었습니다."),
    ))
    result = market_agent.run(request())
    assert not result.get("error") and result["final_answer"].startswith("하프집업 니트는")
    assert "근거 출처·데이터 상태" in result["final_answer"] and "데이터 없음" in result["final_answer"]
    assert result["data_sources"] == ["musinsa", "naver"]
    assert list(result["dataframe"]["keyword"]) == ["하프집업 니트"]          # 지속성 표가 우선
    mr = result["market_result"]
    assert [(t["name"], t["available"]) for t in mr["tools"]] == [
        ("get_shopping_trends", False), ("analyze_trend_sustainability", True), ("analyze_competitor_reviews", True)]
    assert set(mr["keywords"]) == {"하프집업 니트", "없는_테스트_키워드"} and mr["evidence"]


def test_agent_run_local(local_mode, monkeypatch):
    monkeypatch.setattr(market_agent, "get_market_model", fake_model(
        AIMessage(content="", tool_calls=[{"name": "analyze_selling_points", "id": "c1",
                                           "args": {"keywords": ["하프집업 니트"]}}]),
        AIMessage(content="경쟁 상품명은 모두 하프집업을 내세웁니다."),
    ))
    result = market_agent.run(request())
    assert "무신사 (랭킹·리뷰) (로컬 CSV): 기준일 미상" in result["final_answer"]
    assert set(result["dataframe"].columns) >= {"group", "term", "product_share"}


def test_agent_llm_failure(local_mode, monkeypatch):
    def broken(cfg=None):
        raise RuntimeError("no key")
    monkeypatch.setattr(market_agent, "get_market_model", broken)
    result = market_agent.run(request())
    assert result["error"].startswith("RuntimeError") and "완료하지 못했습니다" in result["final_answer"]


def test_prompt_has_status_and_campaign(local_mode):
    prompt = market_agent.build_system_prompt({"values": {"category": "니트"}})
    assert "category=니트" in prompt and "naver: 미연결" in prompt and "H&M 상품의 실제 특성으로 단정하지" in prompt


def test_tool_names_follow_design():
    assert list(T.MARKET_TOOLS) == ["get_shopping_trends", "analyze_trend_sustainability", "analyze_youtube_trends",
                                    "analyze_competitor_reviews", "analyze_selling_points"]
    from agent_system.orchestrator import registry
    spec = next(s for s in registry.get_agents() if s.name == "market_analysis")
    assert tuple(T.MARKET_TOOLS) == spec.tools


# ------------------------------------------------------------------ Orchestrator 연결
def test_orchestrator_routes_to_market(local_mode, monkeypatch, tmp_path):
    from langgraph.checkpoint.sqlite import SqliteSaver
    from agent_system.orchestrator.graph import build_graph, run_turn
    from agent_system.orchestrator.tools import intent, routing
    from agent_system.orchestrator.tools.intent import IntentDecision
    from agent_system.orchestrator.tools.routing import RouteDecision

    class Stub:
        def __init__(self, value):
            self.value = value

        def invoke(self, *a, **k):
            return {"structured_response": self.value}

    monkeypatch.setattr(intent, "get_intent_agent", lambda cfg=None: Stub(IntentDecision(
        intent="analysis", standalone_question="하프집업 니트 리뷰에서 고객이 자주 보는 항목은?", reason="stub")))
    monkeypatch.setattr(routing, "get_routing_agent", lambda cfg=None: Stub(RouteDecision(route="market_analysis")))
    monkeypatch.setattr(market_agent, "get_market_model", fake_model(
        AIMessage(content="", tool_calls=[{"name": "analyze_competitor_reviews", "id": "c1",
                                           "args": {"keywords": ["하프집업 니트"]}}]),
        AIMessage(content="사이즈 언급이 가장 많습니다."),
    ))
    graph = build_graph(SqliteSaver(sqlite3.connect(str(tmp_path / "m.sqlite"), check_same_thread=False)))
    result = run_turn("하프집업 니트 리뷰 항목 알려줘", "dm:U_MARKET", {"provider": "stub", "model": "stub"}, graph=graph)
    assert "사이즈 언급" in result["final_answer"]
    state = graph.get_state({"configurable": {"thread_id": "dm:U_MARKET"}}).values
    assert state["last_analysis"].get("route") == "market_analysis"
