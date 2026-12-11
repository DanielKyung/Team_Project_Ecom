"""V4.27 이미 적용된 환경: 최초 요청의 기획전 주제를 화면 제목으로 반영."""
from types import SimpleNamespace

from agent_system.orchestrator.tools.workflow import _public_workflow_heading


WORKFLOW = SimpleNamespace(name="trend_planning", title="트렌드 기반 기획전")


def test_dynamic_topics():
    cases = {
        "3주 뒤부터 한 달간 20~30대 고객을 대상으로 겨울 여성 의류 온라인 기획전을 진행하려고 해": "겨울 여성 의류",
        "여름 남성 반소매 기획전 진행해줘": "여름 남성 반소매",
        "봄 신상품 기획전": "봄 신상품",
        "가을 니트 기획전": "가을 니트",
        "연말 홀리데이 파티웨어 기획전": "연말 홀리데이 파티웨어",
        "겨울 아우터 기획전": "겨울 아우터",
        "여성 의류 온라인 기획전": "여성 의류",
    }
    for message, topic in cases.items():
        heading = _public_workflow_heading(WORKFLOW, {"request": message, "run_id": "secret"})
        assert heading == f"■ {topic} 기획전 분석", (message, heading)
        assert "secret" not in heading and "워크플로" not in heading


def test_no_invented_topic():
    assert _public_workflow_heading(WORKFLOW, {"request": "주력 상품을 추천해줘"}) == "■ 기획전 분석 결과"
    assert _public_workflow_heading(WORKFLOW, {"request": "온라인 기획전 해줘"}) == "■ 기획전 분석 결과"


def test_no_run_id():
    heading = _public_workflow_heading(WORKFLOW, {"request": "겨울 여성 의류 기획전", "run_id": "abcd1234"})
    assert "abcd1234" not in heading


def test_date_prefix_is_removed_without_dangling_particles():
    cases = (
        "3주 뒤부터 한 달간 겨울 여성 의류 온라인 기획전",
        "3주 뒤부터 한 달 동안 겨울 여성 의류 온라인 기획전",
        "2주 후부터 4주간 겨울 여성 의류 기획전",
        "다음 달부터 2주간 겨울 여성 의류 기획전",
    )
    for request in cases:
        heading = _public_workflow_heading(WORKFLOW, {"request": request})
        assert heading == "■ 겨울 여성 의류 기획전 분석", (request, heading)
        assert "뒤부터" not in heading and "주간" not in heading
