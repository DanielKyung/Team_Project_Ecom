"""R36 승인 시안 보고서 연동. DB/API/Slack 불필요."""
from pathlib import Path
import zipfile

import pytest
from agent_system.tools.reporting.builders import _approved_page_preview_blocks
from agent_system.tools.reporting.document import Image, Paragraph, ReportDocument, Section
from agent_system.tools.reporting.writers import write_docx, write_pdf
from agent_system.tools.content import page_preview_tools as campaign_page


@pytest.fixture
def context(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign_page, 'PREVIEW_DIR', tmp_path / 'previews')
    choice = {'number': 3, 'headline': 'Winter Collection', 'subcopies': ['Black', 'Khaki']}
    package = {'subtype': '경량패딩', 'colors': ['Black', 'Khaki'], 'points': ['색상 비교']}
    campaign = {'values': {'category': '아우터'}}
    first = campaign_page.create_initial_preview('r36-run', choice, package, campaign)
    return {'run_id': 'r36-run', 'page_preview': first}, choice, package, campaign


def _images(blocks):
    return [b for b in blocks if isinstance(b, Image)]


def test_legacy_run_unchanged():
    assert _approved_page_preview_blocks({}, {}) == []


@pytest.mark.parametrize('status', ['review', 'rejected'])
def test_unapproved_never_embedded(context, status):
    run, choice, _, _ = context
    run['page_preview']['status'] = status
    blocks = _approved_page_preview_blocks(run, choice)
    assert not _images(blocks)
    assert any(isinstance(b, Paragraph) and '미첨부' in b.text for b in blocks)


def test_final_revised_and_restored_preview(context):
    run, choice, package, campaign = context
    first = run['page_preview']
    second = campaign_page.revise_preview(first, run['run_id'], package, campaign, '전체 톤을 더 따뜻하게 바꿔줘')
    third = campaign_page.regenerate_preview(second, run['run_id'], package, campaign)
    restored = campaign_page.undo_preview(third)
    for preview in (third, restored):
        preview['status'] = 'approved'
        run['page_preview'] = preview
        block, = _images(_approved_page_preview_blocks(run, choice))
        assert Path(block.path) == Path(preview['current']['image_path']).resolve()
        assert block.max_height_mm == 220
    assert restored['current']['image_path'] == second['current']['image_path']


def test_missing_file_restored_from_saved_spec(context):
    run, choice, _, _ = context
    preview = run['page_preview']
    preview['status'] = 'approved'
    path = Path(preview['current']['image_path'])
    original = path.read_bytes()
    path.unlink()
    block, = _images(_approved_page_preview_blocks(run, choice))
    assert Path(block.path).read_bytes() == original
    assert preview['revision'] == 1


def test_mismatched_copy_or_path_rejected(context, tmp_path):
    run, choice, _, _ = context
    run['page_preview']['status'] = 'approved'
    assert not _images(_approved_page_preview_blocks(run, {**choice, 'number': 2}))
    run['page_preview']['current']['image_path'] = str(tmp_path / 'other.png')
    assert not _images(_approved_page_preview_blocks(run, choice))
    assert not (tmp_path / 'other.png').exists()


def test_approved_png_embedded_in_word_and_pdf(context, tmp_path):
    pytest.importorskip('docx')
    pytest.importorskip('reportlab')
    run, choice, _, _ = context
    run['page_preview']['status'] = 'approved'
    blocks = _approved_page_preview_blocks(run, choice)
    block, = _images(blocks)
    doc = ReportDocument('campaign', 'R36 report', sections=[Section('5. 콘텐츠', blocks)])
    word = write_docx(doc, tmp_path / 'report.docx')
    from docx import Document
    shape, = Document(word).inline_shapes
    assert shape.height.mm <= 220.1
    assert abs(shape.width / shape.height - 1400 / 2200) < 0.001
    with zipfile.ZipFile(word) as archive:
        assert any(archive.read(name) == Path(block.path).read_bytes()
                   for name in archive.namelist() if name.startswith('word/media/'))
    pdf = write_pdf(doc, tmp_path / 'report.pdf')
    assert b'/Subtype /Image' in pdf.read_bytes()
