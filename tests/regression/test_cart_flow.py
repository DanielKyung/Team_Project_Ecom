"""V4.29I: 완성형 카피·직접 확정·보고서 검토 UI 및 상태 회귀 검증."""
import json
import pytest
from interfaces.slack.actions import build_action_blocks, parse_action
from agent_system.tools.content.copy_tools import generate_candidates, render_options, selected_copy_value
from agent_system.tools.reporting.campaign_report_tools import _full_copy
from agent_system.tools.reporting.builders import _approved_copy_blocks


def context():
    ids = ['0775825001','0700429001']
    summary = {'evidence_role':'historical_reference','ids':ids,'candidates':[
        {'label':'색상별 스타일링 선택','scope':'common','matched':{i:'색상' for i in ids}},
        {'label':'상품별 디자인 상세 비교','scope':'common','matched':{i:'디자인' for i in ids}},
    ]}
    campaign={'values':{'category':'아우터','subtype':'경량패딩','colors':'Black, Greenish Khaki',
                        'products':','.join(ids),
                        'selling_points':json.dumps({'points':['색상별 스타일링 선택','상품별 디자인 상세 비교']},ensure_ascii=False)}}
    return summary,campaign


def test_copy_three_complete_unnumbered_subcopy_paragraphs():
    summary,campaign=context()
    package=generate_candidates(summary,campaign)
    rendered=render_options(package)
    assert all(f'{n}안 ·' in rendered for n in (1,2,3))
    assert '서브 카피 1.' not in rendered
    for item in package['candidates']:
        assert item['headline'] in rendered
        assert item['subcopies'][0] in rendered
        assert item['subcopies'][1] in rendered
        approved=json.loads(selected_copy_value(item,package))
        assert approved['full_copy']==' '.join([item['headline']]+item['subcopies'])
        assert _full_copy(approved)=='\n'.join([item['headline']]+item['subcopies'])


def test_word_copy_preserves_headline_and_body_separately():
    page={'headline':'겨울의 순간', 'subcopies':['블랙과 그린 카키','디자인을 비교해 보세요.']}
    blocks=_approved_copy_blocks(page)
    assert [x.text for x in blocks[1:4]] == ['겨울의 순간', '블랙과 그린 카키', '디자인을 비교해 보세요.']
    assert all('서브 카피 1' not in item.text for item in blocks)


def test_copy_select_directly_and_revise_buttons():
    blocks=build_action_blocks([{'type':'copy_revision_review','run_id':'run123','revision':0,'phase':'review'}],
                               'thread1','U1')
    labels=[b['text']['text'] for b in blocks[1]['elements']]
    assert labels==['1안 확정','2안 확정','3안 확정','추가 수정','직전 수정 되돌리기']
    button=blocks[1]['elements'][2]
    parsed=parse_action({'actions':[button],'channel':{'id':'C1'},'user':{'id':'U1'},
                         'message':{'ts':'1','blocks':blocks}})
    assert parsed['action']['command']=='choose3'
    assert parsed['action']['revision']==0


@pytest.mark.parametrize('command', ['approve','edit','cancel'])
def test_report_review_buttons(command):
    blocks=build_action_blocks([{'type':'report_draft_review','run_id':'run123','revision':2}],
                               'thread1','U1')
    assert [x['text']['text'] for x in blocks[1]['elements']]==['승인','수정 요청','취소']
    index={'approve':0,'edit':1,'cancel':2}[command]
    parsed=parse_action({'actions':[blocks[1]['elements'][index]],
                         'channel':{'id':'C1'},'user':{'id':'U1'},
                         'message':{'ts':'1','blocks':blocks}})
    assert parsed['action']=={'type':'report_draft_review','command':command,
                              'run_id':'run123','revision':2}


def test_report_status_and_report_cancel_preserves_approved_copy():
    pytest.importorskip('langchain_core')
    from agent_system.orchestrator.tools import workflow
    from agent_system.workflows.trend_planning.workflow import WORKFLOW
    run={'workflow':'trend_planning','run_id':'run123','status':'paused',
         'step_index':next(i for i,(_,x) in enumerate(WORKFLOW.steps()) if x.no==17),
         'report_draft':{'status':'review','revision':2,'text':'draft text','history':[]}}
    campaign={'values':{'page':'already approved'}}
    for command,expected in [('approve','approved'),('cancel','cancelled')]:
        text,changed,resume=workflow.handle_command('__cart_report_review__:'+command,run,campaign)
        assert changed['report_draft']['status']==expected
        assert changed['step_index']==run['step_index'] and not resume
        assert campaign['values']['page']=='already approved'


def test_existing_approved_run_can_return_to_copy_without_restarting_analysis():
    pytest.importorskip('langchain_core')
    from langchain_core.messages import HumanMessage
    from agent_system.orchestrator.orchestrator import orchestrator_node
    from agent_system.workflows.trend_planning.workflow import WORKFLOW
    summary,campaign=context()
    campaign['values']['page']='previously approved copy'
    campaign['log']=[{'key':'selling_points','at':'2026-11-22T12:00:00+00:00'},
                     {'key':'page','at':'2026-11-22T13:00:00+00:00'}]
    run={'workflow':'trend_planning','run_id':'stay-here','status':'paused',
         'step_index':next(i for i,(_,x) in enumerate(WORKFLOW.steps()) if x.no==17),
         'campaign_summary':summary,'report_draft':{'status':'approved','text':'old draft'}}
    state={'messages':[HumanMessage(content='대표 문구 단계로 되돌리기')],
           'user_question':'대표 문구 단계로 되돌리기', 'campaign':campaign,
           'workflow_run':run, 'pending_approval':{}, 'last_activity_at':''}
    result=orchestrator_node(state)
    assert result['workflow_run']['run_id']=='stay-here'
    assert result['workflow_run']['waiting_key']=='page'
    assert result['workflow_run']['report_draft']=={}
    assert 'page' not in result['campaign']['values']
    assert 'selling_points' in result['campaign']['values']


def test_direct_copy_confirmation_skips_second_approval():
    pytest.importorskip('langchain_core')
    from langchain_core.messages import HumanMessage
    from agent_system.orchestrator.orchestrator import orchestrator_node
    from agent_system.tools.content.copy_tools import validate_candidates
    from agent_system.workflows.trend_planning.workflow import WORKFLOW
    summary,campaign=context()
    package=validate_candidates(generate_candidates(summary,campaign), summary,campaign)
    run={'workflow':'trend_planning','run_id':'stay-here','status':'waiting_input',
         'waiting_key':'page',
         'step_index':next(i for i,(_,x) in enumerate(WORKFLOW.steps()) if x.no==16),
         'campaign_summary':summary,'copy_package':package}
    state={'messages':[HumanMessage(content='3안으로 할게')],
           'user_question':'3안으로 할게','campaign':campaign,'workflow_run':run,
           'pending_approval':{},'last_activity_at':''}
    result=orchestrator_node(state)
    assert result['turn_type']=='chitchat' and 'pending_approval' not in result
    assert json.loads(result['campaign']['values']['page'])['number']==3
    # R35: 카피 확정 후 페이지 미리보기 승인 대기
    new_run = result['workflow_run']

    assert new_run['status'] == 'waiting_input'
    assert new_run['run_id'] == 'stay-here'
    assert new_run['waiting_key'] == 'page'
    assert new_run['step_index'] == run['step_index']
    assert new_run['report_draft'] == {}

    # 페이지 미리보기 생성 및 승인 대기 상태 검증
    preview = new_run['page_preview']

    assert preview['status'] == 'review'
    assert preview['selected_copy']['number'] == 3

    # 실제 PNG 이미지 생성 여부 검증
    from pathlib import Path

    image_path = Path(preview['current']['image_path'])

    assert image_path.is_file()
    assert image_path.read_bytes().startswith(b'\x89PNG')
