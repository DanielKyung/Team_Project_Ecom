"""10단계 승인 → 13단계 입력 대기 회귀 검사. DB/Slack 호출은 대체합니다."""
import sys
from types import ModuleType, SimpleNamespace

import pytest

from agent_system.orchestrator.tools import workflow as flow
from agent_system.workflows import base
from agent_system.workflows.trend_planning.workflow import WORKFLOW

IDS = ['0700144001', '0692632001']


def index(no):
    return next(i for i, (_, step) in enumerate(WORKFLOW.steps()) if step.no == no)


@pytest.fixture
def scenario(monkeypatch):
    monkeypatch.setattr(flow, 'get_workflow', lambda name: WORKFLOW if name == 'trend_planning' else None)
    run = base.new_run(WORKFLOW, '겨울 아우터 기획전')
    run.update(step_index=index(10), status='waiting_input', waiting_key='products',
               review_category='아우터', review_buffer={'9': {'summary': '상품 검토'}},
               verified_candidate_ids=IDS,
               category_market={'category': '아우터', 'sample_reviews': 10, 'saved_rows': [
                   {'source': 'musinsa', 'aspect': '색감', 'mention_reviews': 5, 'mention_rate': .5}]})
    campaign = {'values': {'category': '아우터', 'products': ', '.join(IDS)},
                'log': [{'key': k, 'at': run['started_at']} for k in ('category', 'products')]}
    return {'workflow_run': run, 'campaign': campaign, 'pending_approval': {},
            'approval_result': {'kind': 'approve', 'approved_keys': ['category', 'products']},
            'turn_id': 'test-turn', 'turn_type': 'approval', 'reply': '승인했습니다.'}


def test_approved_products_resume(scenario):
    assert flow.after_approval(scenario) == flow.WORKFLOW_NODE


@pytest.mark.parametrize('change', ['reject', 'cancel', 'revise', 'unrelated', 'pending', 'not_confirmed', 'step13', 'other_workflow'])
def test_no_unintended_resume(scenario, change):
    run = scenario['workflow_run']
    if change in ('reject', 'cancel', 'revise'):
        scenario['approval_result']['kind'] = change
    elif change == 'unrelated':
        scenario['approval_result']['approved_keys'] = ['theme']
    elif change == 'pending':
        scenario['pending_approval'] = {'title': 'pending'}
    elif change == 'not_confirmed':
        scenario['campaign']['log'] = []
    elif change == 'step13':
        run.update(step_index=index(13), waiting_key='selling_points')
    elif change == 'other_workflow':
        run['workflow'] = 'other'
    assert flow.after_approval(scenario) == flow.END


@pytest.fixture
def services(monkeypatch):
    calls, sent = [], {}
    def module(name, **attrs):
        mod = ModuleType(name)
        mod.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, mod)
        parent, _, child = name.rpartition('.')
        if parent in sys.modules:
            monkeypatch.setattr(sys.modules[parent], child, mod, raising=False)
        return mod
    # 외부 서비스 및 결과 전달 경계만 대체하고 실제 workflow/base/campaign_selection을 실행합니다.
    module('agent_system.orchestrator.orchestrator', store_turn_result=lambda key, val: sent.update(result=val))
    module('agent_system.orchestrator.tools.context', memory_answer=lambda x: x,
           summarize_analysis=lambda *args: {})
    report = SimpleNamespace(append=lambda log, entry: log + [entry], make_entry=lambda *a, **kw: kw)
    import agent_system.tools.reporting as reporting_package
    monkeypatch.setattr(
        reporting_package, 'analysis_log', report, raising=False
    )
    import pandas as pd
    frame = pd.DataFrame({'metric': ['sample_reviews'], 'value': [10]})
    def market(saved, step):
        calls.append(11)
        return {'final_answer': '11단계 리뷰 결과', 'dataframe': frame, 'data_sources': ['musinsa']}
    def details(ids):
        calls.append(12)
        return {'available': True, 'data': {'rows': [
            {'article_id': i, 'detail_desc': 'Pile jacket with side pockets.', 'colour_group_name': 'Black'} for i in ids]}}
    def unexpected(*args):
        pytest.fail('저장 표본이 있는데 외부 시장 조회 또는 예상하지 못한 Agent를 실행했습니다.')
    module('agent_system.common_tools.external_data.category_market', build_category_market=unexpected)
    module('agent_system.tools.campaign.category_synthesis', render_market=market, market_view=unexpected)
    module('agent_system.tools.product_tools', get_product_details=details)
    monkeypatch.setattr(flow, 'get_agent', lambda name: SimpleNamespace(name=name, label=name, enabled=name != 'reporting'))
    monkeypatch.setattr(flow, '_run_agent_step', unexpected)
    return calls, sent


def test_10_to_13_one_execution(scenario, services):
    calls, sent = services
    output = flow.run_workflow_node(scenario)
    run = output['workflow_run']
    assert calls == [11, 12]
    assert run['step_index'] == index(13)
    assert (run['status'], run['waiting_key']) == ('waiting_input', 'selling_points')
    assert [h['no'] for h in run['history']] == [10, 11, 12]
    assert run['campaign_summary']['schema_version'] == 2
    assert run['campaign_summary']['ids'] == IDS
    assert run['run_id'] == scenario['workflow_run']['run_id']
    result = sent['result']
    assert result['awaiting_input'] is True
    # R29: 마지막 12단계에서 생성한 소구점 근거표가 Slack 첨부 대상으로 전달된다.
    evidence = result['dataframe']
    assert not evidence.empty
    assert {'번호', '소구점', '적용범위', 'H&M근거상품수',
            'H&M참고상품전체', '무신사연관관심사', '무신사관심사언급건수',
            '관련H&M상품ID'}.issubset(evidence.columns)
    assert evidence['H&M참고상품전체'].eq(len(IDS)).all()
    assert evidence['H&M근거상품수'].between(0, len(IDS)).all()
    # 이전 11단계의 수집 표본은 근거 데이터에 남아 있어야 한다.
    assert run['category_market']['sample_reviews'] == 10
    assert result['final_answer'].startswith('승인했습니다.')
    assert '검증된 소구점 후보 (공통 / 상품별 한정)' in result['final_answer']
    assert '주력 상품 ID를 승인하기 전에는' not in result['final_answer']
    assert '과거 참고 사례는 구매 기록순으로 표시합니다' in result['final_answer']
    assert '실제 판매 상품·가격·혜택·노출 순서는 아직 확정하지 않습니다' in result['final_answer']
    assert flow.handle_command('워크플로 계속', run, scenario['campaign'])[2] is False


@pytest.mark.parametrize('failed_step', [11, 12])
def test_failure_blocks_following_steps(monkeypatch, scenario, services, failed_step):
    calls, _ = services
    if failed_step == 11:
        def failure(*args):
            calls.append(11)
            raise ValueError('market failure')
        monkeypatch.setattr(sys.modules['agent_system.tools.campaign.category_synthesis'], 'render_market', failure)
    else:
        def failure(*args):
            calls.append(12)
            raise ValueError('product failure')
        monkeypatch.setattr(sys.modules['agent_system.tools.product_tools'], 'get_product_details', failure)
    out = flow.run_workflow_node(scenario)['workflow_run']
    assert out['status'] == 'blocked'
    assert out['step_index'] == index(failed_step)
    assert calls == ([11] if failed_step == 11 else [11, 12])
    assert not out.get('campaign_summary')


def test_12_retry_stops_at_13(scenario, services):
    calls, _ = services
    scenario['workflow_run'].update(step_index=index(13), status='waiting_input', waiting_key='selling_points', stage='s2_campaign_page')
    _, run, resume = flow.handle_command('워크플로 12단계 재실행', scenario['workflow_run'], scenario['campaign'])
    assert resume
    scenario['workflow_run'] = run
    out = flow.run_workflow_node(scenario)['workflow_run']
    assert calls == [12]
    assert (out['status'], out['step_index']) == ('waiting_input', index(13))
