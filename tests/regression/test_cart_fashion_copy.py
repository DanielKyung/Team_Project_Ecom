"""V4.22A 패션 캠페인 카피의 구조·재생성·근거 보호 테스트."""
import copy
import json

import pytest

from agent_system.tools.content.copy_tools import generate_candidates, render_options, selected_copy_value, validate_candidates
from agent_system.tools.content.copy_revision_tools import regenerate_copy
from agent_system.tools.content.fashion_copy import make_fashion_copy

IDS = ['0775825001', '0837810001']


def context():
    summary = {'ids': IDS, 'candidates': [
        {'label': '색상별 스타일링 선택', 'scope': 'common', 'matched': {i: '색상' for i in IDS}},
        {'label': '상품별 · 울 혼방 소재', 'scope': 'partial', 'matched': {IDS[0]: 'wool blend'}},
    ]}
    campaign = {'values': {'category': '아우터', 'subtype': '경량패딩',
                           'colors': 'Black, Greenish Khaki', 'products': ','.join(IDS),
                           'selling_points': json.dumps({'theme': '아우터 컬렉션',
                            'points': ['색상별 스타일링 선택', '상품별 · 울 혼방 소재']}, ensure_ascii=False)}}
    return summary, campaign


def test_three_headlines_two_subcopies_and_five_keywords():
    summary, campaign = context()
    checked = validate_candidates(generate_candidates(summary, campaign), summary, campaign)
    assert len(checked['candidates']) == 3
    assert len(checked['keywords']) == 5
    assert len(set(checked['keywords'])) == 5
    assert all(len(c['subcopies']) == 2 and c['description'] == c['subcopies'][0]
               for c in checked['candidates'])
    text = render_options(checked)
    assert all(f'{n}안 ·' in text for n in (1, 2, 3))
    assert '서브 카피 2.' not in text and '배너·상세페이지 키워드' in text
    approved = json.loads(selected_copy_value(checked['candidates'][1], checked))
    assert approved['subcopies'] == checked['candidates'][1]['subcopies']
    assert approved['keywords'] == checked['keywords']


def test_unsupported_fabric_claims_not_invented():
    summary, campaign = context()
    result = generate_candidates(summary, campaign)
    all_copy = ' '.join(c['headline'] + ' ' + ' '.join(c['subcopies']) for c in result['candidates'])
    for unsupported in ('모헤어', '부클레', '시어링', '새틴', '방수', '보온성 보장'):
        assert unsupported not in all_copy
    # 부분 일치 소재는 상품 카드에서만 해당 상품에 귀속된다.
    assert '울 혼방' in result['product_cards'][0]['copy']
    assert '울 혼방' not in result['product_cards'][1]['copy']


def test_revised_copy_and_keywords_revalidated():
    summary, campaign = context()
    result = regenerate_copy(generate_candidates(summary, campaign), '좀 더 감성적으로 다시 3안 추천해줘')
    assert validate_candidates(result, summary, campaign)['status'] == 'verified'
    tampered = copy.deepcopy(result)
    tampered['candidates'][0]['subcopies'][1] = '50% 할인 경량패딩'
    with pytest.raises(ValueError):
        validate_candidates(tampered, summary, campaign)
    bad_keywords = copy.deepcopy(result)
    bad_keywords['keywords'][0] = '최저가'
    with pytest.raises(ValueError):
        validate_candidates(bad_keywords, summary, campaign)


def test_make_fashion_copy_refuses_missing_verified_context():
    with pytest.raises(ValueError):
        make_fashion_copy(subtype='경량패딩', colors=[], points=['색상별 스타일링 선택'])
