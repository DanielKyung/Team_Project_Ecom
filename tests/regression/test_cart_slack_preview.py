"""R37: 기존 시안 이전, Slack 허용 경로 및 사용자용 출력 계약."""
from pathlib import Path

import pytest

from agent_system.tools.content import page_preview_tools as page
from interfaces.slack.actions import build_action_blocks
from interfaces.slack.delivery import build_slack_message, get_visualization_file


@pytest.fixture
def context(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    old = Path('audit_output/page_previews')
    new = Path('visualization_output/page_previews')
    monkeypatch.setattr(page, 'LEGACY_PREVIEW_DIR', old)
    monkeypatch.setattr(page, 'PREVIEW_DIR', old)
    choice = {'number': 3, 'headline': 'Winter Collection', 'subcopies': ['Black', 'Khaki']}
    package = {'subtype': '경량패딩', 'colors': ['Black', 'Khaki'], 'points': ['색상 비교']}
    campaign = {'values': {'category': '아우터'}}
    first = page.create_initial_preview('r37-run', choice, package, campaign)
    second = page.revise_preview(first, 'r37-run', package, campaign, '전체 톤을 더 따뜻하게 바꿔줘')
    monkeypatch.setattr(page, 'PREVIEW_DIR', new)
    return first, second, choice, package, campaign


def test_existing_preview_migrates_without_redesign(context, tmp_path):
    first, second, *_ = context
    moved = page.migrate_preview_paths(second, 'r37-run')
    assert moved['selected_copy'] == second['selected_copy']
    assert moved['revision'] == second['revision']
    assert moved['button_epoch'] == second['button_epoch']
    for old, new in zip(second['history'], moved['history']):
        assert old['spec'] == new['spec']
        assert Path(old['image_path']).read_bytes() == Path(new['image_path']).read_bytes()
        assert Path(new['image_path']).is_relative_to(page.PREVIEW_DIR)
    resolved = get_visualization_file({'visualization_path': moved['current']['image_path']}, tmp_path)
    assert Path(resolved) == Path(moved['current']['image_path']).resolve()
    restored = page.undo_preview(moved)
    assert Path(restored['current']['image_path']).read_bytes() == Path(first['current']['image_path']).read_bytes()
    assert page.migrate_preview_paths(moved, 'r37-run') == moved


def test_new_preview_uses_slack_allowed_path(context, tmp_path):
    _, _, choice, package, campaign = context
    preview = page.create_initial_preview('new-run', choice, package, campaign)
    path = Path(preview['current']['image_path'])
    assert path.is_relative_to(page.PREVIEW_DIR)
    assert Path(get_visualization_file({'visualization_path': str(path)}, tmp_path)) == path.resolve()


def test_missing_legacy_image_restores_same_spec(context):
    first, *_ = context
    old = Path(first['current']['image_path'])
    contents = old.read_bytes()
    old.unlink()
    moved = page.migrate_preview_paths(first, 'r37-run')
    assert Path(moved['current']['image_path']).read_bytes() == contents
    assert moved['current']['spec'] == first['current']['spec']


def test_wrong_run_and_old_slack_path_still_rejected(context, tmp_path):
    first, *_ = context
    with pytest.raises(ValueError):
        page.migrate_preview_paths(first, 'another-run')
    with pytest.raises(ValueError):
        get_visualization_file({'visualization_path': first['current']['image_path']}, tmp_path)


def test_slack_preview_message_and_buttons(context):
    first, *_ = context
    answer = page.preview_message(first) + '\n[진행 중인 워크플로] 기획전 페이지 틀 승인 대기 중. 승인하면 17단계 타깃 선정으로 진행합니다.'
    text = build_slack_message({'final_answer': answer, 'turn_type': 'chitchat', 'page_preview_revision': 1})
    assert '3안' in text and '1차' in text
    assert '고객 타깃 분석' in text
    assert '17단계' not in text and '[진행 중인 워크플로]' not in text
    assert '구성:' not in text and '재표시:' not in text
    blocks = build_action_blocks([{'type':'page_preview_review', 'run_id':'r37-run', 'revision':1}], 'thread', 'user')
    assert [b['text']['text'] for b in blocks[1]['elements']] == ['승인', '반려', '수정', '페이지 다시 만들기', '직전 수정 되돌리기']


def test_general_answer_preserves_meaning():
    answer = '분석 근거: 고객 123명\n주의: 실제 판매 성과를 보장하지 않습니다.'
    assert build_slack_message({'final_answer': answer, 'turn_type':'chitchat'}) == answer
