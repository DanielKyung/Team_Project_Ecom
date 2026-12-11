from io import BytesIO
from pathlib import Path
import pytest
from PIL import Image
from agent_system.tools.execution import recipient_tools as r; from agent_system.tools.execution import attachment_tools as d; from agent_system.tools.execution import mail_tools as mail; from agent_system.tools.execution import delivery_workflow as workflow

@pytest.fixture
def case(tmp_path,monkeypatch):
    for key in d.ROLE_KEYS.values():
        monkeypatch.setenv('CART_RECIPIENT_'+key+'_EMAIL','team@example.com')
    monkeypatch.setenv('CART_APPROVAL_TEST_RECIPIENTS','old@example.com')
    evt={'channel':'C','thread_ts':'1','user':'U'}
    summary={'kind':'r39','run_id':'r','fingerprint':'f','segment_copy_hash':'s','source_date':'2020-09-23','groups':[{'name':'core','count':2}], 'candidate_count':2,'preview_count':2,'control_count':0,'total_scored_customers':10,'selection_basis':'R40 test','scope_label':'Jacket'}
    r.register_campaign_report(tmp_path,evt,summary)
    pdf=tmp_path/'report.pdf';pdf.write_bytes(b'%PDF-test');r.mark_pdf_ready(tmp_path,evt,pdf)
    stream=BytesIO();Image.new('RGB',(5,5)).save(stream,format='PNG')
    return tmp_path,evt,stream.getvalue()

def confirm(case):
    root,evt,_=case
    result=r.start_recipient_confirmation('팀장님께 보내줘',evt,root)
    nonce=result['recipient_confirmation']['nonce']
    r.confirm_recipient(root,evt,nonce,True)
    return nonce

def test_roles(case):
    root,_,_=case
    assert [r.load_recipient(root,x)['role'] for x in d.ROLE_KEYS]==list(d.ROLE_KEYS)
    with pytest.raises(ValueError): workflow._validate_address('old@example.com')

def test_credentials(monkeypatch):
    monkeypatch.setenv('CART_APPROVAL_SMTP_USER','a@example.com');monkeypatch.setenv('CART_APPROVAL_SMTP_PASSWORD','new')
    monkeypatch.setenv('CART_APPROVAL_IMAP_PASSWORD','old')
    assert mail._credentials('IMAP')==('a@example.com','new')

def test_two_stage(case,monkeypatch):
    root,evt,png=case; calls=[]
    monkeypatch.setattr(mail,'send_team_approval',lambda p,**kw: calls.append(workflow.load_review(p)) or {'request_id':'sent'})
    old=confirm(case); assert not calls and d.prepare_send(root,evt) is None
    d.register_png(root,evt,png,'f1'); pending=d.prepare_send(root,evt)
    r.confirm_recipient(root,evt,old,True);assert not calls
    r.confirm_recipient(root,evt,pending['nonce'],True,final=True)
    assert len(calls)==1 and Path(calls[0]['report_png_path']).read_bytes()==png
    r.confirm_recipient(root,evt,pending['nonce'],True,final=True);assert len(calls)==1

def test_png_replace(case):
    root,evt,png=case;confirm(case);d.register_png(root,evt,png,'1');p=d.prepare_send(root,evt)
    d.register_png(root,evt,png,'2'); assert r._read_state(root,evt)['pending']['nonce']!=p['nonce']
    assert '이전' in r.confirm_recipient(root,evt,p['nonce'],True,final=True)

def test_png_owner_and_invalid(case):
    root,evt,png=case
    with pytest.raises(ValueError): d.register_png(root,dict(evt,user='V'),png)
    with pytest.raises(ValueError): d.register_png(root,evt,b'fake')
    with pytest.raises(ValueError): d.register_png(root,dict(evt,thread_ts='2'),png)

def test_pdf_replace(case):
    root,evt,png=case;confirm(case);d.register_png(root,evt,png);p=d.prepare_send(root,evt)
    r.mark_pdf_ready(root,evt,root/'report.pdf')
    assert '이전' in r.confirm_recipient(root,evt,p['nonce'],True,final=True)

def test_tamper(case):
    root,evt,png=case;confirm(case);d.register_png(root,evt,png);p=d.prepare_send(root,evt)
    Path(r._read_state(root,evt)['png']['path']).write_bytes(b'bad')
    assert '무결성' in r.confirm_recipient(root,evt,p['nonce'],True,final=True)

def test_smtp_mime(monkeypatch):
    import hashlib,tempfile
    root=Path(mail.__file__).resolve().parents[3];folder=root/'backup/approval_demo_private/final_reports';folder.mkdir(parents=True,exist_ok=True)
    monkeypatch.setenv('CART_RECIPIENT_MANAGER_EMAIL','team@example.com');monkeypatch.setenv('CART_APPROVAL_SMTP_USER','sender@example.com');monkeypatch.setenv('CART_APPROVAL_SMTP_PASSWORD','dummy')
    with tempfile.NamedTemporaryFile(dir=folder,suffix='.pdf') as pdf, tempfile.NamedTemporaryFile(dir=folder,suffix='.png') as png, tempfile.TemporaryDirectory() as tmp:
        pdf.write(b'%PDF-test');pdf.flush();stream=BytesIO();Image.new('RGB',(2,2)).save(stream,format='PNG');png.write(stream.getvalue());png.flush()
        summary={'kind':'r39','source_date':'2020-09-23','groups':[{'name':'core','count':2}], 'candidate_count':2,'preview_count':2,'control_count':0,'total_scored_customers':10,'selection_basis':'R40 test','scope_label':'Jacket'}
        review=r._build_review(summary,{'email':'team@example.com'})
        for ext,f in [('pdf',pdf),('png',png)]:
            review['report_'+ext+'_path']=f.name;review['report_'+ext+'_sha256']=hashlib.sha256(Path(f.name).read_bytes()).hexdigest()
        record=workflow.store_review(review,Path(tmp)/'r.json');messages=[]
        class SMTP:
            def __init__(self,*a,**k):pass
            def __enter__(self):return self
            def __exit__(self,*a):pass
            def ehlo(self):pass
            def starttls(self,**kw):pass
            def login(self,*a):pass
            def send_message(self,m):messages.append(m)
        monkeypatch.setattr(mail.smtplib,'SMTP',SMTP)
        mail.send_team_approval(record,confirm=True)
        assert [a.get_content_type() for a in messages[0].iter_attachments()]==['application/pdf','image/png']
        assert list(messages[0].iter_attachments())[1].get_payload(decode=True)==stream.getvalue()
