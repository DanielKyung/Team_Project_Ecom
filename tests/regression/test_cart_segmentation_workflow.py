from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import json
import sys

import numpy as np
import pandas as pd
import pytest

from agent_system.tools.targeting import segmentation_tools as r40; from agent_system.tools.targeting import prediction_tools as r39


def test_diagnostic_formula_parity():
    from tests.fixtures.target_reference import aggregate, percentile
    rng = np.random.default_rng(42)
    logits = rng.integers(0, 30, size=(2, 300)).astype(float)
    tastes = rng.choice([0., .1, .2, .3, np.nan], size=(2, 300))
    p,t,seg,cutoff,ranks = r40.classify(logits,tastes)
    expected_p = np.max([percentile(x) for x in logits], axis=0)
    expected_t = np.max(np.where(np.isfinite(tastes),tastes,-np.inf),axis=0)
    expected_t[~np.isfinite(expected_t)] = np.nan
    np.testing.assert_allclose(p,expected_p)
    np.testing.assert_allclose(t,expected_t,equal_nan=True)
    rows = aggregate(expected_p,expected_t,None,{})
    expected = {row['segment']:row['n'] for row in rows if row['prediction_top']==.03 and row['taste_top_positive']==.1}
    assert expected == {key:int((seg==key).sum()) for key in r40.SEGMENTS}
    assert ranks[0,0] == ranks[0,logits[0]==logits[0,0]][0]


def test_zero_and_unknown():
    p,t,s,c,_=r40.classify([[1,2,3]],[[0,np.nan,0]])
    assert c is None and s.tolist()==['excluded','unknown_taste','cross_sell']
    _,_,s,c,_=r40.classify([[1,1,1]],[[.1,.1,.1]])
    assert c==.1 and s.tolist()==['reactivation']*3


def test_weighted_taste():
    f=pd.DataFrame({'product_type_ratio':[1.,.5,np.nan], 'product_type_valid':[20,10,0], 'colour_ratio':[.5,0.,.8], 'colour_valid':[20,10,20]})
    np.testing.assert_allclose(r40.weighted_taste(f), [.325,.05,np.nan], equal_nan=True)


@pytest.fixture
def scored(tmp_path,monkeypatch):
    campaign={'values':{'category':'아우터','subtype':'경량패딩','colors':'Black, Greenish Khaki','products':'0775825001,0700429001'}}
    run={'workflow':'trend_planning','run_id':'r40-test','request':'20~30대 고객 대상 겨울 기획전','status':'paused','page_preview':{'status':'approved','revision':4}}
    supported=pd.DataFrame({'product_type':['Jacket','Jacket'],'colour':['Black','Greenish Khaki']})
    attrs=pd.DataFrame({'product_type_name':['Jacket','Jacket'],'colour_group_name':['Black','Greenish Khaki']})
    ids=[f'{i:03}' for i in range(100)]
    @contextmanager
    def connect(root=None):
        yield SimpleNamespace(con=Connection())
    # 100명은 20~39세, 나머지 2명은 범위 밖 및 연령 결측인 모의 고객.
    frame = pd.DataFrame({'customer_id': ids+['out','unknown'], 'age':[25]*100+[40,None]})
    class Connection:
        def execute(self, sql, params):
            assert 'hm.customers' in sql and 'hm.transactions' in sql
            assert str(params[1]) == r39.DATE
            return SimpleNamespace(df=lambda:frame.copy())
    def score(data,pt,color,date,*,customer_ids):
        assert customer_ids == ids
        customers=customer_ids if color=='Black' else customer_ids[::-1]
        f=pd.DataFrame({'customer_id':customers,'score_logit':np.arange(100,0,-1,dtype=float),'rank':np.arange(1,101),'prob_uncalibrated':.5})
        return SimpleNamespace(scores=f,score_as_of=date,product_type=pt,colour=color,model_run_id='mock')
    def taste(data,date,*,window_days,target,customer_ids):
        assert window_days==180 and len(customer_ids)==100
        x=np.array([1. if int(cid) in (0,50,51) else .01 for cid in customer_ids])
        return pd.DataFrame({'customer_id':customer_ids,'product_type_ratio':x,'colour_ratio':x,'product_type_valid':20,'colour_valid':20})
    monkeypatch.setitem(sys.modules,'modeling.purchase_model',SimpleNamespace(connect_hm=connect,connect_team=connect,article_attributes=lambda *a:attrs,select_model=lambda *a:SimpleNamespace(run_id='mock'),supported_combos=lambda *a:supported,score_combo=score,taste_scores=taste))
    return campaign,run,r40.score_campaign(campaign,run,tmp_path)


def test_approval_and_privacy(scored,tmp_path):
    campaign,run,target=scored
    assert target['proposal']['population']==100
    assert target['audience']=={'age_min':20,'age_max':39}
    assert target['audience_counts']==dict(before_age=102,after_age=100,outside_age=1,unknown_age=1)
    assert sum(g['count'] for g in target['proposal']['all_groups'])==100
    assert not list(Path(target['folder']).glob('selection_*'))
    run['campaign_target_r39']=target
    assert r39.confirmed_for_report(run,campaign) is None
    assert r39.review_action_valid(run,{'run_id':run['run_id'],'token':target['review_token'],'command':'approve'})
    assert not r39.review_action_valid(run,{'run_id':run['run_id'],'token':target['review_token'],'command':'resize'})
    assert r39.review_selection(target,'evidence',campaign,run,root=tmp_path)==target
    result=r39.review_selection(target,'approve',campaign,run,root=tmp_path)
    run['campaign_target_r39']=result
    assert r39.confirmed_for_report(run,campaign)==result
    output=Path(result['output_dir'])
    f=pd.read_csv(output/'target_all.csv',dtype={'customer_id':str})
    assert len(f)==result['total'] and f.customer_id.is_unique
    assert set(f.target_segment)<=set(r40.CANDIDATES)
    assert not (output/'target_all.csv').stat().st_mode & 0o077
    assert 'customer_id' not in json.dumps(r39.email_summary(run,result))
    assert 'R40' in r39.email_summary(run,result)['selection_basis']
    assert '고객 타깃 선정 제안' in r39.proposal_notice(target)


def test_reject_and_tamper(scored,tmp_path):
    campaign,run,target=scored
    rejected=r39.review_selection(target,'reject',campaign,run,root=tmp_path)
    assert 'proposal' not in rejected and 'review_token' not in rejected
    new=r40.propose(rejected,campaign,run,tmp_path)
    assert new['review_token']!=target['review_token']
    (Path(target['folder'])/'r40_scores.csv').write_text('tamper')
    with pytest.raises(ValueError,match='무결성'):
        r39.review_selection(new,'approve',campaign,run,root=tmp_path)
    assert not list(Path(target['folder']).glob('selection_*'))


def test_fixed_policy_buttons():
    from interfaces.slack.actions import build_action_blocks
    b=build_action_blocks([{'type':'target_selection_review','run_id':'r1','token':'t1','fixed_policy':True}],'thread','U1')
    assert [json.loads(x['value'])['d'] for x in b[1]['elements']]==['approve','reject','evidence']


def test_report_email_aggregate_only(scored,tmp_path):
    from agent_system.tools.reporting.builders import build_campaign_report
    from agent_system.tools.execution.recipient_tools import _build_review
    from agent_system.tools.execution.mail_tools import _message_body
    campaign,run,target=scored
    result=r39.review_selection(target,'approve',campaign,run,root=tmp_path)
    run['campaign_target_r39']=result
    doc=repr(build_campaign_report(campaign,run,[]))
    assert '180일' in doc and '전체 점수화 고객' in doc and '취향 미확인' in doc
    assert '색상별 상위' not in doc and 'combo_1_score_logit' not in doc
    summary=r39.email_summary(run,result)
    review=_build_review(summary,{'email':'team@example.com'})
    assert review['customer_delivery_enabled'] is False and review['customer_email_count']==0
    assert 'R40' in review['selection_basis'] and 'customer_id' not in _message_body(review)
    assert set(g['name'] for g in review['target_groups']) <= {'핵심 타깃','교차판매','재활성화'}


def test_graph_approval_and_stale_button(scored,tmp_path,monkeypatch):
    pytest.importorskip('langchain_core')
    pytest.importorskip('langgraph')
    from agent_system.orchestrator import graph as graph_module
    from agent_system.orchestrator.orchestrator import orchestrator_node
    campaign,run,target=scored
    run['campaign_target_r39']=target
    review=r39.review_selection
    monkeypatch.setattr(r39,'review_selection',lambda *a: review(*a,root=tmp_path))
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
    result=graph_module.run_turn('고객 타깃 결과 보여줘','t',{},graph=g)
    action=dict(result['actions'][0],command='approve')
    assert action['fixed_policy'] is True
    graph_module.run_turn('[버튼] 승인','t',{},graph=g,action=dict(action,token='old'))
    assert g.values['workflow_run']['campaign_target_r39']['status']=='review'
    graph_module.run_turn('[버튼] 승인','t',{},graph=g,action=action)
    assert g.values['workflow_run']['campaign_target_r39']['status']=='confirmed'
    graph_module.run_turn('[버튼] 승인','t',{},graph=g,action=action)
    assert len(list(Path(target['folder']).glob('selection_*')))==1
