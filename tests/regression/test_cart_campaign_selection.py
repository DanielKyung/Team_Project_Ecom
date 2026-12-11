"""12~13단계 단위 테스트. 실제 DB/Slack 대신 테스트용 예시 데이터를 사용합니다."""
import pytest
from agent_system.tools.content.selling_point_tools import build_summary, parse_selection, updates

IDS = ['0700144001', '0692632001']
VALID = '주제: 1\n소구점: 1, 2\n가격: 미정\n할인: 미정\n기간: 미정\n노출순서: 추천'

@pytest.fixture
def inputs():
    campaign = {'values': {'products': ', '.join(IDS), 'category': '아우터'}}
    run = {'category_market': {'category': '아우터', 'sample_reviews': 10, 'saved_rows': [
        {'source': 'musinsa', 'aspect': a, 'mention_reviews': n, 'mention_rate': n/10}
        for a, n in [('사이즈', 7), ('보온성', 6), ('색감', 5)]]},
        'verified_candidate_rows': [{'article_id': i, 'winter_online_purchases': n} for i, n in zip(IDS, [2, 5])]}
    details = {'available': True, 'data': {'rows': [
        {'article_id': i, 'detail_desc': 'Padded jacket with regular fit', 'colour_group_name': 'Black'} for i in IDS]}}
    return run, campaign, details

@pytest.fixture
def summary(inputs):
    return build_summary(*inputs)['campaign_summary']


def test_summary(summary):
    assert summary['order'] == IDS[::-1]
    assert all(len(c['matched']) == 2 for c in summary['candidates'])
    assert all(c['verified'] and c['scope'] == 'common' for c in summary['candidates'])


def test_unknown_is_explicit(summary):
    result = parse_selection(VALID, summary)
    assert result['prices_krw'] == dict.fromkeys(IDS)
    assert result['discount_percent'] == dict.fromkeys(IDS)
    assert result['period'] is None
    assert result['display_order'] == IDS[::-1]
    assert set(updates(VALID, summary)) == {'selling_points'}


@pytest.mark.parametrize('text', [
    VALID.replace('1, 2', '1, 1'),
    VALID.replace('노출순서: 추천', '노출순서: 0000000000'),
    VALID.replace('할인: 미정', '할인: 0700144001=101,0692632001=10'),
    VALID.replace('기간: 미정', '기간: 2026-12-10~2026-12-01'),
])
def test_invalid_input(summary, text):
    with pytest.raises(ValueError):
        parse_selection(text, summary)


def test_missing_product(inputs):
    run, campaign, _ = inputs
    with pytest.raises(ValueError):
        build_summary(run, campaign, {'available': True, 'data': {'rows': []}})


def test_wrong_category(inputs):
    run, campaign, details = inputs
    run['category_market']['category'] = '니트'
    with pytest.raises(ValueError):
        build_summary(run, campaign, details)


def test_direction_down_is_not_filling(inputs):
    run, campaign, details = inputs
    for row in details['data']['rows']:
        row['detail_desc'] = 'Pile jacket with visible zip down the front.'
    result = build_summary(run, campaign, details)['campaign_summary']
    assert all('다운' not in c['label'] for c in result['candidates'] + result['partial_candidates'])
    assert any(c['aspect'] == '보온성' for c in result['unknown_aspects'])


def test_partial_is_product_scoped(inputs):
    run, campaign, details = inputs
    details['data']['rows'][0]['detail_desc'] = 'Short coat in a woven wool blend. Lined.'
    details['data']['rows'][1]['detail_desc'] = 'Down-filled jacket with zip down the front.'
    result = build_summary(run, campaign, details)['campaign_summary']
    assert any('다운' in c['label'] for c in result['partial_candidates'])
    assert any('울 혼방' in c['label'] for c in result['partial_candidates'])
    scoped = [c for c in result['candidates'] if c['scope'] == 'partial']
    assert scoped and all(c['label'].startswith('상품별 · ') for c in scoped)
    assert any('다운' in c['label'] for c in scoped)
    assert all(len(c['matched']) < len(IDS) for c in scoped)


def test_old_summary_rejected(summary):
    summary.pop('schema_version')
    with pytest.raises(ValueError, match='재실행'):
        parse_selection(VALID, summary)


def test_order_basis(inputs):
    run, campaign, details = inputs
    run['verified_candidate_rows'] = []
    result = build_summary(run, campaign, details)['campaign_summary']
    assert result['order'] == IDS
    assert '확정 순서' in result['order_basis']


def test_compact_selling_point_selection(summary):
    result = parse_selection('소구점: 1, 2', summary)
    assert result['points'] == [c['label'] for c in summary['candidates'][:2]]
    assert result['period'] is None
    assert all(x is None for x in result['prices_krw'].values())


def test_short_summary_has_no_raw_descriptions(inputs):
    result = build_summary(*inputs)
    text = result['final_answer']
    assert '■ 현재 정리' in text
    assert '2~3개 권장' in text
    assert '상품 원문/속성:' not in text
    assert '■ 확정 상품 상세정보' not in text
    assert 'Padded jacket with regular fit' not in text


def test_compact_selection_accepts_single_point(summary):
    assert parse_selection('소구점: 1', summary)['points'] == [summary['candidates'][0]['label']]
