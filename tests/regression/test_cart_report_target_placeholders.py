"""타깃 모델 미연결 보고서의 빈 항목 및 임의 수치 미포함 검증."""
import json

from agent_system.tools.reporting.campaign_report_tools import build_draft


def _example():
    campaign = {"values": {
        "category": "아우터", "subtype": "경량패딩",
        "colors": ["Black", "Greenish Khaki"],
        "products": "0775825001",
        "page": json.dumps({"headline": "색상은 취향대로, 디자인은 꼼꼼하게 — 경량패딩 컬렉션"}, ensure_ascii=False),
    }}
    run = {"verified_candidate_rows": [
        {"article_id": "0775825001", "prod_name": "Judge Judy Padded",
         "colour_group_name": "Black", "winter_online_purchases": 302}
    ]}
    return run, campaign


def test_target_section_reserves_structured_blank_fields():
    report = build_draft(*_example())
    for heading in ("4.1. 핵심 타깃 정의", "4.2. 고객 점수 및 세그먼트별", "4.3. 발송 규모", "4.4. 대조군", "4.5. 고객군별 메시지", "4.6. 발송 전 검증"):
        assert heading in report
    assert "______명" in report
    assert "[추후 입력]" in report
    assert "[추후 작성]" in report


def test_does_not_present_historical_example_as_target_result():
    report = build_draft(*_example())
    assert "1,000명" not in report
    assert "690명" not in report
    assert "310명" not in report
    assert "고객별 메시지 발송은 금지" in report
    assert "현재 매출이나 재고는 아닙니다" in report
