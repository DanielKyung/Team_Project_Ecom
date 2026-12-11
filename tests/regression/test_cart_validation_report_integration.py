"""V4.26 실제 Slack 호출 없이 승인 검증과 Word 파일 생성 연결 점검."""
import copy
import json

import pytest

from tests.integration.verify_approval_report import diagnose, fixture
from agent_system.tools.reporting.builders import build_campaign_report
from agent_system.validation.semantic_campaign_validator import review_campaign_copy


def test_report_integration_writes_real_docx(tmp_path):
    result = diagnose(tmp_path)
    assert result['passed'], result['checks']
    assert result['semantic_mode'] == 'stub_only_not_real_llm'
    assert (tmp_path / 'v426_validation_summary.json').exists()


def test_semantic_required_rejects_invalid_json():
    run, campaign = fixture()
    with pytest.raises(ValueError, match='의미 검증을 완료하지 못해'):
        review_campaign_copy(run['copy_package'], run['campaign_summary'], campaign,
                             mode='required', invoke=lambda _: 'not json')


def test_semantic_required_rejects_explicit_fail():
    run, campaign = fixture()
    with pytest.raises(ValueError, match='의미 검증 거절'):
        review_campaign_copy(run['copy_package'], run['campaign_summary'], campaign,
                             mode='required', invoke=lambda _: json.dumps({'passed': False, 'reasons': ['검증 불가']}))


def test_semantic_required_rejects_network_error():
    run, campaign = fixture()
    def fail(_):
        raise ConnectionError('offline')
    with pytest.raises(ValueError, match='의미 검증을 완료하지 못해'):
        review_campaign_copy(run['copy_package'], run['campaign_summary'], campaign,
                             mode='required', invoke=fail)


def test_report_rejects_modified_approved_copy():
    run, campaign = fixture()
    changed = copy.deepcopy(campaign)
    page = json.loads(changed['values']['page'])
    page['keywords'][0] = '승인되지 않은 키워드'
    changed['values']['page'] = json.dumps(page, ensure_ascii=False)
    with pytest.raises(ValueError, match='보고서 승인 근거 검증 실패'):
        build_campaign_report(changed, run, [])


def test_report_rejects_other_run_product():
    run, campaign = fixture()
    changed = copy.deepcopy(campaign)
    changed['values']['products'] = '0999999999'
    with pytest.raises(ValueError, match='보고서 승인 근거 검증 실패'):
        build_campaign_report(changed, run, [])


def test_diagnostic_does_not_modify_approval_inputs():
    run, campaign = fixture()
    snapshot = copy.deepcopy((run, campaign))
    review_campaign_copy(run['copy_package'], run['campaign_summary'], campaign, mode='off')
    assert (run, campaign) == snapshot


def test_semantic_prompt_distinguishes_partial_scope_from_ad_claim():
    run, campaign = fixture()
    captured = {}

    def inspect(prompt):
        captured['prompt'] = prompt
        return json.dumps({'passed': True, 'reasons': ['실제 문구에는 안감 공통 주장이 없음']}, ensure_ascii=False)

    result = review_campaign_copy(run['copy_package'], run['campaign_summary'], campaign,
                                  mode='required', invoke=inspect)
    assert result['passed']
    assert 'product_specific_copies' in captured['prompt']
    assert 'scope=partial' in captured['prompt']
    assert 'verified_product_ids' in captured['prompt']
    assert '근거 메타데이터' in captured['prompt']


def test_semantic_explicit_partial_claim_rejection_is_preserved():
    run, campaign = fixture()
    # 독립 LLM이 상품별 한정 특징의 전체 상품 주장 사용을 발견하면 거절해야 한다.
    with pytest.raises(ValueError, match='의미 검증 거절'):
        review_campaign_copy(run['copy_package'], run['campaign_summary'], campaign,
                             mode='required', invoke=lambda _: json.dumps({
                                 'passed': False, 'reasons': ['일부 상품만 안감 확인']}, ensure_ascii=False))
