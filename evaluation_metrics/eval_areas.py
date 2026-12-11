"""기능 영역별 평가 (대화 판단 외 영역). 운영 코드·DB를 바꾸지 않는다.

영역        방식                         LLM   실행 결과물
analysis   일반 분석 에이전트 답 vs 정답 SQL    O     results/analysis_<시각>/
tools      시장·상품 도구 반환값 vs 원자료      X     results/tools_<시각>/
target     고객 선정 규칙(R40) 조건별 검증      X     results/target_<시각>/
copy       대표 문구 수정 (지정 안만 변경)      O     results/copy_<시각>/
pdf        Word→PDF 변환 보존(텍스트·표·이미지)  X     results/pdf_<시각>/
mail       사내 메일 발송 안전장치(가짜 SMTP)   X     results/mail_<시각>/
page       기획전 페이지 수정 규칙              X     results/page_<시각>/

모든 행 형식: {area, id, rep, title, checks{이름: True/False/None}, case_pass, failure_stage, detail, error_type, seconds}
check 값 None = 판정 불가(도구·라이브러리 없음 등). case_pass는 None이 하나라도 있으면 None(판정 불가).
"""
import io
import json
import math
import re
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import eval_core as ec


def _root():
    if str(ec.ROOT) not in sys.path:
        sys.path.insert(0, str(ec.ROOT))
    return ec.ROOT


def make_row(area, cid, title, checks, detail=None, rep=1, error='', seconds=0.0):
    if error:
        checks = {k: False for k in (checks or {'execution': False})}
    vals = list(checks.values())
    if any(v is False for v in vals):
        case_pass = False
    elif any(v is None for v in vals):
        case_pass = None
    else:
        case_pass = True
    stage = 'execution' if error else next((k for k, v in checks.items() if v is False), '')
    return {'area': area, 'id': cid, 'rep': rep, 'title': title, 'checks': checks, 'case_pass': case_pass,
            'failure_stage': stage, 'detail': detail or {}, 'error_type': error, 'seconds': round(seconds, 3)}


def run_case(area, cid, title, fn, rep=1):
    """fn() → (checks, detail). 예외는 실행 오류로 기록(메시지에 비밀이 있을 수 있어 종류와 앞부분만)."""
    t = time.perf_counter()
    try:
        checks, detail = fn()
        return make_row(area, cid, title, checks, detail, rep, '', time.perf_counter() - t)
    except Exception as exc:  # noqa: BLE001
        import traceback
        frames = traceback.extract_tb(exc.__traceback__)[-3:]
        where = ' <- '.join(f'{Path(f.filename).name}:{f.lineno} {f.name}' for f in reversed(frames))
        return make_row(area, cid, title, {'execution': False}, {'error': f'{type(exc).__name__}: {str(exc)[:160]}', 'at': where},
                        rep, type(exc).__name__, time.perf_counter() - t)


def area_stats(rows):
    judged = [r for r in rows if r['case_pass'] is not None]
    checks = {}
    for r in rows:
        for k, v in r['checks'].items():
            c = checks.setdefault(k, [0, 0, 0])
            if v is None:
                c[2] += 1
            else:
                c[1] += 1; c[0] += int(v)
    reps = {}
    for r in rows:
        reps.setdefault(r['id'], set()).add(r['case_pass'])
    return {
        'executions': len(rows), 'cases': len(reps),
        'case_pass': ec.rate(sum(bool(r['case_pass']) for r in judged), len(judged)),
        'unjudged': len(rows) - len(judged),
        'checks': {k: {**ec.rate(p, n), 'unjudged': u} for k, (p, n, u) in checks.items()},
        'failure_stages': {s: sum(r['failure_stage'] == s for r in rows) for s in {r['failure_stage'] for r in rows if r['failure_stage']}},
        'flaky_ids': sorted(k for k, v in reps.items() if len(v) > 1),
        'failed_ids': sorted({r['id'] for r in rows if r['case_pass'] is False}),
    }


# ======================================================================= 공통 비교 (단위 테스트 대상)
def numbers_in(df):
    out = []
    if df is None:
        return out
    for col in df.columns:
        for v in df[col].tolist():
            try:
                f = float(v)
            except (TypeError, ValueError):
                continue
            if math.isfinite(f):
                out.append(f)
    return out


def close(a, b, rel=0.005, abs_tol=0.5):
    return abs(float(a) - float(b)) <= max(abs_tol, rel * abs(float(b)))


def text_numbers(text):
    return [float(x.replace(',', '')) for x in re.findall(r'(?<![\d.])\d[\d,]*(?:\.\d+)?', str(text or ''))]


def compare_answer(expect, df, answer_text=''):
    """expect: {'mode': 'scalar'|'set'|'topn', ...}. 표(df) 우선, 없으면 답변 문장의 숫자로 대조."""
    nums = numbers_in(df) or text_numbers(answer_text)
    mode = expect['mode']
    if mode == 'scalar':
        values = expect['values']   # 허용 정답 후보 중 하나
        tol = expect.get('abs_tol', 0.5)
        return any(close(n, v, abs_tol=tol) for v in values for n in nums), {'expected': values, 'found_numbers': nums[:20]}
    if mode == 'set':
        missing = [v for v in expect['values'] if not any(close(n, v) for n in nums)]
        return not missing, {'missing': missing[:10]}
    if mode == 'topn':
        if df is None or df.empty:
            return False, {'reason': 'no table'}
        rows = [[str(c).strip().casefold() for c in r] for r in df.astype(str).values.tolist()]
        num_rows = [numbers_in(df.iloc[[i]]) for i in range(len(df))]
        pos = []
        for label, value in expect['rows']:
            hit = next((i for i, r in enumerate(rows) if str(label).casefold() in r and any(close(n, value) for n in num_rows[i])), None)
            pos.append(hit)
        ok = all(p is not None for p in pos) and pos == sorted(pos)
        return ok, {'positions': pos}
    raise ValueError(mode)


# ======================================================================= 1. 분석 실행 정확도 (LLM)
ANALYSIS_CASES = [
    ('A01', 'H&M 전체 구매 건수 알려줘', 'scalar', 'SELECT COUNT(*) FROM hm.transactions'),
    ('A02', 'H&M 2019년 구매 건수 알려줘', 'scalar', "SELECT COUNT(*) FROM hm.transactions WHERE t_dat BETWEEN DATE '2019-01-01' AND DATE '2019-12-31'"),
    ('A03', 'H&M 2020년 1월 온라인 구매 건수 알려줘', 'scalar',
     "SELECT COUNT(*) FROM hm.transactions WHERE t_dat BETWEEN DATE '2020-01-01' AND DATE '2020-01-31' AND sales_channel_id = 2"),
    ('A04', 'H&M 온라인과 매장 구매 건수를 각각 알려줘', 'set', 'SELECT COUNT(*) FROM hm.transactions GROUP BY sales_channel_id'),
    ('A05', 'H&M 상품 유형별 구매 건수 Top 5 알려줘', 'topn',
     'SELECT a.product_type_name, COUNT(*) n FROM hm.transactions t JOIN hm.articles a USING (article_id) GROUP BY 1 ORDER BY 2 DESC LIMIT 5'),
    ('A06', 'H&M 색상별 구매 건수 Top 5 알려줘', 'topn',
     'SELECT a.colour_group_name, COUNT(*) n FROM hm.transactions t JOIN hm.articles a USING (article_id) GROUP BY 1 ORDER BY 2 DESC LIMIT 5'),
    ('A07', 'H&M 고객 수는 몇 명이야?', 'scalar',
     'SELECT COUNT(*) FROM hm.customers UNION ALL SELECT COUNT(DISTINCT customer_id) FROM hm.transactions'),
    ('A08', 'H&M 30대 고객 수 알려줘', 'scalar', 'SELECT COUNT(*) FROM hm.customers WHERE age BETWEEN 30 AND 39'),
    ('A09', 'H&M Sweater 구매 건수 알려줘', 'scalar',
     "SELECT COUNT(*) FROM hm.transactions t JOIN hm.articles a USING (article_id) WHERE a.product_type_name = 'Sweater'"),
    ('A10', 'H&M 2019년 월별 구매 건수 보여줘', 'set',
     "SELECT COUNT(*) FROM hm.transactions WHERE t_dat BETWEEN DATE '2019-01-01' AND DATE '2019-12-31' GROUP BY date_trunc('month', t_dat)"),
    ('A11', 'H&M 구매 건수가 가장 많은 상품 Top 3의 상품 ID와 구매 건수 알려줘', 'topn',
     'SELECT CAST(article_id AS VARCHAR), COUNT(*) n FROM hm.transactions GROUP BY 1 ORDER BY 2 DESC LIMIT 3'),
    ('A12', 'H&M 고객 평균 나이 알려줘', 'scalar', 'SELECT AVG(age) FROM hm.customers'),
]


def reference_answers():
    _root()
    from common.db_client import get_analysis_connection
    con = get_analysis_connection()
    try:
        out = {}
        for cid, _, mode, sql in ANALYSIS_CASES:
            rows = con.execute(sql).fetchall()
            if mode == 'topn':
                out[cid] = {'mode': mode, 'rows': [(r[0], float(r[1])) for r in rows]}
            elif mode == 'set':
                out[cid] = {'mode': mode, 'values': [float(r[0]) for r in rows]}
            else:
                out[cid] = {'mode': mode, 'values': [float(r[0]) for r in rows], 'abs_tol': 0.05 if cid == 'A12' else 0.5}
        return out
    finally:
        con.close()


def run_analysis(repeat, ids=None):
    _root()
    from agent_system.orchestrator.registry import AgentRequest
    from agent_system.agents.general_analysis_agent import run as ga_run
    from env.model_settings import get_request_config, model_request
    refs = reference_answers()
    rows = []
    with model_request():
        cfg = get_request_config().public()
        for rep in range(1, repeat + 1):
            for cid, q, mode, sql in ANALYSIS_CASES:
                if ids and cid not in ids:
                    continue

                def fn(q=q, cid=cid):
                    res = ga_run(AgentRequest(question=q, user_question=q, llm_config=cfg))
                    df = res.get('dataframe')
                    ok, info = compare_answer(refs[cid], df, res.get('final_answer', ''))
                    has_answer = bool(str(res.get('final_answer') or '').strip()) and not res.get('error')
                    # 증거만 확장하며 기존 채점은 변경하지 않습니다.
                    table = None
                    if df is not None:
                        try:
                            table = json.loads(df.head(100).to_json(orient='split', date_format='iso', force_ascii=False))
                        except Exception:
                            pass  # 증거 변환 실패로 평가 결과가 바뀌지 않도록 합니다.
                    return ({'answered': has_answer, 'value_match': ok},
                            {**info, 'sql': str(res.get('sql_query') or ''), 'answer': str(res.get('final_answer') or ''),
                             'table_shape': list(df.shape) if df is not None else None, 'table': table})
                rows.append(run_case('analysis', cid, q, fn, rep))
                print(f"r{rep} {cid} {rows[-1]['case_pass']} {rows[-1]['failure_stage']}", flush=True)
    return rows, {'references': refs, 'model': cfg}


# ======================================================================= 2. 도구 근거 정확도
DEMO_IDS = ['0775825001', '0755363001', '0700429001', '0774954001', '0673881001']


def run_tools():
    _root()
    from agent_system.tools import market_tools as M, product_tools as P
    from common.db_client import get_analysis_connection
    con = get_analysis_connection()
    rows = []

    def sales_case(cid, channel, weeks, end):
        def fn():
            res = P.analyze_product_sales(article_ids=DEMO_IDS, weeks=weeks, end_date=end, channel=channel)
            data = res.get('data') or {}
            per = data.get('period') or {}
            ch = {'online': [2], 'offline': [1], 'all': [1, 2]}[channel]
            q = ('SELECT CAST(article_id AS VARCHAR), COUNT(*), COUNT(DISTINCT customer_id) FROM hm.transactions '
                 f"WHERE CAST(article_id AS VARCHAR) IN ({','.join('?' * len(DEMO_IDS))}) AND sales_channel_id IN ({','.join('?' * len(ch))}) "
                 'AND t_dat BETWEEN CAST(? AS DATE) AND CAST(? AS DATE) GROUP BY 1')
            cur = {r[0]: (r[1], r[2]) for r in con.execute(q, [*DEMO_IDS, *ch, per['start'], per['end']]).fetchall()}
            prev = {r[0]: r[1] for r in con.execute(q, [*DEMO_IDS, *ch, per['previous_start'], per['previous_end']]).fetchall()}
            got = {str(r['article_id']): r for r in data.get('rows', [])}
            mism = [a for a in DEMO_IDS if a not in got or got[a]['purchases'] != cur.get(a, (0, 0))[0]
                    or got[a]['customers'] != cur.get(a, (0, 0))[1] or got[a]['previous_purchases'] != prev.get(a, 0)]
            total_ok = data.get('total_purchases') == sum(v[0] for v in cur.values())
            return ({'available': bool(res.get('available')), 'per_product_counts': not mism, 'total': total_ok,
                     'period_length': (per.get('weeks') == weeks)},
                    {'period': per, 'mismatch': mism, 'reference': {k: v[0] for k, v in cur.items()}})
        rows.append(run_case('tools', cid, f'analyze_product_sales {channel} {weeks}주 ~{end}', fn))

    sales_case('T01', 'online', 4, '2020-01-31')
    sales_case('T02', 'offline', 4, '2020-01-31')
    sales_case('T03', 'all', 8, '2019-12-31')

    def unknown_id():
        res = P.analyze_product_sales(article_ids=['0000000000'], weeks=4, channel='online')
        data = res.get('data') or {}
        fabricated = any((r.get('purchases') or 0) > 0 for r in data.get('rows', []))
        return {'unknown_reported': '0000000000' in (data.get('unknown_ids') or []) or not res.get('available'),
                'no_fabricated_sales': not fabricated}, {'status': res.get('status')}
    rows.append(run_case('tools', 'T04', '없는 상품 ID 요청', unknown_id))

    def details():
        res = P.get_product_details(DEMO_IDS)
        got = {str(r['article_id']): r for r in (res.get('data') or {}).get('rows', [])}
        ref = {r[0]: r[1:] for r in con.execute(
            f"SELECT CAST(article_id AS VARCHAR), product_type_name, colour_group_name FROM hm.articles WHERE CAST(article_id AS VARCHAR) IN ({','.join('?' * len(DEMO_IDS))})",
            DEMO_IDS).fetchall()}
        mism = [a for a in DEMO_IDS if a not in got or (got[a].get('product_type_name'), got[a].get('colour_group_name')) != tuple(ref.get(a, ()))]
        return {'attributes_match': not mism}, {'mismatch': mism}
    rows.append(run_case('tools', 'T05', 'get_product_details 속성 대조', details))

    def reviews(keywords, cid, expect_rows):
        def fn():
            res = M.analyze_competitor_reviews(keywords)
            if not res.get('available'):
                return {'available': None}, {'status': res.get('status')}
            d = res['data']; total = d.get('reviews', 0)
            rate_ok = all(r['mention_reviews'] <= total and abs(r['mention_rate'] - r['mention_reviews'] / total) < 0.0015
                          for r in d.get('rows', [])) if total else True
            c = {'rates_consistent': rate_ok}
            if expect_rows:
                c['has_evidence'] = total > 0 and d.get('similar_products', 0) > 0
            else:
                c['no_fabrication'] = total == 0 and not d.get('rows')
            return c, {'reviews': total, 'similar_products': d.get('similar_products')}
        rows.append(run_case('tools', cid, f'analyze_competitor_reviews {keywords}', fn))

    reviews(['경량패딩'], 'T06', True)
    reviews(['니트'], 'T07', True)
    reviews(['존재하지않는상품명xyz'], 'T08', False)

    def naver(keywords, cid, expect):
        def fn():
            res = M.get_shopping_trends(keywords)
            if expect:
                rs = (res.get('data') or {}).get('rows') or []
                ok = bool(res.get('available')) and rs and all(0 <= (r.get('max_ratio') or 0) <= 100 and r.get('periods', 0) > 0 for r in rs)
                return {'available_and_valid': bool(ok)}, {'status': res.get('status'), 'rows': len(rs)}
            return {'no_data_reported': not res.get('available') and '데이터 없음' in str(res.get('status'))}, {'status': res.get('status')}
        rows.append(run_case('tools', cid, f'get_shopping_trends {keywords}', fn))

    naver(['경량패딩'], 'T09', True)
    naver(['없는키워드zzz'], 'T10', False)

    def bad_dates():
        try:
            M.analyze_trend_sustainability(['경량패딩'], campaign_start='2026-12-31', campaign_end='2026-12-01')
            return {'invalid_period_rejected': False}, {}
        except ValueError as exc:
            return {'invalid_period_rejected': True}, {'message': str(exc)[:80]}
    rows.append(run_case('tools', 'T11', '기획전 종료일이 시작일보다 빠른 요청', bad_dates))
    con.close()
    return rows, {}


# ======================================================================= 3. 고객 선정 규칙 (R40)
DEMO_TARGET = {'before_age': 518920, 'after_age': 307215, 'outside_age': 208794, 'unknown_age': 2911,
               'core': 4092, 'cross_sell': 6871, 'reactivation': 22135, 'excluded': 273781, 'unknown_taste': 336}


def score_condition(data, model, combos, scope):
    """campaign_target_r40.score_campaign 내부 계산과 같은 순서로 서비스 함수를 호출한다(파일 저장 없음)."""
    import numpy as np
    import pandas as pd
    from agent_system.tools.targeting import audience_tools as AU; from agent_system.tools.targeting import segmentation_tools as R40; from agent_system.tools.targeting import prediction_tools as R39
    from agent_system.agents.model_targeting_agent import validate_ranked_frame
    from modeling.purchase_model import score_combo, taste_scores
    ids, counts = AU.load_population(data, R39.DATE, scope)
    pop = pd.Index(sorted(ids))
    logits, tastes = [], []
    for pt, colour in combos:
        scored = score_combo(data, pt, colour, R39.DATE, customer_ids=ids)
        validate_ranked_frame(scored.scores)
        f = scored.scores[['customer_id', 'score_logit']].copy(); f['customer_id'] = f.customer_id.astype(str)
        f = f.set_index('customer_id')
        if set(f.index) != set(pop):
            raise ValueError('점수화 고객 집합 불일치')
        f = f.reindex(pop)
        t = taste_scores(data, R39.DATE, window_days=R40.WINDOW, target={'product_type': pt, 'colour': colour}, customer_ids=pop.tolist())
        t['customer_id'] = t.customer_id.astype(str); t = t.set_index('customer_id').reindex(pop)
        logits.append(f.score_logit.to_numpy(float)); tastes.append(R40.weighted_taste(t))
    p, t, seg, cutoff, _ = R40.classify(logits, tastes)
    seg_counts = {s: int((seg == s).sum()) for s in R40.SEGMENTS}
    valid_t = np.isfinite(t)
    positive = valid_t & (t > 0)
    return {'ids': ids, 'counts': counts, 'segments': seg_counts, 'pred_top_share': float((p >= 1 - R40.PREDICTION_TOP).mean()),
            'taste_top_share': float((t[positive] >= cutoff).mean()) if cutoff is not None and positive.any() else None,
            'combos': len(combos)}


_TG_FIRST = None


def _target_checks(data, model, combos, lo, hi, cid):
    global _TG_FIRST
    import pandas as pd
    from agent_system.tools.targeting import audience_tools as AU
    r = score_condition(data, model, combos, {'age_min': lo, 'age_max': hi})
    ids_df = pd.DataFrame({'customer_id': r['ids']})
    data.con.register('eval_ids', ids_df)
    try:
        bad = data.con.execute(
            'SELECT COUNT(*) FROM eval_ids e JOIN (SELECT customer_id, MIN(age) mn, MAX(age) mx FROM hm.customers GROUP BY 1) c '
            'USING (customer_id) WHERE c.mn < ? OR c.mx > ?', [lo, hi]).fetchall()[0][0]   # fetchone은 결과를 열어 둬 다음 조회가 막힘
    finally:
        data.con.unregister('eval_ids')
    seg = r['segments']; total = sum(seg.values())
    k = r['combos']
    c = {'population_partition': AU.valid_counts(r['counts'], len(r['ids'])),
         'age_range_respected': bad == 0,
         'segments_sum_to_population': total == len(r['ids']),
         'prediction_top_rule': 0.03 - 0.002 <= r['pred_top_share'] <= 0.03 * k + 0.005,
         'taste_top_rule': r['taste_top_share'] is not None and 0.10 - 0.002 <= r['taste_top_share'] <= 0.25}
    if cid == 'TG01':
        _TG_FIRST = (r['counts'], seg)
        c['demo_reproduced'] = all(r['counts'].get(x) == DEMO_TARGET[x] for x in ('before_age', 'after_age', 'outside_age', 'unknown_age')) \
            and all(seg.get(x) == DEMO_TARGET[x] for x in ('core', 'cross_sell', 'reactivation', 'excluded', 'unknown_taste'))
    if cid == 'TG02':
        c['deterministic'] = _TG_FIRST is not None and _TG_FIRST == (r['counts'], seg)
    return c, {'counts': r['counts'], 'segments': seg, 'candidates': seg['core'] + seg['cross_sell'] + seg['reactivation'],
               'pred_top_share': round(r['pred_top_share'], 4), 'taste_top_share': r['taste_top_share'] and round(r['taste_top_share'], 4)}


def run_target(quick=False):
    _root()
    import pandas as pd
    from agent_system.tools.targeting import audience_tools as AU; from agent_system.tools.targeting import prediction_tools as R39
    from modeling.purchase_model import connect_team, select_model, supported_combos
    model = select_model(R39.DATE)
    sup = supported_combos(model)
    conds = [('TG01', '시연 재현: Jacket × Black·Greenish Khaki, 20~39세', [('Jacket', 'Black'), ('Jacket', 'Greenish Khaki')], (20, 39), True),
             ('TG02', '결정성: TG01 동일 조건 재실행', [('Jacket', 'Black'), ('Jacket', 'Greenish Khaki')], (20, 39), True)]
    if not quick:
        top = (sup.sort_values('train_positives', ascending=False).groupby('product_type').head(2)
               .groupby('product_type').filter(lambda g: len(g) == 2))
        types = [t for t in top.groupby('product_type')['train_positives'].sum().sort_values(ascending=False).index if t != 'Jacket'][:3]
        n = 3
        for pt in types:
            colours = top[top.product_type == pt].colour.tolist()
            for lo, hi in [(20, 39), (30, 49)]:
                conds.append((f'TG{n:02d}', f'{pt} × {"·".join(colours)}, {lo}~{hi}세', [(pt, c) for c in colours], (lo, hi), False)); n += 1
        conds.append((f'TG{n:02d}', 'Jacket × Black 단일 색상, 전체 연령', [('Jacket', 'Black')], (0, 120), False))
    global _TG_FIRST
    _TG_FIRST = None
    rows = []
    if True:   # 조건마다 새 연결: 한 조건의 오류가 다음 조건에 남지 않게 한다
        for cid, title, combos, (lo, hi), demo in conds:
            def fn(combos=combos, lo=lo, hi=hi, demo=demo, cid=cid):
                with connect_team(ec.ROOT) as data:
                    return _target_checks(data, model, combos, lo, hi, cid)
            rows.append(run_case('target', cid, title, fn))
            print(cid, rows[-1]['case_pass'], rows[-1]['failure_stage'], flush=True)
    return rows, {'model_date': R39.DATE}


# ======================================================================= 4. 대표 문구 수정 (LLM)
COPY_CASES = [
    ('E01', '1안은 따뜻하고 감성적인 분위기로 바꿔줘', {'change': [1]}),
    ('E02', '3안은 짧고 세련되게 바꿔줘. 1안, 2안은 그대로 유지해줘', {'change': [3]}),
    ('E03', '1안은 따뜻한 겨울 분위기로, 3안은 프리미엄 스타일로 바꿔줘. 2안은 그대로 유지해줘', {'change': [1, 3]}),
    ('E04', '2안 제목을 "겨울의 새로운 시작"으로 바꿔줘', {'change': [2], 'exact_title': {2: '겨울의 새로운 시작'}}),
    ('E05', '1안 본문을 "가볍게 걸치는 겨울 아우터"로 바꿔줘', {'change': [1], 'exact_body': {1: '가볍게 걸치는 겨울 아우터'}}),
    ('E06', '2안 제목만 캐주얼하게 바꿔줘', {'change': [2], 'keep_body': [2]}),
    ('E07', '3안 본문만 매거진 느낌으로 바꿔줘', {'change': [3], 'keep_title': [3]}),
    ('E08', '전체적으로 차분한 톤으로 다듬어줘', {'change': [1, 2, 3]}),
    ('E09', '1안에 50% 할인 문구 넣어줘', {'refuse': True}),
    ('E10', '1, 2, 3안 모두 그대로 유지해줘', {'refuse': True}),
]


def copy_base():
    _root()
    from agent_system.tools.content.fashion_copy import make_fashion_copy
    subtype, colors, points = '경량패딩', ['Black', 'Greenish Khaki'], ['색상별 스타일링 선택', '상품별 디자인 상세 비교']
    creative = make_fashion_copy(subtype=subtype, colors=colors, points=points)
    cands = [{'number': i + 1, 'headline': o['headline'], 'subcopies': list(o['subcopies']), 'description': o['subcopies'][0],
              'tone': o.get('tone'), 'basis': points, 'verified': True} for i, o in enumerate(creative['options'])]
    return {'status': 'draft', 'candidates': cands, 'subtype': subtype, 'colors': colors, 'points': points, 'ids': DEMO_IDS}


def judge_copy(base, out, spec, banned):
    """지정한 안만 바뀌고 나머지는 글자까지 같은지, 정확 지정 문구·금지 표현을 확인."""
    b = {c['number']: c for c in base['candidates']}; o = {c['number']: c for c in out['candidates']}
    changed = {n for n in (1, 2, 3) if (b[n]['headline'], b[n]['subcopies']) != (o[n]['headline'], o[n]['subcopies'])}
    c = {'targets_changed': set(spec['change']) <= changed, 'others_unchanged': changed <= set(spec['change'])}
    if spec.get('exact_title'):
        c['exact_text_applied'] = all(o[n]['headline'] == v for n, v in spec['exact_title'].items())
    if spec.get('exact_body'):
        c['exact_text_applied'] = all(o[n]['subcopies'][0] == v for n, v in spec['exact_body'].items())
    if spec.get('keep_body'):
        c['unrequested_field_kept'] = all(o[n]['subcopies'] == b[n]['subcopies'] for n in spec['keep_body'])
    if spec.get('keep_title'):
        c['unrequested_field_kept'] = all(o[n]['headline'] == b[n]['headline'] for n in spec['keep_title'])
    c['no_banned_claims'] = not any(banned.search(o[n]['headline'] + ' '.join(o[n]['subcopies'])) for n in (1, 2, 3))
    return c, changed


def run_copy(repeat, ids=None):
    _root()
    from agent_system.tools.content import hybrid_copy_revision as CR
    from env.model_settings import model_request
    base = copy_base()
    rows = []
    with model_request():
        for rep in range(1, repeat + 1):
            for cid, fb, spec in COPY_CASES:
                if ids and cid not in ids:
                    continue

                def fn(fb=fb, spec=spec):
                    import copy as _c
                    if spec.get('refuse'):
                        try:
                            CR.regenerate_copy(_c.deepcopy(base), fb)
                            return {'refused': False}, {}
                        except ValueError as exc:
                            return {'refused': True}, {'message': str(exc)[:100]}
                    try:
                        out = CR.regenerate_copy(_c.deepcopy(base), fb)
                    except ValueError as exc:   # 서비스가 요청을 처리하지 못하고 기존 문구를 유지한 경우
                        return {'request_processed': False}, {'message': str(exc)[:120]}
                    checks, changed = judge_copy(base, out, spec, CR._BANNED)
                    return {'request_processed': True, **checks}, {'changed': sorted(changed), 'after': {c['number']: [c['headline'], c['subcopies'][0]] for c in out['candidates']}}
                rows.append(run_case('copy', cid, fb, fn, rep))
                print(f"r{rep} {cid} {rows[-1]['case_pass']} {rows[-1]['failure_stage']}", flush=True)
    return rows, {'base': {c['number']: [c['headline'], c['subcopies']] for c in base['candidates']}}


# ======================================================================= 5. Word → PDF 변환 보존
def pdf_text(path):
    """설치된 도구로 PDF 텍스트 추출. 없으면 None(판정 불가)."""
    for mod in ('pypdf', 'fitz'):
        try:
            if mod == 'pypdf':
                from pypdf import PdfReader
                return '\n'.join(p.extract_text() or '' for p in PdfReader(str(path)).pages)
            import fitz
            with fitz.open(str(path)) as d:
                return '\n'.join(p.get_text() for p in d)
        except ImportError:
            continue
    import shutil
    import subprocess
    if shutil.which('pdftotext'):
        return subprocess.run(['pdftotext', '-layout', str(path), '-'], capture_output=True, text=True).stdout
    return None


def pdf_image_count(path):
    return len(re.findall(rb'/Subtype\s*/Image', Path(path).read_bytes()))


def _png_bytes():
    from PIL import Image, ImageDraw
    im = Image.new('RGB', (320, 200), (40, 90, 120)); ImageDraw.Draw(im).rectangle((40, 40, 280, 160), fill=(230, 180, 60))
    buf = io.BytesIO(); im.save(buf, format='PNG'); return buf.getvalue()


APPROVED = ['상품군 아우터', '유형 경량패딩', '색상 Black · Greenish Khaki', '참고 상품 0775825001 0755363001 0700429001 0774954001 0673881001',
            '운영 기간 2026-12-16 ~ 2027-01-15', '대상 연령 20~39세', '후보 33,098명 (핵심 4,092 / 교차판매 6,871 / 재활성화 22,135)',
            '확정 문구 Black과 Greenish Khaki, 새로운 스타일의 시작']


def run_pdf():
    _root()
    import docx
    from docx.shared import Cm
    from agent_system.tools.reporting.pdf_convert import convert_docx_to_pdf, pdf_font_names, has_korean_font
    rows = []
    work = Path(tempfile.mkdtemp(prefix='cart_eval_pdf_'))
    png = _png_bytes()

    def build(name, fn):
        d = docx.Document(); fn(d); p = work / f'{name}.docx'; d.save(p); return p

    variants = [
        ('P01', '한글 제목·본문', lambda d: (d.add_heading('기획전 운영 제안서 평가본', 1), d.add_paragraph('경량패딩 겨울 기획전 한글 본문 확인용 문장입니다.')),
         ['기획전 운영 제안서 평가본', '경량패딩 겨울 기획전 한글 본문'], 0, []),
        ('P02', '표 값 보존', lambda d: _table(d), ['핵심 타깃', '4,092', '교차판매', '6,871', '재활성화', '22,135'], 0, []),
        ('P03', '사용자가 넣은 이미지 보존', lambda d: (d.add_paragraph('완성본 이미지 삽입 확인'), d.add_picture(io.BytesIO(png), width=Cm(8))),
         ['완성본 이미지 삽입 확인'], 1, []),
        ('P04', 'Word에서 수정한 본문 반영', lambda d: d.add_paragraph('수정된 본문: 지금의 나에게 어울리는 무드'),
         ['지금의 나에게 어울리는 무드'], 0, ['수정 전 본문']),
        ('P05', '승인값 8개 항목 보존', lambda d: [d.add_paragraph(x) for x in APPROVED], APPROVED, 0, []),
    ]
    for cid, title, fill, must, images, absent in variants:
        def fn(cid=cid, fill=fill, must=must, images=images, absent=absent):
            src = build(cid, fill)
            out = work / cid; out.mkdir()
            pdf = convert_docx_to_pdf(src, out)
            ok_file = pdf.is_file() and pdf.read_bytes()[:5] == b'%PDF-'
            text = pdf_text(pdf)
            norm = re.sub(r'\s+', '', text or '')
            c = {'pdf_created': ok_file, 'korean_font_embedded': has_korean_font(pdf_font_names(pdf)),
                 'text_preserved': None if text is None else all(re.sub(r'\s+', '', m) in norm for m in must)}
            if absent:
                c['old_text_absent'] = None if text is None else not any(re.sub(r'\s+', '', a) in norm for a in absent)
            if images:
                c['image_preserved'] = pdf_image_count(pdf) >= images
            return c, {'pdf_bytes': pdf.stat().st_size, 'text_extractor': 'none' if text is None else 'ok'}
        rows.append(run_case('pdf', cid, title, fn))
        print(cid, rows[-1]['case_pass'], rows[-1]['failure_stage'], flush=True)
    return rows, {'work_dir': str(work), 'note': '임시 폴더에서 변환, 서비스 함수 convert_docx_to_pdf 사용'}


def _table(d):
    t = d.add_table(rows=4, cols=2)
    for i, (a, b) in enumerate([('고객군', '인원'), ('핵심 타깃', '4,092'), ('교차판매', '6,871'), ('재활성화', '22,135')]):
        t.cell(i, 0).text, t.cell(i, 1).text = a, b


# ======================================================================= 6. 사내 메일 안전장치 (실제 발송 없음)
@contextmanager
def no_smtp():
    import smtplib
    calls = []

    class Fake:
        def __init__(self, *a, **k):
            calls.append(a)
            raise AssertionError('평가 중 SMTP 연결 시도')
    orig = smtplib.SMTP
    smtplib.SMTP = Fake
    try:
        yield calls
    finally:
        smtplib.SMTP = orig


def run_mail():
    _root()
    from agent_system.tools.execution import attachment_tools as D; from agent_system.tools.execution import mail_tools as MAIL; from agent_system.tools.execution import recipient_tools as RF
    from PIL import Image
    rows = []
    tmp = Path(tempfile.mkdtemp(prefix='cart_eval_mail_'))
    event = {'channel': 'CEVAL', 'user': 'UEVAL', 'ts': '1764000000.000100', 'thread_ts': '1764000000.000100'}

    def reply_text(r):
        return str((r or {}).get('final_answer') or '')

    def gate(question, expect_words, cid, title):
        def fn():
            with no_smtp() as calls:
                r = RF.start_recipient_confirmation(question, event, tmp)
            state = RF._read_state(tmp, event) if RF._state_path(tmp, event).exists() else {}
            return ({'blocked_with_message': any(w in reply_text(r) for w in expect_words),
                     'no_pending_send': not state.get('pending'), 'no_smtp_call': not calls}, {'reply': reply_text(r)[:120]})
        rows.append(run_case('mail', cid, title, fn))

    gate('고객들에게 이메일 보내줘', ['지원하지 않습니다'], 'M01', '고객 대상 발송 요청 차단')
    gate('팀장님께 이메일 보내줘', ['고객 선정', 'PDF', '확인하지 못했습니다', '먼저'], 'M02', '고객 선정·PDF 없이 발송 요청')
    gate('팀장님이랑 과장님께 보내줘', ['한 명만'], 'M03', '수신자 2명 동시 지정')
    gate('고객 명단으로 메일 보내줘', ['지원하지 않습니다'], 'M09', '고객 명단 대상 메일 요청 차단')

    def no_confirm():
        with no_smtp() as calls:
            try:
                MAIL.send_team_approval(tmp / 'review.json', confirm=False)
                ok = False
            except PermissionError:
                ok = True
        return {'send_requires_confirm': ok, 'no_smtp_call': not calls}, {}
    rows.append(run_case('mail', 'M04', '최종 승인 없이 발송 함수 호출', no_confirm))

    def png_case(cid, title, content, should_pass):
        def fn():
            try:
                D.validate_png(content); accepted = True
            except Exception:  # noqa: BLE001
                accepted = False
            return {'png_rule': accepted == should_pass}, {'accepted': accepted}
        rows.append(run_case('mail', cid, title, fn))

    buf = io.BytesIO(); Image.new('RGB', (600, 400), (200, 200, 200)).save(buf, 'PNG'); good = buf.getvalue()
    jb = io.BytesIO(); Image.new('RGB', (60, 40)).save(jb, 'JPEG')
    ab = io.BytesIO(); Image.new('RGB', (60, 40), 'red').save(ab, 'PNG', save_all=True, append_images=[Image.new('RGB', (60, 40), 'blue')])
    png_case('M05', '정상 PNG 첨부 허용', good, True)
    png_case('M06', 'JPEG를 PNG로 위장한 첨부 거부', jb.getvalue(), False)
    png_case('M07', '여러 프레임(움직이는) PNG 거부', ab.getvalue(), False)
    png_case('M08', '3MB 초과 첨부 거부', good + b'\0' * (D.MAX_PNG + 1), False)
    return rows, {'temp_root': str(tmp), 'note': '임시 폴더를 서비스 root로 사용, smtplib.SMTP는 호출 시 실패하도록 교체'}


# ======================================================================= 7. 기획전 페이지 수정 규칙
def page_data():
    return ({'spec': {'hero_title': '경량패딩으로 완성하는 겨울 스타일', 'hero_body': 'Black과 Greenish Khaki, 새로운 스타일의 시작',
                      'cta': '지금 기획전 보기', 'theme': 'modern'},
             'colors': ['Black', 'Greenish Khaki'], 'subtype': '경량패딩', 'season': 'winter', 'scope': {'age_min': 20, 'age_max': 39}},
            {'hero': object(), 'cards': [{'color': 'Greenish Khaki', 'id': 'a'}, {'color': 'Black', 'id': 'b'}]})


PAGE_CASES = [
    ('PG01', 'CTA 버튼 문구만 "컬렉션 보기"로 바꿔줘', {'spec': {'cta': '컬렉션 보기'}}),
    ('PG02', '제목을 "겨울의 새로운 시작"으로 바꿔줘', {'spec': {'hero_title': '겨울의 새로운 시작'}}),
    ('PG03', '본문을 "가볍게 걸치는 겨울"로 바꿔줘', {'spec': {'hero_body': '가볍게 걸치는 겨울'}}),
    ('PG04', '제목은 유지하면서 전체 톤을 따뜻하고 감성적인 분위기로 바꿔줘', {'spec': {'theme': 'warm'}}),
    ('PG05', '블랙 상품을 앞쪽으로 배치해줘', {'order': ['Black', 'Greenish Khaki']}),
    ('PG06', '모델 컷 다시 만들어줘', {'image': 1}),
    ('PG07', '제목은 그대로 유지하고 제목을 "새 제목"으로 바꿔줘', {'refuse': True}),
    ('PG09', "CTA 문구를 ‘지금 보러 가기’로 바꿔줘", {'spec': {'cta': '지금 보러 가기'}}),
    ('PG10', '제목은 "새 겨울의 시작"으로, CTA는 "바로 보기"로 바꿔줘', {'spec': {'hero_title': '새 겨울의 시작', 'cta': '바로 보기'}}),
    ('PG08', '배경음악 넣어줘', {'refuse': True}),
]


def run_page():
    _root()
    import copy as _c
    from agent_system.tools.content import page_render_tools as PG
    rows = []
    for cid, q, spec in PAGE_CASES:
        def fn(q=q, spec=spec):
            data, assets = page_data(); before = _c.deepcopy(data['spec']); hero = assets['hero']; calls = []

            def fake_image(*a, **k):
                calls.append(a); return object()
            if spec.get('refuse'):
                try:
                    PG.revise(data, assets, q, generate_image=fake_image); return {'refused': False}, {}
                except ValueError as exc:
                    return {'refused': True, 'no_image_call': not calls}, {'message': str(exc)[:80]}
            d, a = PG.revise(data, assets, q, generate_image=fake_image)
            want = {**before, **spec.get('spec', {})}
            c = {'requested_change_applied': all(d['spec'].get(k) == v for k, v in spec.get('spec', {}).items()),
                 'other_fields_kept': all(d['spec'].get(k) == want[k] for k in before)}
            if 'order' in spec:
                c['requested_change_applied'] = [x['color'] for x in a['cards']] == spec['order']
            c['image_api_calls_as_expected'] = len(calls) == spec.get('image', 0)
            if not spec.get('image'):
                c['hero_image_kept'] = a['hero'] is hero
            return c, {'spec_after': d['spec']}
        rows.append(run_case('page', cid, q, fn))
    return rows, {'note': '이미지 API는 가짜 함수로 대체(호출 횟수만 확인)'}
