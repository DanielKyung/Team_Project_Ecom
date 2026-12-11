"""R39: 팀원 모델 API 계약의 합성 자료 검증. 실제 DB/SMTP 호출 없음."""
from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pandas as pd
import pytest

from agent_system.tools.targeting import prediction_tools as r39


@pytest.fixture
def sample(tmp_path, monkeypatch):
    campaign = {'values': {'category': '아우터', 'subtype': '경량패딩', 'colors': 'Black, Greenish Khaki',
                           'products': '0775825001,0700429001', 'page': '{"number":3}'}}
    run = {'workflow': 'trend_planning', 'run_id': 'r39-test', 'status': 'paused',
           'page_preview': {'status': 'approved', 'revision': 4}}
    attrs = pd.DataFrame({'article_id': ['0775825001', '0700429001'], 'product_type_name': ['Jacket', 'Jacket'], 'colour_group_name': ['Black', 'Greenish Khaki']})
    supported = pd.DataFrame({'product_type': ['Jacket', 'Jacket'], 'colour': ['Black', 'Greenish Khaki']})
    calls = []

    @contextmanager
    def connect(root=None):
        # 팀원 변경: connect_hm()은 인자 없이 프로젝트 기본 H&M 연결을 씁니다.
        assert root in (None, tmp_path)
        yield object()

    def score(data, pt, color, date):
        assert date == r39.DATE and pt == 'Jacket'
        calls.append(color)
        ids = ['001', '002', '003'] if color == 'Black' else ['002', '003', '001']
        frame = pd.DataFrame({'customer_id': ids, 'score_logit': [3., 2., 1.], 'rank': [1, 2, 3], 'prob_uncalibrated': [.9, .8, .7]})
        return SimpleNamespace(scores=frame, product_type=pt, colour=color, score_as_of=date, model_run_id='mock')

    def taste(data, date, *, window_days, target, customer_ids):
        assert date == r39.DATE and window_days == 90
        return pd.DataFrame({'customer_id': customer_ids, 'product_type_ratio': [.2]*len(customer_ids), 'colour_ratio': [.1]*len(customer_ids)})

    monkeypatch.setitem(sys.modules, 'modeling.purchase_model', SimpleNamespace(connect_hm=connect, connect_team=connect, article_attributes=lambda data, ids: attrs, select_model=lambda date: object(), supported_combos=lambda model: supported, score_combo=score, taste_scores=taste))
    return campaign, run, attrs, supported, calls


def test_groups_and_csv(sample, tmp_path):
    campaign, run, _, _, calls = sample
    scored = r39.score_campaign(campaign, run, root=tmp_path)
    assert calls == ['Black', 'Greenish Khaki']
    selected = r39.review_selection(r39.propose_selection(scored, 2, campaign, run, root=tmp_path), 'approve', campaign, run, root=tmp_path)
    assert selected['total'] == 3 and len(selected['groups']) == 3
    output = Path(selected['output_dir'])
    frame = pd.read_csv(output/'target_all.csv', dtype={'customer_id':str})
    assert set(frame.customer_id) == {'001','002','003'} and not frame.customer_id.duplicated().any()
    assert 'prob_uncalibrated' not in ''.join(frame.columns)
    common = frame[frame.customer_id == '002'].iloc[0]
    assert common.combo_1_rank == 2 and common.combo_2_rank == 1
    assert common.combo_1_score_logit == 2 and common.combo_2_score_logit == 3
    for group in selected['groups']:
        assert len(pd.read_csv(output/group['csv'])) == group['count']
    assert not (output/'target_all.csv').stat().st_mode & 0o077
    run['campaign_target_r39'] = selected
    assert r39.confirmed_for_report(run, campaign) == selected
    assert 'customer_id' not in json.dumps(r39.email_summary(run, selected))


def test_unsupported_or_ambiguous_not_guessed(sample):
    campaign, _, attrs, supported, _ = sample
    with pytest.raises(ValueError, match='모델 미지원'):
        r39.campaign_combos(campaign['values'], attrs, supported.iloc[:1])
    with pytest.raises(ValueError, match='단일 모델 품목'):
        r39.campaign_combos(campaign['values'], attrs.iloc[:1], supported)


def test_selection_limits_and_tampering(sample, tmp_path):
    campaign, run, _, _, _ = sample
    scored = r39.score_campaign(campaign, run, root=tmp_path)
    with pytest.raises(ValueError):
        r39.select_groups(scored, 4, campaign, run, root=tmp_path)
    changed = deepcopy(campaign); changed['values']['colors'] = 'Black'
    with pytest.raises(ValueError):
        r39.select_groups(scored, 2, changed, run, root=tmp_path)
    (Path(scored['folder'])/'rank_1.csv').write_text('tamper')
    with pytest.raises(ValueError, match='무결성'):
        r39.review_selection(r39.propose_selection(scored, 2, campaign, run, root=tmp_path), 'approve', campaign, run, root=tmp_path)


def test_intents():
    assert r39.parse_k('색상별 상위 1,000명 확정') == 1000
    assert r39.parse_k('안녕') is None
    with pytest.raises(ValueError): r39.parse_k('색상별 상위 10001명 확정')
    assert r39.target_request('이번 기획전에 맞는 고객을 선정해줘')
    assert r39.target_request('구매 예측 모델을 활용해서 이번 기획전의 상품을 구매할 가능성이 높은 고객을 선정해줘.')
    assert not r39.target_request('고객 선정하지 말아줘')
    assert not r39.active({'workflow':'trend_planning','status':'waiting_input','page_preview':{'status':'review'}})


def test_report_and_email_metadata(sample, tmp_path):
    from agent_system.tools.reporting.builders import build_campaign_report
    from agent_system.tools.execution.recipient_tools import register_campaign_report, matches_campaign_report, _build_review
    from agent_system.tools.execution.mail_tools import _message_body
    campaign, run, _, _, _ = sample
    scored = r39.score_campaign(campaign, run, root=tmp_path)
    selected = r39.review_selection(r39.propose_selection(scored, 2, campaign, run, root=tmp_path), 'approve', campaign, run, root=tmp_path)
    run['campaign_target_r39'] = selected
    doc = build_campaign_report(campaign, run, [])
    text = repr(doc)
    assert '3명 (중복 제거)' in text and '고객군별 메시지' in text
    assert '모델 연결 전 — 추후 작성' not in text and 'Lift' not in text
    assert 'target_all.csv' in text
    assert 'combo_1_score_logit' not in text
    summary = r39.email_summary(run, selected)
    event = {'channel':'C123', 'user':'U123', 'thread_ts':'1.123'}
    register_campaign_report(tmp_path, event, summary)
    assert matches_campaign_report(tmp_path, event, summary)
    assert not matches_campaign_report(tmp_path, dict(event, user='UOTHER'), summary)
    review = _build_review(summary, {'email':'team@example.com'})
    body = _message_body(review)
    assert '3명' in body and 'APPROVE' not in body and '시연' not in body
    assert review['customer_delivery_enabled'] is False and review['customer_email_count'] == 0
    run['page_preview']['status'] = 'review'
    assert r39.confirmed_for_report(run, campaign) is None


def test_finish_only_after_matching_success(sample, tmp_path):
    campaign, run, _, _, _ = sample
    target = r39.review_selection(r39.propose_selection(r39.score_campaign(campaign, run, root=tmp_path), 2, campaign, run, root=tmp_path), 'approve', campaign, run, root=tmp_path)
    run['campaign_target_r39'] = target
    saved = {'target': r39.email_summary(run, target), 'pending': {'status': 'SENT', 'nonce': 'ok'}, 'report_sent': {'request_id': 'x'}}
    assert r39.complete_after_report(run, campaign, saved, 'other') is None
    assert r39.complete_after_report(run, campaign, dict(saved, report_sent=None), 'ok') is None
    finished = r39.complete_after_report(run, campaign, saved, 'ok')
    assert finished['status'] == 'done' and finished['page_preview'] == run['page_preview']
    assert run['status'] == 'paused'


def test_review_no_csv_until_approval(sample, tmp_path):
    campaign, run, _, _, calls = sample
    scored = r39.score_campaign(campaign, run, root=tmp_path)
    proposed = r39.propose_selection(scored, 2, campaign, run, root=tmp_path)
    run['campaign_target_r39'] = proposed
    assert proposed['proposal']['total'] == 3
    assert not list(Path(scored['folder']).glob('selection_*'))
    assert r39.confirmed_for_report(run, campaign) is None
    action = {'command':'approve','run_id':run['run_id'],'token':proposed['review_token']}
    assert r39.review_action_valid(run, action)
    assert not r39.review_action_valid(run, dict(action, token='old'))
    assert not r39.review_action_valid(run, dict(action, run_id='other'))
    assert r39.review_selection(proposed, 'evidence', campaign, run, root=tmp_path) == proposed
    for command in ('reject','resize'):
        reset = r39.review_selection(proposed, command, campaign, run, root=tmp_path)
        assert 'proposal' not in reset and 'review_token' not in reset
        assert not list(Path(scored['folder']).glob('selection_*'))
    changed = r39.propose_selection(proposed, 1, campaign, run, root=tmp_path)
    run['campaign_target_r39'] = changed
    assert not r39.review_action_valid(run, action)
    assert calls == ['Black','Greenish Khaki']
    selected = r39.review_selection(changed, 'approve', campaign, run, root=tmp_path)
    run['campaign_target_r39'] = selected
    assert selected['status'] == 'confirmed' and not r39.review_action_valid(run, action)
    assert len(list(Path(scored['folder']).glob('selection_*'))) == 1
    assert r39.confirmed_for_report(run, campaign) == selected


def test_target_buttons_roundtrip():
    from interfaces.slack.actions import build_action_blocks, parse_action
    from interfaces.slack.button_dispatch import dispatch_cart_signal_button
    blocks = build_action_blocks([{'type':'target_selection_review','run_id':'r1','token':'t1'}], 'thread','U1')
    for button, command in zip(blocks[1]['elements'], ('approve','reject','resize','evidence')):
        parsed = parse_action({'actions':[button], 'channel':{'id':'C1'}, 'user':{'id':'U1'}, 'message':{'ts':'1','blocks':blocks}})
        assert parsed['requester_user_id'] == 'U1' and parsed['thread_id'] == 'thread'
        assert parsed['action'] == {'type':'target_selection_review','command':command,'run_id':'r1','token':'t1'}
        assert dispatch_cart_signal_button({'cart_signal_action':parsed['action']}, lambda a:a) == parsed['action']


def test_graph_target_review_integration(sample, tmp_path, monkeypatch):
    pytest.importorskip('langchain_core')
    pytest.importorskip('langgraph')
    from agent_system.orchestrator import graph as graph_module
    from agent_system.orchestrator.orchestrator import orchestrator_node
    campaign, run, _, _, _ = sample
    run['campaign_target_r39'] = r39.score_campaign(campaign, run, root=tmp_path)
    propose, review = r39.propose_selection, r39.review_selection
    monkeypatch.setattr(r39, 'propose_selection', lambda *a: propose(*a, root=tmp_path))
    monkeypatch.setattr(r39, 'review_selection', lambda *a: review(*a, root=tmp_path))

    class FakeGraph:
        checkpointer = None
        def __init__(self):
            self.values = {'campaign': campaign, 'workflow_run':run, 'pending_approval':{}, 'last_activity_at':''}
        def get_state(self, config):
            return SimpleNamespace(values=self.values, interrupts=[])
        def invoke(self, inputs, config):
            self.values.update(inputs)
            self.values.update(orchestrator_node(self.values))
            return self.values

    g = FakeGraph()
    result = graph_module.run_turn('색상별 상위 2명 선정', 't', {}, graph=g)
    assert result['actions'][0]['type'] == 'target_selection_review'
    target = g.values['workflow_run']['campaign_target_r39']
    assert target['status'] == 'review' and 'target' not in g.values['campaign']['values']
    assert not list(Path(target['folder']).glob('selection_*'))
    blocked = graph_module.run_turn('기획전 보고서 만들어줘', 't', {}, graph=g)
    assert '승인' in blocked['final_answer'] and blocked['turn_type'] == 'chitchat'
    action = dict(result['actions'][0], command='approve')
    graph_module.run_turn('__cart_target_review__:approve', 't', {}, graph=g)
    assert g.values['workflow_run']['campaign_target_r39']['status'] == 'review'
    graph_module.run_turn('[버튼] 승인', 't', {}, graph=g, action=dict(action, token='old'))
    assert g.values['workflow_run']['campaign_target_r39']['status'] == 'review'
    confirmed = graph_module.run_turn('[버튼] 승인', 't', {}, graph=g, action=action)
    assert not confirmed['actions']
    assert g.values['workflow_run']['campaign_target_r39']['status'] == 'confirmed'
    assert 'target' in g.values['campaign']['values']
    graph_module.run_turn('[버튼] 승인', 't', {}, graph=g, action=action)
    assert len(list(Path(target['folder']).glob('selection_*'))) == 1
