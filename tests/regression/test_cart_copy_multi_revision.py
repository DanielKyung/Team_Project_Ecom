"""V4.29E: 일부/전체 안 수정, 선택과 구분, 고객 카피/내부 메모 분리."""
import copy
import json

import pytest
from agent_system.tools.content.copy_tools import generate_candidates, validate_candidates, parse_copy_choice, selected_copy_value, render_options
from agent_system.tools.content.copy_revision_tools import parse_revision_request, parse_revision_targets, regenerate_copy

IDS = ['0775825001', '0700429001']

def context():
    summary = {'evidence_role':'historical_reference', 'ids': IDS, 'candidates': [
        {'label':'색상별 스타일링 선택', 'scope':'common', 'matched':{x:'색상' for x in IDS}},
        {'label':'상품별 디자인 상세 비교', 'scope':'common', 'matched':{x:'디자인' for x in IDS}}]}
    campaign = {'values':{'category':'아우터','subtype':'경량패딩','colors':'Black, Greenish Khaki','products':','.join(IDS),
                          'selling_points':json.dumps({'theme':'경량패딩','points':['색상별 스타일링 선택','상품별 디자인 상세 비교']}, ensure_ascii=False)}}
    return summary, campaign

@pytest.mark.parametrize('message, expected', [
    ('3안을 감성적으로 다듬어줘', [3]), ('1안만 짧게 바꿔줘', [1]),
    ('1,3안 감성적으로 수정해줘', [1,3]), ('1안과 2안 바꿔줘', [1,2]),
    ('1,2,3안 모두 감성적으로 바꿔줘', [1,2,3]),
    ('전체를 더 세련되게 수정해줘', [1,2,3]), ('더 감성적으로 다시 써줘', [1,2,3]),
])
def test_targets(message, expected):
    assert parse_revision_request(message) == message
    assert parse_revision_targets(message) == expected


def test_plain_choice_stays_choice():
    summary, campaign = context()
    base = validate_candidates(generate_candidates(summary,campaign), summary,campaign)
    assert parse_revision_request('3안으로 할게') is None
    assert parse_copy_choice('3안으로 할게', base)['number'] == 3


@pytest.mark.parametrize('feedback, changed', [
    ('1안 감성적으로 바꿔줘',[1]), ('2,3안 짧게 수정해줘',[2,3]),
    ('1,2,3안 모두 감성적으로 바꿔줘',[1,2,3])])
def test_targeted_revision_preserves_other_options(feedback, changed):
    summary, campaign=context()
    base=generate_candidates(summary,campaign)
    checked=validate_candidates(regenerate_copy(base, feedback),summary,campaign)
    assert checked['revision_targets']==changed
    for i in range(1,4):
        if i not in changed:
            assert checked['candidates'][i-1]==base['candidates'][i-1]
    assert '마케터 검토 메모' in render_options(checked)


def test_sequential_targeted_changes_and_tamper_guard():
    summary, campaign=context()
    base=generate_candidates(summary,campaign)
    one=validate_candidates(regenerate_copy(base,'1안 감성적으로 바꿔줘'),summary,campaign)
    two=validate_candidates(regenerate_copy(one,'3안 짧게 바꿔줘',1),summary,campaign)
    assert two['candidates'][0] == one['candidates'][0]
    assert two['candidates'][1] == base['candidates'][1]
    assert two['candidates'][2] != base['candidates'][2]
    assert two['revision']==2
    tamper=copy.deepcopy(two)
    tamper['revision_steps'][0]['targets']=[2]
    with pytest.raises(ValueError): validate_candidates(tamper,summary,campaign)


def test_customer_copy_omits_reference_disclaimer_and_memo_is_preserved():
    summary, campaign=context()
    package=validate_candidates(generate_candidates(summary,campaign),summary,campaign)
    for candidate in package['candidates']:
        assert '과거 상품' not in ' '.join(candidate['subcopies'])
        assert '실제 판매 상품은 추후 확정' not in ' '.join(candidate['subcopies'])
    approved=json.loads(selected_copy_value(package['candidates'][2],package))
    assert approved['review_memo'] and '과거 H&M' in approved['review_memo'][0]
    assert approved['reference_role']=='historical_reference'
