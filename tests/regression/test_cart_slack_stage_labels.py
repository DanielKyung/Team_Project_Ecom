"""Slack 표시에서만 단계 번호를 숨기고 근거·숫자·확정값을 보존하는 테스트."""
from interfaces.slack.message_policy import hide_workflow_stage_labels


def test_stage_labels_hidden_in_headings_and_body():
    source = (
        "■ 13단계 소구점 구성 승인 완료\n"
        "■ 14~15단계 — 대표 문구 3안 (근거 검사 완료)\n"
        "16단계 대표 문구 확정 — 선택한 문구를 저장했습니다.\n"
        "17단계 타깃 분석은 별도 검증 후 진행합니다.\n"
        "15단계에서 근거를 검사합니다."
    )
    output = hide_workflow_stage_labels(source)
    for token in ("13단계", "14~15단계", "16단계", "17단계", "15단계"):
        assert token not in output
    assert "소구점 구성 승인 완료" in output
    assert "대표 문구 3안 (근거 검사 완료)" in output
    assert "대표 문구 확정" in output
    assert "타깃 분석" in output
    assert "근거를 검사합니다" in output


def test_retain_real_evidence_and_selection():
    source = "경량패딩 리뷰 881건, 소구점 1, 2 / Black 881건 / 상품 ID 0775825001\n■ 16단계 대표 문구 확정"
    output = hide_workflow_stage_labels(source)
    assert "881건" in output and "소구점 1, 2" in output
    assert "0775825001" in output
    assert "대표 문구 확정" in output


def test_preserve_code_blocks():
    source = "■ 13단계 승인\n```python\nprint('13단계')\n```"
    output = hide_workflow_stage_labels(source)
    assert "■ 승인" in output
    assert "print('13단계')" in output


def test_approval_button_title_hidden():
    from interfaces.slack.actions import build_action_blocks
    blocks = build_action_blocks([{"type": "approval", "token": "token", "title": "16단계 대표 문구 확정"}], "thread-1")
    assert "16단계" not in blocks[0]["text"]["text"]
    assert "대표 문구 확정" in blocks[0]["text"]["text"]
    assert len(blocks[1]["elements"]) == 3


def test_do_not_change_non_stage_counts():
    source = "11~13건, 110건, 16개 상품, 2026-11-21, 리뷰 1,891건"
    assert hide_workflow_stage_labels(source) == source
