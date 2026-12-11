"""기능 영역 평가 도구 자체 검증 (API·DB 호출 없음)."""

# 평가 모듈의 기존 import 이름 및 직접 실행 호환성 유지
import sys as _layout_sys
from pathlib import Path as _LayoutPath
_layout_root = _LayoutPath(__file__).resolve().parents[2]
for _layout_path in (_layout_root, _layout_root / "evaluation_metrics"):
    if str(_layout_path) not in _layout_sys.path:
        _layout_sys.path.insert(0, str(_layout_path))

import sys
import types
from pathlib import Path

import pandas as pd
import pytest

import cart_eval as ce  # noqa: E402
import eval_areas as ea  # noqa: E402
import eval_core as ec  # noqa: E402


def test_make_row_states():
    assert ea.make_row('a', 'x', 't', {'a': True, 'b': True})['case_pass'] is True
    r = ea.make_row('a', 'x', 't', {'a': True, 'b': None})
    assert r['case_pass'] is None and r['failure_stage'] == ''
    r = ea.make_row('a', 'x', 't', {'a': None, 'b': False})
    assert r['case_pass'] is False and r['failure_stage'] == 'b'


def test_run_case_error():
    r = ea.run_case('a', 'x', 't', lambda: 1 / 0)
    assert r['case_pass'] is False and r['failure_stage'] == 'execution' and r['error_type'] == 'ZeroDivisionError'


def test_compare_scalar_and_text():
    df = pd.DataFrame({'구분': ['전체'], '구매건수': [31788324]})
    assert ea.compare_answer({'mode': 'scalar', 'values': [31788324.0]}, df)[0]
    assert not ea.compare_answer({'mode': 'scalar', 'values': [31000000.0]}, df)[0]
    assert ea.compare_answer({'mode': 'scalar', 'values': [36.39]}, None, '평균 나이는 36.39세입니다')[0]
    assert ea.compare_answer({'mode': 'scalar', 'values': [1371980.0, 1362281.0]}, None, '고객 수는 1,362,281명')[0]


def test_compare_set_topn():
    df = pd.DataFrame({'channel': [2, 1], 'n': [22379862, 9408462]})
    assert ea.compare_answer({'mode': 'set', 'values': [9408462.0, 22379862.0]}, df)[0]
    t = pd.DataFrame({'product_type_name': ['Trousers', 'Dress', 'Sweater'], 'cnt': [100, 80, 60]})
    assert ea.compare_answer({'mode': 'topn', 'rows': [('Trousers', 100), ('Dress', 80)]}, t)[0]
    assert not ea.compare_answer({'mode': 'topn', 'rows': [('Dress', 80), ('Trousers', 100)]}, t)[0]   # 순서 틀림
    assert not ea.compare_answer({'mode': 'topn', 'rows': [('Trousers', 101)]}, t)[0]


def base_copy():
    c = [{'number': i, 'headline': f'제목{i}', 'subcopies': [f'본문{i}a', f'본문{i}b']} for i in (1, 2, 3)]
    return {'candidates': c}


def test_judge_copy():
    import re
    banned = re.compile('최저가')
    b = base_copy()
    o = base_copy(); o['candidates'][1]['headline'] = '겨울의 새로운 시작'
    c, changed = ea.judge_copy(b, o, {'change': [2], 'exact_title': {2: '겨울의 새로운 시작'}, 'keep_body': [2]}, banned)
    assert all(c.values()) and changed == {2}
    o2 = base_copy(); o2['candidates'][0]['headline'] = 'x 최저가'; o2['candidates'][1]['headline'] = 'y'
    c, _ = ea.judge_copy(b, o2, {'change': [2]}, banned)
    assert c['others_unchanged'] is False and c['no_banned_claims'] is False


def test_area_stats():
    rows = [ea.make_row('a', 'x', 't', {'k': True}), ea.make_row('a', 'x', 't', {'k': False}, rep=2),
            ea.make_row('a', 'y', 't', {'k': None})]
    s = ea.area_stats(rows)
    assert s['case_pass']['passed'] == 1 and s['case_pass']['eligible'] == 2 and s['unjudged'] == 1
    assert s['flaky_ids'] == ['x'] and s['failed_ids'] == ['x'] and s['checks']['k']['unjudged'] == 1


def test_case_definitions():
    assert len({c[0] for c in ea.ANALYSIS_CASES}) == len(ea.ANALYSIS_CASES) >= 10
    assert len({c[0] for c in ea.COPY_CASES}) == len(ea.COPY_CASES) >= 8
    assert len({c[0] for c in ea.PAGE_CASES}) == len(ea.PAGE_CASES)
    for _, _, sql in [(c[0], c[2], c[3]) for c in ea.ANALYSIS_CASES]:
        assert sql.strip().upper().startswith('SELECT') and ';' not in sql
    assert sum(ea.DEMO_TARGET[k] for k in ('core', 'cross_sell', 'reactivation', 'excluded', 'unknown_taste')) == ea.DEMO_TARGET['after_age']


def test_pdf_image_count(tmp_path):
    p = tmp_path / 'x.pdf'
    p.write_bytes(b'%PDF-1.4 << /Type /XObject /Subtype /Image >> << /Subtype/Image >>')
    assert ea.pdf_image_count(p) == 2


def test_no_smtp_blocks():
    import smtplib
    with ea.no_smtp() as calls:
        with pytest.raises(AssertionError):
            smtplib.SMTP('localhost', 25)
    assert calls and smtplib.SMTP.__name__ == 'SMTP'


def test_report_with_areas(tmp_path, monkeypatch):
    monkeypatch.setattr(ec, 'RESULTS', tmp_path)
    ce.save_area('mail', [ea.make_row('mail', 'M01', '고객 발송 차단', {'blocked': True})], {})
    ce.save_area('copy', [ea.make_row('copy', 'E02', '1안, 2안 유지', {'request_processed': False}, {'message': '이해하지 못했습니다'})], {}, {'repeat': 3})
    ce.cmd_report(types.SimpleNamespace(llm=None, slack=None, regression=None))
    rep = next(x for x in tmp_path.iterdir() if x.name.startswith('report_'))
    text = (rep / 'report.md').read_text(encoding='utf-8')
    assert '사내 메일 안전장치' in text and '1/1 (100.0%' in text and 'E02' in text and '미실행' in text
    assert (rep / 'table_areas.csv').exists()
