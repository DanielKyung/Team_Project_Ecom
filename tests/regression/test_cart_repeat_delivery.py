from concurrent.futures import ThreadPoolExecutor
from threading import Event
from pathlib import Path
from io import BytesIO
import pytest
from PIL import Image
from agent_system.tools.execution import recipient_tools as r; from agent_system.tools.execution import attachment_tools as d; from agent_system.tools.execution import mail_tools as mail; from agent_system.tools.execution import delivery_workflow as workflow; from agent_system.tools.execution import mail_copy_tools as c
from agent_system.tools.execution.delivery_session import resolve
from agent_system.tools.targeting import prediction_tools as target

@pytest.fixture
def case(tmp_path, monkeypatch):
    for role,key in d.ROLE_KEYS.items():
        monkeypatch.setenv('CART_RECIPIENT_'+key+'_EMAIL',key.lower()+'@example.com')
    monkeypatch.setattr(c,'_llm',lambda _: (_ for _ in ()).throw(RuntimeError('offline')))
    event={'channel':'C','user':'U','thread_ts':'1','ts':'1'}
    summary={'kind':'r39','run_id':'A','fingerprint':'fp','segment_copy_hash':'copy','source_date':'2020-09-23','groups':[{'name':'core','count':2}], 'candidate_count':2,'preview_count':2,'control_count':0,'total_scored_customers':10,'selection_basis':'R40 test','scope_label':'Jacket','campaign_theme':'경량패딩'}
    r.register_campaign_report(tmp_path,event,summary)
    pdf=tmp_path/'report.pdf';pdf.write_bytes(b'%PDF-test');r.mark_pdf_ready(tmp_path,event,pdf)
    stream=BytesIO();Image.new('RGB',(4,4)).save(stream,format='PNG');png=stream.getvalue();d.register_png(tmp_path,event,png,'old')
    calls=[]
    def send(path,**kwargs):
        record=workflow.load_review(path);calls.append(record);return {'request_id':record['request_id']}
    monkeypatch.setattr(mail,'send_team_approval',send)
    return tmp_path,event,summary,pdf,png,calls

def prepare(root,e,role='팀장'):
    result=r.start_recipient_confirmation(role+'님께 보내줘',e,root)
    assert result.get('recipient_confirmation'),result
    r.confirm_recipient(root,e,result['recipient_confirmation']['nonce'],True)
    return d.prepare_send(root,e)

def send(root,e,p):
    return r.confirm_recipient(root,e,p['nonce'],True,final=True)

def test_repeat_same_and_other_role(case):
    root,e,s,pdf,png,calls=case
    a=prepare(root,e);assert '전송했습니다' in send(root,e,a)
    cross=dict(e,thread_ts='2');resolve(root,cross,s)
    b=prepare(root,cross,'과장');assert a['delivery_request_id']!=b['delivery_request_id']
    assert '이미 발송 완료' in send(root,e,a);assert len(calls)==1
    assert '전송했습니다' in send(root,cross,b)
    c2=prepare(root,cross);assert '전송했습니다' in send(root,cross,c2)
    state=r._read_state(root,e)
    assert [x['person']['role'] for x in state['delivery_history']]==['팀장','과장','팀장']
    assert len({x['request_id'] for x in state['delivery_history']})==3
    assert all(x['status']=='SENT' for x in state['delivery_history'])
    assert len({x['report_pdf_sha256'] for x in calls})==1
    assert calls[0]['mail_body']!=calls[1]['mail_body']

def test_replace_after_send_and_stale_approval(case):
    root,e,s,pdf,png,calls=case
    a=prepare(root,e);send(root,e,a)
    pdf.write_bytes(b'%PDF-new');r.mark_pdf_ready(root,e,pdf)
    stream=BytesIO();Image.new('RGB',(3,3),'red').save(stream,format='PNG');d.register_png(root,e,stream.getvalue(),'new')
    b=prepare(root,e);assert b['pdf_hash']!=a['pdf_hash'] and b['png_hash']!=a['png_hash']
    assert '이미 발송 완료' in send(root,e,a)
    assert len(calls)==1;send(root,e,b);assert len(calls)==2
    assert Path(calls[0]['report_pdf_path']).read_bytes()==b'%PDF-test'
    assert Path(calls[1]['report_pdf_path']).read_bytes()==b'%PDF-new'

def test_legacy_migration(case):
    root,e,s,pdf,png,calls=case
    a=prepare(root,e);state=r._read_state(root,e);state['pending']['status']='SENT';state['report_sent']={'at':r._now(),'request_id':'legacy'};state.pop('delivery_history',None);r._write_state(root,e,state)
    b=prepare(root,e,'대리');assert '이미 발송 완료' in send(root,e,a);send(root,e,b)
    hist=r._read_state(root,e)['delivery_history'];assert hist[0]['request_id']=='legacy' and hist[0]['legacy'];assert len(hist)==2

def test_sending_lock_and_uncertain(case,monkeypatch):
    root,e,s,pdf,png,calls=case
    a=prepare(root,e);entered=Event();release=Event()
    def uncertain(path,**kwargs):
        calls.append(path);entered.set();assert release.wait(5);raise TimeoutError('unknown')
    monkeypatch.setattr(mail,'send_team_approval',uncertain)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(send,root,e,a)
        try:
            assert entered.wait(5)
            assert '처리 중' in send(root,e,a)
            assert not r.start_recipient_confirmation('과장님께 보내줘',e,root).get('recipient_confirmation')
            with pytest.raises(ValueError):d.register_png(root,e,png,'new')
            with pytest.raises(ValueError):r.mark_pdf_ready(root,e,pdf)
            with pytest.raises(ValueError):r.create_recipient_choice(root,e)
        finally:release.set()
        assert '확정할 수 없습니다' in future.result()
    assert len(calls)==1 and r._delivery_busy(r._read_state(root,e))
    assert not r.start_recipient_confirmation('과장님께 보내줘',e,root).get('recipient_confirmation')

def test_choice_and_new_run(case):
    root,e,s,pdf,png,calls=case
    a=prepare(root,e);send(root,e,a)
    choice=r.create_recipient_choice(root,e)
    result=r.start_recipient_confirmation('사원님께 보내줘',e,root,choice_nonce=choice['nonce']);assert result.get('recipient_confirmation')
    assert not r.start_recipient_confirmation('대리님께 보내줘',e,root,choice_nonce=choice['nonce']).get('recipient_confirmation')
    b=prepare(root,e);r.register_campaign_report(root,e,dict(s,run_id='B',fingerprint='fpB'))
    state=r._read_state(root,e);assert not state.get('pdf') and not state.get('png') and not state.get('report_sent')
    assert '이전' in send(root,e,b);assert len(calls)==1
    with pytest.raises(ValueError):resolve(root,dict(e,thread_ts='4'),s)
    archived=[p for p in (r._private(root)/'threads').glob('*.json') if '"archived": true' in p.read_text()];assert len(archived)==1

def test_completed_run_eligible_but_cancelled_not():
    run={'workflow':'trend_planning','status':'done','page_preview':{'status':'approved'},'report_sent_r39':{'request_id':'old'}}
    assert target.delivery_allowed(run) and not target.active(run)
    assert not target.delivery_allowed(dict(run,status='cancelled'))
    assert not target.delivery_allowed(dict(run,report_sent_r39=None))

def test_owner_and_channel(case):
    root,e,s,pdf,png,calls=case
    a=prepare(root,e);send(root,e,a)
    for ev in (dict(e,user='V'),dict(e,channel='D',_r424_state_key=r._thread(e))):
        assert not r.start_recipient_confirmation('팀장님께 보내줘',ev,root).get('recipient_confirmation')
        with pytest.raises(ValueError):d.register_png(root,ev,png,'other')
    assert len(calls)==1

@pytest.mark.parametrize('attachments',['png','docx','both'])
def test_actual_slack_batch_after_sent(case,monkeypatch,attachments):
    from types import SimpleNamespace
    from slack_bot import SlackBridge
    from interfaces.slack import report_finalize as f
    root,e,s,pdf,png,calls=case
    a=prepare(root,e);send(root,e,a)
    event=dict(e,thread_ts='2',ts='2',text='<@BOT> 팀장님께 보내줘')
    order=[];posted=[];buttons=[]
    def word(client,event,file_info):
        order.append('docx');r.mark_pdf_ready(root,event,pdf);return True
    def image(client,event,file_info,*,defer=False):
        assert defer;order.append('png');d.register_png(root,event,png,'new');return True
    monkeypatch.setattr(f,'process_uploaded_docx',word);monkeypatch.setattr(f,'process_uploaded_png',image)
    monkeypatch.setattr(d,'post_buttons',lambda client,event,pending=None,**kwargs:buttons.append(pending))
    bridge=SimpleNamespace(base_dir=root,resolve_report_event=lambda event:resolve(root,event,s),runner=lambda q,event:r.start_recipient_confirmation(q,event,root))
    # 팀원 변경: 첨부 처리 본문(_r424_file_batch_run)과 결과 기록(_record_result)이 분리됨
    bridge._r424_file_batch_run=lambda c,ev,j:SlackBridge._r424_file_batch_run(bridge,c,ev,j)
    bridge._record_result=lambda *a,**k:None
    # 모델 설정(.env) 없이도 첨부 처리 흐름만 검사합니다.
    import env.model_settings as ms
    from contextlib import nullcontext
    monkeypatch.setattr(ms,'model_request',lambda:nullcontext())
    client=SimpleNamespace(chat_postMessage=lambda **kwargs:posted.append(kwargs['text']))
    jobs=[(word,{})] if attachments=='docx' else [(image,{})] if attachments=='png' else [(word,{}),(image,{})]
    SlackBridge._r424_file_batch(bridge,client,event,jobs)
    assert order==(['docx','png'] if attachments=='both' else [attachments])
    assert len(buttons)==1 and buttons[0]['status']=='AWAITING_CONFIRMATION' and not any('파일 처리 실패' in x for x in posted)
    assert len(calls)==1
    r.confirm_recipient(root,event,buttons[0]['nonce'],True)
    p=d.prepare_send(root,event);assert d.prepare_send(root,event)['nonce']==p['nonce']
    send(root,event,p);assert len(calls)==2
