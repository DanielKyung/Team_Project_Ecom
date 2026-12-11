"""V4.29: 과거 참고 사례와 향후 기획전 편성 SKU 분리 검증 (합성 데이터)."""
import json
import pytest

from agent_system.tools.campaign.category_confirmation import build_step10_request
from agent_system.tools.content.selling_point_tools import build_summary, parse_selection
from agent_system.tools.content.copy_tools import generate_candidates, validate_candidates, selected_copy_value
from agent_system.tools.campaign.merchandising_direction import build_direction, direction_text
from agent_system.validation.campaign_evidence_gate import validate_copy_evidence, validate_approved_copy_for_report
from agent_system.tools.reporting.builders import build_campaign_report
from agent_system.tools.reporting.document import Paragraph, Table

IDS = ['0775825001', '0700429001']


def example():
    run = {'review_category': '아우터', 'subtype_flow': True,
           'selected_subtype': '경량패딩', 'selected_colors': ['Black', 'Greenish Khaki'],
           'verified_candidate_ids': IDS,
           'verified_candidate_rows': [
               {'article_id': IDS[0], 'prod_name': 'Judge Judy Padded',
                'selected_subtype': '경량패딩', 'keyword_match_verified': True,
                'colour_group_name': 'Black', 'winter_online_purchases': 285,
                'suitability_status': 'rule_matched'},
               {'article_id': IDS[1], 'prod_name': 'Arnica Padded Jacket',
                'selected_subtype': '경량패딩', 'keyword_match_verified': True,
                'colour_group_name': 'Greenish Khaki', 'winter_online_purchases': 34,
                'suitability_status': 'rule_matched'}],
           'category_market': {'category': '아우터', 'sample_reviews': 881,
                               'saved_rows': [{'source': 'musinsa', 'aspect': '색감', 'mention_reviews': 333},
                                              {'source': 'musinsa', 'aspect': '보온성', 'mention_reviews': 276}],
                               'ranked_evidence': {'related_reviews': 881, 'aspects': [
                                   {'label': '색감', 'mentions': 333}, {'label': '보온성', 'mentions': 276}]}}}
    details = {'available': True, 'data': {'rows': [
        {'article_id': IDS[0], 'colour_group_name': 'Black',
         'detail_desc': 'Lightweight jacket with front pockets and lining.'},
        {'article_id': IDS[1], 'colour_group_name': 'Greenish Khaki',
         'detail_desc': 'Lightly padded jacket with side pockets, lined.'}]}}
    campaign = {'values': {'category': '아우터', 'subtype': '경량패딩',
                           'colors': 'Black, Greenish Khaki', 'products': ', '.join(IDS)}}
    return run, campaign, details


def build():
    run, campaign, details = example()
    request = build_step10_request(run)
    summary = build_summary(run, campaign, details)['campaign_summary']
    return run, campaign, request, summary


def document_text(doc):
    lines = []
    for section in doc.sections:
        lines.append(section.heading)
        for block in section.blocks:
            if isinstance(block, Paragraph):
                lines.append(block.text)
            if isinstance(block, Table):
                lines += [str(v) for row in block.rows for v in row]
    return '\n'.join(lines)


def test_approval_is_direction_not_saleable_skus():
    run, _, request, summary = build()
    assert run['reference_product_role'] == 'historical_reference'
    assert summary['evidence_role'] == 'historical_reference'
    assert '과거 판매 참고' in request['question']
    assert '실제 판매 상품으로 확정하지 않습니다' in request['question']
    assert request['updates']['products'].replace(' ', '') == ','.join(IDS)


def test_reference_candidates_are_not_actual_product_claims():
    _, _, _, summary = build()
    assert '상품별 디자인 상세 비교' in [c['label'] for c in summary['candidates']]
    assert summary['selected_colors'] == 'Black, Greenish Khaki'
    selection = parse_selection('소구점: 1,2', summary)
    direction = selection['merchandising_direction']
    assert direction['saleable_article_ids'] == []
    assert direction['reference_article_ids'] == IDS
    assert direction['colors'] == ['Black', 'Greenish Khaki']
    assert all(x['requires_current_sku_verification'] for x in direction['design_features'])
    assert '실제 판매 상품 미확정' in direction_text(direction)


def test_reference_prices_and_selling_order_cannot_be_confirmed():
    _, _, _, summary = build()
    with pytest.raises(ValueError, match='판매 조건'):
        parse_selection('주제: 1\n소구점: 1\n가격: 0775825001=10000,0700429001=20000\n할인: 미정\n기간: 미정\n노출순서: 추천', summary)
    with pytest.raises(ValueError, match='노출 순서'):
        parse_selection(f'주제: 1\n소구점: 1\n가격: 미정\n할인: 미정\n기간: 미정\n노출순서: {",".join(IDS)}', summary)


def test_copy_only_uses_past_ids_for_references():
    _, campaign, _, summary = build()
    campaign['values']['selling_points'] = json.dumps(parse_selection('소구점 1,2', summary), ensure_ascii=False)
    package = validate_candidates(generate_candidates(summary, campaign), summary, campaign)
    assert package['reference_role'] == 'historical_reference'
    assert package['saleable_article_ids'] == []
    assert all('과거' in card['copy'] for card in package['product_cards'])
    assert all('실제 판매 상품은 추후 확정' not in c['description'] for c in package['candidates'])
    assert any('미확정' in note for note in package['review_memo'])
    assert validate_copy_evidence(package, summary, campaign)['passed']


def test_validator_blocks_reference_promoted_to_saleable():
    _, campaign, _, summary = build()
    campaign['values']['selling_points'] = json.dumps(parse_selection('소구점: 1', summary), ensure_ascii=False)
    package = validate_candidates(generate_candidates(summary, campaign), summary, campaign)
    package['saleable_article_ids'] = [IDS[0]]
    assert 'UNVERIFIED_SALEABLE_PRODUCT_IDS' in validate_copy_evidence(package, summary, campaign)['failures']


def test_word_labels_reference_and_strategy_not_confirmed_sales():
    run, campaign, _, summary = build()
    selected = parse_selection('소구점: 1,2', summary)
    campaign['values']['selling_points'] = json.dumps(selected, ensure_ascii=False)
    run['campaign_summary'] = summary
    package = validate_candidates(generate_candidates(summary, campaign), summary, campaign)
    run['copy_package'] = package
    campaign['values']['page'] = selected_copy_value(package['candidates'][0], package)
    assert validate_approved_copy_for_report(run, campaign)['passed']
    report = build_campaign_report(campaign, run, [])
    text = document_text(report)
    assert '과거 H&M 판매 참고 사례' in text
    assert '향후 상품 편성 조건' in text
    assert '실제 판매 상품' in text
    assert 'Black, Greenish Khaki' in text
    assert '과거 참고 사례' in text
    assert '고객 타깃 선정' in text


def test_approved_copy_page_rejects_saleable_ids():
    run, campaign, _, summary = build()
    run['campaign_summary'] = summary
    campaign['values']['selling_points'] = json.dumps(parse_selection('소구점: 1', summary), ensure_ascii=False)
    package = validate_candidates(generate_candidates(summary, campaign), summary, campaign)
    run['copy_package'] = package
    page = json.loads(selected_copy_value(package['candidates'][0], package))
    page['saleable_article_ids'] = [IDS[0]]
    campaign['values']['page'] = json.dumps(page, ensure_ascii=False)
    assert 'REFERENCE_CONTEXT_MISMATCH' in validate_approved_copy_for_report(run, campaign)['failures']
