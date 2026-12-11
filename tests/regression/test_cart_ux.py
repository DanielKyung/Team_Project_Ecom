"""V4.17C 출력·입력·승인 UI 단위 테스트. 실제 Slack/DB 연결은 별도 검증."""
import json
import pytest
from interfaces.slack.actions import build_action_blocks, parse_action
from interfaces.slack.message_policy import format_workflow_text, hide_workflow_stage_labels, use_csv_only_preview
from agent_system.tools.content.selling_point_tools import parse_selection

@pytest.fixture
def summary():
    return {"schema_version": 2, "ids": ["0775825001", "0837810001"], "order": ["0775825001", "0837810001"],
            "themes": ["아우터 컬렉션"], "candidates": [{"label": "색상별 스타일링 선택"}, {"label": "포켓이 있는 아우터"}, {"label": "상품별 디자인 상세 비교"}]}

@pytest.mark.parametrize('text', ['소구점: 1, 2','소구점 1,2', '1, 2', '1번이랑 2번으로 할게','소구점 1번하고 2번','1번과 2번을'])
def test_selection(summary, text):
    if text.endswith('을'):
        # 조사로 끝나는 미완성 표현은 임의 확정하지 않는다.
        with pytest.raises(ValueError): parse_selection(text, summary)
        return
    got = parse_selection(text, summary)
    assert got['points'] == ["색상별 스타일링 선택", "포켓이 있는 아우터"]
    assert got['period'] is None
    assert all(v is None for v in got['prices_krw'].values())

@pytest.mark.parametrize('text', ['1,1','1,4','1번 또는 2번','1,2 하지 마'])
def test_invalid_selection(summary, text):
    with pytest.raises(ValueError): parse_selection(text, summary)

def test_format_keeps_values_and_deduplicates_period():
    period = 'H&M 핵심 분석 월: 2018-12-01~2019-01-31 (총 62일)'
    original = f'■ 5·6단계 시장 분석\n{period}\n54,610건 / 605건 / 0775825001\n■ 무신사 분석\n881건 / +197.08%\n{period}'
    got = format_workflow_text(hide_workflow_stage_labels(original))
    assert '*시장 분석*' in got and '*무신사 분석*' in got
    assert '\n\n*무신사 분석*\n\n' in got
    assert got.count(period) == 1
    for item in ('54,610건','605건','0775825001','881건','+197.08%'):
        assert item in got

def test_distinct_periods_not_removed():
    a = '운영 일정: 2026-12-10~2027-01-09'
    b = '운영 일정: 2026-12-13~2027-01-12'
    got = format_workflow_text(f'{a}\n{b}')
    assert a in got and b in got

def test_reexecute_command_preserved():
    assert '워크플로 11단계 재실행' in hide_workflow_stage_labels('이 경우 워크플로 11단계 재실행을 입력하세요.')

def test_code_preserved():
    text = '```\n■ 5단계 ID 0775825001\n```'
    assert format_workflow_text(hide_workflow_stage_labels(text)) == text

@pytest.mark.parametrize('decision', ['approve','reject','cancel'])
def test_category_button_action(decision):
    blocks = build_action_blocks([{'type':'category_confirm','run_id':'r1','category':'아우터','token':'t1'}], 'thread', 'U1')
    buttons = blocks[-1]['elements']
    assert len(buttons) == 3
    button = next(b for b in buttons if json.loads(b['value']).get('d','approve') == decision)
    parsed = parse_action({'actions':[button], 'channel':{'id':'C1'}, 'user':{'id':'U1'}, 'message':{'ts':'1.1'}})
    assert parsed['action']['run_id'] == 'r1'
    assert parsed['action']['token'] == 't1'
    assert parsed['action'].get('decision','approve') == decision
    assert parsed['requester_user_id'] == 'U1'

def test_csv_only_is_conservative():
    result={'workflow_run':{'workflow':'trend_planning'}}
    assert use_csv_only_preview(result,'*상품 후보*\n605건',True)
    assert not use_csv_only_preview(result,'*상품 후보*\n605건',False)
    assert not use_csv_only_preview(result,'기타 결과',True)
    assert not use_csv_only_preview({'turn_type':'analysis'},'상품 후보',True)

def test_word_image_row_and_heading(tmp_path):
    pytest.importorskip('docx')
    from PIL import Image as PILImage
    from docx import Document
    from agent_system.tools.reporting.document import ReportDocument, Section, Paragraph, ImageGrid
    from agent_system.tools.reporting.writers import write_docx
    img = tmp_path/'item.png'
    PILImage.new('RGB',(50,80),'white').save(img)
    doc = ReportDocument(kind='campaign', title='검증 예시', sections=[Section('상품 구성',[Paragraph('3.1 분석 근거','subheading'), ImageGrid([(str(img),'0775825001')])])])
    path = write_docx(doc,tmp_path/'example.docx')
    read = Document(path)
    assert any(p.text == '3.1 분석 근거' and p.style.name == 'Heading 2' for p in read.paragraphs)
    assert read.tables[0].rows[0]._tr.xpath('./w:trPr/w:cantSplit')
    assert read.tables[0].cell(0,0).paragraphs[1].text == '0775825001'

def test_slack_sections():
    from interfaces.slack.message_policy import workflow_section_blocks
    blocks = workflow_section_blocks('*H&M 구매 근거*\n605건\n\n*무신사 시장 근거*\n881건')
    assert [b['type'] for b in blocks] == ['section','divider','section']
    assert '605건' in blocks[0]['text']['text'] and '881건' in blocks[2]['text']['text']
    assert not workflow_section_blocks('```\n*제목*\n```')
