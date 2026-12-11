"""오케스트레이터 명령 분기 회귀 검사. DB/Slack 호출 없이 상태를 검증한다."""
from agent_system.orchestrator.tools import workflow as flow
from agent_system.workflows import base
from agent_system.workflows.trend_planning.workflow import WORKFLOW


def index(no):
    return next(i for i, (_,s) in enumerate(WORKFLOW.steps()) if s.no==no)


def make_run(monkeypatch, no=4):
    monkeypatch.setattr(flow,'get_workflow',lambda name:WORKFLOW if name=='trend_planning' else None)
    run=base.new_run(WORKFLOW,'겨울 온라인 기획전')
    run.update(step_index=index(no),status='waiting_input',waiting_key='category' if no==4 else 'subtype_colors')
    if no==8:
        run.update(review_category='아우터',category_confirmed=True,subtype_flow=True,subtype_options=[{'keyword':'경량패딩','growth':.2,'purchases':180,'colors':[{'name':'Black','purchases':100},{'name':'Light Beige','purchases':80}]}])
    return run


def test_start_natural_category(monkeypatch):
    run=make_run(monkeypatch)
    _, next_run, resume=flow.handle_command('아우터로 할게. 어떤 종류의 아우터가 좋을까?',run,{})
    assert resume and next_run['subtype_flow'] and next_run['review_category']=='아우터'
    assert next_run['selected_colors']==[] and next_run['selected_subtype']==''


def test_type_then_colors_resume(monkeypatch):
    run=make_run(monkeypatch,8)
    # 유형만 선택하려는 표현은 확정하지 않고 색상 안내를 표시한다.
    reply, next_run, resume = flow.handle_command('경량패딩으로 갈게. 어떤 색상이 좋아?', run, {})
    assert not resume
    assert next_run is not None
    assert next_run.get('selected_subtype', '') == ''
    assert next_run.get('selected_colors', []) == []
    assert '색상' in reply

    # 유형과 색상을 명시적으로 함께 선택해야 다음 검증 단계로 진행한다.
    _, last_run, resume = flow.handle_command('경량패딩으로 할게 색상: Black, Light Beige', next_run, {})
    assert resume and last_run['step_index'] == index(8)
    assert last_run['selected_subtype'] == '경량패딩'
    assert last_run['selected_colors'] == ['Black', 'Light Beige']


def test_waiting_cannot_be_bypassed(monkeypatch):
    run=make_run(monkeypatch,8)
    assert not flow.handle_command('워크플로 계속',run,{})[2]
    assert not flow.handle_command('유형: 9, 색상: Black',run,{})[2]
    assert not flow.handle_command('경량패딩으로 갈게. 빨강으로 할게',run,{})[2]
