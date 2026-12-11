from copy import deepcopy
import pytest
from agent_system.tools.content import segment_copy_tools as copy41; from agent_system.tools.targeting import prediction_tools as target39
from agent_system.tools.execution import recipient_tools as recipient; from agent_system.tools.execution import attachment_tools as delivery
from agent_system.tools.execution.delivery_session import resolve
from test_cart_segment_copy import case
from test_cart_repeat_delivery import case as delivery_case, prepare, send


def approved_run(case):
    run, campaign = case
    run['segment_copy_r41'] = copy41.generate(run, campaign)
    run['segment_copy_r41'] = copy41.handle(copy41.PREFIX+'approve',run,campaign)
    return run,campaign


def test_actual_completion_and_repeat(case, delivery_case):
    run,campaign=approved_run(case)
    root,event,_,pdf,png,calls=delivery_case
    selected=target39.confirmed_for_report(run,campaign)
    summary=target39.email_summary(run,selected)
    recipient.register_campaign_report(root,event,summary)
    recipient.mark_pdf_ready(root,event,pdf)
    delivery.register_png(root,event,png,'initial')
    first=prepare(root,event)
    assert '전송했습니다' in send(root,event,first)
    completed=target39.complete_after_report(run,campaign,recipient._read_state(root,event),first['nonce'])
    assert completed and completed['status']=='done' and not target39.active(completed)
    before=deepcopy(completed)
    cross=dict(event,thread_ts='3')
    # Slack 자연어 요청 및 승인 버튼에서 사용하는 실제 검증 함수.
    assert copy41.approved(completed,campaign)
    resolve(root,cross,target39.email_summary(completed,selected))
    delivery.register_png(root,cross,png,'replacement')
    assert recipient.matches_campaign_report(root,cross,summary)
    second=prepare(root,cross,'과장')
    assert copy41.approved(completed,campaign)
    assert recipient._read_state(root,cross)['target']['segment_copy_hash']==summary['segment_copy_hash']
    assert '전송했습니다' in send(root,cross,second)
    assert len(calls)==2 and completed==before
    assert '이미 발송 완료' in send(root,event,first)
    assert len(calls)==2


@pytest.mark.parametrize('mutation',['cancelled','unsent','other_run','changed_campaign','tampered','review','changed_target','bad_hash'])
def test_invalid_reuse(case,mutation):
    run,campaign=approved_run(case)
    run.update(status='done',report_sent_r39={'request_id':'old'})
    if mutation=='cancelled':run['status']='cancelled'
    elif mutation=='unsent':run.pop('report_sent_r39')
    elif mutation=='other_run':run['run_id']='other'
    elif mutation=='changed_campaign':campaign['values']['colors']='White'
    elif mutation=='tampered':run['segment_copy_r41']['rows']['core']['headline']='변조'
    elif mutation=='review':run['segment_copy_r41']['status']='review'
    elif mutation=='changed_target':run['campaign_target_r39']['groups'][0]['count']+=1
    elif mutation=='bad_hash':run['segment_copy_r41']['approved_hash']='invalid'
    assert copy41.approved(run,campaign) is None


def test_completed_mutations_still_blocked(case):
    run,campaign=approved_run(case)
    run.update(status='done',report_sent_r39={'request_id':'old'})
    assert copy41.approved(run,campaign)
    for fn in (lambda:copy41.generate(run,campaign),lambda:copy41.handle('교차판매 제목을 "새 문구"로 바꿔줘',run,campaign),lambda:copy41.handle(copy41.PREFIX+'approve',run,campaign)):
        with pytest.raises(ValueError):fn()
    assert not copy41.action_valid(run,{'run_id':run['run_id'],'command':'approve','token':'old'})
