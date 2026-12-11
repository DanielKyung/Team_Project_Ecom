"""V4 대분류 검토/확정 자연어 파서 회귀 테스트 (DB 불필요)."""

import pytest

from agent_system.tools.campaign.selection_request_tools import parse_category_confirmation, parse_category_review


@pytest.mark.parametrize(
    ("message", "category"),
    [
        ("아우터 분석해줘", "아우터"),
        ("니트 분석해줘", "니트·스웨터"),
        ("아우터 다시 분석해줘", None),  # 기존 파서의 지원 범위 밖
    ],
)
def test_review_requests(message, category):
    assert parse_category_review(message) == category
    assert parse_category_confirmation(message) is None


@pytest.mark.parametrize(
    ("message", "category"),
    [
        ("아우터로 할게", "아우터"),
        ("아우터로 갈게", "아우터"),
        ("아우터로 확정할게", "아우터"),
        ("좋아, 아우터로 할게.", "아우터"),
        ("니트로 할게", "니트·스웨터"),
        ("셔츠로 갈게", "셔츠·블라우스"),
    ],
)
def test_confirmation_requests(message, category):
    assert parse_category_confirmation(message) == category


@pytest.mark.parametrize(
    "message",
    [
        "아우터 분석해줘",
        "니트 분석해줘",
        "아우터가 좋을까?",
        "경량패딩으로 할게",
        "아우터로 하지 마",
        "아우터랑 니트 비교해줘",
    ],
)
def test_not_a_confirmation(message):
    assert parse_category_confirmation(message) is None
