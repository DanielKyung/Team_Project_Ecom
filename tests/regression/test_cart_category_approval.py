"""대분류 2단계 승인, 선택 후보 근거 구분 및 자연어 선택 회귀 테스트."""
from agent_system.tools.campaign.subtype_selection import review_options, parse_selection, guide
from interfaces.slack.actions import build_action_blocks, parse_action
from agent_system.orchestrator.tools.workflow import handle_command
from agent_system.workflows.trend_planning.workflow import WORKFLOW


def run():
    return {'run_id':'r1','workflow':'trend_planning','stage':'s1_product_selection',
            'status':'waiting_input','waiting_key':'category_confirmation',
            'step_index':next(i for i, (_, step) in enumerate(WORKFLOW.steps()) if step.no == 8),'review_category':'아우터','subtype_flow':True,
            'category_confirmed':False,'subtype_options':[{'keyword':'경량패딩','growth':.2,'purchases':100,
            'colors':[{'name':'Black','purchases':70},{'name':'Greenish Khaki','purchases':30}]}]}


def test_request_category_requires_button():
    response, changed, resume = handle_command('아우터로 할게',run(),{})
    assert changed['waiting_key']=='category_decision' and not changed['category_confirmed']
    assert not resume and '확정하시겠습니까' in response
    response2, unchanged, resume2=handle_command('아우터로 할게',changed,{})
    assert unchanged is None and not resume2
    assert '승인' in response2


def test_actual_category_button_approves():
    _, requested, _=handle_command('아우터로 할게',run(),{})
    response, approved, resume=handle_command('아우터 확정 승인',requested,{})
    assert approved['category_confirmed'] and approved['waiting_key']=='subtype_colors'
    assert not resume and '경량패딩' in response


def test_several_options_with_evidence_separation():
    inv={'경량패딩':{'purchases':100,'colors':[{'name':'Black','purchases':70},{'name':'Greenish Khaki','purchases':30}]},
         '코트':{'purchases':190,'colors':[{'name':'Black','purchases':190}]},
         '플리스':{'purchases':40,'colors':[{'name':'Beige','purchases':40}]}}
    opts=review_options('아우터',{'경량패딩':{'recent_growth':.2}},inv)
    assert [o['keyword'] for o in opts]==['경량패딩','코트','플리스']
    assert [o['growth'] for o in opts]==[.2,None,None]
    assert '네이버 상승 근거 없음' in guide(opts)
    assert parse_selection('경량패딩 블랙, 그린 카키',opts)['colors']==['Black','Greenish Khaki']
    assert parse_selection('코트 블랙',opts)['subtype']=='코트'


def test_confirmation_slack_button_label():
    blocks=build_action_blocks([{'type':'category_confirm','run_id':'r1','category':'아우터'}],'thread','U1')
    assert blocks[1]['elements'][0]['text']['text']=='아우터 승인'
