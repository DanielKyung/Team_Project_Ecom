"""V4.22: 대화형 피드백, 승인 검증, H&M×무신사 근거 범위 (합성 데이터)."""
import copy
import json

import pytest

from agent_system.tools.content.copy_tools import generate_candidates, validate_candidates, selected_copy_value
from agent_system.tools.content.copy_revision_tools import parse_revision_request, regenerate_copy, validate_copy_claims
from agent_system.tools.content.selling_point_tools import build_summary

IDS = ['0775825001', '0837810001']


def sample():
    campaign = {'values': {'category': '아우터', 'subtype': '경량패딩',
                           'products': ','.join(IDS), 'colors': 'Black, Greenish Khaki',
                           'selling_points': json.dumps({'theme': '아우터 컬렉션',
                             'points': ['색상별 스타일링 선택', '상품별 · 울 혼방 소재']}, ensure_ascii=False)}}
    summary = {'ids': IDS, 'candidates': [
        {'label': '색상별 스타일링 선택', 'scope': 'common', 'matched': {i: 'color' for i in IDS}},
        {'label': '상품별 · 울 혼방 소재', 'scope': 'partial', 'matched': {IDS[0]: 'wool blend'}},
    ]}
    return summary, campaign


@pytest.mark.parametrize('feedback', [
    '더 감성적인 느낌으로 다시 3안 추천해줘',
    '영어 없이 한글로 수정해줘',
    '좀 더 짧게 다시 추천해줘',
    '"겨울에도 나만의 스타일" 같은 느낌을 반영해줘',
])
def test_revision_generates_three_verified_options(feedback):
    summary, campaign = sample()
    base = validate_candidates(generate_candidates(summary, campaign), summary, campaign)
    revised = regenerate_copy(copy.deepcopy(base), feedback)
    checked = validate_candidates(revised, summary, campaign)
    assert checked['status'] == 'verified' and len(checked['candidates']) == 3
    assert checked['ids'] == IDS and checked['points'] == base['points']
    assert len(set(c['headline'] for c in checked['candidates'])) == 3
    assert checked['revision'] == 1


def test_english_color_excluded_when_korean_requested():
    summary, campaign = sample()
    revised = regenerate_copy(generate_candidates(summary, campaign), '영어 없이 한글로 수정해줘')
    assert all('Greenish Khaki' not in c['headline'] and 'Black' not in c['headline']
               for c in revised['candidates'])


def test_non_revision_questions_or_choices_not_consumed():
    for message in ('1안으로 할게', '왜 3안이 추천이야?', '최종 보고서 작성해줘', '3번 확정'):
        assert parse_revision_request(message) is None


@pytest.mark.parametrize('feedback', ['50% 할인으로 문구 수정해줘', '최저가를 반영해줘', '완벽한 보온성 보장으로 바꿔줘'])
def test_unverified_claims_rejected(feedback):
    summary, campaign = sample()
    with pytest.raises(ValueError, match='검증되지'):
        regenerate_copy(generate_candidates(summary, campaign), feedback)


def test_changed_feedback_or_headline_blocks_approval():
    summary, campaign = sample()
    checked = validate_candidates(regenerate_copy(generate_candidates(summary, campaign), '감성적으로 바꿔줘'), summary, campaign)
    choice = checked['candidates'][0]
    assert json.loads(selected_copy_value(choice, checked))['headline'] == choice['headline']
    tampered = copy.deepcopy(checked)
    tampered['candidates'][0]['headline'] = '완벽한 보온성 보장'
    with pytest.raises(ValueError):
        validate_candidates({**tampered, 'status': 'draft'}, summary, campaign)
    tampered2 = copy.deepcopy(checked)
    tampered2['revision_feedback'] = '짧게 다시 추천해줘'
    with pytest.raises(ValueError):
        validate_candidates({**tampered2, 'status': 'draft'}, summary, campaign)


def test_changed_products_blocks_revision():
    summary, campaign = sample()
    checked = regenerate_copy(generate_candidates(summary, campaign), '좀 더 감성적으로 수정해줘')
    campaign['values']['products'] = '0000000000'
    with pytest.raises(ValueError, match='상품'):
        validate_candidates(checked, summary, campaign)


def test_partial_product_card_scope_violation():
    summary, campaign = sample()
    package = generate_candidates(summary, campaign)
    package['product_cards'][1]['copy'] += ' 상품별 · 울 혼방 소재'
    with pytest.raises(ValueError, match='상품별 소구점'):
        validate_copy_claims(package, summary)


def test_cross_evidence_keeps_sources_and_product_ids_separate():
    summary, campaign = sample()
    market = {'category': '아우터', 'sample_reviews': 100,
              'saved_rows': [{'source': 'musinsa', 'aspect': '색감', 'mention_reviews': 20},
                             {'source': 'musinsa', 'aspect': '보온성', 'mention_reviews': 10}],
              'ranked_evidence': {'related_products': 5, 'related_reviews': 30,
                                  'aspects': [{'label': '색감', 'mentions': 7},
                                              {'label': '보온성', 'mentions': 4}]}}
    details = {'available': True, 'data': {'rows': [
        {'article_id': IDS[0], 'detail_desc': 'Wool blend padded jacket with side pockets', 'colour_group_name': 'Black'},
        {'article_id': IDS[1], 'detail_desc': 'Padded jacket with front pockets', 'colour_group_name': 'Greenish Khaki'},
    ]}}
    result = build_summary({'category_market': market}, campaign, details)
    cross = result['campaign_summary']['cross_evidence']
    assert any(x['hm_matched_ids'] == IDS and x['musinsa_aspect'] == '색감' and x['musinsa_mentions'] == 7 for x in cross)
    assert any(x['hm_matched_ids'] == [IDS[0]] and x['musinsa_aspect'] == '보온성' for x in cross)
    assert 'H&M × 무신사 교차 소구점 근거' in result['final_answer']
    assert 'H&M 직접 후기 아님' not in result['final_answer'] or '품질·만족도 검증' in result['final_answer']
