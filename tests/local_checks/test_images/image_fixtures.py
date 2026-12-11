"""이미지 테스트 공용 준비물 — 가짜 H&M DB(이미지 경로 테이블 포함) + 가짜 이미지 폴더.

    WITH_IMAGE      이미지가 있는 상품 3개 (0100000001 네이비 하프집업, 0100000002 브라운 하프집업, 0300000001 케이블 가디건)
    나머지 3개       원본에 이미지 없음 (0200000001, 0400000001, 0500000001)

prepare(tmp_path, monkeypatch) 하나로 환경을 맞춥니다.
    - CART_SIGNAL_HM_DB → 가짜 DB, CART_SIGNAL_AMAZON_DB → 없는 파일
    - 실제 프로젝트에 h-and-m-parquet/images가 있어도 보지 않도록 hm_images.DEFAULT_DIR을 임시 폴더로 바꿈
    - 백엔드·이미지 폴더 환경변수 제거 (로컬 모드)
"""

from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path

import duckdb
from PIL import Image as PILImage

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "test_kyung_market" / "test_agents"))
from product_fixtures import write_hm_db  # noqa: E402

import db_setup  # noqa: E402
from agent_system.common_tools.local_data import hm_images  # noqa: E402

WITH_IMAGE = ("0100000001", "0100000002", "0300000001")
WITHOUT_IMAGE = ("0200000001", "0400000001", "0500000001")
BACKEND_ENV = ("CART_SIGNAL_BACKEND_URL", "CART_SIGNAL_BACKEND_API_KEY", "CART_SIGNAL_BACKEND_TOKEN")
COLORS = [(31, 45, 90), (120, 80, 50), (170, 140, 200), (90, 90, 90), (200, 60, 60), (60, 160, 90)]


def make_image(path: Path, size=(60, 90), color=(40, 80, 120)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    PILImage.new("RGB", size, color).save(path, "JPEG")
    return path


def make_images(folder: Path, ids=WITH_IMAGE, size=(60, 90)) -> Path:
    for i, article_id in enumerate(ids):
        make_image(folder / article_id[:3] / f"{article_id}.jpg", size, COLORS[i % len(COLORS)])
    return folder


def build_db(path: Path, image_dir: Path | None) -> str:
    db = write_hm_db(path)
    if image_dir is not None:
        con = duckdb.connect(db)
        db_setup.create_hm_image_table(con, "hm", image_dir)
        con.close()
    return db


def prepare(tmp_path: Path, monkeypatch, *, with_table: bool = True) -> Path:
    """가짜 DB + 이미지 폴더 준비. 반환: 이미지 폴더"""
    for key in BACKEND_ENV + ("CART_SIGNAL_ANALYSIS_AS_OF", hm_images.ENV_DIR):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(hm_images, "DEFAULT_DIR", tmp_path / "project" / "h-and-m-parquet" / "images")
    images = make_images(tmp_path / "images")
    monkeypatch.setenv("CART_SIGNAL_HM_DB", build_db(tmp_path / "hm_data.duckdb", images if with_table else None))
    monkeypatch.setenv("CART_SIGNAL_AMAZON_DB", str(tmp_path / "no_amazon.duckdb"))
    return images


# ---------------------------------------------------------------- 문서 안 이미지 세기
def docx_image_count(path) -> int:
    """Word 문서에 들어간 그림 수 (본문·표 안 모두)."""
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8")
    return len(re.findall(r"<pic:pic\b", xml))


def docx_text(path) -> str:
    """Word 문서의 모든 글자 (본문 + 표 칸)."""
    from docx import Document
    doc = Document(str(path))
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                parts += [p.text for p in cell.paragraphs]
                for inner in cell.tables:
                    parts += [c.text for r in inner.rows for c in r.cells]
    return "\n".join(parts)


def pdf_image_count(path) -> int:
    """PDF에 들어간 서로 다른 이미지 수 (reportlab은 이미지 사전을 압축하지 않음).
    같은 파일을 여러 곳에 넣으면 PDF에는 한 번만 저장되므로 1로 셉니다.
    투명도가 있는 PNG(그래프)는 투명도 마스크(SMask)가 이미지 개체로 하나 더 생기므로 뺍니다."""
    data = Path(path).read_bytes()
    return len(re.findall(rb"/Subtype\s*/Image", data)) - len(re.findall(rb"/SMask\s+\d+\s+0\s+R", data))


def pdf_page_count(path) -> int:
    return len(re.findall(rb"/Type\s*/Page[^s]", Path(path).read_bytes()))
