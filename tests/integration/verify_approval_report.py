"""V4.26 승인→검증→Word 연결 진단. 발송/Slack/승인 저장 없이 실행.

기본 모드는 합성 승인 fixture와 LLM 대역으로 안전하게 검증한다.
--live-llm 은 명시적으로만 호출한다 (API 비용 발생 가능).
"""
from __future__ import annotations

import argparse
import copy
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

# 스크립트를 직접 실행해도 프로젝트 루트 모듈을 찾도록 설정
PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from agent_system.tools.reporting.builders import build_campaign_report
from agent_system.tools.reporting.writers import write_docx
from agent_system.validation.campaign_evidence_gate import validate_approved_copy_for_report
from agent_system.validation.semantic_campaign_validator import review_campaign_copy


def fixture():
    """실제 승인 기록이 아닌, 검증 전용 합성 예시."""
    ids = ['0775825001', '0700429001']
    colors = ['Black', 'Greenish Khaki']
    points = ['색상별 스타일링 선택', '상품별 · 안감이 명시된 아우터']
    options = []
    for index in range(1, 4):
        texts = [f'블랙과 카키를 소개하는 겨울 스타일 {index}', f'다른 디테일을 비교하는 겨울 스타일 {index}']
        options.append({'number': index, 'headline': f'겨울의 취향 {index}',
                        'description': texts[0], 'subcopies': texts, 'basis': points, 'verified': True})
    keywords = ['윈터 워드로브', '색상 선택', '겨울 무드', '상품 비교', '일상 스타일']
    package = {'ids': ids, 'points': points, 'subtype': '경량패딩', 'colors': colors,
               'candidates': options, 'keywords': keywords, 'status': 'verified',
               'product_cards': [
                   {'article_id': ids[0], 'copy': '상품별 · 안감이 명시된 아우터'},
                   {'article_id': ids[1], 'copy': '색상별 스타일링 선택'}]}
    summary = {'ids': ids, 'candidates': [
        {'label': points[0], 'scope': 'common', 'matched': {ids[0]: 'Black', ids[1]: 'Greenish Khaki'}},
        {'label': points[1], 'scope': 'partial', 'matched': {ids[0]: 'Lined'}}]}
    page = {'number': 2, 'headline': options[1]['headline'], 'subcopies': options[1]['subcopies'],
            'keywords': keywords, 'article_ids': ids, 'colors': colors, 'subtype': '경량패딩'}
    campaign = {'values': {'products': ', '.join(ids), 'category': '아우터', 'subtype': '경량패딩',
                           'colors': colors, 'theme': '아우터 컬렉션',
                           'selling_points': json.dumps({'points': points}, ensure_ascii=False),
                           'page': json.dumps(page, ensure_ascii=False)}}
    run = {'campaign_summary': summary, 'copy_package': package, 'verified_candidate_rows': [
        {'article_id': ids[0], 'prod_name': 'Judge Judy Padded', 'colour_group_name': colors[0], 'winter_online_purchases': 285},
        {'article_id': ids[1], 'prod_name': 'Arnica Padded Jacket', 'colour_group_name': colors[1], 'winter_online_purchases': 34}]}
    return run, campaign


def _doc_text(path: Path):
    from docx import Document
    doc = Document(str(path))
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        parts.extend(cell.text for row in table.rows for cell in row.cells)
    return '\n'.join(parts)


def diagnose(output_dir: Path, *, live_llm=False):
    """보고서 사본과 JSON 결과만 출력. 영구 승인·메시지 발송 없음."""
    run, campaign = fixture()
    checks = {}
    checks['evidence'] = validate_approved_copy_for_report(run, campaign)['passed']

    # LLM 실행 모드에서 API 호출까지 확인하되, 실제 승인 상태는 변경하지 않는다.
    if live_llm:
        semantic = review_campaign_copy(run['copy_package'], run['campaign_summary'], campaign, mode='required')
        checks['semantic'] = semantic['semantic_status'] == 'passed'
        semantic_label = 'real_llm_passed'
    else:
        response = lambda _: json.dumps({'passed': True, 'reasons': ['합성 테스트 승인']}, ensure_ascii=False)
        semantic = review_campaign_copy(run['copy_package'], run['campaign_summary'], campaign,
                                        mode='required', invoke=response)
        checks['semantic'] = semantic['semantic_status'] == 'passed'
        semantic_label = 'stub_only_not_real_llm'

    # 다른 Run 상품 ID 또는 승인 문구 변경 시 PDF/Word용 생성 검증을 차단해야 한다.
    other = copy.deepcopy(campaign)
    other['values']['products'] = '0999999999'
    checks['other_run_blocked'] = not validate_approved_copy_for_report(run, other)['passed']
    tampered = copy.deepcopy(campaign)
    page = json.loads(tampered['values']['page'])
    page['subcopies'][0] = '승인되지 않은 다른 문구'
    tampered['values']['page'] = json.dumps(page, ensure_ascii=False)
    checks['tampered_copy_blocked'] = not validate_approved_copy_for_report(run, tampered)['passed']

    # Word를 실제로 파일에 작성하고 다시 열어 내용 일치를 검증한다.
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / 'v426_synthetic_approval_report.docx'
    document = build_campaign_report(campaign, run, [], now=datetime(2026, 11, 22, tzinfo=timezone.utc))
    write_docx(document, report_path)
    contents = _doc_text(report_path)
    page = json.loads(campaign['values']['page'])
    checks['docx_exists'] = report_path.is_file() and report_path.stat().st_size > 0
    checks['docx_headline'] = page['headline'] in contents
    checks['docx_subcopies'] = all(x in contents for x in page['subcopies'])
    checks['docx_keywords'] = all(x in contents for x in page['keywords'])
    checks['docx_products'] = all(x in contents for x in run['copy_package']['ids'])
    checks['docx_target_blank'] = '추후 입력' in contents and '발송' in contents

    result = {'passed': all(checks.values()), 'checks': checks, 'semantic_mode': semantic_label,
              'fixture': 'synthetic_not_marketer_approved', 'report_path': str(report_path),
              'customer_selection': 'not_run', 'message_send': 'not_run', 'slack': 'not_run'}
    summary_path = output_dir / 'v426_validation_summary.json'
    summary_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return result


def main():
    parser = argparse.ArgumentParser(description='V4.26 승인·LLM 검증·Word 연결 진단')
    parser.add_argument('--output', default='audit_output/integration/v426_approval_report')
    parser.add_argument('--live-llm', action='store_true', help='실제 외부 LLM 호출 (비용 발생 가능)')
    args = parser.parse_args()
    try:
        result = diagnose(Path(args.output), live_llm=args.live_llm)
    except Exception as exc:
        print(f'FAIL: {type(exc).__name__}: {exc}')
        raise SystemExit(1) from exc
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result['passed'] else 1)


if __name__ == '__main__':
    main()
