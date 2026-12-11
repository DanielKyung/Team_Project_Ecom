"""⑥ Reporting Agent가 문서 작성을 담당하는지 (11/20) — 가짜 분석 기록, API 키·LibreOffice 불필요.

- "보고서 만들어줘" → Orchestrator는 넘기기만, Reporting Agent의 generate_analysis_report Tool이 Word 초안 작성
- "기획전 보고서" → generate_campaign_report (백엔드 실패 시 로컬 초안)
- Slack Word 수정본 → export_report_pdf Tool → 최종 PDF (report_finalize도 Reporting Agent를 거침)
- 모든 Tool 호출은 로그([Tool 호출] reporting → …)
- Reporting Agent 밖에서 Tool을 부르면 지금처럼 미구현 (가짜 문서 없음)
"""

from pathlib import Path

import pytest
from docx import Document

from agent_system.agents import reporting_agent
from agent_system.tools.reporting import analysis_log; from agent_system.tools.reporting import pdf_convert
from agent_system.orchestrator.tools import report
from agent_system.tools.reporting import report_tools as T

BACKEND_ENV = ("CART_SIGNAL_BACKEND_URL", "CART_SIGNAL_BACKEND_API_KEY", "CART_SIGNAL_BACKEND_TOKEN")


@pytest.fixture(autouse=True)
def local(monkeypatch, tmp_path):
    for key in BACKEND_ENV:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(analysis_log, "DATA_DIR", tmp_path / "report_data")
    monkeypatch.setattr(report, "REPORT_DIR", tmp_path / "reports")


def entry(i, question):
    return analysis_log.make_entry({"final_answer": f"{question} 결과입니다.", "data_sources": ["hm"]},
                                   entry_id=f"e{i}", question=question, user_question=question,
                                   route="general_analysis", route_label="일반 분석")


def test_analysis_report_by_reporting_agent(tmp_path, capsys):
    log = [entry(1, "H&M 니트 월별 구매"), entry(2, "채널별 비중")]
    made = report.handle_report_request("analysis", log, {}, {})
    assert len(made["attachments"]) == 1 and made["attachments"][0].endswith("_초안.docx")
    assert Path(made["attachments"][0]).parent == tmp_path / "reports"
    assert "분석 보고서 (분석 2건) Word 초안" in made["reply"] and "- 2. 채널별 비중" in made["reply"]
    text = "\n".join(p.text for p in Document(made["attachments"][0]).paragraphs)
    assert "H&M 니트 월별 구매 결과입니다." in text
    out = capsys.readouterr().out
    assert "[Tool 호출] reporting → generate_analysis_report" in out and "[Tool 요약] reporting" in out
    assert T._local() is None                                              # 요청이 끝나면 재료를 비움


def test_analysis_report_selected_entries_and_empty():
    log = [entry(1, "니트"), entry(2, "아우터")]
    with T.report_context(analysis_log=log, report_dir=Path("unused"), now=None):
        assert T.generate_analysis_report(entry_ids=["zzz"])["available"] is False
    made = report.handle_report_request("analysis", [], {}, {})
    assert made["attachments"] == [] and "묶을 분석 결과가 아직 없습니다" in made["reply"] and made["errors"] == {}


def test_campaign_report_local_and_missing():
    made = report.handle_report_request("campaign", [], {}, {})
    assert made["attachments"] == [] and "만들 수 없습니다" in made["reply"]
    made = report.handle_report_request("campaign", [], {"values": {"category": "니트"}}, {})
    assert made["attachments"][0].endswith(".docx") and "기획전 실행 계획 보고서 (초안)" in made["reply"]


def test_campaign_report_backend_failure_falls_back_to_local(monkeypatch):
    monkeypatch.setenv("CART_SIGNAL_BACKEND_URL", "http://127.0.0.1:9")  # 연결 안 되는 주소
    monkeypatch.setenv("CART_SIGNAL_BACKEND_TIMEOUT", "2")
    made = report.handle_report_request("campaign", [], {"campaign_id": "c1", "values": {"category": "니트"}}, {})
    assert made["attachments"] and "기획전 실행 계획 보고서 (초안)" in made["reply"]
    made_analysis = report.handle_report_request("analysis", [entry(1, "니트")], {}, {})
    assert made_analysis["attachments"]                                    # 일반 분석 보고서는 백엔드가 있어도 로컬


def test_write_failure_reported(monkeypatch):
    from agent_system.tools.reporting import writers

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(writers, "write_docx", boom)
    made = report.handle_report_request("analysis", [entry(1, "니트")], {}, {})
    assert made["attachments"] == [] and "DOCX 생성 실패" in made["reply"] and "disk full" in made["errors"]["docx"]


def test_export_uploaded_docx_through_tool(monkeypatch, tmp_path, capsys):
    docx = tmp_path / "수정본.docx"
    Document().save(docx)

    def fake_convert(source, out_dir):
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        pdf = Path(out_dir) / (Path(source).stem + ".pdf")
        pdf.write_bytes(b"%PDF-1.7\n/BaseFont /AAAAAA+AppleGothic\n")
        return pdf
    monkeypatch.setattr(pdf_convert, "convert_docx_to_pdf", fake_convert)
    from interfaces.slack import report_finalize
    pdf = report_finalize.convert_docx_to_pdf(docx, tmp_path / "out")      # Slack 업로드 경로도 Reporting Agent를 거침
    assert pdf == tmp_path / "out" / "수정본.pdf" and pdf.is_file()
    assert "[Tool 호출] reporting → export_report_pdf" in capsys.readouterr().out

    def fail(*a, **k):
        raise RuntimeError("한글 글꼴이 PDF에 들어가지 않았습니다")
    monkeypatch.setattr(pdf_convert, "convert_docx_to_pdf", fail)
    with pytest.raises(RuntimeError, match="한글 글꼴"):
        reporting_agent.export_uploaded_docx(docx, tmp_path / "out2")


def test_export_missing_file_and_outside_context(tmp_path):
    with T.report_context(files={}, report_dir=tmp_path, out_dir=tmp_path):
        r = T.export_report_pdf("nope")
    assert r["available"] is False and "찾지 못했습니다" in r["status"]
    for func, args in ((T.generate_analysis_report, {}), (T.generate_campaign_report, {"campaign_id": ""}),
                       (T.export_report_pdf, {"report_id": "x"})):
        r = func(**args)
        assert r["available"] is False, func.__name__
        assert r["evidence"] == []
        if func is T.export_report_pdf:
            assert "컨텍스트가 필요합니다" in r["status"]
            assert not r["data"].get("files")
        else:
            assert r.get("not_ready"), func.__name__
