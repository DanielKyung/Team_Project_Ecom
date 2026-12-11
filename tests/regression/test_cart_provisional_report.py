"""타깃 모델 우회 보고서 초안의 근거와 실행 경계 테스트."""
import json
from agent_system.tools.reporting.campaign_report_tools import build_draft
from agent_system.orchestrator.tools import workflow
from agent_system.workflows.trend_planning.workflow import WORKFLOW


def example():
    ids = ['0775825001', '0837810001']
    campaign = {'values': {
        'category': '아우터', 'subtype': '경량패딩', 'colors': 'Black, Greenish Khaki',
        'products': ', '.join(ids),
        'selling_points': json.dumps({'points': ['색상별 스타일링 선택', '상품별 디자인 상세 비교']}, ensure_ascii=False),
        'page': json.dumps({'number': 3, 'headline': '색상은 취향대로, 디자인은 꼼꼼하게 — 경량패딩 컬렉션'}, ensure_ascii=False),
    }}
    run = {'run_id': 'test-run', 'workflow': 'trend_planning', 'status': 'paused',
           'step_index': next(i for i, (_, step) in enumerate(WORKFLOW.steps()) if step.no == 17),
           'verified_candidate_rows': [
               {'article_id': ids[0], 'prod_name': '제품 A', 'colour_group_name':'Black', 'winter_online_purchases':302},
               {'article_id': ids[1], 'prod_name': '제품 B', 'colour_group_name':'Greenish Khaki', 'winter_online_purchases':218},
           ]}
    return run, campaign


def test_report_is_draft_not_target_result():
    run, campaign = example()
    report = build_draft(run, campaign)
    assert '승인된 완성형 카피:\n색상은 취향대로, 디자인은 꼼꼼하게 — 경량패딩 컬렉션' in report
    assert '과거 겨울 온라인 구매 302건' in report
    assert '실제 고객 점수' in report and '미확정' in report
    assert '고객별 메시지 발송은 금지' in report
    assert '발송 완료' not in report


def test_command_does_not_advance_stage():
    run, campaign = example()
    text, changed, resume = workflow.handle_command('기획전 보고서 초안 작성해줘', run, campaign)
    assert not resume
    assert changed['step_index'] == run['step_index']
    assert changed['status'] == 'paused'
    assert changed['report_draft']['status'] == 'review'
    assert '기획전 운영 제안서 초안' in text


def test_command_blocked_before_page_approval():
    run, campaign = example()
    run['status'] = 'waiting_input'
    run['waiting_key'] = 'page'
    msg, changed, resume = workflow.handle_command('기획전 보고서 초안 작성해줘', run, campaign)
    assert '대표 문구를 확정한 뒤' in msg
    assert changed is None and resume is False
