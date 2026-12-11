"""13~16단계 문구 생성·근거검사·자연어 선택 회귀 테스트."""
import json
from pathlib import Path

import pytest

from agent_system.tools.content.copy_tools import approval_brief, generate_candidates, parse_copy_choice, render_options, selected_copy_value, selection_brief, validate_candidates

IDS = ['0775825001', '0837810001']


@pytest.fixture
def scenario():
    summary = {'ids': IDS, 'candidates': [
        {'label': '색상별 스타일링 선택'},
        {'label': '상품별 디자인 상세 비교'},
    ]}
    selection = {'points': ['색상별 스타일링 선택', '상품별 디자인 상세 비교'],
                 'theme': '겨울 아우터 컬렉션'}
    campaign = {'values': {'category': '아우터', 'subtype': '경량패딩',
                           'colors': 'Black, Greenish Khaki', 'products': ', '.join(IDS),
                           'selling_points': json.dumps(selection, ensure_ascii=False)}}
    return summary, selection, campaign


def test_approval_is_human_readable_without_raw_json(scenario):
    summary, selection, campaign = scenario
    text = approval_brief(summary, selection, campaign)
    assert '현재 정리:' in text and 'Black·Greenish Khaki' in text
    assert '기획전 주제' in text and '기획전 구성 승인 대기' in text
    assert '선택한 소구점과 구성 방향을 확정하시겠습니까?' in text
    assert '[승인] 확정 후 대표 문구 3안 생성·검증 단계로 진행합니다.' in text
    assert '[반려]·[승인 요청 취소] 확정하지 않고 검토 단계로 돌아갑니다.' in text
    assert '이 구성으로 대표 문구 3안을 만들까요?' not in text
    assert 'claim_policy' not in text and 'display_order' not in text
    assert '보온 성능' in text and '광고에 사용하지 않습니다' in text


def test_3_candidates_and_validation(scenario):
    summary, selection, campaign = scenario
    draft = generate_candidates(summary, campaign)
    assert len(draft['candidates']) == 3
    assert draft['ids'] == IDS
    assert draft['colors'] == ['Black', 'Greenish Khaki']
    checked = validate_candidates(draft, summary, campaign)
    assert checked['status'] == 'verified'
    text = render_options(checked)
    assert '1안 ·' in text and '2안 ·' in text and '3안 ·' in text
    assert '추천: 3안' in text
    assert '보온 성능' in text


@pytest.mark.parametrize(('message', 'chosen'), [
    ('3번으로 할게', 3), ('첫 번째가 좋아', 1), ('2안으로 할래', 2),
    ('마지막으로 선택할게', 3), ('1번 확정', 1),
    ('3번이랑 2번으로 할게', None), ('3번 왜 추천해?', None),
    ('다른 문구 추천해줘', None), ('전부 승인', None),
])
def test_natural_copy_selection(scenario, message, chosen):
    summary, selection, campaign = scenario
    checked = validate_candidates(generate_candidates(summary, campaign), summary, campaign)
    result = parse_copy_choice(message, checked)
    assert (result or {}).get('number') == chosen
    if result:
        saved = json.loads(selected_copy_value(result, checked))
        assert saved['number'] == chosen and saved['article_ids'] == IDS


def test_evidence_changes_block_confirmation(scenario):
    summary, selection, campaign = scenario
    draft = generate_candidates(summary, campaign)
    campaign['values']['colors'] = 'Beige'
    with pytest.raises(ValueError, match='일치하지'):
        validate_candidates(draft, summary, campaign)


def test_missing_or_changed_products_block_generation(scenario):
    summary, selection, campaign = scenario
    campaign['values']['products'] = '0000000000'
    with pytest.raises(ValueError, match='상품'):
        generate_candidates(summary, campaign)


def test_implementation_has_14_15_16_workflow_routes():
    source = Path('agent_system/orchestrator/tools/workflow.py').read_text(encoding='utf-8')
    assert 'step.no in (14, 15)' in source
    assert 'step.no in (10, 13, 16)' in source
    assert 'waiting_key="page"' in source
    source = Path('agent_system/orchestrator/orchestrator.py').read_text(encoding='utf-8')
    assert 'parse_copy_choice(question, package)' in source


def test_review_scope_and_sample_count_in_approval(scenario):
    summary, selection, campaign = scenario
    market = {'category': '아우터', 'sample_reviews': 1891, 'saved_rows': [
        {'source': 'musinsa', 'aspect': '사이즈', 'mention_reviews': 719},
        {'source': 'musinsa', 'aspect': '색감', 'mention_reviews': 522}]}
    text = approval_brief(summary, selection, campaign, market)
    assert '1,891건' in text and '사이즈 719건' in text and '색감 522건' in text
    assert '해당 소분류만의 리뷰가 아닙니다' in text
