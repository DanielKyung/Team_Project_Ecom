"""R2: 기존 일반 수정과 정확한 문구 지정의 엔진 호환성을 검증한다."""
import pytest
from agent_system.tools.content import copy_revision_tools as mod


@pytest.mark.parametrize('feedback', [
    '더 감성적인 느낌으로 다시 3안 추천해줘',
    '영어 없이 한글로 수정해줘',
    '1안은 감성적이고 따뜻하게, 3안은 짧고 세련된 프리미엄 스타일로 수정해줘',
    '1안 감성적으로 바꿔줘',
    '"겨울에도 나만의 스타일" 같은 느낌을 반영해줘',
])
def test_general_style_uses_legacy(monkeypatch, feedback):
    calls = []
    monkeypatch.setattr(mod, '_regenerate_copy_legacy', lambda *args: calls.append('legacy') or {'engine': 'legacy'})
    monkeypatch.setattr(mod, '_regenerate_copy_v429p', lambda *args: calls.append('modern') or {'engine': 'modern'})
    expected = 'modern' if feedback.startswith(('1안', '3안')) else 'legacy'
    assert mod.regenerate_copy({}, feedback)['engine'] == expected
    assert calls == [expected]


@pytest.mark.parametrize('feedback', [
    "3안 제목을 'WINTER EDIT 2026'으로 바꿔줘",
    "1안은 제목을 '겨울의 순간'으로 바꾸고 본문을 따뜻한 느낌으로 수정해줘",
    "1안 본문을 '두 가지 무드.'로 바꿔줘. 2안 그대로 유지해줘",
])
def test_explicit_field_uses_modern(monkeypatch, feedback):
    calls = []
    monkeypatch.setattr(mod, '_regenerate_copy_legacy', lambda *args: calls.append('legacy') or {'engine': 'legacy'})
    monkeypatch.setattr(mod, '_regenerate_copy_v429p', lambda *args: calls.append('modern') or {'engine': 'modern'})
    assert mod.regenerate_copy({}, feedback)['engine'] == 'modern'
    assert calls == ['modern']


def test_legacy_replay_reuses_legacy(monkeypatch):
    called = []
    monkeypatch.setattr(mod, '_regenerate_copy_legacy', lambda base, feedback, revision: called.append((feedback, revision)) or {'status': 'draft'})
    assert mod.replay_copy_step({'revision': 0}, {'feedback': '감성적으로', 'targets': [1, 2, 3]}) == {'status': 'draft'}
    assert called == [('감성적으로', 0)]
