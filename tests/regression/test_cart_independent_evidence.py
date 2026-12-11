"""V4.25: 생성기와 분리된 승인/보고서 근거 검증 (외부 API 호출 없음)."""
import copy
import json

import pytest

from agent_system.validation.campaign_evidence_gate import (
    validate_copy_evidence, validate_approved_copy_for_report, require_approved_copy_for_report,
)


def scenario():
    ids = ['0775825001', '0700429001']
    summary = {'ids': ids, 'candidates': [
        {'label': '색상별 스타일링 선택', 'scope': 'common',
         'matched': {ids[0]: 'Black', ids[1]: 'Greenish Khaki'}},
        {'label': '상품별 · 안감이 명시된 아우터', 'scope': 'partial',
         'matched': {ids[0]: 'Lined'}}]}
    points = ['색상별 스타일링 선택', '상품별 · 안감이 명시된 아우터']
    campaign = {'values': {'products': ', '.join(ids), 'category': '아우터',
                           'subtype': '경량패딩', 'colors': ['Black', 'Greenish Khaki'],
                           'selling_points': json.dumps({'points': points}, ensure_ascii=False)}}
    options = []
    for i in range(1, 4):
        sub = [f'색상별로 고르는 겨울 아우터 {i}', f'취향대로 선택하는 겨울의 무드 {i}']
        options.append({'number': i, 'headline': f'겨울의 취향 {i}',
                        'description': sub[0], 'subcopies': sub,
                        'basis': points, 'verified': True})
    keywords = ['윈터 워드로브', '색상 선택', '겨울 무드', '상품 비교', '일상 스타일']
    package = {'ids': ids, 'points': points, 'subtype': '경량패딩',
               'colors': ['Black', 'Greenish Khaki'], 'candidates': options,
               'keywords': keywords, 'status': 'verified',
               'product_cards': [
                   {'article_id': ids[0], 'copy': '상품별 · 안감이 명시된 아우터'},
                   {'article_id': ids[1], 'copy': '색상별 스타일링 선택'}]}
    campaign['values']['page'] = json.dumps({'number': 2, 'headline': options[1]['headline'],
                                               'subcopies': options[1]['subcopies'],
                                               'keywords': keywords, 'article_ids': ids,
                                               'colors': package['colors'], 'subtype': package['subtype']},
                                              ensure_ascii=False)
    return {'campaign_summary': summary, 'copy_package': package}, campaign


def test_independent_checker_approves_consistent_run():
    run, campaign = scenario()
    result = validate_copy_evidence(run['copy_package'], run['campaign_summary'], campaign)
    assert result['passed'] and result['semantic_llm_validation'] == 'not_run'
    assert validate_approved_copy_for_report(run, campaign)['passed']


def test_rejects_other_run_product():
    run, campaign = scenario()
    run['copy_package']['ids'][0] = '0999999999'
    assert 'PRODUCT_IDS_MISMATCH' in validate_copy_evidence(run['copy_package'], run['campaign_summary'], campaign)['failures']


def test_rejects_partial_claim_on_unverified_product_card():
    run, campaign = scenario()
    run['copy_package']['product_cards'][1]['copy'] = '상품별 · 안감이 명시된 아우터'
    assert 'PARTIAL_POINT_LEAK' in validate_copy_evidence(run['copy_package'], run['campaign_summary'], campaign)['failures']


def test_rejects_unverified_discount_claim():
    run, campaign = scenario()
    run['copy_package']['candidates'][0]['subcopies'][0] = '50% 할인 특별 혜택'
    assert 'UNSUPPORTED_MARKETING_CLAIM' in validate_copy_evidence(run['copy_package'], run['campaign_summary'], campaign)['failures']


def test_rejects_report_with_modified_headline_and_subcopy():
    run, campaign = scenario()
    changed = json.loads(campaign['values']['page'])
    changed['subcopies'][0] = '검증되지 않은 새 문구'
    campaign['values']['page'] = json.dumps(changed, ensure_ascii=False)
    assert 'APPROVED_COPY_SET_MISMATCH' in validate_approved_copy_for_report(run, campaign)['failures']
    with pytest.raises(ValueError, match='보고서 승인 근거 검증 실패'):
        require_approved_copy_for_report(run, campaign)


def test_rejects_report_with_stale_approval():
    run, campaign = scenario()
    run['copy_package']['status'] = 'draft'
    assert 'COPY_APPROVAL_NOT_VERIFIED' in validate_approved_copy_for_report(run, campaign)['failures']


def test_legacy_run_returns_unchecked_not_verified():
    run, campaign = scenario()
    del run['copy_package']
    status = validate_approved_copy_for_report(run, campaign)
    assert status['checks'] == 'not_checked_legacy_run'


def test_does_not_mutate_inputs():
    run, campaign = scenario()
    previous = copy.deepcopy((run, campaign))
    validate_approved_copy_for_report(run, campaign)
    assert (run, campaign) == previous


def test_semantic_validator_is_off_by_default_and_reports_not_run():
    from agent_system.validation.semantic_campaign_validator import review_campaign_copy
    run, campaign = scenario()
    status = review_campaign_copy(run['copy_package'], run['campaign_summary'], campaign, mode='off')
    assert status['passed'] and status['semantic_status'] == 'not_run'


def test_semantic_validator_required_uses_injected_review():
    from agent_system.validation.semantic_campaign_validator import review_campaign_copy
    run, campaign = scenario()
    status = review_campaign_copy(run['copy_package'], run['campaign_summary'], campaign,
                                  mode='required', invoke=lambda _: json.dumps({'passed': True, 'reasons': []}))
    assert status['semantic_status'] == 'passed'


def test_semantic_validator_fails_closed():
    from agent_system.validation.semantic_campaign_validator import review_campaign_copy
    run, campaign = scenario()
    with pytest.raises(ValueError, match='의미 검증을 완료하지 못해'):
        review_campaign_copy(run['copy_package'], run['campaign_summary'], campaign,
                             mode='required', invoke=lambda _: 'INVALID JSON')
    with pytest.raises(ValueError, match='의미 검증 거절'):
        review_campaign_copy(run['copy_package'], run['campaign_summary'], campaign,
                             mode='required', invoke=lambda _: json.dumps({'passed': False, 'reasons': ['미확인 소재']}))
