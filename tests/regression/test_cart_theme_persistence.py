"""V4.29D: 이전 단계의 확정 주제 및 과거 참고 사례 의미 보존."""
import json
import pytest
from agent_system.tools.content.selling_point_tools import parse_selection, guide
from agent_system.tools.content.copy_tools import approval_brief
from agent_system.workflows.trend_planning.s1_product_selection import STAGE


def reference_summary():
    return {
        'schema_version': 2, 'evidence_role': 'historical_reference',
        'category': '아우터', 'subtype': '경량패딩',
        'selected_colors': 'Black, Greenish Khaki',
        'themes': ['아우터 컬렉션', '나에게 맞는 아우터 스타일'],
        'ids': ['0775825001', '0700429001'],
        'order': ['0775825001', '0700429001'],
        'candidates': [{'label': '색상별 스타일링 선택', 'matched': {'0775825001': 'Black', '0700429001': 'Greenish Khaki'}, 'scope': 'common'},
                       {'label': '포켓이 있는 아우터', 'matched': {'0775825001': 'front', '0700429001': 'side'}, 'scope': 'common'},
                       {'label': '상품별 디자인 상세 비교', 'matched': {'0775825001': 'shape1', '0700429001': 'shape2'}, 'scope': 'common'}],
    }


@pytest.mark.parametrize('message', ['소구점 1,3 할게', '소구점: 1, 3', '소구점 1이랑 3으로 할게'])
def test_natural_short_selection_does_not_replace_theme(message):
    out = parse_selection(message, reference_summary())
    assert out['theme'] == '경량패딩'
    assert out['points'] == ['색상별 스타일링 선택', '상품별 디자인 상세 비교']
    assert out['merchandising_direction']['subtype'] == '경량패딩'
    assert out['merchandising_direction']['saleable_article_ids'] == []
    assert 'content_concept' not in out


def test_full_form_content_concept_does_not_replace_theme():
    out = parse_selection('주제: 2\n소구점: 1,3\n가격: 미정\n할인: 미정\n기간: 미정\n노출순서: 추천', reference_summary())
    assert out['theme'] == '경량패딩'
    assert out['content_concept'] == '나에게 맞는 아우터 스타일'


def test_approval_brief_preserves_subtype_even_for_stale_pending_data():
    summary = reference_summary()
    campaign = {'values': {'subtype': '경량패딩', 'category': '아우터', 'colors': 'Black, Greenish Khaki'}}
    old = {'theme': '아우터 컬렉션', 'points': ['색상별 스타일링 선택']}
    result = approval_brief(summary, json.dumps(old, ensure_ascii=False), campaign)
    assert '기획전 주제: 경량패딩' in result
    assert '기획전 주제: 아우터 컬렉션' not in result


def test_step10_uses_strategy_label_instead_of_confirmed_products():
    label = next(s.title for s in STAGE.steps if s.no == 10)
    assert label == '기획전 카테고리·상품 구성 방향 승인'
    assert '기획전 카테고리·주력 상품 확정' not in label


def test_reference_guide_does_not_override_theme():
    assert '기획전 주제는 1번' not in guide(reference_summary())
