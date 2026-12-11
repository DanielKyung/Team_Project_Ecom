"""Word 수정본 → PDF 한글 글꼴 테스트 (agent_system/tools/reporting/pdf_convert.py, 11/20 report_finalize.py에서 이동).

- 이 컴퓨터에 있는 한글 글꼴만 후보로 씀 (CART_SIGNAL_PDF_FONT가 있으면 맨 앞)
- PDF에 한글 글꼴이 안 들어가면 다음 글꼴로 다시 변환, 끝까지 없으면 한글 빠진 PDF를 보내지 않고 오류
- LibreOffice가 있으면 실제 변환해서 한글 글꼴이 들어갔는지 확인 (없으면 건너뜀)
"""

import shutil
from pathlib import Path

import pytest
from docx import Document

from agent_system.tools.reporting import pdf_convert as R

LINUX_LIBERTINE_PDF = (b"%PDF-1.7\n1 0 obj << /Type /Font /BaseFont /BAAAAA+LinuxLibertineG >> endobj\n"
                       b"2 0 obj << /Type /Font /BaseFont /HAAAAA+OpenSymbol >> endobj\n")
NANUM_PDF = b"%PDF-1.7\n1 0 obj << /Type /Font /BaseFont /CAAAAA+NanumGothic >> endobj\n"


def make_docx(path: Path, text="CART SIGNAL 분석 보고서") -> Path:
    doc = Document()
    doc.add_paragraph(text)
    doc.save(path)
    return path


def test_font_names_and_korean_check(tmp_path):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(LINUX_LIBERTINE_PDF)
    assert R.pdf_font_names(bad) == ["LinuxLibertineG", "OpenSymbol"]
    assert not R.has_korean_font(R.pdf_font_names(bad))                    # 11/20 한글이 빠진 PDF와 같은 상태
    good = tmp_path / "good.pdf"
    good.write_bytes(NANUM_PDF)
    assert R.has_korean_font(R.pdf_font_names(good))


def test_candidates_only_installed_and_env_first(monkeypatch, tmp_path):
    font_file = tmp_path / "AppleGothic.ttf"
    font_file.write_bytes(b"x")
    monkeypatch.setattr(R, "KOREAN_FONTS", [("Apple SD Gothic Neo", [str(tmp_path / "none.ttc")], "AppleSDGothicNeo"),
                                            ("AppleGothic", [str(font_file)], "AppleGothic")])
    monkeypatch.delenv("CART_SIGNAL_PDF_FONT", raising=False)
    assert R.korean_font_candidates() == [("AppleGothic", "AppleGothic")]   # 없는 글꼴은 후보에서 뺌
    monkeypatch.setenv("CART_SIGNAL_PDF_FONT", "Nanum Gothic")
    assert R.korean_font_candidates()[0] == ("Nanum Gothic", "NanumGothic")


def _fake_office(results):
    """변환할 때마다 results에서 PDF 내용을 하나씩 꺼내 씀 (LibreOffice 대신)."""
    calls = []

    def run(executable, prepared, out_dir, profile):
        calls.append(prepared.name)
        pdf = out_dir / (prepared.stem + ".pdf")
        pdf.write_bytes(results.pop(0))
        return pdf
    return run, calls


def test_retry_next_font_when_korean_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(R, "_office_executable", lambda: "soffice")
    monkeypatch.setattr(R, "korean_font_candidates", lambda: [("Apple SD Gothic Neo", "AppleSDGothicNeo"),
                                                              ("NanumGothic", "NanumGothic")])
    run, calls = _fake_office([LINUX_LIBERTINE_PDF, NANUM_PDF])
    monkeypatch.setattr(R, "_run_office", run)
    pdf = R.convert_docx_to_pdf(make_docx(tmp_path / "수정본.docx"), tmp_path / "out")
    assert len(calls) == 2 and R.pdf_font_names(pdf) == ["NanumGothic"]


def test_error_instead_of_pdf_without_korean(monkeypatch, tmp_path):
    monkeypatch.setattr(R, "_office_executable", lambda: "soffice")
    monkeypatch.setattr(R, "korean_font_candidates", lambda: [("Apple SD Gothic Neo", "AppleSDGothicNeo")])
    run, _ = _fake_office([LINUX_LIBERTINE_PDF])
    monkeypatch.setattr(R, "_run_office", run)
    with pytest.raises(RuntimeError, match="한글 글꼴이 PDF에 들어가지 않았습니다"):
        R.convert_docx_to_pdf(make_docx(tmp_path / "수정본.docx"), tmp_path / "out")
    assert not list((tmp_path / "out").glob("*.pdf"))                      # 한글 빠진 PDF는 남기지 않음
    monkeypatch.setattr(R, "korean_font_candidates", lambda: [])
    with pytest.raises(RuntimeError, match="한글 글꼴을 찾지 못했습니다"):
        R.convert_docx_to_pdf(make_docx(tmp_path / "수정본2.docx"), tmp_path / "out")


def test_english_only_docx_converts_without_font_change(monkeypatch, tmp_path):
    monkeypatch.setattr(R, "_office_executable", lambda: "soffice")
    run, calls = _fake_office([LINUX_LIBERTINE_PDF])
    monkeypatch.setattr(R, "_run_office", run)
    pdf = R.convert_docx_to_pdf(make_docx(tmp_path / "en.docx", "CART SIGNAL report"), tmp_path / "out")
    assert pdf.is_file() and len(calls) == 1


@pytest.mark.skipif(not (shutil.which("soffice") or Path("/Applications/LibreOffice.app/Contents/MacOS/soffice").is_file()),
                    reason="LibreOffice 없음")
def test_real_libreoffice_keeps_korean(tmp_path):
    if not R.korean_font_candidates():
        pytest.skip("이 컴퓨터에서 한글 글꼴을 찾지 못함")
    pdf = R.convert_docx_to_pdf(make_docx(tmp_path / "수정본.docx", "한글 보고서 변환 확인"), tmp_path / "out")
    assert R.has_korean_font(R.pdf_font_names(pdf)), R.pdf_font_names(pdf)
