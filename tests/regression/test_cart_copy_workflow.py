"""13단계 승인 후 14~16단계 연속 진행과 16단계 확정 경계 검증."""
import json
import sys
from types import ModuleType, SimpleNamespace

import pytest

from agent_system.orchestrator.tools import workflow as flow
from agent_system.workflows import base
from agent_system.workflows.trend_planning.workflow import WORKFLOW

IDS = ['0775825001', '0837810001']


def index(no):
    return next(i for i, (_, step) in enumerate(WORKFLOW.steps()) if step.no == no)


@pytest.fixture
def scenario(monkeypatch):
    monkeypatch.setattr(flow, 'get_workflow', lambda name: WORKFLOW if name == 'trend_planning' else None)
    run = base.new_run(WORKFLOW, '겨울 아우터 기획전')
    run.update(stage='s2_campaign_page', step_index=index(13),
               status='waiting_input', waiting_key='selling_points')
    summary = {'ids': IDS, 'candidates': [
        {'label': '색상별 스타일링 선택'}, {'label': '상품별 디자인 상세 비교'}]}
    chosen = {'theme': '겨울 아우터 컬렉션', 'points': ['색상별 스타일링 선택', '상품별 디자인 상세 비교']}
    run['campaign_summary'] = summary
    campaign = {'values': {'category': '아우터', 'subtype': '경량패딩',
                           'colors': 'Black, Greenish Khaki', 'products': ', '.join(IDS),
                           'selling_points': json.dumps(chosen, ensure_ascii=False)},
                'log': [{'key': 'selling_points', 'at': run['started_at']}]}
    state = {'workflow_run': run, 'campaign': campaign, 'pending_approval': {},
             'approval_result': {'kind': 'approve', 'approved_keys': ['selling_points']},
             'turn_id': 'v46-test', 'turn_type': 'approval', 'reply': '소구점을 확정했습니다.'}
    return state


@pytest.fixture
def services(monkeypatch):
    captured = {}
    module = ModuleType('agent_system.orchestrator.orchestrator')
    module.store_turn_result = lambda key, result: captured.update(result=result)
    monkeypatch.setitem(sys.modules, 'agent_system.orchestrator.orchestrator', module)
    import agent_system.orchestrator as parent
    monkeypatch.setattr(parent, 'orchestrator', module, raising=False)
    context = ModuleType('agent_system.orchestrator.tools.context')
    context.memory_answer = lambda text: text
    context.summarize_analysis = lambda *args: {}
    monkeypatch.setitem(sys.modules, 'agent_system.orchestrator.tools.context', context)
    from agent_system.orchestrator import tools as tools_parent
    monkeypatch.setattr(tools_parent, 'context', context, raising=False)
    report = SimpleNamespace(append=lambda log, entry: log+[entry], make_entry=lambda *a, **k: k)
    import agent_system.tools.reporting as reporting_package
    monkeypatch.setattr(
        reporting_package, 'analysis_log', report, raising=False
    )
    monkeypatch.setattr(flow, 'get_agent', lambda name: SimpleNamespace(name=name, label=name, enabled=False))
    monkeypatch.setattr(flow, '_run_agent_step', lambda *a: pytest.fail('비활성 Agent 호출 금지'))
    return captured


def test_step13_approval_automatically_runs_14_15_and_waits_16(scenario, services):
    assert flow.after_approval(scenario) == flow.WORKFLOW_NODE
    result = flow.run_workflow_node(scenario)
    run = result['workflow_run']
    assert (run['step_index'], run['waiting_key'], run['status']) == (index(16), 'page', 'waiting_input')
    assert len(run['copy_package']['candidates']) == 3
    assert run['copy_package']['status'] == 'verified'
    assert '1안 ·' in services['result']['final_answer']
    assert '3안 ·' in services['result']['final_answer']
    assert '미정' not in run['copy_package']['candidates'][0]['headline']


def test_step16_approval_saves_and_pauses_before_17(scenario, services):
    first = flow.run_workflow_node(scenario)
    run = first['workflow_run']
    option = run['copy_package']['candidates'][2]
    from agent_system.tools.content.copy_tools import selected_copy_value
    scenario['campaign']['values']['page'] = selected_copy_value(option, run['copy_package'])
    scenario['campaign']['log'].append({'key': 'page', 'at': run['started_at']})
    scenario['workflow_run'] = run
    scenario['approval_result']['approved_keys'] = ['page']
    assert flow.after_approval(scenario) == flow.WORKFLOW_NODE
    result = flow.run_workflow_node(scenario)
    assert result['workflow_run']['step_index'] == index(17)
    assert result['workflow_run']['status'] == 'paused'
    assert '17단계 타깃 분석은 별도 검증 후' in services['result']['final_answer']
