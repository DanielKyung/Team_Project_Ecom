"""보고서 PDF·Word 생성 테스트 — 상품 이미지가 실제로 문서에 들어가는지 (가짜 이미지, API 키·실제 DB 불필요).

- 이미지 칸(ImageGrid): 장 수만큼 그림이 들어가고 3장씩 줄을 나눔, 없는 파일은 안내 문구
- 큰 이미지·세로로 긴 이미지도 페이지에 맞게 줄여서 PDF가 만들어짐
- 분석 보고서: 표 + 그래프 + 상품 이미지가 함께 들어감, 이미지 없는 기록은 이미지 칸 없음
- 기획전 실행 계획 보고서: 확정된 주력 상품 ID의 이미지 + 단계 결과의 이미지
- 두 형식 중 하나가 실패해도 나머지는 만들어짐
"""

import sys
from pathlib import Path

import matplotlib
import pandas as pd
import pytest

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from image_fixtures import (WITH_IMAGE, docx_image_count, docx_text, make_image, pdf_image_count,  # noqa: E402
                            pdf_page_count, prepare)
from agent_system.common_tools.local_data import hm_images  # noqa: E402
from agent_system.tools.reporting import analysis_log; from agent_system.tools.reporting import builders; from agent_system.tools.reporting import writers  # noqa: E402
from agent_system.tools.reporting.document import ImageGrid, Paragraph, ReportDocument, Section


@pytest.fixture
def images(tmp_path, monkeypatch):
    monkeypatch.setattr(analysis_log, "DATA_DIR", tmp_path / "report_data")
    return prepare(tmp_path, monkeypatch)


def one_grid_doc(items, caption="상품 이미지") -> ReportDocument:
    return ReportDocument(kind="analysis", title="이미지 테스트", sections=[
        Section("상품", [Paragraph("후보 상품"), ImageGrid(items, caption)])])


def export(doc, tmp_path, name="r"):
    out = writers.export_report(doc, tmp_path / "out", name)
    assert out["errors"] == {}, out["errors"]
    pdf = next(p for p in out["files"] if p.endswith(".pdf"))
    docx = next(p for p in out["files"] if p.endswith(".docx"))
    assert Path(pdf).read_bytes()[:4] == b"%PDF"
    return pdf, docx


# ------------------------------------------------------------------ 이미지 칸
def test_grid_puts_every_image_in_both_formats(tmp_path):
    files = [make_image(tmp_path / f"img{i}.jpg", color=(30 * i, 90, 150)) for i in range(5)]
    pdf, docx = export(one_grid_doc([(str(f), f"상품 {i}") for i, f in enumerate(files)]), tmp_path)
    assert pdf_image_count(pdf) == 5
    assert docx_image_count(docx) == 5
    from docx import Document
    grid = Document(docx).tables[-1]
    assert len(grid.rows) == 2 and len(grid.columns) == 3                   # 3장씩 2줄
    text = docx_text(docx)
    assert "상품 0" in text and "상품 4" in text and "상품 이미지" in text


def test_grid_missing_file_shows_notice(tmp_path):
    ok = make_image(tmp_path / "ok.jpg")
    pdf, docx = export(one_grid_doc([(str(ok), "있음"), (str(tmp_path / "none.jpg"), "0200000001")]), tmp_path)
    assert pdf_image_count(pdf) == 1 and docx_image_count(docx) == 1
    assert "(이미지 파일 없음) 0200000001" in docx_text(docx)


def test_large_and_tall_images_fit_page(tmp_path):
    big = make_image(tmp_path / "big.jpg", size=(3000, 2000))
    tall = make_image(tmp_path / "tall.jpg", size=(400, 4000), color=(200, 30, 30))
    pdf, docx = export(one_grid_doc([(str(big), "가로로 큰 이미지"), (str(tall), "세로로 긴 이미지")]), tmp_path)
    assert pdf_image_count(pdf) == 2 and pdf_page_count(pdf) == 1           # 한 쪽에 들어감
    assert docx_image_count(docx) == 2


def test_only_grid_when_no_other_blocks(tmp_path):
    pdf, docx = export(one_grid_doc([]), tmp_path)                          # 빈 이미지 칸도 오류 없이
    assert pdf_image_count(pdf) == 0 and docx_image_count(docx) == 0


# ------------------------------------------------------------------ 분석 보고서
def chart(tmp_path) -> str:
    path = tmp_path / "chart.png"
    plt.figure(figsize=(4, 2.5))
    plt.bar(["네이비", "브라운"], [30, 10])
    plt.savefig(path)
    plt.close()
    return str(path)


def product_entry(entry_id, ids, tmp_path, with_chart=False):
    files = hm_images.image_files(ids)
    result = {"final_answer": "**하프집업 후보** 비교\n- 0100000001: 30건", "data_sources": ["hm"],
              "data_purpose": "상품 분석: compare_product_candidates",
              "dataframe": pd.DataFrame({"article_id": list(ids), "image_available": [i in WITH_IMAGE for i in ids]}),
              "product_images": [{"article_id": f["article_id"], "label": f"{f['article_id']} · 후보", "path": f["path"]}
                                 for f in files]}
    if with_chart:
        result.update(visualization_path=chart(tmp_path), visualization_result={"title": "후보별 구매"})
    return analysis_log.make_entry(result, entry_id=entry_id, question="후보 비교", user_question="하프집업 후보 비교",
                                   route="product_analysis", route_label="상품 분석")


def test_analysis_report_with_table_chart_and_images(images, tmp_path):
    entries = [product_entry("p1", ["0100000001", "0100000002", "0200000001"], tmp_path, with_chart=True),
               analysis_log.make_entry({"final_answer": "채널 비중", "data_sources": ["hm"]}, entry_id="g1",
                                       question="q", user_question="채널별 비중", route="general_analysis",
                                       route_label="일반 분석")]
    assert len(entries[0]["images"]) == 2 and entries[1]["images"] == []
    doc = builders.build_analysis_report(entries)
    grids = [b for s in doc.sections for b in s.blocks if isinstance(b, ImageGrid)]
    assert len(grids) == 1                                                  # 이미지 없는 기록엔 이미지 칸 없음
    pdf, docx = export(doc, tmp_path, "analysis")
    assert pdf_image_count(pdf) == 3 and docx_image_count(docx) == 3        # 그래프 1 + 상품 2
    text = docx_text(docx)
    assert "0100000001 · 후보" in text and "0200000001 · 후보" not in text
    assert "**" not in text and "상품 이미지 (H&M 원본 이미지" in text


def test_report_skips_image_deleted_after_logging(images, tmp_path):
    entry = product_entry("p1", ["0100000001", "0100000002"], tmp_path)
    Path(entry["images"][1]["path"]).unlink()                               # 기록 뒤 파일이 사라진 경우
    pdf, docx = export(builders.build_analysis_report([entry]), tmp_path)
    assert pdf_image_count(pdf) == 1 and docx_image_count(docx) == 1
    assert "(이미지 파일 없음)" in docx_text(docx)


# ------------------------------------------------------------------ 기획전 실행 계획 보고서
def test_campaign_report_only_confirmed_product_images(images, tmp_path):
    from agent_system.workflows.base import new_run
    from agent_system.workflows.registry import get_workflow

    run = new_run(get_workflow("trend_planning"), "기획전 준비")
    step = product_entry("w1", ["0300000001"], tmp_path)
    step.update(kind="workflow_step", workflow={"run_id": run["run_id"], "workflow": "trend_planning",
                                                "title": "트렌드 기획전", "step_no": 8, "step_title": "상품 찾기"})
    campaign = {"values": {"category": "니트", "products": "브라운 0100000002, 네이비 0100000001, 울 0200000001"}}
    doc = builders.build_campaign_report(campaign, run, [step])
    grids = [b for s in doc.sections for b in s.blocks if isinstance(b, ImageGrid)]
    assert [label for _, label in grids[0].items] == ["0100000002", "0100000001"]   # 확정 순서 그대로
    assert "이미지 없음: 0200000001" in grids[0].caption
    pdf, docx = export(doc, tmp_path, "campaign")
    # 최종 기획전 보고서는 내부 단계 기록이 아닌 확정 상품만 표시한다.
    assert all(label != "0300000001" for grid in grids for _, label in grid.items)
    assert pdf_image_count(pdf) == 2 and docx_image_count(docx) == 2
    assert "기획전 타깃 및 운영 제안서 (초안)" in docx_text(docx)


def test_campaign_report_without_image_table(tmp_path, monkeypatch):
    prepare(tmp_path, monkeypatch, with_table=False)                        # db_setup 전: 경로 테이블 없음
    doc = builders.build_campaign_report({"values": {"products": "0100000001"}}, {}, [])
    notes = [b.text for s in doc.sections for b in s.blocks if isinstance(b, Paragraph)]
    assert any("주력 상품 이미지 없음" in n and "경로 테이블 없음" in n for n in notes)
    pdf, docx = export(doc, tmp_path)
    assert pdf_image_count(pdf) == 0 and docx_image_count(docx) == 0


def test_one_format_fails_other_still_made(images, tmp_path, monkeypatch):
    doc = builders.build_analysis_report([product_entry("p1", ["0100000001"], tmp_path)])
    monkeypatch.setattr(writers, "write_docx", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("word 오류")))
    out = writers.export_report(doc, tmp_path / "out", "r")
    assert len(out["files"]) == 1 and out["files"][0].endswith(".pdf") and "word 오류" in out["errors"]["docx"]
    assert pdf_image_count(out["files"][0]) == 1
