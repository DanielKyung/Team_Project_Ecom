"""대분류 확정 후 UI 구성과 저장 근거표 생성 검사."""
import pandas as pd
from agent_system.tools.campaign.confirmation_report import build_confirmation_evidence, build_selected_color_evidence, enrich_confirmation_result
from interfaces.slack.actions import build_action_blocks, parse_action


def example_run():
    return {'run_id':'example42', 'status':'waiting_input', 'waiting_key':'subtype_colors',
            'category_confirmed':True, 'subtype_flow':True,
            'subtype_options':[{'keyword':'경량패딩','growth':1.9708,'purchases':2144,
                'prior_window':'2026-09-21 ~ 2026-10-12','recent_window':'2026-10-19 ~ 2026-11-09',
                'colors':[{'name':'Black','purchases':881},{'name':'Greenish Khaki','purchases':318}]}]}


def test_confirmation_table_grounded():
    frame, text = build_confirmation_evidence(example_run())
    assert isinstance(frame, pd.DataFrame) and len(frame) == 1
    assert frame['세부유형'].tolist() == ['경량패딩']
    assert frame['과거겨울온라인구매(건)'].tolist() == [2144]
    assert '색상' not in frame.columns
    assert '2,144건' in text
    assert '유형과 색상 1~3개를 함께 선택하세요' in text
    assert '구매 상위 색상 5개' in text
    assert '상세 그래프를 확인한 뒤 1~3개 결정합니다' in text
    assert '구매상위색상5개' in frame.columns
    assert frame['구매상위색상5개'].tolist() == ['Black 881건 · Greenish Khaki 318건']


def test_enrich_adds_chart(tmp_path, monkeypatch):
    from agent_system.tools.campaign.confirmation_report import build_confirmation_chart
    monkeypatch.setattr('agent_system.tools.campaign.confirmation_report.build_confirmation_chart', lambda run, path: 'sample.png')
    r = enrich_confirmation_result({'final_answer':'대분류 확정: 아우터'}, example_run())
    assert r['visualization_path'] == 'sample.png'
    assert len(r['dataframe']) == 1
    assert r['dataframe']['세부유형'].tolist() == ['경량패딩']
    assert '■ 상품 유형 비교 결과' in r['final_answer']


def test_no_chart_before_confirmation():
    run=example_run();run['category_confirmed']=False
    r=enrich_confirmation_result({'final_answer':'분석중'},run)
    assert 'dataframe' not in r and 'visualization_path' not in r


def test_category_confirm_button():
    blocks=build_action_blocks([{'type':'category_confirm','run_id':'example42','category':'아우터'}], 't1','U1')
    button=blocks[1]['elements'][0]
    payload={'actions':[{'action_id':button['action_id'],'value':button['value']}],
             'channel':{'id':'C1'},'user':{'id':'U1'},'message':{'ts':'123'}}
    parsed=parse_action(payload)
    assert parsed['action']=={'type':'category_confirm','run_id':'example42','category':'아우터'}
    assert parsed['requester_user_id']=='U1'


def test_subtype_button_preserves_two_colors():
    item={'type':'subtype_suggestion','run_id':'example42','subtype':'경량패딩',
          'colors':['Black','Greenish Khaki']}
    blocks=build_action_blocks([item],'t1','U1')
    button=blocks[1]['elements'][0]
    payload={'actions':[{'action_id':button['action_id'],'value':button['value']}],
             'channel':{'id':'C1'},'user':{'id':'U1'},'message':{'ts':'123'}}
    parsed=parse_action(payload)
    assert parsed['action']['colors']==['Black','Greenish Khaki']


def test_chart_is_rendered(tmp_path):
    from agent_system.tools.campaign.confirmation_report import build_confirmation_chart
    p=tmp_path/'chart.png'
    assert build_confirmation_chart(example_run(),p)==str(p.resolve())
    assert p.is_file() and p.stat().st_size > 1000


def test_colors_only_after_subtype_selection():
    # 상품 유형 선택 이전에는 색상이 유형 비교표에 포함되지 않아야 합니다.
    run = example_run()
    type_frame, _ = build_confirmation_evidence(run)
    assert len(type_frame) == 1
    assert '색상' not in type_frame.columns

    run['selected_subtype'] = '경량패딩'
    color_frame, color_text = build_selected_color_evidence(run)
    assert len(color_frame) == 2
    assert color_frame['색상'].tolist() == ['Black', 'Greenish Khaki']
    assert color_frame['색상구매건수'].tolist() == [881, 318]
    assert '색상 1~3개' in color_text
