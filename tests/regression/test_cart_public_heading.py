"""Slack 사용자 제목에 내부 식별자가 노출되지 않는지 확인합니다."""
from types import SimpleNamespace

from agent_system.orchestrator.tools.workflow import _public_workflow_heading


def test_winter_womens_campaign_heading():
    workflow = SimpleNamespace(name="trend_planning", title="트렌드 기반 기획전")
    run = {"request": "3주 뒤부터 한 달간 겨울 여성 의류 온라인 기획전", "run_id": "4e53d7575ff0"}
    title = _public_workflow_heading(workflow, run)
    assert title == "■ 겨울 여성 의류 기획전 분석"
    assert "run" not in title and run["run_id"] not in title


def test_generic_request_does_not_invent_winter():
    workflow = SimpleNamespace(name="trend_planning", title="트렌드 기반 기획전")
    assert _public_workflow_heading(workflow, {"request": "여성 의류 온라인 기획전"}) == "■ 여성 의류 기획전 분석"
    assert _public_workflow_heading(workflow, {"request": "주력 상품 추천해줘"}) == "■ 기획전 분석 결과"


def test_other_workflow_title_has_no_internal_id():
    workflow = SimpleNamespace(name="general_flow", title="일반")
    assert _public_workflow_heading(workflow, {"run_id": "secret"}) == "■ 일반 진행 안내"
