from copy import deepcopy
import json
import pytest
from agent_system.tools.content import segment_copy_tools as r41; from agent_system.tools.targeting import prediction_tools as r39
from agent_system.tools.targeting.segmentation_tools import STRATEGIES, LABELS

@pytest.fixture
def case():
    campaign={'values':{'category':'아우터','subtype':'경량패딩','colors':'Black, Greenish Khaki'}}
    run={'workflow':'trend_planning','run_id':'r41-test','request':'20~30대 고객 대상 겨울 기획전','status':'paused','page_preview':{'status':'approved','revision':1}}
    all_groups=[{'key':k,'name':LABELS[k],'count':n,'share_percent':n} for k,n in [('core',5),('cross_sell',10),('reactivation',15),('excluded',65),('unknown_taste',5)]]
    groups=[dict(g,strategy=STRATEGIES[g['key']][0],message=STRATEGIES[g['key']][1],csv='target_'+g['key']+'.csv') for g in all_groups[:3]]
    run['campaign_target_r39']=dict(policy='r40_v1',status='confirmed',fingerprint=r39.fingerprint(campaign,run),population=100,total=30,audience={'age_min':20,'age_max':39},audience_counts=dict(before_age=120,after_age=100,outside_age=15,unknown_age=5),all_groups=all_groups,groups=groups,combos=[{'product_type':'Jacket','colour':'Black','total':100}],taste_cutoff=.1,output_dir='test-selection')
    return run,campaign

def draft(case):
    run,campaign=case
    run['segment_copy_r41']=r41.handle('고객군별 마케팅 문구 생성해줘',run,campaign)
    return run,campaign

def test_generation_only_candidates(case):
    run,campaign=draft(case)
    p=run['segment_copy_r41']
    assert set(p['rows'])=={'core','cross_sell','reactivation'}
    assert 'customer_id' not in json.dumps(p)
    assert len({r['cta'] for r in p['rows'].values()})==3
    assert r41.approved(run,campaign) is None

def test_approval_required(case):
    run,campaign=case
    run['campaign_target_r39']['status']='review'
    with pytest.raises(ValueError): r41.handle('고객군별 문구 생성해줘',run,campaign)

def test_edit_exact_and_style(case):
    run,campaign=draft(case)
    old=deepcopy(run['segment_copy_r41'])
    new=r41.handle('교차판매 제목을 "컬러로 여는 새로운 일상"으로 바꿔줘',run,campaign)
    assert new['rows']['cross_sell']['headline']=='컬러로 여는 새로운 일상'
    assert new['rows']['core']==old['rows']['core'] and new['rows']['reactivation']==old['rows']['reactivation']
    assert new['rows']['cross_sell']['body']==old['rows']['cross_sell']['body']
    assert new['token']!=old['token']
    run['segment_copy_r41']=new
    shorter=r41.handle('재활성화 문구를 간결하게 수정해줘',run,campaign)
    assert shorter['rows']['reactivation']['body']!=new['rows']['reactivation']['body']
    assert shorter['rows']['cross_sell']==new['rows']['cross_sell']

def test_unsafe_and_pending(case):
    run,campaign=draft(case)
    for msg in ['핵심 타깃 제목을 "무료 배송"으로 바꿔줘','재활성화 본문을 "오랜만이에요"로 바꿔줘','교차판매 CTA를 "https://example.com"으로 바꿔줘']:
        with pytest.raises(ValueError): r41.handle(msg,run,campaign)
    with pytest.raises(ValueError): r41.handle('고객군별 문구 생성해줘',run,campaign,{'pending':True})

def test_review_stale_and_locked(case):
    run,campaign=draft(case)
    p=run['segment_copy_r41']
    action=dict(run_id=run['run_id'],token=p['token'],command='approve')
    assert r41.action_valid(run,action)
    assert not r41.action_valid(run,dict(action,token='old'))
    assert r41.handle('고객군별 문구 승인',run,campaign)['status']=='review'
    run['segment_copy_r41']=r41.handle(r41.PREFIX+'approve',run,campaign)
    assert r41.approved(run,campaign)
    assert not r41.action_valid(run,action)
    with pytest.raises(ValueError): r41.handle('교차판매 제목을 "새로운 컬러"로 바꿔줘',run,campaign)
    assert r39.email_summary(run,run['campaign_target_r39'])['segment_copy_hash']==run['segment_copy_r41']['approved_hash']
    run['segment_copy_r41']['rows']['core']['headline']='변조'
    assert not r41.approved(run,campaign)

def test_reject_and_regenerate(case):
    run,campaign=draft(case)
    p=run['segment_copy_r41']
    run['segment_copy_r41']=r41.handle(r41.PREFIX+'reject',run,campaign)
    assert not r41.approved(run,campaign)
    new=r41.handle('고객군별 문구 다시 생성해줘',run,campaign)
    assert new['revision']==2 and new['token']!=p['token']

def test_source_change(case):
    run,campaign=draft(case)
    campaign['values']['colors']='White'
    with pytest.raises(ValueError): r41.handle('고객군별 문구 보여줘',run,campaign)

def test_slack_action_dispatch(case):
    from interfaces.slack.actions import build_action_blocks,parse_action
    from interfaces.slack.button_dispatch import dispatch_cart_signal_button
    run,campaign=draft(case)
    p=run['segment_copy_r41']
    blocks=build_action_blocks([dict(type='segment_copy_review',run_id=run['run_id'],token=p['token'])],'thread','U1')
    button=blocks[1]['elements'][0]
    result=parse_action(dict(actions=[button],channel={'id':'C1'},user={'id':'U1'}))
    assert result['requester_user_id']=='U1' and r41.action_valid(run,result['action'])
    assert dispatch_cart_signal_button({'cart_signal_action':result['action']},lambda a:a)==result['action']

def test_report_approved_copy(case):
    from agent_system.tools.reporting.builders import build_campaign_report
    run,campaign=draft(case)
    with pytest.raises(ValueError,match='문구'): build_campaign_report(campaign,run,[])
    run['segment_copy_r41']=r41.handle(r41.PREFIX+'approve',run,campaign)
    text=repr(build_campaign_report(campaign,run,[]))
    for row in run['segment_copy_r41']['rows'].values():
        assert row['headline'] in text and row['body'] in text and row['cta'] in text

def test_graph_review(case):
    pytest.importorskip('langchain_core')
    pytest.importorskip('langgraph')
    from types import SimpleNamespace
    from agent_system.orchestrator import graph as graph_module
    from agent_system.orchestrator.orchestrator import orchestrator_node
    run,campaign=case
    class FakeGraph:
        checkpointer=None
        def __init__(self):
            self.values={'campaign':campaign,'workflow_run':run,'pending_approval':{},'last_activity_at':''}
        def get_state(self,config):
            return SimpleNamespace(values=self.values,interrupts=[])
        def invoke(self,inputs,config):
            self.values.update(inputs)
            self.values.update(orchestrator_node(self.values))
            return self.values
    g=FakeGraph()
    result=graph_module.run_turn('고객군별 마케팅 문구 생성해줘','r41-thread',{},graph=g)
    action=dict(result['actions'][0],command='approve')
    assert action['type']=='segment_copy_review'
    graph_module.run_turn('교차판매 제목을 "새로운 컬러의 발견"으로 바꿔줘','r41-thread',{},graph=g)
    graph_module.run_turn('[버튼] 문구 승인','r41-thread',{},graph=g,action=action)
    assert g.values['workflow_run']['segment_copy_r41']['status']=='review'
    graph_module.run_turn(r41.PREFIX+'approve','r41-thread',{},graph=g)
    assert g.values['workflow_run']['segment_copy_r41']['status']=='review'
    new=graph_module.pending_actions(g,'r41-thread')[0]
    graph_module.run_turn('[버튼] 문구 승인','r41-thread',{},graph=g,action=dict(new,command='approve'))
    assert g.values['workflow_run']['segment_copy_r41']['status']=='approved'
