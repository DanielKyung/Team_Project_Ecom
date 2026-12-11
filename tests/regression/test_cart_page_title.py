from copy import deepcopy
import pytest
from agent_system.tools.content import page_preview_tools as page

TITLE = "Black과 Greenish Khaki, 새로운 스타일의 시작"

@pytest.fixture
def spec():
    return page._base_spec({"headline": TITLE, "subcopies": ["본문 문구", "상세 문구"]}, {"colors": ["Black", "Greenish Khaki"], "points": ["색상별 스타일링"]}, {})

def test_exact_original_request(spec):
    msg = TITLE + " 이 제목은 유지하면서 전체 톤을 따뜻하고 감성적인 겨울 분위기로 바꿔줘"
    assert page.parse_page_preview_edit_request(msg) == msg
    new = page._apply_feedback(spec, msg)
    assert new["hero_title"] == TITLE and new["theme"] == "warm"
    assert new["points"] == spec["points"]
    assert spec["theme"] == "modern"

def test_style_only_preserves_title(spec):
    assert page._apply_feedback(spec, "전체 톤을 따뜻하게 바꿔줘")["hero_title"] == TITLE

def test_keep_title_short_style(spec):
    new = page._apply_feedback(spec, "제목은 그대로 두고 전체 톤을 짧게 세련되게 바꿔줘")
    assert new["hero_title"] == TITLE and new["theme"] == "premium"

def test_restore_revision_three(spec):
    spec.update(hero_title="포근한 겨울의 스타일링", theme="warm")
    old = deepcopy(spec)
    msg = f'제목을 "{TITLE}"으로 복원하고 나머지 디자인과 문구는 그대로 유지해줘.'
    assert page.parse_page_preview_edit_request(msg) == msg
    new = page._apply_feedback(spec, msg)
    assert new == {**old, "hero_title": TITLE, "feedback_note": msg}

def test_named_keep_restores_original(spec):
    spec.update(hero_title="포근한 겨울의 스타일링", theme="warm")
    new = page._apply_feedback(spec, TITLE + " 이 제목은 유지하면서 전체 톤을 따뜻하게 바꿔줘")
    assert new["hero_title"] == TITLE

def test_explicit_banner_compatibility(spec):
    new = page._apply_feedback(spec, '배너 제목 "겨울의 새로운 스타일"로 바꿔줘')
    assert new["hero_title"] == "겨울의 새로운 스타일"

def test_explicit_title_style(spec):
    from agent_system.tools.campaign.scope_tools import resolve_season
    spec["season_context"] = resolve_season("겨울 기획전")
    assert page._apply_feedback(spec, "제목을 따뜻하고 감성적으로 바꿔줘")["hero_title"] == "포근한 겨울의 스타일링"

def test_revision_preserves_history(spec, monkeypatch, tmp_path):
    monkeypatch.setattr(page, "PREVIEW_DIR", tmp_path)
    choice = {"headline": TITLE, "number": 1}
    preview = page.create_initial_preview("test", choice, {}, {})
    new = page.revise_preview(preview, "test", {}, {}, TITLE + " 이 제목은 유지하면서 전체 톤을 따뜻하게 바꿔줘")
    assert new["revision"] == 2 and new["status"] == "review"
    assert new["current"]["spec"]["hero_title"] == TITLE
    assert len(new["history"]) == 2 and len(preview["history"]) == 1
    assert page.undo_preview(new)["current"] == preview["current"]
