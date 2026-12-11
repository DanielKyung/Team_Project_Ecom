"""V4.17B: 실제 DB/Slack 호출 없이 기간 전파와 집계 경계를 검사한다."""
import json
import sqlite3
import sys
from datetime import date, timedelta, datetime, timezone
from types import ModuleType

import pandas as pd
import pytest

from shared_analysis.product.campaign_period import build_period_plan, validate_observed_days
from agent_system.tools.campaign import period_context as pc


@pytest.fixture
def plan():
    first, last = date(2018, 9, 20), date(2020, 9, 22)
    p = build_period_plan('2026-12-10', '2027-01-09', first, last, last)
    return validate_observed_days(p, (first + timedelta(days=i) for i in range((last-first).days+1)))


@pytest.mark.parametrize('text', [
    '20~30대 온라인 고객 대상 2026-12-10 ~ 2027-01-09 기획전 준비해줘',
    '2026년 12월 10일부터 2027년 1월 9일까지',
])
def test_exact_schedule(text):
    assert pc.parse_period(text) == {'start': '2026-12-10', 'end': '2027-01-09'}


@pytest.mark.parametrize('text', ['12월 10일 정도에 한달간', '2026-12-10~2027-01-09 정도', '2026-12-10~2027-01-09 또는 2027-01-10'])
def test_ambiguous_schedule_not_guessed(text):
    assert pc.parse_period(text) is None


@pytest.mark.parametrize('text', ['2026-02-30~2026-03-01', '2027-01-09~2026-12-10'])
def test_invalid_schedule(text):
    with pytest.raises(ValueError):
        pc.parse_period(text)


@pytest.mark.parametrize('text,start,end', [
    ('3주뒤 한달', '2026-12-13', '2027-01-12'),
    ('3주 뒤부터 4주간 기획전', '2026-12-13', '2027-01-09'),
    ('3주 후에 한 달 동안 20~30대 온라인 기획전', '2026-12-13', '2027-01-12'),
    ('다음 달부터 2개월간', '2026-12-01', '2027-01-31'),
    ('내년 3월부터 한 달간', '2027-03-01', '2027-03-31'),
    ('12월 10일~1월 9일', '2026-12-10', '2027-01-09'),
    ('202611/15~12/15', '2026-11-15', '2026-12-15'),
    ('2026/11/15~12/15', '2026-11-15', '2026-12-15'),
])
def test_calculated_schedule_auto(text, start, end):
    actual = pc.interpret_schedule(text, today=date(2026,11,22))
    assert actual['dates'] == {'start':start,'end':end}
    assert actual['precision'] == 'calculated'
    assert '운영 확정 전' in actual['label']
    assert actual['reference_date'] == '2026-11-22'


@pytest.mark.parametrize('text', ['12월 중순부터 4주','2026년 12월 중순부터 4주간','12월 말부터 4주간'])
def test_month_precision_reuses_valid_months(text):
    actual = pc.interpret_schedule(text, today=date(2026,11,22))
    assert actual['precision'] == 'month'
    assert actual['dates']['start'][:7] == '2026-12'
    assert actual['dates']['end'][:7] == '2027-01'
    assert actual['label'] == '2026년 12월 ~ 2027년 1월 (운영 일자 미확정, 분석 월 기준)'


@pytest.mark.parametrize('text', [
    '12월 초부터 한 달간', '12월 10일 정도에 한달간', '4주간 기획전', '겨울에 기획전',
    '12월 중순부터', '3주 뒤부터 4주 또는 8주간', '3주 뒤 4주 5주간',
    '2026-12-10~2027-01-09 또는 2027-01-10', '2026-12-10~2027-01-09 3주 뒤 한달',
])
def test_natural_schedule_waits_only_without_unique_month_scope(text):
    assert pc.interpret_schedule(text,today=date(2026,11,22)) is None


def test_inferred_year_and_month_rollover():
    actual = pc.interpret_schedule('다음 달부터 한 달간',today=date(2026,12,31))
    assert actual['dates'] == {'start':'2027-01-01','end':'2027-01-31'}
    actual = pc.interpret_schedule('12월 31일부터 한 달간',today=date(2026,12,20))
    assert actual['dates'] == {'start':'2026-12-31','end':'2027-01-30'}


def test_month_precision_is_not_operational_confirmation(plan):
    interpretation = pc.interpret_schedule('12월 중순부터 4주',today=date(2026,11,22))
    plan['schedule_interpretation'] = interpretation
    run = {'period_plan':plan}
    label = pc.run_schedule(run)
    assert label == interpretation['label']
    assert not pc.execution_schedule_ready(plan)
    assert pc.schedule_matches(run,label)
    assert not pc.schedule_matches(run,'2026-12-10 ~ 2027-01-09')
    assert '운영 일자 미확정' in pc.period_note(plan)
    assert '2026-12-11' not in pc.period_note(plan)
    assert pc.execution_schedule_ready({'campaign_start':'2026-12-10','campaign_end':'2027-01-09'})


@pytest.fixture
def synthetic_db(monkeypatch):
    """실제 SQL 실행용 메모리 DB. 사용자 DB에는 연결하지 않는다."""
    from agent_system.common_tools.local_data import hm_products
    con = sqlite3.connect(':memory:')
    con.execute("ATTACH DATABASE ':memory:' AS hm")
    con.execute('CREATE TABLE hm.transactions(t_dat TEXT, customer_id TEXT, article_id TEXT, sales_channel_id INTEGER)')
    con.execute('CREATE TABLE hm.customers(customer_id TEXT, age INTEGER)')
    con.executemany('INSERT INTO hm.customers VALUES (?,?)', [('valid', 25), ('old', 50)])
    positions = [
        ('0000000001', 'A', 'Lightweight padded jacket', 'Jacket', 'Outdoor', 'Black', 'Ladieswear'),
        ('0000000002', 'B', 'Lightweight padded jacket', 'Jacket', 'Outdoor', 'Greenish Khaki', 'Divided'),
        ('0000000003', 'C', 'Sweater', 'Sweater', 'Knitwear', 'Black', 'Ladieswear'),
        ('0000000004', 'D', 'Lightweight padded jacket', 'Jacket', 'Outdoor', 'Black', 'Menswear'),
    ]
    articles = pd.DataFrame(positions, columns=['article_id', 'product_code', 'prod_name', 'product_type_name', 'garment_group_name', 'colour_group_name', 'index_group_name'])
    articles['detail_desc'] = articles['prod_name']
    articles['style_tags'] = [['sample']] * len(articles)
    transactions = (
        [('2018-12-10','valid','0000000001',2)] * 3 +
        [('2020-01-31','valid','0000000002',2)] * 2 +
        [('2019-11-01','valid','0000000002',2)] * 20 +
        [('2018-12-01','valid','0000000003',2)] +
        [('2018-11-01','valid','0000000003',2)] * 30 +
        [('2019-02-02','valid','0000000001',2)] * 50 +
        [('2019-12-15','old','0000000001',2)] * 10 +
        [('2019-12-15','valid','0000000002',1)] * 10 +
        [('2019-12-15','valid','0000000004',2)] * 10 +
        [('2020-12-15','valid','0000000001',2)] * 10
    )
    con.executemany('INSERT INTO hm.transactions VALUES (?,?,?,?)', transactions)
    calls = []

    class Connection:
        def execute(self, query, params):
            calls.append((query, params))
            cursor = con.execute(query, params)
            data = pd.DataFrame(cursor.fetchall(), columns=[c[0] for c in cursor.description])
            return type('Result', (), {'df': lambda self: data})()

        def close(self):
            pass

    db = ModuleType('common.db_client')
    db.get_analysis_connection = Connection
    monkeypatch.setitem(sys.modules, 'common.db_client', db)
    monkeypatch.setattr(hm_products, 'articles', lambda: articles.copy())
    monkeypatch.setattr(hm_products, 'data_as_of', lambda: date(2020, 9, 22))
    yield calls
    con.close()


def test_core_and_before_sql_are_separate(plan, synthetic_db):
    from agent_system.common_tools.local_data.category_sales import category_sales
    core = {r['category']: r for r in category_sales(period_plan=plan)['rows']}
    before = {r['category']: r for r in category_sales(period_plan=plan, scope='before')['rows']}
    assert core['아우터']['purchases'] == 5
    assert core['아우터']['product_count'] == 2
    assert before['아우터']['purchases'] == 20
    assert core['니트·스웨터']['purchases'] == 1
    assert before['니트·스웨터']['purchases'] == 30
    assert all('EXTRACT' not in query for query, _ in synthetic_db)
    assert synthetic_db[0][1][-4:] == ['2018-12-01','2019-01-31','2019-12-01','2020-01-31']
    assert synthetic_db[1][1][-4:] == ['2018-11-01','2018-11-30','2019-11-01','2019-11-30']


def test_step5_and_8_use_same_scope(plan, synthetic_db):
    from agent_system.tools.campaign.product_selection_tools import build_verified_step8
    result = pc.build_period_product_result('아우터', plan, True)
    assert result['period_comparison'] == {'core_purchases': 5, 'before_purchases': 20}
    item = result['subtype_inventory']['경량패딩']
    assert item['purchases'] == 5 and item['before_purchases'] == 20
    assert item['colors'][0]['name'] == 'Black'
    result = build_verified_step8('아우터', subtype='경량패딩', colors=['Black','Greenish Khaki'], period_plan=plan)
    rows = result['dataframe']
    assert rows['article_id'].tolist() == ['0000000001','0000000002']
    assert rows['winter_online_purchases'].tolist() == [3,2]
    assert rows['analysis_period'].tolist() == [pc.scope_text(plan)] * 2
    assert '2020-01-31' in result['final_answer']
    assert '12~2월' not in result['final_answer']
    assert synthetic_db[-1][1][-4:] == ['2018-12-01','2019-01-31','2019-12-01','2020-01-31']


def test_incomplete_before_is_unknown_not_zero(plan, synthetic_db):
    plan['seasons'][0]['before']['complete'] = False
    result = pc.build_period_product_result('아우터', plan, True)
    assert result['period_comparison']['before_purchases'] is None
    assert result['subtype_inventory']['경량패딩']['before_purchases'] is None
    assert '사전 비교 불가' in result['final_answer']
    assert len(synthetic_db) == 1


def test_category_recommendations_use_core_not_before(plan, synthetic_db, monkeypatch, tmp_path):
    from agent_system.tools.campaign import workflow_bridge as bridge
    from agent_system.common_tools.external_data import musinsa_sample, trend_files
    monkeypatch.setattr(musinsa_sample, 'load', lambda: {'products': pd.DataFrame(columns=['item_id','category','ranking']), 'reviews': pd.DataFrame(columns=['item_id','category'])})
    monkeypatch.setattr(trend_files, 'load_naver', lambda: pd.DataFrame(columns=['keyword','period','ratio','request_id']))
    monkeypatch.setattr(bridge, 'save_charts', lambda *a, **k: None)
    monkeypatch.setattr(bridge, 'save_recent_chart', lambda *a, **k: None)
    result = bridge.build_category_result('20~30대 온라인 고객', tmp_path, period_plan=plan)
    assert [r['category'] for r in result['candidates']] == ['아우터', '니트·스웨터']
    assert result['candidates'][0]['hm_purchases'] == 5
    outer = next(r for r in result['rows'] if r['category'] == '아우터')
    assert outer['hm_before_purchases'] == 20
    assert outer['hm_core_days'] == 124 and outer['hm_before_days'] == 60
    assert '네이버 검색 관심도 변화' not in result['final_answer']
    assert '5개 상품군 비교' in result['final_answer']


def test_dynamic_offline_not_silently_replaced(plan, tmp_path):
    from agent_system.tools.campaign.workflow_bridge import build_category_result
    with pytest.raises(ValueError, match='온라인 채널만'):
        build_category_result('20~30대 오프라인 고객', tmp_path, period_plan=plan)


def test_subtype_guide_preserves_core_and_reference(plan, synthetic_db):
    from agent_system.tools.campaign.subtype_selection import review_options, guide
    result = pc.build_period_product_result('아우터', plan, True)
    options = review_options('아우터', {}, result['subtype_inventory'])
    text = guide(options)
    assert '사전 20건' in text
    assert '핵심 월 온라인 구매 5건' in text
    assert '네이버 상승 근거 없음/미수집' in text
    assert '겨울' not in text


def test_approval_period_matches_candidate(plan, synthetic_db):
    from agent_system.tools.campaign.category_approval import validated_updates
    from agent_system.tools.campaign.product_selection_tools import build_verified_step8
    result = build_verified_step8('아우터', subtype='경량패딩', colors=['Black','Greenish Khaki'], period_plan=plan)
    rows = result['product_result']['search_products']['rows']
    run = {'period_plan':plan, 'review_category':'아우터','subtype_flow':True, 'selected_subtype':'경량패딩','selected_colors':['Black','Greenish Khaki'], 'verified_candidate_ids':[r['article_id'] for r in rows], 'verified_candidate_rows':rows}
    approval = validated_updates(run, '아우터')
    assert approval['schedule'] == '2026-12-10 ~ 2027-01-09'
    rows[0]['analysis_period'] = 'stale'
    with pytest.raises(ValueError, match='분석 기간'):
        validated_updates(run,'아우터')


@pytest.mark.parametrize('natural', [False, True])
def test_reports_preserve_period_and_dedup(plan, synthetic_db, monkeypatch, natural):
    from agent_system.tools.reporting import builders
    from agent_system.tools.reporting import campaign_report_tools as provisional_report
    from agent_system.tools.campaign.product_selection_tools import build_verified_step8
    from agent_system.tools.campaign.category_approval import validated_updates
    rows = build_verified_step8('아우터', subtype='경량패딩', colors=['Black','Greenish Khaki'], period_plan=plan)['product_result']['search_products']['rows']
    run = {'period_plan':plan, 'period_required':True, 'review_category':'아우터','subtype_flow':True, 'selected_subtype':'경량패딩','selected_colors':['Black','Greenish Khaki'], 'verified_candidate_ids':[r['article_id'] for r in rows], 'verified_candidate_rows':rows, 'started_at':'2026-11-22T00:00:00+00:00', 'hm_period_comparison':{'core_purchases':5,'before_purchases':20}}
    if natural:
        plan['schedule_interpretation'] = pc.interpret_schedule('12월 중순부터 4주',today=date(2026,11,22))
        plan['campaign_start'] = plan['schedule_interpretation']['dates']['start']
        plan['campaign_end'] = plan['schedule_interpretation']['dates']['end']
    values = {**validated_updates(run,'아우터'), 'page':json.dumps({'headline':'경량패딩 컬렉션'}), 'selling_points':json.dumps({'theme':'테스트','points':['색상별 스타일링 선택','상품별 디자인 상세 비교']})}
    campaign = {'values':values, 'log':[{'key':key,'at':'2026-11-22T00:01:00+00:00'} for key in ('products','schedule','page')]}
    draft = provisional_report.build_draft(run,campaign)
    assert '2018-12-01~2019-01-31' in draft and '사전 20건' in draft
    assert '겨울(12~2월)' not in draft
    run['report_draft'] = {'text':draft}
    run['report_draft']['text'] = provisional_report.revise_draft(run,campaign,'보고서 구매 기록 합계를 추가해줘')
    monkeypatch.setattr(builders,'_confirmed_product_images',lambda _, *, reference_only=False: None)
    doc = builders.build_campaign_report(
        campaign, run, [],
        now=datetime(2026, 11, 22, 0, 0, tzinfo=timezone.utc)
    )
    text = str(doc)
    if natural:
        assert '운영 일자 미확정' in text and '2026-12-11' not in text
    else:
        assert '2026-12-10 ~ 2027-01-09' in text
    assert '2018-12-01~2019-01-31' in text and '사전 20건' in text
    assert text.count('구매 기록 합계: 5건') == 1
    assert '겨울(12~2월)' not in text
    campaign['values']['schedule'] = '2027-02-01 ~ 2027-02-28'
    with pytest.raises(ValueError, match='일정'):
        builders.build_campaign_report(campaign,run,[])


def test_legacy_label_preserved():
    assert pc.purchase_label(None) == '과거 겨울 온라인 구매'
    assert pc.run_schedule({}, '미확정') == '미확정'
    pc.validate_report_context({}, {})


@pytest.mark.parametrize('input_kind', ['missing','relative','month'])
def test_workflow_waits_then_resumes_with_period(plan, monkeypatch, tmp_path, input_kind):
    pytest.importorskip('langchain_core.messages')
    pytest.importorskip('langgraph.graph')
    from agent_system.orchestrator.tools import workflow
    from agent_system.tools.campaign import workflow_bridge
    from agent_system.common_tools.local_data import campaign_period
    from agent_system.orchestrator import tools
    import agent_system.orchestrator as package
    from types import SimpleNamespace
    captured = {}
    # graph/LLM 의존성을 분리하고 실제 워크플로 함수의 상태 변경만 검증한다.
    fake_orchestrator = ModuleType('agent_system.orchestrator.orchestrator')
    fake_orchestrator.store_turn_result = lambda turn_id, value: captured.update(result=value)
    monkeypatch.setitem(sys.modules, fake_orchestrator.__name__, fake_orchestrator)
    monkeypatch.setattr(package, 'orchestrator', fake_orchestrator, raising=False)
    monkeypatch.setattr(tools,'context',SimpleNamespace(memory_answer=lambda text:text, summarize_analysis=lambda *a:{}), raising=False)
    monkeypatch.chdir(tmp_path)
    calls = []
    monkeypatch.setattr(campaign_period,'load_period_plan',lambda **kw: calls.append(kw) or plan)
    def fake_bridge(request, output, **kw):
        captured['plan'] = kw.get('period_plan')
        return {'final_answer':'test category', 'rows':[{'category':'아우터','hm_purchases':5,'hm_before_purchases':20}]}
    monkeypatch.setattr(workflow_bridge,'build_category_result',fake_bridge)
    original_interpret = pc.interpret_schedule
    monkeypatch.setattr(pc,'interpret_schedule',lambda text: original_interpret(text,today=date(2026,11,22)))
    inputs = {'missing':'','relative':'3주 뒤부터 4주간 ', 'month':'12월 중순부터 4주간 '}
    run, error = workflow.start_run('trend_planning',inputs[input_kind]+'20~30대 온라인 고객 기획전 준비해줘',{},None)
    assert not error and run['period_required']
    if input_kind == 'missing':
        waited = workflow.run_workflow_node({'workflow_run':run, 'campaign':{}, 'turn_id':'test'})['workflow_run']
        assert waited['waiting_key'] == 'campaign_period' and waited['step_index'] == 0 and not calls
        assert workflow.handle_command('워크플로 계속', waited, {})[2] is False
        text, revised, resume = workflow.handle_command('기획전 기간: 2026-12-10 ~ 2027-01-09',waited,{})
        assert not text and resume
    else:
        revised = run
        assert revised['campaign_dates'] and revised['schedule_interpretation']['precision'] != 'exact'
        plan['campaign_start'] = revised['campaign_dates']['start']
        plan['campaign_end'] = revised['campaign_dates']['end']
    result = workflow.run_workflow_node({'workflow_run':revised,'campaign':{},'turn_id':'test'})['workflow_run']
    assert result['period_plan']['seasons'] == plan['seasons'] and captured['plan'] == result['period_plan']
    assert result['waiting_key'] == 'category' and result['step_index'] == 2
    assert calls == [{**revised['campaign_dates'],'buffer_months':1,'after_months':0}]
    if input_kind != 'missing':
        assert not pc.execution_schedule_ready(result['period_plan'])
    text, _, resumed = workflow.handle_command('기획전 기간 변경해줘', result,{})
    assert not resumed and '새 분석' in text
