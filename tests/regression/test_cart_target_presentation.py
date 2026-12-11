from copy import deepcopy
import json
from pathlib import Path
import pytest
from PIL import Image
from agent_system.tools.targeting import prediction_tools as legacy
from agent_system.tools.targeting import presentation_tools as ui
from interfaces.slack.actions import build_action_blocks, parse_action
from interfaces.slack.target_review import toggle_blocks

@pytest.fixture
def case(tmp_path):
    campaign={'values':{'products':'1234567890','colors':'Black','page':'approved'}}
    run={'workflow':'trend_planning','status':'paused','run_id':'t1','request':'20~30대 고객 대상 겨울 기획전','page_preview':{'status':'approved','revision':1}}
    folder=legacy._folder(run,tmp_path)/'result'; folder.mkdir()
    rows=[{'key':k,'name':k,'count':n,'share_percent':n} for k,n in zip(('core','cross_sell','reactivation','excluded','unknown_taste'),(10,20,30,35,5))]
    target={'policy':'r40_v1','status':'review','review_token':'token','folder':str(folder),'fingerprint':legacy.fingerprint(campaign,run),'combos':[{'product_type':'Jacket','colour':'Black'}], 'proposal':{'population':100,'total':60,'taste_cutoff':.123,'all_groups':rows}}
    target['audience']={'age_min':20,'age_max':39}
    target['audience_counts']=dict(before_age=120,after_age=100,outside_age=15,unknown_age=5)
    target['proposal'].update(audience=target['audience'].copy(), audience_counts=target['audience_counts'].copy())
    target['combos'][0]['total']=100
    run['campaign_target_r39']=target
    return campaign,run,target

def parsed(blocks):
    button=next(e for e in blocks[1]['elements'] if e['action_id'].endswith('_evidence'))
    return parse_action({'actions':[button],'channel':{'id':'C1'},'user':{'id':'U1'},'message':{'ts':'1.0','thread_ts':'0.1','blocks':blocks}})

def initial():
    return build_action_blocks([{'type':'target_selection_review','fixed_policy':True,'run_id':'t1','token':'token'}],'thread','U1')

def test_toggle_is_read_only(case):
    campaign,run,target=case; before=deepcopy(run)
    opened=toggle_blocks(parsed(initial()),run,campaign)
    assert len(opened)==4 and parsed(opened)['action']['view']=='close'
    assert '0.123000' in str(opened) and '2020-07-01' in str(opened)
    closed=toggle_blocks(parsed(opened),run,campaign)
    assert len(closed)==2 and parsed(closed)['action']['view']=='open'
    assert [json.loads(e['value'])['d'] for e in closed[1]['elements']]==['approve','reject','evidence']
    assert run==before

@pytest.mark.parametrize('mode',['token','policy','fingerprint','pending','confirmed','age_changed','missing_age','population_mismatch'])
def test_toggle_guard(case,mode):
    campaign,run,target=case; pending=False
    if mode=='token': target['review_token']='other'
    if mode=='policy': target.pop('policy')
    if mode=='fingerprint': campaign['values']['page']='changed'
    if mode=='pending': pending=True
    if mode=='confirmed': target['status']='confirmed'
    if mode=='age_changed': run['target_audience']={'age_min':30,'age_max':39}
    if mode=='missing_age': target.pop('audience')
    if mode=='population_mismatch': target['combos'][0]['total']=99
    with pytest.raises(ValueError): toggle_blocks(parsed(initial()),run,campaign,pending)

def test_png_and_privacy(case,tmp_path):
    _,run,target=case
    path=Path(ui.chart_path(target,run,tmp_path))
    with Image.open(path) as img:
        assert img.size==(1200,1000) and img.format=='PNG'
        assert not img.info.get('customer_id')
    assert not path.stat().st_mode & 0o077
    assert not list(path.parent.glob('*.csv'))
    confirmed={**target,**target['proposal'],'status':'confirmed'}
    assert ui.chart_path(confirmed,run,tmp_path)==str(path)

def test_bad_summary_and_path(case,tmp_path):
    _,run,target=case
    target['proposal']['total']=61
    assert ui.optional_chart(target,run,tmp_path) is None
    target['proposal']['total']=60; target['folder']=str(tmp_path)
    assert ui.optional_chart(target,run,tmp_path) is None

def test_legacy_evidence_unchanged():
    blocks=build_action_blocks([{'type':'target_selection_review','run_id':'t1','token':'token'}],'thread','U1')
    assert 'view' not in parsed(blocks)['action']


def test_report_contains_quadrants_and_evidence(case,tmp_path,monkeypatch):
    from agent_system.tools.reporting.builders import build_campaign_report
    from agent_system.tools.reporting.document import Image as ReportImage, Paragraph
    campaign,run,target=case
    # 실제 승인된 타깃과 같은 형태의 집계 fixture (고객 행 없음).
    groups=[{**g,'strategy':'전략','message':'문구','csv':f"target_{g['key']}.csv"} for g in target['proposal']['all_groups'] if g['key'] in ('core','cross_sell','reactivation')]
    target['combos'][0]['total']=100
    target.update(target['proposal'],status='confirmed',groups=groups,output_dir=target['folder'])
    monkeypatch.setattr(legacy,'ROOT',tmp_path)
    doc=build_campaign_report(campaign,run,[])
    section=doc.sections[5]
    images=[b for b in section.blocks if isinstance(b,ReportImage)]
    assert len(images)==1 and Path(images[0].path).is_file()
    text=' '.join(b.text for b in section.blocks if isinstance(b,Paragraph))
    assert '정책 선정용 검증' in text and '독립 테스트' in text and '0.123000' in text
