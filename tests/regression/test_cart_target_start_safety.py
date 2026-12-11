"""R38 Hotfix: Slack 버튼 전달 및 명시적 배너 문구 회귀."""
import pytest
from interfaces.slack.button_dispatch import dispatch_cart_signal_button, INVALID_BUTTON_REPLY
from agent_system.tools.content import page_preview_tools as page
from interfaces.slack.actions import build_action_blocks, parse_action

@pytest.mark.parametrize('command,index', [('approve',0),('reject',1),('edit',2),('regenerate',3),('undo',4)])
def test_page_button_passes_dispatch_unchanged(command,index):
    blocks = build_action_blocks([{'type':'page_preview_review','run_id':'run','revision':4}], 'th','U111')
    parsed = parse_action({'actions':[blocks[1]['elements'][index]],'channel':{'id':'C123'}, 'user':{'id':'U111'},'message':{'ts':'1.0','blocks':blocks}})
    expected = {'type':'page_preview_review','command':command,'run_id':'run','revision':4}
    assert parsed['action'] == expected
    assert dispatch_cart_signal_button({'cart_signal_action':parsed['action']}, lambda action: action) == expected

def test_unknown_button_still_blocked():
    def forbidden(action):
        pytest.fail('허용되지 않은 버튼 전달')
    assert dispatch_cart_signal_button({'cart_signal_action':{'type':'unknown'}}, forbidden)['final_answer'] == INVALID_BUTTON_REPLY

@pytest.mark.parametrize('request_text,title', [
    ('배너 제목을 ‘경량패딩으로 완성하는 겨울 스타일’로 바꿔줘','경량패딩으로 완성하는 겨울 스타일'),
    ('배너 제목 "겨울의 새로운 스타일"로 바꿔줘','겨울의 새로운 스타일'),
    ('배너 문구를 “짧은 겨울, 따뜻하고 세련된 프리미엄 스타일”로 바꿔줘','짧은 겨울, 따뜻하고 세련된 프리미엄 스타일'),
    ('배너 제목을 "새로운 겨울 스타일"로 바꾸고 전체 톤은 따뜻하게 바꿔줘','새로운 겨울 스타일'),
])
def test_exact_title(request_text,title):
    spec = page._base_spec({'headline':'포근한 겨울의 스타일링'}, {}, {})
    assert page.parse_page_preview_edit_request(request_text)
    result = page._apply_feedback(spec,request_text)
    assert result['hero_title'] == title
    assert result['theme'] == ('warm' if '전체 톤' in request_text else spec['theme'])
    assert spec['hero_title'] == '포근한 겨울의 스타일링'
