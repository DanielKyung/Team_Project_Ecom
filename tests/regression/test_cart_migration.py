from copy import deepcopy
from types import SimpleNamespace
import pytest
from agent_system.orchestrator.tools.target_start import migrate_legacy_review
from agent_system.tools.targeting.prediction_tools import review_action_valid

QUESTION = '이번 기획전에 맞는 고객을 선정해줘'
STEPS = [(None, SimpleNamespace(no=n)) for n in (16,17,23)]

@pytest.fixture
def case():
    run = dict(workflow='trend_planning',status='paused',run_id='test',step_index=2,
               page_preview=dict(status='approved',revision=3),copy_package={'title':'keep'},
               campaign_target_r39=dict(status='review',proposal={'k':1000},review_token='old'))
    campaign={'values':{'products':'1234567890','page':'approved','colors':'Black'}}
    return run,campaign

def test_migrate(case):
    run,campaign=case
    original=deepcopy(run)
    new,msg=migrate_legacy_review(run,campaign,{},QUESTION,STEPS)
    assert not msg and new['status']=='running' and new['step_index']==1
    assert new['page_preview']==run['page_preview'] and new['copy_package']==run['copy_package']
    assert not new['campaign_target_r39'] and run==original
    assert not review_action_valid(new,dict(run_id='test',token='old',command='approve'))

@pytest.mark.parametrize('mode', ['r40','confirmed','lookup','pending','report','unapproved'])
def test_preserve(case,mode):
    run,campaign=case; pending={}; question=QUESTION
    if mode=='r40': run['campaign_target_r39']['policy']='r40_v1'
    if mode=='confirmed': run['campaign_target_r39']['status']='confirmed'
    if mode=='lookup': question='고객 타깃 선정 결과 다시 보여줘'
    if mode=='pending': pending={'key':'other'}
    if mode=='report': run['report_draft']={'path':'existing'}
    if mode=='unapproved': run['page_preview']['status']='review'
    old=deepcopy(run)
    new,msg=migrate_legacy_review(run,campaign,pending,question,STEPS)
    assert new is None and run==old
    if mode in ('pending','report'): assert msg

def test_orchestrator_routes(case):
    pytest.importorskip('langchain_core'); pytest.importorskip('langgraph')
    from agent_system.orchestrator.orchestrator import orchestrator_node
    run,campaign=case
    result=orchestrator_node({'user_question':QUESTION,'workflow_run':run,'campaign':campaign,'messages':[]})
    assert result['turn_type']=='workflow' and not result['workflow_run']['campaign_target_r39']
