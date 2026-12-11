"""워크플로 테스트 (가짜 대화 판단·가짜 Agent, API 키·DB 불필요).

메인 워크플로(trend_planning)를 Orchestrator 그래프로 여러 턴 진행합니다.
    시작 → 2단계(시장) → 3단계(결과 정리 구현 전 → 건너뜀) → 4단계 카테고리 선택 대기
    → 다른 질문(같은 단계로 복귀 안내) → "니트로 할게"(decision) → 승인 → 5~9단계 → 10단계 주력 상품 선택 대기
    → 승인 → s2 11단계(시장) → 13단계 소구점 선택 → 승인 → 14단계(콘텐츠 생성 구현 전 → 멈춤)
    → 상태·계속·취소 명령
"""

import sqlite3

import pandas as pd
import pytest
from langgraph.checkpoint.sqlite import SqliteSaver

from agent_system.agents import market_analysis_agent, product_analysis_agent
from agent_system.orchestrator.graph import build_graph, run_turn
from agent_system.orchestrator.registry import get_agent
from agent_system.orchestrator.tools import conversation_state, intent, workflow
from agent_system.orchestrator.tools.intent import IntentDecision, StateUpdate
from agent_system.workflows import base
from agent_system.workflows.registry import WORKFLOWS, get_workflow

LLM = {"provider": "stub", "model": "stub"}


# ------------------------------------------------------------------ 구조
def test_workflow_definitions_follow_scenario():
    main = get_workflow("trend_planning")
    numbers = [step.no for _, step in main.steps()]
    assert numbers == list(range(2, 30))                                     # 원본 2~29단계 (1단계 = 시작 요청)
    assert [s.key for s in main.stages] == ["s1_product_selection", "s2_campaign_page", "s3_targeting",
                                            "s4_report_execution"]
    for wf in WORKFLOWS.values():
        for _, step in wf.steps():
            if step.kind == "select":
                assert step.selects in conversation_state.CAMPAIGN_KEYS, step
            if step.kind == "agent":
                assert get_agent(step.owner) is not None, step.owner         # 등록된 Agent(구현 전 포함)만 담당
    assert get_workflow("photography_planning").requires == ("products",)


def test_render_and_confirmed_since():
    run = base.new_run(get_workflow("trend_planning"), "가을 기획전")
    text = base.render("{request} / {category} / {previous}", run, {"values": {"category": "니트"}})
    assert text == "가을 기획전 / 니트 / (없음)"
    assert base.render("{products}", run, {}) == "(미정)"
    old = {"log": [{"key": "category", "at": "2000-01-01T00:00:00+00:00"}]}
    assert not base.confirmed_since(old, "category", run["started_at"])   # 시작 전 확정값은 다시 고르게 함


# ------------------------------------------------------------------ 그래프 흐름
class Script:
    """대화 판단 LLM 대신 정해진 순서로 IntentDecision을 돌려줍니다."""

    def __init__(self):
        self.queue = []

    def push(self, **kwargs):
        self.queue.append(IntentDecision(reason="stub", **kwargs))

    def invoke(self, payload, *args, **kwargs):
        self.inputs.append(payload["messages"][0].content)
        return {"structured_response": self.queue.pop(0)}

    inputs: list = []


@pytest.fixture
def flow(monkeypatch, tmp_path):
    script = Script()
    script.inputs = []
    calls = []
    monkeypatch.setattr(intent, "get_intent_agent", lambda cfg=None: script)

    from datetime import date, timedelta
    from shared_analysis.product.campaign_period import (
        build_period_plan, validate_observed_days
    )
    from agent_system.common_tools.local_data import campaign_period
    from agent_system.tools.campaign import workflow_bridge

    # 실제 운영 DB 대신 테스트용 거래 기간 사용
    def fake_period_plan(start, end, **kwargs):
        first = date(2018, 9, 20)
        last = date(2020, 9, 22)

        plan = build_period_plan(
            start, end, first, last, last, **kwargs
        )

        return validate_observed_days(
            plan,
            (
                first + timedelta(days=i)
                for i in range((last - first).days + 1)
            )
        )

    # 현재 워크플로의 2~3단계 상품군 비교 호출 검증
    def fake_category_result(request, output, *, period_plan):
        calls.append(("category_bridge", request))

        assert period_plan["analysis_audience"] == {
            "age_min": 20,
            "age_max": 39
        }

        return {
            "final_answer": "5개 상품군 비교 및 주력 상품군 추천",
            "data_sources": ["hm"],
            "rows": [
                {
                    "category": "니트·스웨터",
                    "hm_purchases": 30,
                    "hm_before_purchases": 10,
                }
            ],
        }

    monkeypatch.setattr(
        campaign_period, "load_period_plan", fake_period_plan
    )

    monkeypatch.setattr(
        workflow_bridge, "build_category_result",
        fake_category_result
    )

    def market(request):
        calls.append(("market", request.question))
        return {"final_answer": f"[시장] {request.question[:40]}", "data_sources": ["musinsa"]}

    def product(request):
        calls.append(("product", request.question))
        return {"final_answer": "[상품] 하프집업 니트 후보 2개", "data_sources": ["hm"],
                "dataframe": pd.DataFrame({"article_id": ["0100000001", "0100000002"], "purchases": [30, 10]})}

    monkeypatch.setattr(market_analysis_agent, "run", market)
    monkeypatch.setattr(product_analysis_agent, "run", product)
    graph = build_graph(SqliteSaver(sqlite3.connect(str(tmp_path / "wf.sqlite"), check_same_thread=False)))
    thread = "dm:U_WF"

    def turn(text):
        return run_turn(text, thread, LLM, graph=graph)

    def state():
        return graph.get_state({"configurable": {"thread_id": thread}}).values

    return script, calls, turn, state


def test_main_workflow_s1_to_blocked(flow):
    """공통 상품군 분석과 마케터 선택 대기 검증."""
    script, calls, turn, state = flow

    script.push(intent="workflow", workflow="trend_planning")

    request = (
        "20~30대 고객 대상으로 "
        "2026-12-10 ~ 2027-01-09 "
        "여성 의류 기획전 주력 상품 찾아줘"
    )
    r = turn(request)

    assert r["turn_type"] == "workflow"
    assert r["awaiting_input"]
    assert "5개 상품군 비교" in r["final_answer"]

    run = state()["workflow_run"]
    run_id = run["run_id"]

    assert run["status"] == "waiting_input"
    assert run["waiting_key"] == "category"
    assert run["step_index"] == 2

    # 2~3단계는 건너뛰지 않고 통합 분석 완료
    completed = {
        h["no"] for h in run["history"]
        if h["status"] == "done"
    }
    assert {2, 3} <= completed

    assert calls == [("category_bridge", request)]
    assert run["period_plan"]["campaign_scope"]["product_gender"] == "women"

    # 사용자가 선택하기 전에는 상품을 확정하지 않는다.
    values = (state().get("campaign") or {}).get("values", {})
    assert not values.get("products")

    # 상태 조회가 새로운 분석을 발생시키지 않는지 검증
    r = turn("워크플로 상태 알려줘")
    assert "[워크플로 상태]" in r["final_answer"]
    assert state()["workflow_run"]["run_id"] == run_id
    assert len(calls) == 1

    # 취소 후에는 기존 실행이 종료되어야 한다.
    turn("워크플로 취소")
    assert state()["workflow_run"]["status"] == "cancelled"



def test_failed_step_resumes_with_continue(flow, monkeypatch):
    """현재 상품군 비교 함수의 실패 및 동일 단계 재시도."""
    from agent_system.tools.campaign import workflow_bridge

    script, calls, turn, state = flow
    attempts = []

    original = workflow_bridge.build_category_result

    def flaky(*args, **kwargs):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("timeout")
        return original(*args, **kwargs)

    monkeypatch.setattr(
        workflow_bridge, "build_category_result", flaky
    )

    script.push(intent="workflow", workflow="trend_planning")

    r = turn(
        "20~30대 고객 대상으로 "
        "2026-12-10 ~ 2027-01-09 여성 의류 기획전 준비해줘"
    )

    failed = state()["workflow_run"]
    assert "실패" in r["final_answer"]
    assert failed["status"] == "blocked"
    assert failed["step_index"] == 0
    assert len(attempts) == 1

    run_id = failed["run_id"]

    r = turn("워크플로 계속")
    resumed = state()["workflow_run"]

    assert resumed["run_id"] == run_id
    assert resumed["status"] == "waiting_input"
    assert resumed["waiting_key"] == "category"
    assert resumed["step_index"] == 2
    assert len(attempts) == 2
    assert len(calls) == 1



def test_start_rules(flow):
    """선행 조건 및 중복 실행 방지 검증."""
    script, calls, turn, state = flow

    script.push(intent="workflow", workflow="photography_planning")
    r = turn("촬영 기획 시작하자")

    assert "확정값이 필요합니다" in r["final_answer"]
    assert not state().get("workflow_run")

    script.push(intent="workflow", workflow="trend_planning")
    turn("20~30대 고객 대상으로 여성 의류 기획전 준비 시작하자")

    original = state()["workflow_run"]

    assert original["waiting_key"] == "campaign_period"
    assert original["status"] == "waiting_input"

    turn("기획전 준비 다시 시작")
    current = state()["workflow_run"]

    # 안내 문구보다 동일 실행 유지 여부를 검사한다.
    assert current["run_id"] == original["run_id"]
    assert current["waiting_key"] == "campaign_period"
    assert current["step_index"] == original["step_index"]
    assert not calls

    turn("워크플로 취소")
    assert state()["workflow_run"]["status"] == "cancelled"

    assert (
        turn("워크플로 취소")["final_answer"]
        == "진행 중인 워크플로가 없습니다."
    )



def test_workflow_disabled(flow, monkeypatch):
    from agent_system.orchestrator import settings
    script, calls, turn, state = flow
    monkeypatch.setattr(settings, "ENABLE_WORKFLOWS", False)
    from agent_system.orchestrator.tools import routing
    from agent_system.orchestrator.tools.routing import RouteDecision

    class Route:
        def invoke(self, *a, **k):
            return {"structured_response": RouteDecision(route="market_analysis")}

    monkeypatch.setattr(routing, "get_routing_agent", lambda cfg=None: Route())
    script.push(intent="workflow", workflow="trend_planning", standalone_question="기획전 주력 상품 찾아줘")
    r = turn("기획전 주력 상품 찾아줘")
    assert r["turn_type"] == "analysis" and not state().get("workflow_run")
