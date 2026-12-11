"""V4.29F: 안별 지시·수정 보존·Slack 버튼 안전 확인."""
import copy
import json
from types import SimpleNamespace

from agent_system.tools.content.copy_revision_tools import parse_revision_targets, regenerate_copy, replay_copy_step
from agent_system.tools.content.copy_tools import generate_candidates, validate_candidates
from interfaces.slack.actions import build_action_blocks, parse_action


def _context():
    ids = ['0775825001', '0700429001']
    summary = {'evidence_role': 'historical_reference', 'ids': ids, 'candidates': [
        {'label': '색상별 스타일링 선택', 'scope': 'common', 'matched': {i:'색상' for i in ids}},
        {'label': '상품별 디자인 상세 비교', 'scope': 'common', 'matched': {i:'디자인' for i in ids}}]}
    campaign = {'values':{'category':'아우터', 'subtype':'경량패딩',
                          'colors':'Black, Greenish Khaki', 'products':','.join(ids),
                          'selling_points':json.dumps({'theme':'경량패딩','points':[
                              '색상별 스타일링 선택','상품별 디자인 상세 비교']},ensure_ascii=False)}}
    return summary, campaign


def test_separate_styles_and_preservation():
    summary, campaign = _context()
    original = generate_candidates(summary,campaign)
    feedback = ('1안은 감성적이고 따뜻한 겨울 분위기로 바꿔주고, '
                '3안은 짧고 세련된 프리미엄 스타일로 수정해줘. 2안은 그대로 유지해줘.')
    assert parse_revision_targets(feedback) == [1,3]
    revised = validate_candidates(regenerate_copy(original, feedback), summary,campaign)
    assert revised['candidates'][1] == original['candidates'][1]
    assert revised['candidates'][0]['headline'] != original['candidates'][0]['headline']
    assert revised['candidates'][2]['headline'] != original['candidates'][2]['headline']
    assert revised['candidates'][2]['subcopies'] != original['candidates'][2]['subcopies']
    assert revised['revision_targets'] == [1,3]


def test_undo_replay_without_losing_previous_change():
    summary,campaign = _context()
    original = generate_candidates(summary,campaign)
    one = validate_candidates(regenerate_copy(original,'1안 감성적으로 바꿔줘'),summary,campaign)
    two = validate_candidates(regenerate_copy(one,'3안 짧게 바꿔줘',1),summary,campaign)
    replay = generate_candidates(summary,campaign)
    for step in two['revision_steps'][:-1]:
        replay = replay_copy_step(replay, step)
    replay = validate_candidates(replay,summary,campaign)
    assert replay == one
    assert replay['candidates'][2] == original['candidates'][2]


def test_review_buttons_and_action_payload():
    actions = [{'type':'copy_revision_review', 'run_id':'r42', 'revision':2, 'phase':'review'}]
    blocks = build_action_blocks(actions, 'threadX', requester_user_id='U123')
    assert [x['text']['text'] for x in blocks[1]['elements']] == ['1안 확정','2안 확정','3안 확정','추가 수정','직전 수정 되돌리기']
    button = blocks[1]['elements'][4]
    parsed = parse_action({'actions':[button], 'channel':{'id':'C123'},'user':{'id':'U123'},
                           'message':{'ts':'1.2','blocks':blocks}})
    assert parsed['action'] == {'type':'copy_revision_review','command':'undo',
                                'run_id':'r42','revision':2,'phase':'review'}


def test_select_phase_buttons():
    blocks = build_action_blocks([{'type':'copy_revision_review','run_id':'r','revision':1,
                                   'phase':'select'}], 'threadX','U123')
    assert [x['text']['text'] for x in blocks[1]['elements']] == [
        '1안 확정','2안 확정','3안 확정','추가 수정','직전 수정 되돌리기']


def test_stale_button_verification_by_state(monkeypatch):
    import pytest
    pytest.importorskip("langchain_core")
    from agent_system.orchestrator import graph as graph_module
    class FakeGraph:
        def get_state(self, config):
            return SimpleNamespace(values={'workflow_run':{'run_id':'latest','status':'waiting_input',
                'waiting_key':'page','copy_review_phase':'review','copy_package':{'revision':2}}},tasks=[])
    fake = FakeGraph()
    action = {'type':'copy_revision_review','command':'undo','run_id':'older',
              'revision':1,'phase':'review'}
    result = graph_module._run_turn('ignored','threadX',{},fake,None,action)
    assert '지난 요청' in result['final_answer'] and '가장 최근 메시지' in result['final_answer']
