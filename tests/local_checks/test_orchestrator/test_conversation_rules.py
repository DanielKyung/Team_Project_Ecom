"""Slack 실사용 피드백 반영 테스트 (11/18)

- 새 질문에 직전 조건(남성 등)이 붙지 않게 (drop_inherited_conditions)
- Slack 굵게 표기 변환 (**글자** → *글자*)
- 특화 Agent 공통 Tool 호출 로그 (run_logged_tool)
"""

import sqlite3

from langgraph.checkpoint.sqlite import SqliteSaver

from agent_system.common_tools.tool_call_log import log_tool_summary, run_logged_tool
from agent_system.orchestrator.tools.context import drop_inherited_conditions
from interfaces.slack.message_policy import simplify_slack_lines


# ------------------------------------------------------------------ 직전 조건 검사
def test_new_question_drops_inherited_gender():
    q, reason = drop_inherited_conditions("H&M에서 니트가 몇 건 팔렸어?", "H&M 남성 상품의 니트 구매 건수", False)
    assert q == "H&M에서 니트가 몇 건 팔렸어?" and "남성" in reason


def test_followup_and_short_questions_keep_conditions():
    assert drop_inherited_conditions("Top 5로", "H&M 남성 Top 5", True)[0] == "H&M 남성 Top 5"
    # LLM이 is_followup을 놓친 짧은 생략형 질문도 그대로 둠
    assert drop_inherited_conditions("남성은?", "H&M 남성 상품 유형별 온라인 Top 10", False)[1] == ""


def test_conditions_from_user_or_campaign_are_kept():
    q, reason = drop_inherited_conditions("H&M 여성 온라인 구매 Top 10 보여줘", "H&M 여성 상품 온라인 구매 Top 10", False)
    assert reason == ""
    q, reason = drop_inherited_conditions("타깃 고객 구매 추이 보여줘", "20대 여성 고객 구매 추이", False,
                                          {"values": {"target": "20대 여성"}})
    assert reason == ""


def test_graph_uses_original_question_when_condition_inherited(monkeypatch, tmp_path):
    from agent_system.orchestrator.graph import build_graph, run_turn
    from agent_system.orchestrator.tools import intent, routing
    from agent_system.orchestrator.tools.intent import IntentDecision
    from agent_system.orchestrator.tools.routing import RouteDecision
    from agent_system.agents import general_analysis_agent

    class Stub:
        def __init__(self, value):
            self.value = value

        def invoke(self, *a, **k):
            return {"structured_response": self.value}

    seen = []
    monkeypatch.setattr(intent, "get_intent_agent", lambda cfg=None: Stub(IntentDecision(
        intent="analysis", standalone_question="H&M 남성 상품의 니트 구매 건수는 몇 건인지 알려줘", is_followup=False)))
    monkeypatch.setattr(routing, "get_routing_agent", lambda cfg=None: Stub(RouteDecision(route="general_analysis")))
    monkeypatch.setattr(general_analysis_agent, "run",
                        lambda request: seen.append(request.question) or {"final_answer": "ok", "data_sources": ["hm"]})
    graph = build_graph(SqliteSaver(sqlite3.connect(str(tmp_path / "m.sqlite"), check_same_thread=False)))
    run_turn("H&M에서 니트가 몇 건 팔렸어?", "dm:U_RULE", {"provider": "stub", "model": "stub"}, graph=graph)
    assert seen == ["H&M에서 니트가 몇 건 팔렸어?"]


# ------------------------------------------------------------------ Slack 표기
def test_slack_bold_conversion_keeps_code():
    text = simplify_slack_lines(['- **사이즈**: 2.44%', '***"보풀"*** (4회)', '## 요약', '```sql',
                                 'SELECT COUNT(*) AS n', '```'])
    assert '- *사이즈*: 2.44%' in text and '*"보풀"* (4회)' in text and '*요약*' in text
    assert 'SELECT COUNT(*) AS n' in text and '**' not in text


# ------------------------------------------------------------------ Tool 호출 로그
def test_run_logged_tool(capsys):
    ok, record = run_logged_tool("demo", "good_tool", lambda **k: {"available": True, "status": "연결됨",
                                                                   "data": {"rows": [1, 2]}, "evidence": []}, {"a": 1})
    bad, record2 = run_logged_tool("demo", "missing_tool", lambda **k: {"available": False, "status": "미연결"}, {})
    err, record3 = run_logged_tool("demo", "broken_tool", lambda **k: 1 / 0, {"x": 2})
    log_tool_summary("demo", [record, record2, record3])
    out = capsys.readouterr().out
    assert record["outcome"] == "성공" and record2["outcome"] == "사용 불가" and record3["outcome"] == "오류"
    assert err["available"] is False and "ZeroDivisionError" in err["status"]
    assert '[Tool 호출] demo → good_tool {"a": 1}' in out and "rows=2" in out
    assert "[Tool 요약] demo | 3회 호출: 성공 1 · 사용 불가 1 · 오류 1" in out


# ------------------------------------------------------------------ 일상대화: 날짜·외부 정보
def test_intent_input_has_korean_date_and_weekday():
    from datetime import datetime, timezone
    from agent_system.orchestrator.tools.context import manage_context

    # UTC 2026-11-18 15:30 → 한국 시간 11-19(목) 00:30 (날짜가 바뀌는 경계)
    text = manage_context("오늘 무슨 요일이야?", [], {}, now=datetime(2026, 11, 18, 15, 30, tzinfo=timezone.utc))
    assert text.startswith("[현재 시각] 2026-11-19 (목) 00:30 KST")


def test_intent_prompt_has_out_of_scope_rules():
    from agent_system.orchestrator.tools.intent import INTENT_SYSTEM_PROMPT

    assert "[현재 시각]" in INTENT_SYSTEM_PROMPT
    assert "실시간 확인 없이 사실을 꾸며내지 마십시오" in INTENT_SYSTEM_PROMPT
    assert "조회 도구가 없는 이 서비스의 한계" in INTENT_SYSTEM_PROMPT
    assert "날씨" in INTENT_SYSTEM_PROMPT


# ------------------------------------------------------------------ 카테고리 조건 이어받기 검사
def test_new_short_question_drops_inherited_category():
    from agent_system.orchestrator.tools.context import is_elliptical_question

    # 짧아도 지표(건수·추이)가 있는 새 질문 → 직전 카테고리(니트) 빼고, 출처(H&M)는 유지
    q, reason = drop_inherited_conditions("월별 구매 건수 추이", "H&M 니트 월별 구매 건수 추이", False)
    assert q == "H&M 월별 구매 건수 추이" and "카테고리" in reason and "니트" in reason
    assert not is_elliptical_question("월별 구매 건수 추이")
    # 생략형은 그대로 (이어받는 것이 맞음)
    for short in ("남성은?", "Top 5로", "월별로는?", "온라인만", "그래프로 보여줘"):
        assert is_elliptical_question(short), short
    assert drop_inherited_conditions("월별로는?", "H&M 니트 월별 구매 건수", False)[1] == ""


def test_category_kept_when_user_or_campaign_says_it():
    assert drop_inherited_conditions("티셔츠 월별 구매 건수 추이", "H&M 티셔츠 월별 구매 건수 추이", False)[1] == ""
    assert drop_inherited_conditions("주력 카테고리 월별 구매 추이 보여줘", "H&M 니트 월별 구매 추이", False,
                                     {"values": {"category": "니트"}})[1] == ""
    # 색상 '브라운', '베스트셀러'는 카테고리로 오인하지 않음
    assert drop_inherited_conditions("색상별 구매 건수 알려줘", "H&M 브라운 베스트셀러 색상별 구매 건수", False)[1] == ""
