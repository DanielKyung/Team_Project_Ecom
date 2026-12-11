"""V4.7에서 승인 전 11단계 재분석 경계를 확인한다."""
from agent_system.orchestrator.tools import workflow as flow
from agent_system.workflows import base
from agent_system.workflows.trend_planning.workflow import WORKFLOW


def _index(no):
    return next(i for i, (_, step) in enumerate(WORKFLOW.steps()) if step.no == no)


def test_explicit_step11_retry_preserves_approved_products(monkeypatch):
    monkeypatch.setattr(flow, 'get_workflow', lambda name: WORKFLOW)
    run = base.new_run(WORKFLOW, '겨울 아우터 기획전')
    run.update(stage='s2_campaign_page', status='waiting_input', waiting_key='selling_points',
               step_index=_index(13), category_market={'category':'아우터',
               'ranked_evidence':{'related_products':5}, 'saved_rows':[{'metric':'sample_reviews','value':20}]},
               campaign_summary={'ids':['0775825001']})
    campaign = {'values':{'products':'0775825001', 'category':'아우터'}, 'log':[]}
    answer, revised, resume = flow.handle_command('워크플로 11단계 재실행',run,campaign)
    assert resume and not answer
    assert revised['step_index'] == _index(11)
    assert revised['status'] == 'running'
    assert revised['campaign_summary'] == {}
    assert 'ranked_evidence' not in revised['category_market']
    assert revised['category_market']['saved_rows'][0]['value'] == 20
    assert run['campaign_summary']['ids'] == ['0775825001']


def test_step11_retry_refused_after_selling_point_approval(monkeypatch):
    monkeypatch.setattr(flow, 'get_workflow', lambda name: WORKFLOW)
    run = base.new_run(WORKFLOW, '겨울 아우터 기획전')
    run.update(stage='s2_campaign_page', status='waiting_input', waiting_key='selling_points',
               step_index=_index(13))
    campaign = {'values':{'selling_points':'selected'},
                'log':[{'key':'selling_points', 'at':'9999-12-31T23:59:59+00:00'}]}
    _, revised, resume = flow.handle_command('워크플로 11단계 재실행',run,campaign)
    assert not resume and revised is None
