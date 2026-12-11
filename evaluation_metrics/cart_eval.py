"""CART_SIGNAL 통합 평가 CLI (RAG 제외). 운영 코드·DB·대화 상태를 변경하지 않는다.

  llm                 LLM 대화 경로 평가 (의도 → 보정 → 조건 되돌림 규칙 → 그래프 형태 규칙 → 에이전트 라우팅)
  slack init|summary|aggregate|elapsed|compare   Slack 실제 시나리오 수동 평가 기록·집계
  analysis            일반 분석 에이전트 답 vs 정답 SQL (유료 API)
  copy                대표 문구 수정: 지정한 안만 바뀌는가 (유료 API)
  tools|target|pdf|mail|page   도구 근거·고객 선정 규칙·Word→PDF 보존·메일 안전장치·페이지 수정 규칙 (API 없음)
  offline             tools·target·pdf·mail·page 한 번에 실행
  regression          기존 비DB 회귀 테스트
  report              보고서용 표·그림·요약 생성 (results/report_<시각>/)

모든 명령은 프로젝트 루트(SeSAC_Ecom_local)에서 실행한다. 자세한 절차는 README.md.
"""
import argparse
import hashlib
import json
import os
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import eval_core as ec

NOW = datetime(2026, 11, 25, 3, tzinfo=timezone.utc)   # KST 12:00 고정 (날짜 질문·운영기간 계산 재현용)


def new_run(prefix):
    name = f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4]}"
    p = ec.RESULTS / name
    (p / 'evidence').mkdir(parents=True)
    return name, p


def git_meta():
    status = ec.git('status', '--porcelain', '--untracked-files=no')
    return {'commit': ec.git('rev-parse', 'HEAD') or 'unavailable', 'dirty': None if status is None else bool(status)}


# ================================================================ LLM 경로 평가
def cmd_llm(args):
    dataset = ec.BASE / 'cases' / 'llm_cases.json'
    cases = ec.read_json(dataset)
    if args.ids:
        cases = [c for c in cases if c['id'] in set(args.ids)]
    analysis_n = sum(c['intent'] == 'analysis' for c in cases)
    if not args.allow_api:
        print(f'검토 모드(API 호출 없음): {len(cases)}문항 × {args.repeat}회. 예상 LLM 호출 약 {(len(cases) + analysis_n) * args.repeat}회')
        print('의도별', dict(Counter(c['intent'] for c in cases)), '/ 그룹별', dict(Counter(c['group'] for c in cases)))
        return 0
    if os.getenv('LANGSMITH_TRACING') or os.getenv('LANGCHAIN_TRACING_V2'):
        print('[주의] LangSmith 추적이 켜져 있어 평가 질문·응답이 LangSmith로 전송됩니다.', flush=True)
    sys.path.insert(0, str(ec.ROOT))
    from agent_system.orchestrator import settings
    from agent_system.orchestrator.tools import context, intent, routing
    from agent_system.orchestrator.tools.conversation_state import normalize_updates
    from env.model_settings import get_request_config
    from langchain_core.messages import AIMessage, HumanMessage
    if not settings.ENABLE_WORKFLOWS:
        raise SystemExit('워크플로 비활성 상태: 평가 중단')
    config = get_request_config()
    agent = intent.get_intent_agent(config)

    name, dest = new_run('llm')
    (dest / 'cases_snapshot.json').write_bytes(dataset.read_bytes())
    ec.write_json(dest / 'metadata.json', {
        'evaluation_id': name, 'kind': 'llm', 'planned_cases': len(cases), 'repeat': args.repeat, **git_meta(),
        'model_config': config.public(), 'fixed_context_time': NOW.isoformat(),
        'dataset_sha256': hashlib.sha256(dataset.read_bytes()).hexdigest(),
        'prompt_sha256': hashlib.sha256(intent.build_intent_prompt().encode()).hexdigest(),
        'rag': 'excluded',
        'scope': 'orchestrator 대화 판단 경로 재현(의도 LLM, 보정, drop_inherited_conditions, keep_previous_chart_type, '
                 'route_request). Slack 규칙 선처리·에이전트 실행·실제 상태 변경 제외'})
    print('회차 ID:', name, flush=True)

    rows = []
    for rep in range(1, args.repeat + 1):
        for case in cases:
            t = time.perf_counter()
            out, updates, error = {}, {}, ''
            standalone = after_drop = final_q = route = ''
            eff, checks, stage = 'ERROR', ec.empty_checks(case), 'execution'
            try:
                history = [(HumanMessage if role == 'user' else AIMessage)(content=text) for role, text in case.get('history', [])]
                last = case.get('last_analysis') or {}
                prompt = context.manage_context(case['request'], history, case.get('last_analysis'), case.get('campaign'), None, now=NOW)
                decision = agent.invoke({'messages': [HumanMessage(content=prompt)]}, config={'recursion_limit': 10}).get('structured_response')
                if decision is None:
                    raise ValueError('missing_structured_output')
                out = decision.model_dump()
                updates = normalize_updates(out.get('updates') or [])
                is_followup = bool(out.get('is_followup'))
                if ec.effective_intent(out.get('intent'), (out.get('reply') or '').strip(), updates) == 'analysis':
                    standalone = (out.get('standalone_question') or '').strip() or case['request']
                    after_drop, _ = context.drop_inherited_conditions(case['request'], standalone, is_followup, case.get('campaign'))
                    final_q = context.keep_previous_chart_type(after_drop, case['request'], last, is_followup)
                    route = routing.route_request(final_q, is_followup=is_followup, last_route=last.get('route', ''),
                                                  llm_config=config).route
                eff, checks, stage = ec.score_case(case, out, updates, standalone, after_drop, final_q, route)
            except Exception as exc:
                error = 'execution:' + type(exc).__name__   # 메시지에 키가 있을 수 있어 종류만 저장
            row = {'rep': rep, 'id': case['id'], 'group': case['group'], 'axis': case['axis'], 'category': case['category'],
                   'request': case['request'], 'expected_intent': case['intent'], 'raw_intent': out.get('intent', 'ERROR'),
                   'effective_intent': eff, 'is_followup': out.get('is_followup'), 'route': route,
                   'case_pass': not error and all(checks.values()), 'failure_stage': stage if not error else 'execution',
                   'checks': checks, 'updates': updates, 'standalone_question': standalone, 'after_drop': after_drop,
                   'final_question': final_q, 'reply': (out.get('reply') or '')[:200], 'error_type': error,
                   'seconds': round(time.perf_counter() - t, 3)}
            rows.append(row)
            ec.write_json(dest / 'evidence' / f"{case['id']}_r{rep}.json", {'case': case, 'output': out, 'result': row})
            ec.write_json(dest / 'results.json', rows)
            ec.write_json(dest / 'metrics.json', ec.llm_stats(rows) | {'complete': len(rows) == len(cases) * args.repeat})
            ec.write_csv(dest / 'observations.csv', [{**r, 'checks': json.dumps(r['checks'], ensure_ascii=False),
                                                      'updates': json.dumps(r['updates'], ensure_ascii=False)} for r in rows], list(row))
            print(f"r{rep} {case['id']} {'PASS' if row['case_pass'] else 'FAIL ' + row['failure_stage']} eff={eff} route={route}", flush=True)
    print(dest / 'metrics.json')
    return 0


# ================================================================ Slack 수동 평가
def cmd_slack_init(args):
    cases = ec.read_csv(ec.BASE / 'cases' / f'slack_{args.suite}.csv')
    name, p = new_run(f'slack_{args.suite}')
    rows = [{**r, 'status': 'NOT_RUN', 'actual': '', 'evidence': '', 'seconds': '', 'error_type': ''} for r in cases]
    ec.write_csv(p / 'observations.csv', rows, list(rows[0]))
    ec.write_json(p / 'metadata.json', {'evaluation_id': name, 'kind': 'slack', 'suite': args.suite, **git_meta(),
                                        'created_at': datetime.now(timezone.utc).isoformat(), 'rag': 'excluded',
                                        'campaign_run_id': None, 'execution_date_kst': None, 'data_snapshot': None, 'model_config': None,
                                        'note': '실제 Run ID·실행일·DB 스냅샷·모델명은 수동 기록. API 키 기록 금지.'})
    print(name); print(p / 'observations.csv')
    return 0


def slack_outputs(dest, title, rows_by_run, suite):
    all_rows = [r for rows in rows_by_run.values() for r in rows]
    metrics = ec.obs_summary(all_rows, 'metric'); report = ec.report_table(all_rows)
    timings = [t for run, rows in rows_by_run.items() for t in ec.timing_rows(rows, run)]
    tsum = ec.timing_summary(timings)
    ec.write_csv(dest / 'metrics.csv', metrics, list(metrics[0]))
    ec.write_csv(dest / 'report_metrics.csv', report, ['report_metric', 'planned', 'executed', 'passed', 'failed', 'unjudged', 'not_run', 'report_value'])
    ec.write_csv(dest / 'timings.csv', timings, ['run', 'id', 'time_kind', 'seconds', 'status'])
    ec.write_csv(dest / 'timing_summary.csv', tsum, ['time_kind', 'n', 'median', 'min', 'max'])
    e2e = {run: ec.e2e_status(rows) for run, rows in rows_by_run.items()} if suite == 'main' else {}
    if e2e:
        ec.write_csv(dest / 'e2e.csv', [{'run': k, 'e2e': v} for k, v in e2e.items()], ['run', 'e2e'])
    text = [f'# Slack 평가 — {title}', '', f'suite={suite}, 회차 {len(rows_by_run)}개', '']
    if e2e:
        text += [f'**전체 시나리오 완료율: {ec.e2e_value(list(e2e.values()))}** (단위: 실행 회차, 필수 행 모두 PASS)', '']
    text += ['| 지표 | 측정값 | 미실행 |', '|---|---|---:|'] + [f"| {d['report_metric']} | {d['report_value']} | {d.get('not_run', '')} |" for d in report]
    text += ['', '| 처리 시간 종류 | 관찰 수 | 중앙값(초) | 최소 | 최대 |', '|---|---:|---:|---:|---:|']
    text += [f"| {t['time_kind']} | {t['n']} | {t['median']} | {t['min']} | {t['max']} |" for t in tsum] or ['| (기록 없음) | 0 | 미측정 | | |']
    (dest / 'summary.md').write_text('\n'.join(text) + '\n', encoding=ec.ENC)
    print(dest / 'summary.md')


def cmd_slack_summary(args):
    p = ec.run_folder(args.run); meta = ec.read_json(p / 'metadata.json')
    slack_outputs(p, args.run, {args.run: ec.read_csv(p / 'observations.csv')}, meta['suite'])
    return 0


def cmd_slack_aggregate(args):
    runs = list(dict.fromkeys(args.runs)); rows_by_run, suites, sets = {}, set(), set()
    for run in runs:
        p = ec.run_folder(run); suites.add(ec.read_json(p / 'metadata.json')['suite'])
        rows = ec.read_csv(p / 'observations.csv'); sets.add(tuple(r['id'] for r in rows)); rows_by_run[run] = rows
    if len(suites) != 1 or len(sets) != 1:
        raise ValueError('같은 suite·같은 문항 세트의 회차만 합산할 수 있음')
    name, dest = new_run('slack_aggregate')
    suite = suites.pop()
    ec.write_json(dest / 'metadata.json', {'kind': 'slack_aggregate', 'suite': suite, 'aggregate_of': runs})
    slack_outputs(dest, name, rows_by_run, suite)
    return 0


def cmd_slack_elapsed(args):
    s, e = ec.slack_ts(args.start), ec.slack_ts(args.end)
    if e < s:
        raise ValueError('종료 시각이 시작보다 빠름')
    print(f'{e - s:.3f}')
    return 0


def cmd_slack_compare(args):
    p = ec.run_folder(args.run)
    h = lambda f: hashlib.sha256(Path(f).read_bytes()).hexdigest()
    x, y = h(args.expected), h(args.received)
    result = {'expected_name': Path(args.expected).name, 'received_name': Path(args.received).name,
              'expected_sha256': x, 'received_sha256': y, 'identical': x == y}
    ec.write_json(p / f'compare_{uuid.uuid4().hex[:8]}.json', result); print(result)
    return 0 if x == y else 1



# ================================================================ 기능 영역별 평가
AREA_INFO = {
    'analysis': ('분석 실행 정확도', '일반 분석 에이전트 답의 수치 vs 정답 SQL', True),
    'tools': ('도구 근거 정확도', '상품·시장 도구 반환값 vs 원자료 집계, 없는 데이터 요청', False),
    'target': ('고객 선정 규칙', 'R40 정책을 조건별로 실행해 연령·집계·기준값·시연 재현 확인', False),
    'copy': ('대표 문구 수정', '지정한 안·필드만 바뀌고 나머지는 동일, 금지 표현 없음', True),
    'pdf': ('Word→PDF 보존', '서비스 변환 함수로 텍스트·표·이미지·승인값 보존 확인', False),
    'mail': ('사내 메일 안전장치', '가짜 SMTP·임시 폴더로 발송 차단 규칙과 첨부 검증 확인', False),
    'page': ('페이지 수정 규칙', '지정한 문구·톤·순서만 바뀌고 이미지 API는 필요할 때만 호출', False),
}


def save_area(area, rows, extra, meta_extra=None):
    import eval_areas as ea
    name, dest = new_run(area)
    stats = ea.area_stats(rows)
    ec.write_json(dest / 'metadata.json', {'evaluation_id': name, 'kind': 'area', 'area': area, **git_meta(), 'rag': 'excluded',
                                           'created_at': datetime.now(timezone.utc).isoformat(), **(meta_extra or {})})
    ec.write_json(dest / 'results.json', rows)
    ec.write_json(dest / 'metrics.json', stats)
    ec.write_json(dest / 'context.json', extra)
    ec.write_csv(dest / 'observations.csv', [{**r, 'checks': json.dumps(r['checks'], ensure_ascii=False),
                                              'detail': json.dumps(r['detail'], ensure_ascii=False, default=str)[:2000]} for r in rows],
                 ['area', 'id', 'rep', 'title', 'case_pass', 'failure_stage', 'checks', 'detail', 'error_type', 'seconds'])
    print(f"{name}: 문항 통과 {ec.fmt_rate(stats['case_pass'])}, 판정 불가 {stats['unjudged']}건")
    return name


def cmd_area(args):
    import eval_areas as ea
    sys.path.insert(0, str(ec.ROOT))
    area = args.cmd
    if AREA_INFO[area][2] and not args.allow_api:
        n = len(ea.ANALYSIS_CASES if area == 'analysis' else ea.COPY_CASES)
        print(f'검토 모드(API 호출 없음): {n}문항 × {args.repeat}회. 실행하려면 --allow-api')
        return 0
    if area in ('analysis', 'copy') and (os.getenv('LANGSMITH_TRACING') or os.getenv('LANGCHAIN_TRACING_V2')):
        print('[주의] LangSmith 추적이 켜져 있어 평가 내용이 LangSmith로 전송됩니다.', flush=True)
    if area == 'analysis':
        rows, extra = ea.run_analysis(args.repeat, args.ids)
    elif area == 'copy':
        rows, extra = ea.run_copy(args.repeat, args.ids)
    elif area == 'target':
        rows, extra = ea.run_target(quick=args.quick)
    else:
        rows, extra = getattr(ea, f'run_{area}')()
    save_area(area, rows, extra, {'repeat': getattr(args, 'repeat', 1)})
    return 0


def cmd_offline(args):
    for area in ('tools', 'page', 'mail', 'pdf', 'target'):
        print(f'=== {area}', flush=True)
        try:
            cmd_area(argparse.Namespace(cmd=area, quick=args.quick, allow_api=False, repeat=1, ids=None))
        except Exception as exc:  # noqa: BLE001  한 영역 실패가 나머지 실행을 막지 않게
            print(f'[{area}] 실행 실패: {type(exc).__name__}: {str(exc)[:200]}', flush=True)
    return 0


# ================================================================ 회귀 테스트
def parse_junit(xml_path):
    root = ET.parse(xml_path).getroot()
    suites = [root] if root.tag == 'testsuite' else root.findall('testsuite')
    tot = {k: sum(int(s.get(k, 0)) for s in suites) for k in ('tests', 'failures', 'errors', 'skipped')}
    tot['passed'] = tot['tests'] - tot['failures'] - tot['errors'] - tot['skipped']
    return tot


def cmd_regression(args):
    import re
    import subprocess
    name, p = new_run('regression'); xml = p / 'pytest.xml'
    cmd = [sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-m', 'not db', '--junitxml', str(xml)]
    t = time.perf_counter(); proc = subprocess.run(cmd, cwd=ec.ROOT, capture_output=True, text=True); wall = time.perf_counter() - t
    log = proc.stdout + '\n' + proc.stderr
    (p / 'pytest.log').write_text(log, encoding=ec.ENC)
    m = re.search(r'(\d+) deselected', log)
    result = {'kind': 'regression', 'exit_code': proc.returncode, 'wall_seconds': round(wall, 3), 'deselected': int(m[1]) if m else 0,
              **git_meta(), 'note': '기능 회귀 결과이며 LLM 정확도가 아님'}
    result.update(parse_junit(xml) if xml.exists() else {'junit': 'missing (수집 실패 가능, pytest.log 확인)'})
    ec.write_json(p / 'metadata.json', result); ec.write_json(p / 'regression.json', result)
    print(name); print(json.dumps(result, ensure_ascii=False, indent=2))
    return proc.returncode


# ================================================================ 보고서 생성
def latest(prefix):
    runs = sorted(p.name for p in ec.RESULTS.glob(f'{prefix}_*') if (p / 'metadata.json').exists())
    return runs[-1] if runs else None


def legacy_rows():
    """v1~v3 시절 회차(보존용)의 대표 수치. 형식이 달라 읽을 수 있는 값만 가져온다."""
    out = []
    for p in sorted(ec.RESULTS.iterdir()):
        if not p.is_dir() or not (p / 'metadata.json').exists() or p.name.split('_')[0] in ('llm', 'slack', 'regression', 'report', 'analysis', 'tools', 'target', 'copy', 'pdf', 'mail', 'page'):
            continue
        meta = ec.read_json(p / 'metadata.json'); m = ec.read_json(p / 'metrics.json') if (p / 'metrics.json').exists() else {}
        reg = ec.read_json(p / 'regression.json') if (p / 'regression.json').exists() else None
        suite = meta.get('suite', '')
        if reg:
            out.append({'run': p.name, 'suite': 'regression', 'value': f"{reg.get('passed')} passed / {reg.get('failed')} failed (deselected {reg.get('deselected')})"})
        elif 'intent_accuracy_all' in m:
            out.append({'run': p.name, 'suite': suite, 'value': f"의도 {m['correct']}/{m['executed']} (case 단위 채점 없음)"})
        elif 'case_pass' in m:
            cond = (m.get('checks') or {}).get('conditions')
            out.append({'run': p.name, 'suite': suite, 'value': f"case {m['case_pass']['passed']}/{m['case_pass']['eligible']}"
                        + (f", 조건 {cond['passed']}/{cond['eligible']}" if cond else '')})
    return out


def charts(dest, stats):
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        from matplotlib import font_manager
    except ImportError:
        return []
    names = {f.name for f in font_manager.fontManager.ttflist}
    for f in ('AppleGothic', 'Apple SD Gothic Neo', 'Malgun Gothic', 'NanumGothic', 'Noto Sans CJK KR'):
        if f in names:
            plt.rcParams['font.family'] = f; break
    plt.rcParams['axes.unicode_minus'] = False
    files = []
    items = [(ec.CHECK_NAMES[k], v) for k, v in stats['checks'].items()] + [('문항 전체 통과', stats['case_pass'])]
    fig, ax = plt.subplots(figsize=(7, 0.55 * len(items) + 1))
    for i, (label, r) in enumerate(items):
        lo, hi = r['ci95']
        ax.barh(i, 100 * r['rate'], color='#2F6B8A' if label != '문항 전체 통과' else '#B5651D')
        ax.errorbar(100 * r['rate'], i, xerr=[[100 * (r['rate'] - lo)], [100 * (hi - r['rate'])]], fmt='none', ecolor='#333', capsize=3)
        ax.text(101, i, f"{r['passed']}/{r['eligible']}", va='center', fontsize=8)
    ax.set_yticks(range(len(items))); ax.set_yticklabels([x[0] for x in items]); ax.invert_yaxis()
    ax.set_xlim(0, 112); ax.set_xlabel('통과율(%) · 막대 끝 선 = 95% 신뢰구간')
    fig.tight_layout(); fig.savefig(dest / 'fig_checks.png', dpi=200); plt.close(fig); files.append('fig_checks.png')
    m = stats['confusion_matrix_effective']; cols = [*ec.LABELS, 'ERROR']
    fig, ax = plt.subplots(figsize=(5.5, 3.6))
    data = [[m[r][c] for c in cols] for r in ec.LABELS]
    ax.imshow(data, cmap='Blues')
    for i, row in enumerate(data):
        for j, v in enumerate(row):
            ax.text(j, i, v, ha='center', va='center', fontsize=9, color='white' if v > max(map(max, data)) / 2 else 'black')
    ax.set_xticks(range(len(cols))); ax.set_xticklabels(cols); ax.set_yticks(range(len(ec.LABELS))); ax.set_yticklabels(ec.LABELS)
    ax.set_xlabel('실제 경로(effective)'); ax.set_ylabel('기대 의도')
    fig.tight_layout(); fig.savefig(dest / 'fig_confusion.png', dpi=200); plt.close(fig); files.append('fig_confusion.png')
    return files


def cmd_report(args):
    llm_run = args.llm or latest('llm')
    slack_runs = args.slack or ([latest('slack_main')] if latest('slack_main') else [])
    reg_run = args.regression or latest('regression')
    name, dest = new_run('report')
    (dest / 'evidence').rmdir()
    base = ec.read_json(ec.BASE / 'baseline_history.json')
    lines = [f'# CART_SIGNAL 성능 평가 결과 (보고서 6장용) — {name}', '',
             'RAG 제외. 아래 수치는 각 회차 폴더의 원자료에서 자동 생성했다. 문장으로 옮길 때 평가 조건과 표본 수를 함께 적는다.', '']

    # ---- 6-1 표
    t61 = []
    slack_rep = None
    if slack_runs:
        rows_by_run = {r: ec.read_csv(ec.run_folder(r) / 'observations.csv') for r in slack_runs}
        all_rows = [x for v in rows_by_run.values() for x in v]
        slack_rep = {d['report_metric']: d['report_value'] for d in ec.report_table(all_rows)}
        e2e = ec.e2e_value([ec.e2e_status(v) for v in rows_by_run.values()])
        tsum = {t['time_kind']: t for t in ec.timing_summary([t for k, v in rows_by_run.items() for t in ec.timing_rows(v, k)])}
    cond_slack = f'Slack 실제 시나리오 {len(slack_runs)}회 (사람 판정)' if slack_runs else '미실행'
    target_of = {'대화 조건 유지율': '멀티턴 대화', '수정 요청 반영률': '멀티턴 대화', '답변 근거 일치율': '응답 근거',
                 'PDF 생성 성공률': '결과물', 'PDF 내용 일치율': '결과물'}
    for metric in ec.REPORT_METRICS:
        t61.append({'평가 대상': target_of[metric], '지표': metric, '목표값': '사전 목표 미설정',
                    '측정값': (slack_rep or {}).get(metric, '미측정'), '평가 조건': cond_slack, '결과 해석': ''})
    t61.append({'평가 대상': 'E2E', '지표': '전체 시나리오 완료율', '목표값': '사전 목표 미설정', '측정값': e2e if slack_runs else '미측정',
                '평가 조건': '시작~메일 수신, 필수 단계 모두 PASS = 완료', '결과 해석': ''})
    for kind in ('일반 응답', 'PDF 생성(합계)'):
        t = tsum.get(kind) if slack_runs else None
        t61.append({'평가 대상': '응답 시간', '지표': f'{kind} 시간(중앙값)', '목표값': '사전 목표 미설정',
                    '측정값': f"{t['median']}초 (n={t['n']}, {t['min']}~{t['max']}초)" if t else '미측정',
                    '평가 조건': 'Slack 표시 처리 시간 / PDF=Word 생성+변환', '결과 해석': '평균 아님'})
    stats = None
    if llm_run:
        stats = ec.read_json(ec.run_folder(llm_run) / 'metrics.json'); meta = ec.read_json(ec.run_folder(llm_run) / 'metadata.json')
        cond = f"격리 경로 평가 {meta['planned_cases']}문항×{meta['repeat']}회, {meta['model_config']['model']}"
        t61 += [{'평가 대상': 'LLM 대화 경로(보조)', '지표': '문항 전체 통과율', '목표값': '사전 목표 미설정', '측정값': ec.fmt_rate(stats['case_pass']),
                 '평가 조건': cond, '결과 해석': 'Slack 실제 실행 아님'},
                {'평가 대상': 'LLM 대화 경로(보조)', '지표': '후속 질문 조건 유지율', '목표값': '사전 목표 미설정',
                 '측정값': ec.fmt_rate(stats['checks'].get('conditions')), '평가 조건': cond, '결과 해석': '최종 분석 질문 기준'},
                {'평가 대상': 'LLM 대화 경로(보조)', '지표': '의도 판단 정확도', '목표값': '사전 목표 미설정',
                 '측정값': ec.fmt_rate(stats['checks'].get('intent')), '평가 조건': cond, '결과 해석': 'orchestrator 보정 후 경로'},
                {'평가 대상': 'LLM 대화 경로(보조)', '지표': '에이전트 라우팅 정확도', '목표값': '사전 목표 미설정',
                 '측정값': ec.fmt_rate(stats['checks'].get('route')), '평가 조건': cond, '결과 해석': 'analysis 문항'}]
    t61.append({'평가 대상': '구매 예측 모델(6-2)', '지표': 'Lift@10,000 / Lift@1,000', '목표값': '사전 목표 미설정', '측정값': '5.20배 / 10.59배',
                '평가 조건': '기준일 4개, 8,445 사례', '결과 해석': '오프라인 순위 평가'})
    if reg_run:
        reg = ec.read_json(ec.run_folder(reg_run) / 'regression.json')
        regv = f"{reg.get('passed')}/{reg.get('tests')} (deselected {reg.get('deselected')})"
    else:
        r0 = base['regression']; regv = f"{r0['passed']}/{r0['passed'] + r0['failed']} (deselected {r0['deselected']}, 11/25 기록)"
    t61.append({'평가 대상': '코드 안정성(보조)', '지표': '회귀 테스트 통과', '목표값': '사전 목표 미설정', '측정값': regv,
                '평가 조건': '비DB, Mock LLM', '결과 해석': 'LLM 정확도 아님'})
    cols = ['평가 대상', '지표', '목표값', '측정값', '평가 조건', '결과 해석']
    ec.write_csv(dest / 'table_6-1.csv', t61, cols)
    lines += ['## 6-1 성능지표 전체 현황 (초안)', '', '| ' + ' | '.join(cols) + ' |', '|' + '---|' * len(cols)]
    lines += ['| ' + ' | '.join(str(r[c]) for c in cols) + ' |' for r in t61]

    # ---- 6-3 LLM 상세
    if stats:
        rows = ec.read_json(ec.run_folder(llm_run) / 'results.json')
        lines += ['', f'## 6-3 LLM 대화 경로 평가 — {llm_run}', '',
                  f"- 평가 조건: {cond}, 고정 시각 {meta['fixed_context_time']}, RAG 제외, 사후 대조 아님(사전 정답).",
                  f"- 반복 일관성: {stats['consistency']['consistent']}/{stats['consistency']['cases']}문항이 반복 간 결과 동일"
                  + (f" (흔들린 문항: {', '.join(stats['consistency']['flaky_ids'])})" if stats['consistency']['flaky_ids'] else ''),
                  f"- 매 반복 실패 문항: {', '.join(stats['always_fail_ids']) or '없음'}",
                  f"- 처리 시간(호출당): 중앙값 {stats['median_seconds']}초, p95 {stats['p95_nearest_rank_seconds']}초", '',
                  '| 체크 | 결과 |', '|---|---|'] + [f"| {ec.CHECK_NAMES[k]} | {ec.fmt_rate(v)} |" for k, v in stats['checks'].items()]
        lines += ['', '| 평가 축 | 문항 전체 통과 |', '|---|---|'] + [f"| {k} | {ec.fmt_rate(v)} |" for k, v in stats['by_axis'].items()]
        ec.write_csv(dest / 'table_6-3_by_category.csv', [{'category': k, 'result': ec.fmt_rate(v)} for k, v in stats['by_category'].items()], ['category', 'result'])
        lines += ['', '| 실패 단계 | 건수 |', '|---|---:|'] + [f"| {ec.STAGE_NAMES.get(k, k)} | {v} |" for k, v in sorted(stats['failure_stages'].items(), key=lambda x: -x[1])]
        fails = {}
        for r in rows:
            if not r['case_pass'] and r['id'] not in fails:
                fails[r['id']] = r
        ec.write_csv(dest / 'table_6-3_failures.csv', list(fails.values()),
                     ['id', 'axis', 'category', 'request', 'expected_intent', 'effective_intent', 'failure_stage', 'standalone_question', 'after_drop', 'final_question', 'route', 'reply'])
        lines += ['', '### 실패 사례 (문항별 첫 실패)', '', '| ID | 질문 | 실패 단계 | LLM 재작성 | 최종 분석 질문 |', '|---|---|---|---|---|']
        lines += [f"| {r['id']} | {r['request']} | {ec.STAGE_NAMES.get(r['failure_stage'], r['failure_stage'])} | {r['standalone_question'] or '-'} | {r['final_question'] or r['effective_intent']} |" for r in fails.values()]
        figs = charts(dest, stats)
        if figs:
            lines += ['', '그림: ' + ', '.join(figs)]

    # ---- 기능 영역별 결과 (영역마다 최신 회차)
    area_rows = []
    for area, (label, how, uses_llm) in AREA_INFO.items():
        run = latest(area)
        if not run:
            area_rows.append({'영역': label, '측정 방식': how, '표본': '미실행', '문항 통과': '미측정', '판정 불가': '', '실패 문항': '', '회차': ''})
            continue
        m = ec.read_json(ec.run_folder(run) / 'metrics.json'); meta_a = ec.read_json(ec.run_folder(run) / 'metadata.json')
        rep = meta_a.get('repeat', 1)
        area_rows.append({'영역': label, '측정 방식': how + (' (LLM)' if uses_llm else ' (결정적, 1회)'),
                          '표본': f"{m['cases']}문항×{rep}회" if uses_llm else f"{m['cases']}문항",
                          '문항 통과': ec.fmt_rate(m['case_pass']), '판정 불가': m['unjudged'],
                          '실패 문항': ', '.join(m['failed_ids']) or '없음', '회차': run})
    if stats:
        area_rows.insert(0, {'영역': '대화 판단 경로', '측정 방식': '의도→보정→조건 되돌림→라우팅 (LLM)', '표본': f"{meta['planned_cases']}문항×{meta['repeat']}회",
                             '문항 통과': ec.fmt_rate(stats['case_pass']), '판정 불가': 0, '실패 문항': ', '.join(stats['always_fail_ids']) or '없음', '회차': llm_run})
    acols = ['영역', '측정 방식', '표본', '문항 통과', '판정 불가', '실패 문항', '회차']
    ec.write_csv(dest / 'table_areas.csv', area_rows, acols)
    lines += ['', '## 기능 영역별 결과 (6-1·6-3 보강용)', '', '| ' + ' | '.join(acols) + ' |', '|' + '---|' * len(acols)]
    lines += ['| ' + ' | '.join(str(r[c]) for c in acols) + ' |' for r in area_rows]
    for area in AREA_INFO:
        run = latest(area)
        if not run:
            continue
        rows_a = ec.read_json(ec.run_folder(run) / 'results.json')
        bad = [r for r in rows_a if r['case_pass'] is not True]
        if bad:
            lines += ['', f'### {AREA_INFO[area][0]} — 실패·판정 불가 ({run})', '', '| ID | 내용 | 결과 | 실패 체크 | 근거 |', '|---|---|---|---|---|']
            seen = set()
            for r in bad:
                if r['id'] in seen:
                    continue
                seen.add(r['id'])
                lines.append(f"| {r['id']} | {r['title']} | {'판정 불가' if r['case_pass'] is None else '실패'} | {r['failure_stage'] or '-'} | "
                             f"{json.dumps(r['detail'], ensure_ascii=False, default=str)[:160]} |")

    hist = legacy_rows()
    if hist:
        ec.write_csv(dest / 'history_legacy_runs.csv', hist, ['run', 'suite', 'value'])
        lines += ['', '## 이전 회차 (v1~v3, 보존용·보고서 본문 미사용 권장)', '', '| 회차 | 종류 | 대표 수치 |', '|---|---|---|']
        lines += [f"| {h['run']} | {h['suite']} | {h['value']} |" for h in hist]
    ec.write_json(dest / 'metadata.json', {'kind': 'report', 'llm_run': llm_run, 'slack_runs': slack_runs, 'regression_run': reg_run})
    (dest / 'report.md').write_text('\n'.join(lines) + '\n', encoding=ec.ENC)
    print(dest / 'report.md')
    return 0


# ================================================================ CLI
def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    q = sub.add_parser('llm'); q.add_argument('--allow-api', action='store_true'); q.add_argument('--repeat', type=int, default=3)
    q.add_argument('--ids', nargs='*'); q.set_defaults(fn=cmd_llm)
    s = sub.add_parser('slack').add_subparsers(dest='sub', required=True)
    q = s.add_parser('init'); q.add_argument('--suite', choices=['main', 'additional'], default='main'); q.set_defaults(fn=cmd_slack_init)
    q = s.add_parser('summary'); q.add_argument('run'); q.set_defaults(fn=cmd_slack_summary)
    q = s.add_parser('aggregate'); q.add_argument('runs', nargs='+'); q.set_defaults(fn=cmd_slack_aggregate)
    q = s.add_parser('elapsed'); q.add_argument('start'); q.add_argument('end'); q.set_defaults(fn=cmd_slack_elapsed)
    q = s.add_parser('compare'); q.add_argument('run'); q.add_argument('expected'); q.add_argument('received'); q.set_defaults(fn=cmd_slack_compare)
    for area in AREA_INFO:
        q = sub.add_parser(area); q.add_argument('--allow-api', action='store_true'); q.add_argument('--repeat', type=int, default=3 if AREA_INFO[area][2] else 1)
        q.add_argument('--ids', nargs='*'); q.add_argument('--quick', action='store_true', help='target: 시연 재현·결정성 2개 조건만'); q.set_defaults(fn=cmd_area)
    q = sub.add_parser('offline'); q.add_argument('--quick', action='store_true'); q.set_defaults(fn=cmd_offline)
    q = sub.add_parser('regression'); q.set_defaults(fn=cmd_regression)
    q = sub.add_parser('report'); q.add_argument('--llm'); q.add_argument('--slack', nargs='*'); q.add_argument('--regression'); q.set_defaults(fn=cmd_report)
    a = p.parse_args()
    if getattr(a, 'repeat', 1) < 1:
        p.error('--repeat는 1 이상')
    return a.fn(a) or 0


if __name__ == '__main__':
    raise SystemExit(main())
