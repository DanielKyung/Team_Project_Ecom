"""평가 도구 자체 검증 (API·Slack·DB 호출 없음)."""

# 평가 모듈의 기존 import 이름 및 직접 실행 호환성 유지
import sys as _layout_sys
from pathlib import Path as _LayoutPath
_layout_root = _LayoutPath(__file__).resolve().parents[2]
for _layout_path in (_layout_root, _layout_root / "evaluation_metrics"):
    if str(_layout_path) not in _layout_sys.path:
        _layout_sys.path.insert(0, str(_layout_path))

import sys
import types
from collections import Counter
from pathlib import Path

import pytest

import cart_eval as ce  # noqa: E402
import eval_core as ec  # noqa: E402

KEYS = {'category', 'products', 'target', 'schedule', 'theme', 'note'}
ROUTES = {'general_analysis', 'market_analysis', 'product_analysis', 'targeting'}


# ---------------------------------------------------------------- 데이터셋
def test_llm_cases():
    cases = ec.read_json(ec.BASE / 'cases' / 'llm_cases.json')
    ids = [c['id'] for c in cases]
    assert len(ids) == len(set(ids)) and len(cases) >= 50
    assert set(Counter(c['intent'] for c in cases)) == set(ec.LABELS)
    for c in cases:
        assert c['group'] in {'independent', 'context'} and c['category'] and c['axis']
        assert '(' not in c['request'], '채점용 설명을 입력에 넣지 않음'
        if c['intent'] == 'decision':
            assert 'updates_contains' in c or 'updates_any_contains' in c
            assert set(c.get('updates_contains', {})) <= KEYS
        if c['intent'] == 'workflow':
            assert c.get('workflow')
        assert set(c.get('expected_route', [])) <= ROUTES
        if 'must_include' in c or 'must_exclude' in c:
            assert c['intent'] == 'analysis'


@pytest.mark.parametrize('name', ['slack_main', 'slack_additional'])
def test_slack_cases(name):
    rows = ec.read_csv(ec.BASE / 'cases' / f'{name}.csv')
    assert len({r['id'] for r in rows}) == len(rows)
    for r in rows:
        assert r['required'] in {'Y', 'N'}
        assert r['report_metric'] in ec.REPORT_METRICS or r['report_metric'].startswith('보조:')


# ---------------------------------------------------------------- 채점
L = {'intent': 'analysis', 'must_include': [['매장', '오프라인'], '니트', '2019'], 'must_exclude': ['막대'], 'expected_route': ['general_analysis']}


def score(case, out, updates=None, sa='', ad='', fq='', route=''):
    return ec.score_case(case, out, updates or {}, sa, ad, fq, route)


def test_synonym_alternatives():
    eff, checks, stage = score(L, {'intent': 'analysis'}, sa='x', ad='x', fq='H&M 2019년 니트 오프라인 구매', route='general_analysis')
    assert checks == {'intent': True, 'conditions': True, 'route': True} and stage == ''


def test_stage_drop_rule():
    q = 'H&M 2019년 니트 매장 구매'
    assert score(L, {'intent': 'analysis'}, sa=q, ad='H&M 매장 쪽은?', fq='H&M 매장 쪽은?', route='general_analysis')[2] == 'drop_rule'


def test_stage_rewrite_and_chart():
    assert score(L, {'intent': 'analysis'}, sa='매장 쪽은?', ad='매장 쪽은?', fq='매장 쪽은?')[2] == 'rewrite'
    q = 'H&M 2019년 니트 매장 구매'
    assert score(L, {'intent': 'analysis'}, sa=q, ad=q, fq=q + ' 막대그래프로')[2] == 'chart_rule'


def test_stage_intent_first():
    eff, checks, stage = score(L, {'intent': 'chitchat', 'reply': '무엇을 볼까요?'})
    assert eff == 'chitchat' and stage == 'intent' and checks['conditions'] is False


def test_route_stage():
    q = 'H&M 2019년 니트 매장 구매'
    assert score(L, {'intent': 'analysis'}, sa=q, ad=q, fq=q, route='market_analysis')[2] == 'route'


@pytest.mark.parametrize('raw,reply,updates,expected', [
    ('decision', '', {}, 'analysis'), ('decision', '네', {}, 'chitchat'), ('decision', '', {'category': '니트'}, 'decision'),
    ('chitchat', '', {}, 'analysis'), ('chitchat', '안녕', {}, 'chitchat'), ('workflow', '', {}, 'workflow')])
def test_effective(raw, reply, updates, expected):
    assert ec.effective_intent(raw, reply, updates) == expected


def test_decision_and_reply():
    d = {'intent': 'decision', 'updates_contains': {'category': ['아우터', 'outer'], 'target': ['20']}}
    assert score(d, {'intent': 'decision'}, {'category': 'Outer', 'target': '20대'})[1] == {'intent': True, 'updates': True}
    assert score(d, {'intent': 'decision'}, {'category': '아우터'})[2] == 'updates'
    ref = {'intent': 'decision', 'updates_any_contains': ['가디건']}
    assert score(ref, {'intent': 'decision'}, {'products': '가디건'})[1]['updates']
    ch = {'intent': 'chitchat', 'reply_contains': [['샐러드']]}
    assert score(ch, {'intent': 'chitchat', 'reply': '가벼운 메뉴'})[2] == 'reply'


def test_empty_checks():
    assert ec.empty_checks(L) == {'intent': False, 'conditions': False, 'route': False}


@pytest.mark.parametrize('k,n,lo,hi', [(60, 60, 0.9404, 1.0), (0, 10, 0.0, 0.3085), (5, 10, 0.1871, 0.8129)])
def test_ci(k, n, lo, hi):
    ci = ec.clopper_pearson(k, n)
    assert ci[0] == pytest.approx(lo, abs=2e-4) and ci[1] == pytest.approx(hi, abs=2e-4)


def llm_row(rep, i, ok, stage='', eff='analysis', route='general_analysis', cat='c'):
    return {'rep': rep, 'id': i, 'group': 'context', 'axis': '후속 질문 조건 유지', 'category': cat, 'request': 'q', 'expected_intent': 'analysis',
            'raw_intent': eff, 'effective_intent': eff, 'is_followup': True, 'route': route, 'case_pass': ok,
            'failure_stage': stage, 'checks': {'intent': eff == 'analysis', 'conditions': ok}, 'updates': {},
            'standalone_question': 'sa', 'after_drop': 'ad', 'final_question': 'fq', 'reply': '', 'error_type': '', 'seconds': 1.0}


def test_llm_stats():
    rows = [llm_row(1, 'A', True), llm_row(2, 'A', False, 'drop_rule'), llm_row(1, 'B', False, 'drop_rule'), llm_row(2, 'B', False, 'drop_rule')]
    s = ec.llm_stats(rows)
    assert s['case_pass']['passed'] == 1 and s['failure_stages'] == {'drop_rule': 3}
    assert s['consistency']['flaky_ids'] == ['A'] and s['always_fail_ids'] == ['B']


# ---------------------------------------------------------------- Slack 집계
def obs(i, status, required='Y', report='대화 조건 유지율', seconds=''):
    return {'id': i, 'metric': 'm', 'report_metric': report, 'time_kind': '일반 응답', 'required': required, 'status': status,
            'actual': 'a', 'evidence': 'e', 'error_type': 'x', 'seconds': seconds}


@pytest.mark.parametrize('statuses,text', [(['NOT_RUN'], '미측정'), (['UNJUDGED'], '판정 불가 1건'),
                                           (['PASS', 'FAIL', 'UNJUDGED'], '1/2 (50.0%), 판정 불가 1건')])
def test_obs_label(statuses, text):
    assert ec.obs_summary([obs(str(i), s) for i, s in enumerate(statuses)], 'report_metric')[0]['report_value'] == text


@pytest.mark.parametrize('statuses,value', [(['PASS'], '1/1회, 단일 시연'), (['PASS', 'FAIL', 'UNJUDGED'], '1/2회 (50.0%), 판정 불가 1회'), (['NOT_RUN'], '미측정')])
def test_e2e_value(statuses, value):
    assert ec.e2e_value(statuses) == value


def test_e2e_status():
    assert ec.e2e_status([obs('1', 'PASS'), obs('2', 'FAIL', required='N')]) == 'PASS'
    assert ec.e2e_status([obs('1', 'PASS'), obs('2', 'NOT_RUN')]) == 'UNJUDGED'


def test_pdf_total_and_ts():
    rows = [{**obs('S10', 'PASS', seconds='2.1'), 'time_kind': 'Word 생성'}, {**obs('S11A', 'PASS', seconds='18.5'), 'time_kind': 'PDF 변환'}]
    assert ec.timing_rows(rows)[-1]['seconds'] == 20.6
    assert ec.slack_ts('https://x.slack.com/archives/C1/p1764051234123456?thread_ts=1.2') == pytest.approx(1764051234.123456)
    with pytest.raises(ValueError):
        ec.slack_ts('13:19')


# ---------------------------------------------------------------- 보고서 생성 (가짜 회차)
def test_report_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setattr(ec, 'RESULTS', tmp_path)
    # 가짜 LLM 회차
    p = tmp_path / 'llm_20260101_000000_aaaa'; (p / 'evidence').mkdir(parents=True)
    rows = [llm_row(1, 'C02', False, 'drop_rule'), llm_row(1, 'C03', True)]
    ec.write_json(p / 'results.json', rows); ec.write_json(p / 'metrics.json', ec.llm_stats(rows))
    ec.write_json(p / 'metadata.json', {'planned_cases': 2, 'repeat': 1, 'model_config': {'model': 'm'}, 'fixed_context_time': 't'})
    # 가짜 Slack 회차
    ce.cmd_slack_init(types.SimpleNamespace(suite='main'))
    run = next(x for x in tmp_path.iterdir() if x.name.startswith('slack_main'))
    srows = ec.read_csv(run / 'observations.csv')
    for r in srows:
        r.update(status='PASS', actual='a', evidence='e')
    ec.write_csv(run / 'observations.csv', srows, list(srows[0]))
    # 이전(v3) 형식 회차
    old = tmp_path / '20261125_180202_00e5af'; old.mkdir()
    ec.write_json(old / 'metadata.json', {'suite': 'context_report_v3'})
    ec.write_json(old / 'metrics.json', {'case_pass': {'passed': 52, 'eligible': 60}, 'checks': {'conditions': {'passed': 34, 'eligible': 42}}})
    ce.cmd_report(types.SimpleNamespace(llm=None, slack=None, regression=None))
    rep = next(x for x in tmp_path.iterdir() if x.name.startswith('report_'))
    text = (rep / 'report.md').read_text(encoding='utf-8')
    assert '1/1회, 단일 시연' in text and '조건 되돌림 규칙' in text and 'case 52/60, 조건 34/42' in text
    assert (rep / 'table_6-1.csv').exists() and (rep / 'table_6-3_failures.csv').exists()
