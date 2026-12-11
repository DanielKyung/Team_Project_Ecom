"""실제 분석 함수를 모의 연결하는 읽기 전용 통합 진단기 안전성 검사."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import json

MODULE = Path(__file__).resolve().parents[2] / 'tests' / 'integration' / 'run_all.py'
spec = spec_from_file_location('cart_readonly_integration', MODULE)
runner = module_from_spec(spec)
spec.loader.exec_module(runner)


def test_colors_are_unique_and_required():
    assert runner._parse_colors('Black, Greenish Khaki,Black') == ['Black', 'Greenish Khaki']
    try:
        runner._parse_colors(',,')
    except ValueError as exc:
        assert '색상' in str(exc)
    else:
        raise AssertionError('빈 색상이 허용되었습니다.')


def test_report_and_send_never_claimed_on_failure(tmp_path, monkeypatch):
    from argparse import Namespace
    monkeypatch.setattr(runner, '_market', lambda *args: (_ for _ in ()).throw(ValueError('자료 없음')))
    args = Namespace(category='아우터', subtype='경량패딩', colors='Black', start='2026-12-13',
                     end='2027-01-12', output=str(tmp_path), traceback=False)
    assert runner.execute(args) == 1
    outputs = list(tmp_path.glob('integration_*/integration_summary.json'))
    assert len(outputs) == 1
    result = json.loads(outputs[0].read_text(encoding='utf-8'))
    assert result['real_approval'] is False
    assert result['report_export'] == 'not_run_requires_approval'
    assert result['message_send'] == 'not_run'
    assert result['error']['type'] == 'ValueError'


def test_simulated_selection_is_never_real_approval(monkeypatch):
    def fake_summary(run, campaign, details):
        return {'campaign_summary': {'ids': ['0775825001'], 'candidate_count': 1,
                 'candidates': [{'label': '색상별 스타일링 선택', 'scope': 'common',
                                 'matched': {'0775825001': 'Black'}}],
                 'cross_evidence': []}}
    def fake_generate(summary, campaign):
        return {'ids': ['0775825001'], 'candidates': [
            {'subcopies': ['A', 'B']} for _ in range(3)], 'keywords': ['A','B','C','D','E']}
    def fake_validate(package, summary, campaign):
        return package
    import sys
    import types
    first = types.ModuleType('agent_system.tools.content.selling_point_tools')
    first.build_summary = fake_summary
    second = types.ModuleType('agent_system.tools.content.copy_tools')
    second.generate_candidates = fake_generate
    second.validate_candidates = fake_validate
    monkeypatch.setitem(sys.modules, first.__name__, first)
    monkeypatch.setitem(sys.modules, second.__name__, second)
    products = [{'article_id':'0775825001','detail_desc':'Pockets','winter_online_purchases':1}]
    summary, package, choice = runner._selling_and_copy('아우터', '경량패딩', ['Black'], {},
             products, {'category':'아우터'})
    assert choice['status'] == 'simulation_only_not_approved'
    assert len(package['candidates']) == 3
