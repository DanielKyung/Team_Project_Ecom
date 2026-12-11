"""CART SIGNAL v15-7 시장 분석 + Orchestrator 멀티턴 통합 회귀 테스트.

배치/LLM/Slack/운영 DB를 호출하지 않으며 임시 SQLite 기억 DB만 사용합니다.
실행: python -m pytest -q tests/local_checks/test_kyung_market/test_market_multiturn.py
별도 시장 분석 Tool 정확도: python -m pytest -q tests/local_checks/test_kyung_market/test_agents/test_market_analysis_agent.py
"""

import sqlite3
from pathlib import Path

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver

from agent_system.orchestrator.graph import build_graph, run_turn
from agent_system.orchestrator.tools import intent, routing
from agent_system.orchestrator.tools.intent import IntentDecision
from agent_system.orchestrator.tools.routing import RouteDecision
from agent_system.agents import general_analysis_agent
from agent_system.agents import market_analysis_agent as market_agent
from agent_system.tools import market_tools


class FixedDecisionAgent:
    def __init__(self, decision):
        self.decision = decision

    def invoke(self, *args, **kwargs):
        return {"structured_response": self.decision}


def test_market_followup_general_switch_and_memory(tmp_path, monkeypatch):
    """시장 질문 → 후속 질문 → 일반 분석 전환 및 독립 thread 격리를 확인합니다."""
    from agent_system.orchestrator import registry

    enabled = {spec.name for spec in registry.get_agents()}
    assert {"market_analysis", "general_analysis"} <= enabled

    # LLM이 반환할 판단을 고정하되, 그래프 및 SQLite 체크포인트는 실제 코드 사용
    current = {"decision": None, "route": "market_analysis"}
    recorded = []

    def decision_stub(cfg=None):
        return FixedDecisionAgent(current["decision"])

    def route_stub(cfg=None):
        return FixedDecisionAgent(RouteDecision(route=current["route"], reason="통합 테스트"))

    monkeypatch.setattr(intent, "get_intent_agent", decision_stub)
    monkeypatch.setattr(routing, "get_routing_agent", route_stub)

    # 시장 Tool은 실제 호출: 데이터가 없을 때 조작된 수치를 반환하지 않는지 확인
    missing_dir = tmp_path / "unavailable"
    missing_dir.mkdir()
    monkeypatch.setenv("CART_SIGNAL_EXTERNAL_SOURCE", "csv")
    monkeypatch.setenv("CART_SIGNAL_NAVER_DIR", str(missing_dir / "naver_csv"))
    monkeypatch.setenv("CART_SIGNAL_YOUTUBE_DIR", str(missing_dir / "youtube_csv"))
    monkeypatch.setenv("CART_SIGNAL_NAVER_DB", str(missing_dir / "naver.duckdb"))
    monkeypatch.setenv("CART_SIGNAL_YOUTUBE_DB", str(missing_dir / "youtube.duckdb"))
    monkeypatch.setenv("CART_SIGNAL_MUSINSA_DB", str(missing_dir / "musinsa.duckdb"))
    monkeypatch.setenv("CART_SIGNAL_MUSINSA_DIR", str(missing_dir / "musinsa_files"))

    def market_stub(request):
        result = market_tools.get_shopping_trends(["하프집업 니트"])
        recorded.append(("market_analysis", request))
        assert result["available"] is False
        return {
            "final_answer": "네이버 배치 데이터 미연결: 수치 산출 불가",
            "data_sources": ["naver"],
            "data_purpose": request.question,
            "error": "",
        }

    def general_stub(request):
        recorded.append(("general_analysis", request))
        return {
            "final_answer": "H&M 판매 분석 (테스트용 모의 응답)",
            "data_sources": ["hm"],
            "data_purpose": request.question,
            "error": "",
        }

    monkeypatch.setattr(market_agent, "run", market_stub)
    monkeypatch.setattr(general_analysis_agent, "run", general_stub)

    memory = tmp_path / "isolated_memory.sqlite"
    con = sqlite3.connect(str(memory), check_same_thread=False)
    graph = build_graph(SqliteSaver(con))
    thread = "dm:MARKET_V157_TEST"
    cfg = {"provider": "stub", "model": "stub"}

    current["decision"] = IntentDecision(intent="analysis", standalone_question="하프집업 니트 시장 관심도 추이를 분석해줘", is_followup=False)
    first = run_turn("하프집업 니트 시장 관심도 알려줘", thread, cfg, graph=graph)
    assert first["turn_type"] == "analysis" and first["route"] == "market_analysis"
    assert not first["is_followup"] and "미연결" in first["final_answer"]

    current["decision"] = IntentDecision(intent="analysis", standalone_question="하프집업 니트 시장 관심도의 최근 4주 변화는?", is_followup=True)
    # 후속 질문은 직전 Agent 유지: route_stub에서 general_analysis를 선택해도 무시돼야 함
    current["route"] = "general_analysis"
    second = run_turn("최근 4주는?", thread, cfg, graph=graph)
    assert second["route"] == "market_analysis" and second["is_followup"] is True
    assert "최근 4주" in recorded[-1][1].question

    current["decision"] = IntentDecision(intent="analysis", standalone_question="H&M 상의 판매량 TOP 5를 조회해줘", is_followup=False)
    third = run_turn("새 질문: H&M 상의 판매량 TOP 5", thread, cfg, graph=graph)
    assert third["route"] == "general_analysis" and not third["is_followup"]
    assert recorded[-1][0] == "general_analysis"

    state = graph.get_state({"configurable": {"thread_id": thread}}).values
    assert state["last_analysis"]["route"] == "general_analysis"

    # 새 사용자 대화에는 이전 분석의 기억이 섞이지 않아야 함
    other = graph.get_state({"configurable": {"thread_id": "dm:OTHER_USER"}}).values
    assert not other.get("last_analysis")
    con.close()
