"""V4.29H: 기존 Run의 카피 수정 이력만 안전하게 초기화."""
import json
import pytest

from agent_system.tools.content.copy_revision_tools import is_copy_reset_request, regenerate_copy
from agent_system.tools.content.copy_tools import generate_candidates, validate_candidates


def _context():
    ids = ['0775825001', '0700429001']
    summary = {
        'evidence_role': 'historical_reference', 'ids': ids,
        'candidates': [
            {'label': '색상별 스타일링 선택', 'scope': 'common', 'matched': {i: '색상' for i in ids}},
            {'label': '상품별 디자인 상세 비교', 'scope': 'common', 'matched': {i: '디자인' for i in ids}},
        ],
    }
    campaign = {'values': {
        'category': '아우터', 'subtype': '경량패딩',
        'colors': 'Black, Greenish Khaki', 'products': ','.join(ids),
        'selling_points': json.dumps({
            'theme': '경량패딩',
            'points': ['색상별 스타일링 선택', '상품별 디자인 상세 비교'],
        }, ensure_ascii=False),
    }}
    return summary, campaign


@pytest.mark.parametrize('message', [
    '카피 수정 이력 초기화', '카피 수정 이력 초기화해줘',
    '카피 초기화', '대표 문구 원본으로 복구',
])
def test_explicit_copy_reset(message):
    assert is_copy_reset_request(message)


@pytest.mark.parametrize('message', [
    '워크플로 취소', '워크플로 초기화', '전체 분석 초기화',
    '1안만 수정해줘', '카피 수정 이력 보여줘',
])
def test_no_accidental_reset(message):
    assert not is_copy_reset_request(message)


def test_reset_restores_original_and_new_targeted_revision_works():
    summary, campaign = _context()
    original = validate_candidates(generate_candidates(summary, campaign), summary, campaign)
    prior = validate_candidates(regenerate_copy(original, '1,2,3안 모두 감성적으로 바꿔줘'), summary, campaign)
    assert prior['revision'] == 1
    # 이력 충돌 시 전체 워크플로를 건드리지 않고 카피만 재생성한다.
    recovered = validate_candidates(generate_candidates(summary, campaign), summary, campaign)
    assert recovered == original
    assert 'revision_steps' not in recovered
    feedback = ('1안은 따뜻하고 감성적인 겨울 분위기로 수정하고, '
                '3안은 짧고 세련된 프리미엄 스타일로 바꿔줘. 2안은 그대로 유지해줘.')
    changed = validate_candidates(regenerate_copy(recovered, feedback), summary, campaign)
    assert changed['revision_targets'] == [1, 3]
    assert changed['candidates'][1] == recovered['candidates'][1]
    assert changed['candidates'][0] != recovered['candidates'][0]
    assert changed['candidates'][2] != recovered['candidates'][2]
