"""CART_SIGNAL 평가 공통 로직 (API·Slack 호출 없음 → 단위 테스트 대상).

LLM 경로 평가, Slack 수동 평가 집계, 보고서 표 생성에 쓰는 순수 함수만 둔다.
"""
import csv
import json
import math
import re
import statistics
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
RESULTS = BASE / 'results'
ENC = 'utf-8'
LABELS = ('chitchat', 'analysis', 'decision', 'workflow')
CHECK_ORDER = ('intent', 'updates', 'workflow', 'conditions', 'route', 'reply')
CHECK_NAMES = {'intent': '의도(실제 경로)', 'updates': '확정값(updates)', 'workflow': '워크플로 이름',
               'conditions': '최종 질문 조건 유지', 'route': '담당 에이전트', 'reply': '맥락 답변'}
STAGE_NAMES = {'execution': '실행 오류', 'intent': '의도 판단', 'updates': '확정값 추출', 'workflow': '워크플로 선택',
               'rewrite': 'LLM 질문 재작성', 'drop_rule': '조건 되돌림 규칙(drop_inherited_conditions)',
               'chart_rule': '그래프 형태 규칙(keep_previous_chart_type)', 'route': '에이전트 라우팅', 'reply': '답변 내용'}


# ---------------------------------------------------------------- 입출력
def read_json(path):
    return json.loads(Path(path).read_text(encoding=ENC))


def write_json(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding=ENC)


def write_csv(path, rows, fields):
    with Path(path).open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)


def read_csv(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def git(*args):
    try:
        p = subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True)
    except FileNotFoundError:
        return None
    return p.stdout.strip() if p.returncode == 0 else None


def run_folder(run):
    if not re.fullmatch(r'[A-Za-z0-9_-]+', str(run)):
        raise ValueError('회차 ID 형식 오류')
    p = RESULTS / run
    if not p.is_dir():
        raise ValueError(f'회차 폴더 없음: {run}')
    return p


# ---------------------------------------------------------------- 통계
def clopper_pearson(k, n, alpha=0.05):
    """정확 이항 95% 신뢰구간. n=0이면 None."""
    if n == 0:
        return None

    def cdf(x, p):
        return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(x + 1))

    def solve(f):
        lo, hi = 0.0, 1.0
        for _ in range(60):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if f(mid) else (lo, mid)
        return round((lo + hi) / 2, 4)

    lower = 0.0 if k == 0 else solve(lambda p: 1 - cdf(k - 1, p) < alpha / 2)
    upper = 1.0 if k == n else solve(lambda p: cdf(k, p) > alpha / 2)
    return [lower, upper]


def rate(k, n):
    return {'passed': k, 'eligible': n, 'rate': round(k / n, 4) if n else None, 'ci95': clopper_pearson(k, n)}


def fmt_rate(r):
    """보고서 표기: 통과/평가 (xx.x%, 95% CI a~b%)."""
    if not r or not r['eligible']:
        return '평가 대상 없음'
    lo, hi = r['ci95']
    return f"{r['passed']}/{r['eligible']} ({100 * r['rate']:.1f}%, 95% CI {100 * lo:.1f}~{100 * hi:.1f}%)"


# ---------------------------------------------------------------- LLM 경로 채점
def norm(s):
    return re.sub(r'\s+', '', str(s)).casefold()


def has(text, term):
    """term: 문자열 또는 동의어 목록(하나라도 포함되면 참)."""
    terms = term if isinstance(term, (list, tuple)) else [term]
    t = norm(text)
    return any(norm(x) in t for x in terms)


def effective_intent(raw, reply, updates):
    """orchestrator.py 대화 판단 직후 보정 (R42.8.3)."""
    intent = raw
    if intent == 'decision' and not updates:
        intent = 'chitchat' if reply else 'analysis'
    if intent == 'chitchat' and not reply:
        intent = 'analysis'
    return intent


def conditions_ok(case, question):
    return (all(has(question, t) for t in case.get('must_include', []))
            and not any(has(question, t) for t in case.get('must_exclude', [])))


def score_case(case, out, updates, standalone, after_drop, final_question, route):
    """필수 체크와 실패 단계를 돌려준다. out: IntentDecision.model_dump()."""
    reply = (out.get('reply') or '').strip()
    eff = effective_intent(out.get('intent'), reply, updates)
    checks = {'intent': eff == case['intent']}
    if 'updates_contains' in case:
        checks['updates'] = all(k in updates and has(updates[k], v) for k, v in case['updates_contains'].items())
    if 'updates_any_contains' in case:
        checks['updates'] = any(has(v, case['updates_any_contains']) for v in updates.values())
    if 'workflow' in case:
        checks['workflow'] = out.get('workflow') == case['workflow']
    if 'must_include' in case or 'must_exclude' in case:
        checks['conditions'] = eff == 'analysis' and conditions_ok(case, final_question)
    if 'expected_route' in case:
        checks['route'] = route in case['expected_route']
    if 'reply_contains' in case:
        checks['reply'] = all(has(reply, t) for t in case['reply_contains'])
    stage = ''
    for name in CHECK_ORDER:
        if checks.get(name) is False:
            stage = name
            if name == 'conditions' and eff == 'analysis':
                if not conditions_ok(case, standalone):
                    stage = 'rewrite'
                elif not conditions_ok(case, after_drop):
                    stage = 'drop_rule'
                else:
                    stage = 'chart_rule'
            break
    return eff, checks, stage


def empty_checks(case):
    """실행 오류 시 해당 문항의 모든 필수 체크를 실패로 분모에 남긴다."""
    keys = ['intent'] + [k for k, src in (('updates', 'updates_contains'), ('updates', 'updates_any_contains'),
                                          ('workflow', 'workflow'), ('conditions', 'must_include'),
                                          ('conditions', 'must_exclude'), ('route', 'expected_route'),
                                          ('reply', 'reply_contains')) if src in case]
    return dict.fromkeys(keys, False)


def llm_stats(rows):
    n = len(rows)
    matrix = {k: {j: 0 for j in (*LABELS, 'ERROR')} for k in LABELS}
    for r in rows:
        matrix[r['expected_intent']][r['effective_intent'] if r['effective_intent'] in LABELS else 'ERROR'] += 1
    per_class = []
    for k in LABELS:
        tp = matrix[k][k]; sup = sum(matrix[k].values()); pred = sum(matrix[j][k] for j in LABELS)
        per_class.append({'label': k, 'support': sup, 'precision': round(tp / pred, 4) if pred else None,
                          'recall': round(tp / sup, 4) if sup else None})
    checks = {k: rate(sum(r['checks'].get(k) is True for r in rows), sum(k in r['checks'] for r in rows))
              for k in CHECK_ORDER if any(k in r['checks'] for r in rows)}
    by = lambda key: {v: rate(sum(r['case_pass'] for r in rows if r[key] == v), sum(r[key] == v for r in rows))
                      for v in sorted({r[key] for r in rows})}
    reps = defaultdict(list)
    for r in rows:
        reps[r['id']].append((r['effective_intent'], r['case_pass'], r['route']))
    flaky = sorted(k for k, v in reps.items() if len(set(v)) > 1)
    always_fail = sorted(k for k in reps if all(not r['case_pass'] for r in rows if r['id'] == k))
    times = sorted(r['seconds'] for r in rows)
    return {
        'executions': n, 'cases': len(reps),
        'case_pass': rate(sum(r['case_pass'] for r in rows), n),
        'checks': checks, 'by_group': by('group'), 'by_axis': by('axis'), 'by_category': by('category'),
        'failure_stages': dict(Counter(r['failure_stage'] for r in rows if r['failure_stage'])),
        'raw_intent_accuracy': rate(sum(r['raw_intent'] == r['expected_intent'] for r in rows), n),
        'raw_to_effective_changed': sum(r['raw_intent'] != r['effective_intent'] for r in rows),
        'consistency': {'consistent': len(reps) - len(flaky), 'cases': len(reps), 'flaky_ids': flaky},
        'always_fail_ids': always_fail,
        'confusion_matrix_effective': matrix, 'per_class': per_class,
        'median_seconds': round(statistics.median(times), 3) if times else None,
        'p95_nearest_rank_seconds': times[math.ceil(.95 * len(times)) - 1] if times else None,
    }


# ---------------------------------------------------------------- Slack 수동 평가 집계
STATUSES = {'PASS', 'FAIL', 'UNJUDGED', 'NOT_RUN'}
REPORT_METRICS = ['대화 조건 유지율', '수정 요청 반영률', '답변 근거 일치율', 'PDF 생성 성공률', 'PDF 내용 일치율']


def validate_obs(rows):
    for row in rows:
        if row['status'] not in STATUSES:
            raise ValueError(f"{row['id']}: 판정값 오류 ({row['status']})")
        if row['status'] in {'PASS', 'FAIL', 'UNJUDGED'} and (not row['actual'].strip() or not row['evidence'].strip()):
            raise ValueError(f"{row['id']}: 실제 결과와 증빙 필요")
        if row['status'] == 'FAIL' and not row['error_type'].strip():
            raise ValueError(f"{row['id']}: 실패 유형 필요")
        sec = row.get('seconds', '').strip()
        if sec:
            if row['status'] == 'NOT_RUN':
                raise ValueError(f"{row['id']}: 미실행 행에 시간 기록")
            if not 0 <= float(sec) < float('inf'):
                raise ValueError(f"{row['id']}: 시간 기록 오류")


def obs_label(planned, c, judged, executed):
    if planned == 0:
        return '평가 대상 없음'
    if executed == 0:
        return '미측정'
    if judged == 0:
        return f"판정 불가 {c['UNJUDGED']}건"
    text = f"{c['PASS']}/{judged} ({100 * c['PASS'] / judged:.1f}%)"
    return text + (f", 판정 불가 {c['UNJUDGED']}건" if c['UNJUDGED'] else '')


def obs_summary(rows, key):
    validate_obs(rows)
    groups = defaultdict(list)
    for r in rows:
        groups[r.get(key, '')].append(r)
    out = []
    for name, items in groups.items():
        c = {s: sum(r['status'] == s for r in items) for s in STATUSES}
        judged = c['PASS'] + c['FAIL']; executed = judged + c['UNJUDGED']
        out.append({key: name, 'planned': len(items), 'executed': executed, 'passed': c['PASS'], 'failed': c['FAIL'],
                    'unjudged': c['UNJUDGED'], 'not_run': c['NOT_RUN'],
                    'report_value': obs_label(len(items), c, judged, executed)})
    return out


def report_table(rows):
    by = {d['report_metric']: d for d in obs_summary(rows, 'report_metric')}
    table = [by.get(m, {'report_metric': m, 'planned': 0, 'report_value': '평가 대상 없음'}) for m in REPORT_METRICS]
    return table + [d for k, d in by.items() if k not in REPORT_METRICS]


def e2e_status(rows):
    req = [r for r in rows if r.get('required', 'Y') == 'Y']
    if not req or all(r['status'] == 'NOT_RUN' for r in req):
        return 'NOT_RUN'
    if any(r['status'] == 'FAIL' for r in req):
        return 'FAIL'
    if all(r['status'] == 'PASS' for r in req):
        return 'PASS'
    return 'UNJUDGED'


def e2e_value(statuses):
    started = [s for s in statuses if s != 'NOT_RUN']
    done = sum(s == 'PASS' for s in started); unj = sum(s == 'UNJUDGED' for s in started); judged = len(started) - unj
    if not started:
        return '미측정'
    if len(started) == 1 and judged == 1:
        return f'{done}/1회, 단일 시연'
    if judged == 0:
        return f'판정 불가 {unj}회'
    return f'{done}/{judged}회 ({100 * done / judged:.1f}%)' + (f', 판정 불가 {unj}회' if unj else '')


def timing_rows(rows, run=''):
    out = []
    by_id = {r['id']: r for r in rows}
    for r in rows:
        if r.get('seconds', '').strip():
            out.append({'run': run, 'id': r['id'], 'time_kind': r.get('time_kind', ''), 'seconds': float(r['seconds']), 'status': r['status']})
    w, c = by_id.get('S10'), by_id.get('S11A')
    if w and c and w.get('seconds', '').strip() and c.get('seconds', '').strip():
        out.append({'run': run, 'id': 'S10+S11A', 'time_kind': 'PDF 생성(합계)',
                    'seconds': round(float(w['seconds']) + float(c['seconds']), 3), 'status': 'DERIVED'})
    return out


def timing_summary(timings):
    groups = defaultdict(list)
    for t in timings:
        groups[t['time_kind'] or '(미분류)'].append(t['seconds'])
    return [{'time_kind': k, 'n': len(v), 'median': round(statistics.median(v), 3), 'min': min(v), 'max': max(v)} for k, v in groups.items()]


def slack_ts(value):
    """Slack 메시지 ts 또는 메시지 링크(…/p1764051234123456) → 초."""
    s = str(value).strip()
    m = re.search(r'/p(\d{10})(\d{6})(?:\D|$)', s)
    if m:
        return float(f'{m[1]}.{m[2]}')
    if re.fullmatch(r'\d{10}(\.\d+)?', s):
        return float(s)
    raise ValueError(f'Slack ts 또는 메시지 링크가 아님: {s[:40]}')
