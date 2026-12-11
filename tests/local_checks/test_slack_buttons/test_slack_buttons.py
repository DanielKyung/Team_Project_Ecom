"""Slack 버튼 테스트 — 승인·반려·취소, 워크플로 다시 시도·진행 상황·취소 (가짜 LLM·가짜 Slack, API 키 불필요).

- run_turn 결과의 actions: 승인 대기면 승인 버튼, 워크플로 멈춤·선택 대기면 워크플로 버튼
- 버튼 값 그대로 처리 (글자 판단 없음), 지난 버튼·두 번째 클릭·다른 사용자 클릭은 처리하지 않음
- Block Kit 모양, 클릭 payload 해석, 누른 뒤 버튼 제거
- SlackBridge: 결과에 버튼 붙이기, 버튼 클릭 → 같은 대화로 처리
"""

import json
import sqlite3
import sys
import time
from pathlib import Path

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver

from agent_system.agents import market_analysis_agent, product_analysis_agent
from agent_system.orchestrator.graph import build_graph, run_turn
from agent_system.orchestrator.tools import intent
from agent_system.orchestrator.tools.intent import IntentDecision, StateUpdate
from interfaces.slack import actions as A

LLM = {"provider": "stub", "model": "stub"}
THREAD = "dm:U_BTN"


class Script:
    def __init__(self):
        self.queue = []

    def push(self, **kw):
        self.queue.append(IntentDecision(reason="stub", **kw))

    def invoke(self, *a, **k):
        return {"structured_response": self.queue.pop(0)}


@pytest.fixture
def flow(monkeypatch, tmp_path):
    script = Script()
    monkeypatch.setattr(intent, "get_intent_agent", lambda cfg=None: script)
    monkeypatch.setattr(market_analysis_agent, "run", lambda req: {"final_answer": "[시장] 결과", "data_sources": []})
    monkeypatch.setattr(product_analysis_agent, "run", lambda req: {"final_answer": "[상품] 후보", "data_sources": ["hm"]})
    graph = build_graph(SqliteSaver(sqlite3.connect(str(tmp_path / "b.sqlite"), check_same_thread=False)))

    def turn(text, action=None, thread=THREAD):
        return run_turn(text, thread, LLM, graph=graph, action=action)

    def state(thread=THREAD):
        return graph.get_state({"configurable": {"thread_id": thread}}).values

    turn.graph = graph
    return script, turn, state


def ask_approval(script, turn, value="니트"):
    script.push(intent="decision", updates=[StateUpdate(key="category", value=value)])
    return turn(f"카테고리는 {value}로 확정")


# ------------------------------------------------------------------ 승인 버튼
def test_approval_buttons_approve(flow):
    script, turn, state = flow
    r = ask_approval(script, turn)
    assert r["awaiting_approval"] and r["actions"][0]["type"] == "approval" and r["actions"][0]["token"]
    token = r["actions"][0]["token"]
    r = turn("[버튼] 승인", action={"type": "approval", "decision": "approve", "token": token})
    assert r["turn_type"] == "approval" and r["final_answer"].startswith("승인했습니다")
    assert state()["campaign"]["values"]["category"] == "니트" and r["actions"] == []
    # 같은 버튼을 다시 눌러도(두 번째 클릭) 처리하지 않음
    again = turn("[버튼] 승인", action={"type": "approval", "decision": "approve", "token": token})
    assert again["final_answer"].startswith("이 버튼은 이미 처리")


@pytest.mark.parametrize("decision, reply", [("reject", "반려했습니다"), ("cancel", "승인 요청을 취소했습니다")])
def test_approval_buttons_reject_cancel(flow, decision, reply):
    script, turn, state = flow
    token = ask_approval(script, turn)["actions"][0]["token"]
    r = turn("[버튼]", action={"type": "approval", "decision": decision, "token": token})
    assert r["final_answer"].startswith(reply)
    assert "category" not in (state().get("campaign") or {}).get("values", {})


def test_old_approval_button_is_ignored(flow):
    script, turn, state = flow
    old = ask_approval(script, turn, "니트")["actions"][0]["token"]
    turn("반려")                                                             # 글자 답도 그대로 동작
    new = ask_approval(script, turn, "카디건")["actions"][0]["token"]
    assert old != new
    r = turn("[버튼] 승인", action={"type": "approval", "decision": "approve", "token": old})
    assert r["final_answer"].startswith("이 버튼은 이미 처리")                # 지난 요청 버튼으로 새 요청 승인 안 됨
    assert "category" not in (state().get("campaign") or {}).get("values", {})
    r = turn("[버튼] 승인", action={"type": "approval", "decision": "approve", "token": new})
    assert state()["campaign"]["values"]["category"] == "카디건"


def test_button_with_bad_decision_is_ignored(flow):
    script, turn, state = flow
    token = ask_approval(script, turn)["actions"][0]["token"]
    r = turn("x", action={"type": "approval", "decision": "revise", "token": token})
    assert r["final_answer"].startswith("이 버튼은") and state().get("pending_approval")


# ------------------------------------------------------------------ 워크플로 버튼
def start_workflow(script, turn):
    script.push(intent="workflow", workflow="trend_planning")
    return turn("기획전 준비 시작하자")


def test_workflow_buttons_waiting_and_cancel(flow):
    script, turn, state = flow
    r = start_workflow(script, turn)
    assert r["actions"] == [{"type": "workflow", "run_id": state()["workflow_run"]["run_id"], "status": "waiting_input"}]
    run_id = r["actions"][0]["run_id"]
    # 대기 중 다른 질문 답변에는 워크플로 버튼을 다시 붙이지 않음
    script.push(intent="chitchat", reply="오늘은 목요일입니다.")
    assert turn("오늘 무슨 요일이야?")["actions"] == []
    r = turn("[버튼] 진행 상황", action={"type": "workflow", "command": "status", "run_id": run_id})
    assert "[워크플로 상태]" in r["final_answer"]
    r = turn("[버튼] 워크플로 취소", action={"type": "workflow", "command": "cancel", "run_id": run_id})
    assert "워크플로를 취소했습니다" in r["final_answer"] and state()["workflow_run"]["status"] == "cancelled"
    assert r["actions"] == []
    r = turn("[버튼] 진행 상황", action={"type": "workflow", "command": "status", "run_id": run_id})
    assert r["final_answer"].startswith("이 버튼은 이미 처리")                # 끝난 워크플로 버튼


def _seed_category_review(script, turn, state):
    """분석 결과가 저장된 승인 직전 상태만 구성하고 승인 자체는 실제 그래프로 처리한다."""
    from agent_system.workflows.trend_planning.workflow import WORKFLOW
    start_workflow(script, turn)
    run = dict(state()["workflow_run"])
    # 앞 단계의 DB 분석은 별도 회귀 테스트에서 검증한다.
    run.update(status="waiting_input", waiting_key="category_confirmation",
               step_index=next(i for i, (_, step) in enumerate(WORKFLOW.steps()) if step.no == 8),
               review_category="아우터", subtype_flow=True, category_confirmed=False,
               subtype_options=[{"keyword": "경량패딩", "growth": .2, "purchases": 100,
                                 "colors": [{"name": "Black", "purchases": 70},
                                            {"name": "Greenish Khaki", "purchases": 30}]}])
    turn.graph.update_state({"configurable": {"thread_id": THREAD}}, {"workflow_run": run})
    assert state()["workflow_run"]["waiting_key"] == "category_confirmation"
    return run


def test_workflow_selection_then_approval_buttons(flow):
    """검토된 상품군의 전용 버튼, 토큰 및 재사용 방지 검증."""
    script, turn, state = flow
    run = _seed_category_review(script, turn, state)
    r = turn("아우터로 할게")
    current = state()["workflow_run"]
    assert current["waiting_key"] == "category_decision"
    assert not current["category_confirmed"]
    assert current["category_decision_token"]
    action, = r["actions"]
    assert action == {"type": "category_confirm", "run_id": run["run_id"],
                      "category": "아우터", "token": current["category_decision_token"]}
    blocks = A.build_action_blocks([action], THREAD, "U_BTN")
    button = blocks[1]["elements"][0]
    assert button["text"]["text"] == "아우터 승인"
    parsed = A.parse_action({"actions": [button], "user": {"id": "U_BTN"},
                             "channel": {"id": "D123"}, "team": {"id": "T1"},
                             "message": {"ts": "1.0", "blocks": blocks}})
    assert parsed["action"] == action
    for bad in ({**action, "token": "wrong"}, {**action, "run_id": "wrong"},
                {**action, "category": "니트·스웨터"}):
        denied = turn("[버튼] 승인", action=bad)
        assert denied["final_answer"].startswith("이 버튼은 이미 처리")
        assert not state()["workflow_run"]["category_confirmed"]
        assert state()["workflow_run"]["category_decision_token"] == action["token"]
    turn("[버튼] 승인", action=parsed["action"])
    approved = state()["workflow_run"]
    assert approved["run_id"] == run["run_id"]
    assert approved["category_confirmed"]
    assert approved["waiting_key"] == "subtype_colors"
    assert not approved["category_decision_token"]
    again = turn("[버튼] 승인", action=action)
    assert again["final_answer"].startswith("이 버튼은 이미 처리")
    assert state()["workflow_run"]["waiting_key"] == "subtype_colors"



def test_workflow_cancel_button_not_taken_as_approval_cancel(flow):
    """상품군 승인 취소와 전체 워크플로 취소를 구분한다."""
    script, turn, state = flow
    run = _seed_category_review(script, turn, state)
    action, = turn("아우터로 할게")["actions"]
    assert action["type"] == "category_confirm" and action["token"]
    turn("[버튼] 승인 요청 취소", action={**action, "decision": "cancel"})
    current = state()["workflow_run"]
    assert current["run_id"] == run["run_id"]
    assert current["status"] == "waiting_input"
    assert current["waiting_key"] == "category_confirmation"
    assert not current["category_confirmed"]
    assert not current["category_decision_token"]
    fresh, = turn("아우터로 할게")["actions"]
    assert fresh["token"] != action["token"]
    turn("[버튼] 워크플로 취소", action={"type": "workflow", "command": "cancel", "run_id": run["run_id"]})
    assert state()["workflow_run"]["status"] == "cancelled"
    denied = turn("[버튼] 승인", action=fresh)
    assert denied["final_answer"].startswith("이 버튼은 이미 처리")
    assert state()["workflow_run"]["status"] == "cancelled"
    assert not state()["workflow_run"]["category_confirmed"]



def test_blocked_workflow_retry_button(flow, monkeypatch):
    """상품군 분석 실패 후 Slack 재시도 버튼 검증."""
    from datetime import date, timedelta
    from shared_analysis.product.campaign_period import (
        build_period_plan, validate_observed_days
    )
    from agent_system.common_tools.local_data import campaign_period
    from agent_system.tools.campaign import workflow_bridge

    script, turn, state = flow
    attempts = []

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

    def flaky(request, output, *, period_plan):
        attempts.append(request)

        if len(attempts) == 1:
            raise RuntimeError("timeout")

        return {
            "final_answer": "상품군 비교 재시도 성공",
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
        campaign_period,
        "load_period_plan",
        fake_period_plan
    )

    monkeypatch.setattr(
        workflow_bridge,
        "build_category_result",
        flaky
    )

    script.push(intent="workflow", workflow="trend_planning")

    r = turn(
        "20~30대 고객 대상으로 "
        "2026-12-10 ~ 2027-01-09 여성 의류 기획전 준비해줘"
    )

    failed = state()["workflow_run"]
    run_id = failed["run_id"]

    assert failed["status"] == "blocked"
    assert failed["step_index"] == 0
    assert len(attempts) == 1
    assert r["actions"] == [{
        "type": "workflow",
        "run_id": run_id,
        "status": "blocked",
    }]

    # 실제 Slack 재시도 버튼과 같은 action 전달
    r = turn(
        "[버튼] 다시 시도",
        action={
            "type": "workflow",
            "command": "continue",
            "run_id": run_id,
        }
    )

    resumed = state()["workflow_run"]

    assert resumed["run_id"] == run_id
    assert resumed["status"] == "waiting_input"
    assert resumed["waiting_key"] == "category"
    assert resumed["step_index"] == 2

    assert len(attempts) == 2
    assert attempts[0] == attempts[1]
    assert "재시도 성공" in r["final_answer"]

    assert r["actions"] == [{
        "type": "workflow",
        "run_id": run_id,
        "status": "waiting_input",
    }]



def ask_approval_key(script, turn, key, value):
    script.push(intent="decision", updates=[StateUpdate(key=key, value=value)])
    return turn(f"{key}는 {value}로 확정")


# ------------------------------------------------------------------ Block Kit · payload
def test_blocks_and_parse_roundtrip():
    blocks = A.build_action_blocks([{"type": "approval", "token": "tok1", "title": "카테고리 확정"}], "dm:U1")
    buttons = blocks[1]["elements"]
    assert [b["text"]["text"] for b in buttons] == ["승인", "반려", "승인 요청 취소"]
    assert buttons[0]["style"] == "primary" and all(b["action_id"].startswith("cartsignal_") for b in buttons)
    body = {"actions": [buttons[0]], "user": {"id": "U1"}, "channel": {"id": "D123"}, "team": {"id": "T1"},
            "message": {"ts": "111.1", "blocks": blocks}}
    parsed = A.parse_action(body)
    assert parsed["action"] == {"type": "approval", "decision": "approve", "token": "tok1"}
    assert parsed["thread_id"] == "dm:U1" and parsed["event"]["channel_type"] == "im" and parsed["label"] == "승인"
    after = A.resolved_blocks(blocks, "승인", "U1")
    assert after[1]["type"] == "context" and "선택: *승인*" in after[1]["elements"][0]["text"]
    wf = A.build_action_blocks([{"type": "workflow", "run_id": "r1", "status": "blocked"}], "dm:U1")
    assert [b["text"]["text"] for b in wf[1]["elements"]] == ["다시 시도", "진행 상황", "워크플로 취소"]
    assert "confirm" in wf[1]["elements"][2]                                # 취소는 확인 창
    assert A.build_action_blocks([{"type": "workflow", "run_id": "r1", "status": "waiting_input"}], "x")[1]["elements"][0]["text"]["text"] == "진행 상황"
    assert A.build_action_blocks([], "x") == []


@pytest.mark.parametrize("value", ["not json", json.dumps({"k": "approval", "d": "approve"}),
                                   json.dumps({"k": "approval", "d": "delete_all", "tok": "t"}),
                                   json.dumps({"k": "other"})])
def test_parse_rejects_bad_values(value):
    body = {"actions": [{"action_id": "cartsignal_x", "value": value}], "user": {"id": "U1"}, "channel": {"id": "D1"}}
    assert A.parse_action(body) is None
    assert A.parse_action({"actions": [{"action_id": "other_app", "value": "{}"}]}) is None


# ------------------------------------------------------------------ SlackBridge
class FakeClient:
    def __init__(self):
        self.posts, self.updates, self.ephemeral = [], [], []

    def chat_postMessage(self, **kw):
        self.posts.append(kw)
        return {"ok": True, "ts": f"{len(self.posts)}.0"}

    def chat_update(self, **kw):
        self.updates.append(kw)
        return {"ok": True}

    def chat_postEphemeral(self, **kw):
        self.ephemeral.append(kw)
        return {"ok": True}


def _bridge(runner):
    root = Path(__file__).resolve().parents[3]
    sys.path.insert(0, str(root))
    import slack_bot
    return slack_bot.SlackBridge(runner=runner, delivery_runner=lambda **kw: {"status": "success"}, base_dir=root)


def _wait(future):
    if future is not None:
        future.result(timeout=10)
    time.sleep(0.05)


def test_bridge_posts_buttons_and_handles_click(monkeypatch):
    import contextlib

    from env import model_settings
    monkeypatch.setattr(model_settings, "model_request", contextlib.nullcontext)   # LLM 설정 없이 실행
    seen = []

    def runner(question, event):
        seen.append((question, event.get("cart_signal_action")))
        if event.get("cart_signal_action"):
            return {"turn_type": "approval", "final_answer": "승인했습니다.", "thread_id": "dm:U1", "actions": []}
        return {"turn_type": "approval_request", "final_answer": "[승인 요청] 저장할까요?", "thread_id": "dm:U1",
                "actions": [{"type": "approval", "token": "tok1", "title": "확정값 저장"}]}

    bridge = _bridge(runner)
    client = FakeClient()
    try:
        _wait(bridge.receive({"channel": "D1", "user": "U1", "channel_type": "im", "text": "니트로 확정", "ts": "1.0"},
                             {"team_id": "T1", "event_id": "E1"}, client))
        button_posts = [p for p in client.posts if p.get("blocks")]
        assert len(button_posts) == 1
        approve = button_posts[0]["blocks"][1]["elements"][0]
        body = {"actions": [approve], "user": {"id": "U1"}, "channel": {"id": "D1"}, "team": {"id": "T1"},
                "message": {"ts": "9.0", "blocks": button_posts[0]["blocks"]}}
        _wait(bridge.receive_action(body, client))
        assert seen[-1] == ("[버튼] 승인", {"type": "approval", "decision": "approve", "token": "tok1"})
        button_update = [u for u in client.updates if u.get("ts") == "9.0"]
        assert button_update and button_update[0]["blocks"][1]["type"] == "context"   # 버튼 → 선택 결과로 바뀜
        assert bridge.receive_action(body, client) is None                              # 같은 메시지 두 번째 클릭은 무시
        other = {**body, "user": {"id": "U2"}}                                          # 다른 사용자
        assert bridge.receive_action(other, client) is None and client.ephemeral
        assert len(seen) == 2
    finally:
        bridge.close()


# ------------------------------------------------------------------ 안내 문구 (버튼 기준, 11/19 사용자 결정)
def test_prompts_point_to_buttons(flow):
    script, turn, state = flow
    r = ask_approval(script, turn)
    assert "[승인] / [반려] 버튼" in r["final_answer"] and "'승인' / '반려'" not in r["final_answer"]
    r = turn("승인합니다")                                                   # 버튼 대신 긴 글자 답 → 버튼 안내
    assert r["final_answer"].startswith("승인 대기 중입니다. 아래 [승인] / [반려] 버튼")
    assert r["actions"][0]["type"] == "approval"
    turn("승인")                                                             # 글자 답도 그대로 동작


def test_running_workflow_new_request_shows_cancel_button(flow):
    """기간 입력 대기 중 중복 워크플로 생성 방지."""
    script, turn, state = flow

    r = start_workflow(script, turn)
    original = state()["workflow_run"]
    run_id = original["run_id"]

    assert original["waiting_key"] == "campaign_period"
    assert r["actions"] == [{
        "type": "workflow",
        "run_id": run_id,
        "status": "waiting_input",
    }]

    # 기간 입력 대기 중에는 새 실행을 만들지 않는다.
    r = turn("기획전 준비 다시 시작하자")
    current = state()["workflow_run"]

    assert current["run_id"] == run_id
    assert current["status"] == "waiting_input"
    assert current["waiting_key"] == "campaign_period"
    assert current["step_index"] == original["step_index"]

    # 최초 워크플로 취소 버튼은 계속 유효해야 한다.
    r = turn(
        "[버튼] 워크플로 취소",
        action={
            "type": "workflow",
            "command": "cancel",
            "run_id": run_id,
        }
    )

    assert state()["workflow_run"]["status"] == "cancelled"
    assert "취소했습니다" in r["final_answer"]
    assert r["actions"] == []
