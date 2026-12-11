"""V4.21: 공통/상품별 소구점 범위, 개수 유연화, 문구 연결 검증 (예시 데이터)."""
import json
from copy import deepcopy

import pytest

from agent_system.tools.content.selling_point_tools import build_summary, guide, parse_selection
from agent_system.tools.content.copy_tools import generate_candidates, selection_brief, validate_candidates

IDS = ('0775825001', '0837810001', '0755363001', '0700429001')


def sample():
    campaign = {'values': {'category': '아우터', 'subtype': '경량패딩',
                           'products': ','.join(IDS), 'colors': 'Black, Greenish Khaki'}}
    market = {'category': '아우터', 'sample_reviews': 100,
              'saved_rows': [{'source': 'musinsa', 'aspect': a, 'mention_reviews': 20+i,
                              'mention_rate': (20+i)/100}
                             for i,a in enumerate(('색감','보온성','사이즈','퀄리티'))]}
    run = {'category_market': market}
    descriptions = (
        'Padded jacket in a wool blend, lined with side pockets, slim fit, stand-up collar.',
        'Padded jacket, down-filled with side pockets, regular fit, zip.',
        'Padded jacket in soft pile with front pockets, loose fit, hoodie.',
        'Padded jacket with pockets, drawstring at the hem, oversized fit.',
    )
    details = {'available': True, 'data': {'rows': [
        {'article_id': item, 'colour_group_name': 'Black' if i<3 else 'Greenish Khaki',
         'detail_desc': descriptions[i]} for i,item in enumerate(IDS)]}}
    return run, campaign, details


def test_candidates_no_arbitrary_three_limit_and_scoped_info():
    run, campaign, details = sample()
    result = build_summary(run, campaign, details)
    summary = result['campaign_summary']
    assert len(summary['candidates']) > 3
    assert summary['candidate_count'] == len(summary['candidates'])
    assert '상품별 디자인 상세 비교' in [c['label'] for c in summary['candidates']]
    assert '상품별 한정' in result['final_answer']
    assert all(c['matched'] for c in summary['candidates'])
    assert any(c['scope'] == 'partial' for c in summary['candidates'])
    assert all(c['label'].startswith('상품별 · ') for c in summary['candidates'] if c['scope'] == 'partial')
    assert '2~3개 권장' in guide(summary)


def test_more_than_three_and_single_selected_are_valid():
    summary = build_summary(*sample())['campaign_summary']
    assert len(parse_selection('소구점 1,2,3,4', summary)['points']) == 4
    assert len(parse_selection('소구점: 1', summary)['points']) == 1
    long_text = '주제: 1\n소구점: 1,2,3,4\n가격: 미정\n할인: 미정\n기간: 미정\n노출순서: 추천'
    assert len(parse_selection(long_text, summary)['points']) == 4
    with pytest.raises(ValueError):
        parse_selection('소구점: 1,1', summary)
    with pytest.raises(ValueError):
        parse_selection('소구점: 999', summary)
    with pytest.raises(ValueError):
        parse_selection('소구점: ' + ','.join(str(i) for i in range(1, len(summary['candidates']) + 2)), summary)


def test_scoped_claim_only_on_supported_product_cards():
    run, campaign, details = sample()
    summary = build_summary(run, campaign, details)['campaign_summary']
    partial = next(c for c in summary['candidates'] if c['scope'] == 'partial' and '울 혼방' in c['label'])
    selected = parse_selection('소구점: ' + str(summary['candidates'].index(partial) + 1), summary)
    campaign['values']['selling_points'] = json.dumps(selected, ensure_ascii=False)
    brief = selection_brief(summary, selected, campaign, run['category_market'])
    assert '전체 상품의 공통 특징으로 광고하지 않습니다' in brief
    package = validate_candidates(generate_candidates(summary, campaign), summary, campaign)
    assert package['status'] == 'verified' and len(package['candidates']) == 3
    for card in package['product_cards']:
        if card['article_id'] in partial['matched']:
            assert partial['label'] in card['copy']
        else:
            assert partial['label'] not in card['copy']
    assert all('상품별 한정' in c['description'] for c in package['candidates'])


def test_selection_rechecks_changed_product_basis():
    run, campaign, details = sample()
    summary = build_summary(run, campaign, details)['campaign_summary']
    selected = parse_selection('소구점: 1', summary)
    campaign['values']['selling_points'] = json.dumps(selected, ensure_ascii=False)
    package = generate_candidates(summary, campaign)
    changed = deepcopy(campaign)
    changed['values']['products'] = '0000000000'
    with pytest.raises(ValueError, match='상품'):
        validate_candidates(package, summary, changed)
