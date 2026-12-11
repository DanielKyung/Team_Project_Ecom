"""R38: 페이지 승인과 타깃 분석 시작을 분리하는 상태 계약."""
from copy import deepcopy

from agent_system.orchestrator.tools.target_start import approve_preview, start_targeting, target_start_intent, waiting_for_target_start
from interfaces.slack.message_policy import simplify_page_preview_text


def context():
    preview = {'status': 'review', 'revision': 1,
               'current': {'image_path': 'visualization_output/page_previews/run/page_preview_r1.png'},
               'selected_copy': {'number': 3}, 'history': []}
    run = {'workflow': 'trend_planning', 'run_id': 'run', 'step_index': 15,
           'status': 'waiting_input', 'waiting_key': 'page', 'page_preview': preview,
           'campaign_summary': {'ids': ['123']}, 'copy_package': {'status': 'verified'}}
    campaign = {'values': {'products': '123', 'page': '{"number":3}'}}
    return run, preview, campaign


def test_approval_preserves_preview_and_pauses():
    run, preview, _ = context()
    original = deepcopy(run)
    approved = approve_preview(run, preview, 16)
    assert waiting_for_target_start(approved)
    assert approved['step_index'] == 16 and approved['run_id'] == run['run_id']
    assert approved['page_preview'] == {**preview, 'status': 'approved'}
    assert approved['campaign_summary'] == run['campaign_summary']
    assert approved['copy_package'] == run['copy_package']
    assert run == original


def test_natural_requests():
    for text in ('고객 선정하자', '타깃 분석해줘', '이번 기획전에 맞는 고객 찾아줘',
                 '구매 가능성이 높은 고객을 추천해줘', '이제 누구한테 마케팅할지 정해보자',
                 '고객 타깃 선정해줘', '타겟 분석 시작해줘', '다음 단계 진행해줘',
                 '계속 진행해줘', '워크플로 계속'):
        assert target_start_intent(text), text
    for text in ('안녕', '승인', '고객 타깃 분석하지 말아줘', '타깃 분석 결과 보여줘',
                 '타깃 선정 기준이 뭐야?', '타깃 분석할까요?', '보고서 만들어줘', '워크플로 취소'):
        assert not target_start_intent(text), text


def test_start_only_after_approval_and_only_once():
    run, preview, campaign = context()
    assert start_targeting(run, campaign, {}, '고객 선정하자') == (None, '')
    approved = approve_preview(run, preview, 16)
    original = deepcopy(approved)
    assert start_targeting(approved, campaign, {}, '안녕') == (None, '')
    started, notice = start_targeting(approved, campaign, {}, '고객 선정하자')
    assert not notice and started['status'] == 'running'
    assert started['target_start_pending'] is False
    assert started['page_preview'] == approved['page_preview']
    assert started['step_index'] == approved['step_index']
    assert approved == original
    assert start_targeting(started, campaign, {}, '고객 선정하자') == (None, '')


def test_pending_approval_and_missing_values_block():
    run, preview, campaign = context()
    approved = approve_preview(run, preview, 16)
    for values, pending in ((campaign, {'title': 'other'}), ({}, {})):
        updated, notice = start_targeting(approved, values, pending, '고객 선정하자')
        assert updated is None and notice
        assert waiting_for_target_start(approved)


def test_slack_approval_notice_has_no_duplicate_status():
    from agent_system.orchestrator.tools.target_start import WAIT_NOTICE
    text = WAIT_NOTICE + '\n[진행 중인 워크플로] 17단계 대기 중'
    assert simplify_page_preview_text(text) == WAIT_NOTICE
    assert simplify_page_preview_text('일반 분석 결과') == '일반 분석 결과'


def test_orchestrator_approval_then_explicit_start(monkeypatch):
    from langchain_core.messages import HumanMessage
    from agent_system.orchestrator.orchestrator import orchestrator_node
    from agent_system.tools.content import page_preview_tools as campaign_page
    from agent_system.workflows.trend_planning.workflow import WORKFLOW

    run, preview, campaign = context()
    monkeypatch.setattr(campaign_page, 'migrate_preview_paths', lambda value, run_id: deepcopy(value))
    step17 = next(i for i, (_, step) in enumerate(WORKFLOW.steps()) if step.no == 17)
    run['step_index'] = step17 - 1

    def call(question, current_run):
        return orchestrator_node({'messages': [HumanMessage(content=question)],
                                  'user_question': question, 'campaign': campaign,
                                  'workflow_run': current_run, 'pending_approval': {},
                                  'last_activity_at': ''})

    blocked = call('고객 선정하자', run)
    assert blocked['turn_type'] == 'chitchat' and 'workflow_run' not in blocked
    approved = call('__cart_page_preview__:approve', run)
    assert approved['turn_type'] == 'chitchat'
    next_run = approved['workflow_run']
    assert waiting_for_target_start(next_run) and next_run['step_index'] == step17
    assert next_run['page_preview']['status'] == 'approved'
    started = call('고객 타깃 선정해줘', next_run)
    assert started['turn_type'] == 'workflow'
    assert started['workflow_run']['status'] == 'running'
    assert started['workflow_run']['page_preview'] == next_run['page_preview']
    repeated = call('고객 타깃 선정해줘', started['workflow_run'])
    assert repeated['turn_type'] == 'chitchat' and 'workflow_run' not in repeated
