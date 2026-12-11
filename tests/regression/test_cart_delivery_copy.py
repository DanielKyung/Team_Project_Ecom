from io import BytesIO
from pathlib import Path
import pytest
from PIL import Image
from agent_system.tools.execution import recipient_tools as r; from agent_system.tools.execution import attachment_tools as d; from agent_system.tools.execution import mail_copy_tools as c; from agent_system.tools.execution import mail_tools as mail; from agent_system.tools.execution import delivery_workflow as workflow
from agent_system.tools.execution.delivery_session import resolve
from agent_system.orchestrator.tools.report import detect

@pytest.fixture
def sample(tmp_path,monkeypatch):
    for key in d.ROLE_KEYS.values(): monkeypatch.setenv('CART_RECIPIENT_'+key+'_EMAIL','team@example.com')
    monkeypatch.setattr(c,'_llm',lambda payload: (_ for _ in ()).throw(RuntimeError('offline')))
    evt={'channel':'C','user':'U','thread_ts':'1','ts':'1'}
    summary={'kind':'r39','run_id':'runA','fingerprint':'fpA','segment_copy_hash':'hashA','source_date':'2020-09-23','groups':[{'name':'핵심 타깃','count':2}], 'candidate_count':2,'preview_count':2,'control_count':0,'total_scored_customers':10,'selection_basis':'R40 test','scope_label':'Jacket','campaign_theme':'경량패딩'}
    r.register_campaign_report(tmp_path,evt,summary)
    pdf=tmp_path/'f.pdf';pdf.write_bytes(b'%PDF-test')
    b=BytesIO();Image.new('RGB',(4,4)).save(b,format='PNG')
    return tmp_path,evt,summary,pdf,b.getvalue()

@pytest.mark.parametrize('order',['pdf_png','png_pdf','recipient_first','png_recipient_pdf','pdf_recipient_png'])
def test_attachment_orders(sample,order):
    root,e,s,pdf,png=sample
    def confirm():
        p=r.start_recipient_confirmation('팀장님께 보내줘',e,root)['recipient_confirmation']
        r.confirm_recipient(root,e,p['nonce'],True)
    for step in {'pdf_png':['pdf','png','confirm'],'png_pdf':['png','pdf','confirm'],'recipient_first':['confirm','pdf','png'],'png_recipient_pdf':['png','confirm','pdf'],'pdf_recipient_png':['pdf','confirm','png']}[order]:
        if step=='pdf':r.mark_pdf_ready(root,e,pdf)
        elif step=='png':d.register_png(root,e,png)
        else:confirm()
    p=d.prepare_send(root,e)
    assert p['status']=='AWAITING_SEND' and p['mail_hash']==c.digest(p['mail_draft'])

def test_png_preserves_confirmation(sample):
    root,e,s,pdf,png=sample;r.mark_pdf_ready(root,e,pdf)
    p=r.start_recipient_confirmation('팀장님께 보내줘',e,root)['recipient_confirmation']
    d.register_png(root,e,png);assert r._read_state(root,e)['pending']['nonce']==p['nonce']
    assert r.confirm_recipient(root,e,p['nonce'],True)=='수신자가 확인되었습니다.'

def test_current_run_other_thread_and_isolation(sample):
    root,e,s,pdf,png=sample
    second=dict(e,thread_ts='2',ts='2');resolve(root,second,s)
    r.mark_pdf_ready(root,second,pdf);assert r._read_state(root,e)['pdf']
    for other in [dict(e,user='other',thread_ts='3'),dict(e,channel='other',thread_ts='3')]:
        with pytest.raises(ValueError):resolve(root,other,s)
    with pytest.raises(ValueError):resolve(root,dict(e,thread_ts='3'),dict(s,run_id='runB'))
    newer=dict(s,run_id='runB',fingerprint='fpB');r.register_campaign_report(root,e,newer)
    assert not r._read_state(root,e).get('pdf')
    assert r._read_state(root,e)['target']['run_id']=='runB'
    with pytest.raises(ValueError):resolve(root,dict(e,thread_ts='3'),s)

def test_llm_roles_and_safe_fallback(sample,monkeypatch):
    _,_,s,_,_=sample; seen=[]
    def fake(p):
        seen.append(p);return {'subject':p['role']+' 검토 요청','intro':'자료를 전달드립니다.','closing':p['direction']+' 부탁드립니다.'}
    monkeypatch.setattr(c,'_llm',fake)
    drafts=[c.generate(s,role) for role in d.ROLE_KEYS]
    assert all(mode=='llm' for _,mode in drafts) and len({c.digest(x) for x,_ in drafts})==4
    assert [x['role'] for x in seen]==list(d.ROLE_KEYS)
    assert all('2명' in c.body(s,x) for x,_ in drafts)
    monkeypatch.setattr(c,'_llm',lambda p:{'subject':'할인 90%','intro':'x','closing':'y'})
    assert c.generate(s,'팀장')[1]=='fallback'

def test_edit_preview_and_exact_smtp(sample,monkeypatch):
    root,e,s,pdf,png=sample;r.mark_pdf_ready(root,e,pdf);d.register_png(root,e,png)
    p=r.start_recipient_confirmation('팀장님께 보내줘',e,root)['recipient_confirmation'];r.confirm_recipient(root,e,p['nonce'],True)
    old=d.prepare_send(root,e);new=d.revise_mail(root,e,'메일 제목을 “겨울 기획전 검토 요청”으로 바꿔줘')
    assert new['mail_draft']['subject']=='겨울 기획전 검토 요청' and old['nonce']!=new['nonce']
    calls=[];monkeypatch.setattr(mail,'send_team_approval',lambda path,**kw: calls.append(workflow.load_review(path)) or {'request_id':'sent'})
    r.confirm_recipient(root,e,old['nonce'],True,final=True);assert not calls
    r.confirm_recipient(root,e,new['nonce'],True,final=True);assert len(calls)==1
    assert calls[0]['mail_subject']==new['mail_draft']['subject'] and calls[0]['mail_body']==c.body(s,new['mail_draft'])
    r.confirm_recipient(root,e,new['nonce'],True,final=True);assert len(calls)==1

@pytest.mark.parametrize('text',['이번 기획전의 운영 제안서 초안을 만들어줘','기획전 제안서 작성해줘','기획전 보고서 만들어줘','운영 제안서 초안 작성해줘','워드 파일로 정리해줘'])
def test_report_routes(text):assert detect(text)

def test_no_report_on_delivery():assert not detect('기획전 보고서를 팀장님께 보내줘')
