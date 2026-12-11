"""CART_SIGNAL V4.18~V4.23 읽기 전용 로컬 데이터 통합 진단.

실제 프로젝트의 분석 함수를 호출한다. 마케터 승인/발송/공개/DB 쓰기는 수행하지 않는다.
마케터 선택은 기능 검증용 임시값이며 Slack 승인과 동일하지 않다.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _json_default(value):
    from datetime import date
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if hasattr(value, 'item'):
        return value.item()
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f'직렬화할 수 없는 값: {type(value).__name__}')


def _save_json(path: Path, content: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content, ensure_ascii=False, indent=2, default=_json_default), encoding='utf-8')


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _parse_colors(value):
    colors = list(dict.fromkeys(x.strip() for x in str(value).split(',') if x.strip()))
    _require(bool(colors), '색상 1개 이상 지정 필요')
    return colors


def _market(category: str, subtype: str):
    from agent_system.common_tools.external_data.category_market import build_category_market
    from agent_system.tools.campaign.musinsa_ranked_evidence import load_ranked_evidence
    result = build_category_market(category)
    ranked = load_ranked_evidence(category, subtype)
    market = result['category_market']
    market['ranked_evidence'] = ranked
    # 데이터 소스별 참조 행: 사용자 데이터 원문/개인정보는 결과 JSON에 저장하지 않는다.
    market['saved_rows'] = result['dataframe'].loc[
        result['dataframe']['source'].eq('musinsa')
    ].to_dict(orient='records')
    _require(market.get('sample_products', 0) > 0, '무신사 상품 표본이 없습니다.')
    _require(ranked.get('related_reviews', 0) >= 0, '관련 리뷰 수 오류')
    metrics = market.get('market_metrics') or {}
    _require(metrics.get('sample_products') == market['sample_products'], '무신사 상품 분모 불일치')
    return market


def _hm_and_products(category, subtype, colors, start, end):
    from agent_system.common_tools.local_data.campaign_period import load_period_plan
    from agent_system.tools.campaign.product_selection_tools import (
        load_purchase_inputs, choose_products, purchase_candidates,
    )
    from agent_system.tools.campaign.subtype_selection import build_inventory
    from agent_system.tools.campaign.period_context import scope_days, scope_text
    plan = load_period_plan(start, end)
    _require(scope_days(plan, 'core') is not None, '검증된 핵심 기간이 없습니다.')
    articles, purchases = load_purchase_inputs(period_plan=plan, scope='core')
    _require(not articles.empty and not purchases.empty, 'H&M 상품 또는 구매 데이터가 없습니다.')
    inventory = build_inventory(category, articles, purchases)
    _require(subtype in inventory, f'{subtype} 유형의 거래 근거가 없습니다.')
    for k, item in inventory.items():
        total = sum(c['purchases'] for c in item['colors']) + item['unknown_color_purchases']
        _require(total == item['purchases'], f'{k} 색상별 구매수 합계 불일치')
        _require(all(c['article_count'] >= 1 and 0 <= c['purchase_share_percent'] <= 100
                     for c in item['colors']), f'{k} 색상별 상품 수 또는 비중 오류')
    rows = choose_products(articles, purchases, category, limit=5, subtype=subtype, colors=colors)
    _require(not rows.empty, '검증된 자동 승인 후보가 없습니다. 유형/색상 조건을 재검토하세요.')
    _require(set(colors).issubset(set(rows['colour_group_name'])), '선택 색상별 승인 가능 후보가 부족합니다.')
    _require(rows['suitability_status'].eq('rule_matched').all(), '검토 필요 유형이 자동 후보에 포함됨')
    _require(rows['article_id'].astype(str).str.fullmatch(r'\d{10}').all(), '상품 ID 형식 오류')
    raw = purchase_candidates(articles, purchases, category, subtype=subtype, colors=colors)
    _require(set(rows['article_id']).issubset(set(raw['article_id'])), '후보가 원본 조회 결과에 없음')
    records = rows.to_dict(orient='records')
    for item in records:
        item['analysis_period'] = scope_text(plan)
    return plan, inventory, records


def _selling_and_copy(category, subtype, colors, plan, products, market):
    from agent_system.tools.content.selling_point_tools import build_summary
    from agent_system.tools.content.copy_tools import generate_candidates, validate_candidates
    ids = [str(p['article_id']) for p in products]
    campaign = {'values': {'category': category, 'subtype': subtype, 'colors': colors,
                           'products': ', '.join(ids)}}
    run = {'period_plan': plan, 'category_market': market,
           'verified_candidate_rows': products}
    details = {'available': True, 'data': {'rows': products}}
    result = build_summary(run, campaign, details)
    summary = result['campaign_summary']
    _require(summary['ids'] == ids, '소구점 단계에서 상품 ID가 변경됨')
    _require(all(set(c['matched']).issubset(set(ids)) for c in summary['candidates']),
             '소구점 근거에 다른 Run 상품 ID가 포함됨')
    _require(all(c['scope'] != 'partial' or c['label'].startswith('상품별') for c in summary['candidates']),
             '일부 상품 소구점에 한정 안내 없음')
    _require(all(set(c['hm_matched_ids']).issubset(set(ids)) for c in summary['cross_evidence']),
             '교차 소구점 상품 ID가 현재 상품과 불일치')
    # 사용자 결정과 구분되는 모의 선택: 첫 공통 후보 1개를 검증 목적으로 사용한다.
    commons = [c for c in summary['candidates'] if c['scope'] == 'common']
    _require(bool(commons), '공통 소구점이 없으므로 카피 자동 검증을 중단합니다.')
    point = commons[0]['label']
    campaign['values']['selling_points'] = json.dumps({'points': [point]}, ensure_ascii=False)
    package = generate_candidates(summary, campaign)
    verified = validate_candidates(package, summary, campaign)
    _require(len(verified['candidates']) == 3, '헤드라인 후보가 3안이 아닙니다.')
    _require(len(verified.get('keywords') or []) == 5, '키워드가 5개가 아닙니다.')
    _require(all(len(c.get('subcopies') or []) == 2 for c in verified['candidates']),
             '서브 카피가 안별 2개가 아닙니다.')
    _require(verified['ids'] == ids, '카피 생성 중 확정 대상 상품 변경')
    return summary, verified, {'points': [point], 'status': 'simulation_only_not_approved'}


def execute(args):
    out = Path(args.output).expanduser().resolve()
    # audit_output 아래 새 파일만 생성한다. 기존 결과를 덮어쓰지 않도록 실행마다 폴더 구분.
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    folder = out / f'integration_{stamp}_{os.getpid()}'
    folder.mkdir(parents=True, exist_ok=False)
    summary = {'mode': 'read_only_local_diagnostics', 'real_approval': False,
               'customer_targeting': 'not_run', 'message_send': 'not_run',
               'report_export': 'not_run_requires_approval',
               'conditions': {'category': args.category, 'subtype': args.subtype,
                              'colors': _parse_colors(args.colors),
                              'campaign_start': args.start, 'campaign_end': args.end},
               'stages': {}}
    try:
        colors = summary['conditions']['colors']
        print('[1/3] 무신사·네이버 실제 CSV 분석')
        market = _market(args.category, args.subtype)
        ranked = market['ranked_evidence']
        market_public = {'sample_products': market['sample_products'],
                         'sample_reviews': market['sample_reviews'],
                         'metrics': market.get('market_metrics'),
                         'naver_metrics': market.get('naver_metrics'),
                         'related_products': ranked.get('related_products'),
                         'related_reviews': ranked.get('related_reviews'),
                         'aspects': ranked.get('aspects')}
        _save_json(folder / 'market_summary.json', market_public)
        summary['stages']['market'] = {'status': 'PASS',
                                       'products': market['sample_products'],
                                       'linked_reviews': market['sample_reviews']}
        print('[2/3] H&M 읽기 전용 DB·기간·상품 적합성 분석')
        plan, inventory, products = _hm_and_products(
            args.category, args.subtype, colors, args.start, args.end)
        safe_products = [{k: p.get(k) for k in ('article_id','prod_name','colour_group_name',
                        'winter_online_purchases','winter_online_customers',
                        'suitability_status','suitability_reason')} for p in products]
        _save_json(folder / 'hm_summary.json', {'period_plan': plan,
                    'selected_subtype_inventory': inventory[args.subtype],
                    'candidate_products': safe_products,
                    'note': '실제 과거 온라인 구매 기록이며 현재 판매량/재고 아님'})
        summary['stages']['hm_products'] = {'status': 'PASS', 'count': len(products),
                        'purchases_sum': sum(int(p['winter_online_purchases']) for p in products)}
        print('[3/3] 소구점 교차 근거·카피 생성 검증 (승인 아님)')
        selling, copy, simulation = _selling_and_copy(
            args.category, args.subtype, colors, plan, products, market)
        _save_json(folder / 'selling_points_summary.json', {
            'candidate_count': selling['candidate_count'],
            'candidates': [{k: c.get(k) for k in ('label','scope','aspect','matched','evidence_type')}
                           for c in selling['candidates']],
            'cross_evidence': selling.get('cross_evidence'),
            'simulated_selection': simulation})
        _save_json(folder / 'copy_simulation.json', {
            'candidates': copy['candidates'], 'keywords': copy.get('keywords'),
            'status': 'validated_draft_not_marketer_approved'})
        summary['stages']['selling_copy'] = {'status': 'PASS',
                     'candidates': selling['candidate_count'],
                     'cross_evidence': len(selling.get('cross_evidence', [])),
                     'headline_options': len(copy['candidates'])}
        print('모든 실제 데이터 기반 읽기 전용 검증 PASS (승인·발송·보고서 생성 미수행)')
        return 0
    except Exception as exc:
        summary['error'] = {'type': type(exc).__name__, 'message': str(exc),
                            'failed_after': list(summary['stages'])}
        print(f'검증 중단: {type(exc).__name__}: {exc}', file=sys.stderr)
        if args.traceback:
            traceback.print_exc()
        return 1
    finally:
        summary['output_folder'] = str(folder)
        _save_json(folder / 'integration_summary.json', summary)
        print(f'결과: {folder / "integration_summary.json"}')


def main(argv=None):
    parser = argparse.ArgumentParser(description='실제 Mac 데이터로 V4.18~V4.23 읽기 전용 분석 검증')
    parser.add_argument('--category', default='아우터')
    parser.add_argument('--subtype', default='경량패딩')
    parser.add_argument('--colors', default='Black,Greenish Khaki')
    parser.add_argument('--start', default='2026-12-13', help='운영 예정 시작일 (데이터 검증용 예시 기본값)')
    parser.add_argument('--end', default='2027-01-12', help='운영 예정 종료일 (데이터 검증용 예시 기본값)')
    parser.add_argument('--output', default=str(ROOT / 'audit_output' / 'integration'))
    parser.add_argument('--traceback', action='store_true')
    return execute(parser.parse_args(argv))


if __name__ == '__main__':
    raise SystemExit(main())
