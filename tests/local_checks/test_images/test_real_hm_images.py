"""실제 H&M 데이터로 이미지 조회 확인 — 실제 DB·이미지 폴더가 있을 때만 실행 (없으면 건너뜀).

필요: python db_setup.py --dataset hm --overwrite 로 만든 database/hm_data.duckdb (hm.article_image_paths 포함)
      + h-and-m-parquet/images (또는 CART_SIGNAL_HM_IMAGE_DIR)
읽기만 합니다. 확인용 보고서(PDF·Word)는 tests/local_checks/test_images/output/ 에 남깁니다 (git 제외 폴더).

- 경로 테이블 행 수·이미지 없는 상품 수 (H&M 데이터 분석 보고서 5장 값과 같은지)
- 실제 상품 ID 조회 (이미지 있음 / 원본에 이미지 없음)
- 무작위 이미지 SAMPLE장이 실제로 열리는지 (전체 확인: 환경변수 CART_SIGNAL_TEST_ALL_IMAGES=1, 몇 분 걸림)
- 상품 분석 Tool 결과의 이미지 상태, 실제 이미지로 분석·기획전 보고서 만들기
"""

import os
import random
import sys
from pathlib import Path

import duckdb
import pytest
from PIL import Image as PILImage

sys.path.insert(0, str(Path(__file__).resolve().parent))
from image_fixtures import docx_image_count, pdf_image_count  # noqa: E402
from agent_system.common_tools.local_data import hm_images  # noqa: E402
from agent_system.tools.reporting import analysis_log; from agent_system.tools.reporting import builders; from agent_system.tools.reporting import writers  # noqa: E402

OUTPUT = Path(__file__).resolve().parent / "output"
SAMPLE = 300
EXPECTED_ROWS = 105_100          # H&M 데이터 분석 보고서 5.1 (2026-11-19 db_setup 결과)
EXPECTED_NO_IMAGE = 442
KNOWN_ID = "0108775015"          # 이미지 있는 실제 상품 (보고서 예시 상품)
BACKEND_ENV = ("CART_SIGNAL_BACKEND_URL", "CART_SIGNAL_BACKEND_API_KEY", "CART_SIGNAL_BACKEND_TOKEN")


def _db_path() -> Path:
    from common.data_sources import get_source
    return Path(get_source("hm").path)


def _real_ready() -> str:
    """실행 조건 확인. 문제가 없으면 빈 문자열, 있으면 건너뛸 이유."""
    path = _db_path()
    if not path.is_file():
        return f"H&M DB 없음 ({path})"
    try:
        con = duckdb.connect(str(path), read_only=True)
        try:
            found = con.execute("SELECT COUNT(*) FROM duckdb_tables() WHERE schema_name = 'hm' "
                                "AND table_name = 'article_image_paths'").fetchone()[0]
            rows = con.execute("SELECT COUNT(*) FROM hm.article_image_paths").fetchone()[0] if found else 0
        finally:
            con.close()
    except Exception as exc:
        return f"H&M DB를 열 수 없음 ({type(exc).__name__})"
    if not found:
        return "hm.article_image_paths 없음 (python db_setup.py --dataset hm --overwrite)"
    if rows < 1000:
        return f"테스트용 작은 DB로 보임 ({rows}행)"
    if not hm_images.image_root().is_dir():
        return f"이미지 폴더 없음 ({hm_images.image_root()})"
    return ""


REASON = _real_ready()
pytestmark = pytest.mark.skipif(bool(REASON), reason=f"실제 H&M 이미지 데이터 없음: {REASON}")


@pytest.fixture(autouse=True)
def local_mode(monkeypatch):
    for key in BACKEND_ENV:
        monkeypatch.delenv(key, raising=False)


def _index() -> dict:
    return hm_images._load_index()["paths"]


def _no_image_ids(limit=3) -> list[str]:
    con = duckdb.connect(str(_db_path()), read_only=True)
    try:
        rows = con.execute("SELECT a.article_id FROM hm.articles a LEFT JOIN hm.article_image_paths i "
                           "USING (article_id) WHERE i.article_id IS NULL ORDER BY a.article_id LIMIT ?",
                           [limit]).fetchall()
    finally:
        con.close()
    return [str(r[0]) for r in rows]


def test_index_counts_match_report():
    index = _index()
    assert len(index) == EXPECTED_ROWS
    assert all(len(k) == 10 and v == f"{k[:3]}/{k}.jpg" for k, v in index.items())   # 파일 이름 규칙
    assert len(_no_image_ids(limit=1000)) == EXPECTED_NO_IMAGE
    assert hm_images.status()["available"] is True


def test_lookup_real_ids():
    no_image = _no_image_ids(limit=2)
    info = hm_images.lookup([KNOWN_ID, *no_image])
    assert info[KNOWN_ID]["image_available"] is True and info[KNOWN_ID]["image_path"] == "010/0108775015.jpg"
    assert hm_images.image_file(KNOWN_ID).is_file()
    for article_id in no_image:
        assert info[article_id]["image_status"] == hm_images.STATUS_NO_IMAGE


def test_images_open():
    """무작위 SAMPLE장(또는 전체)이 실제 JPEG로 열리는지."""
    ids = sorted(_index())
    if os.getenv("CART_SIGNAL_TEST_ALL_IMAGES") != "1":
        ids = random.Random(20201922).sample(ids, min(SAMPLE, len(ids)))
    broken = []
    for article_id in ids:
        path = hm_images.image_file(article_id)
        try:
            with PILImage.open(path) as image:
                image.verify()
                if image.format != "JPEG":
                    broken.append((article_id, image.format))
        except Exception as exc:
            broken.append((article_id, type(exc).__name__))
    assert broken == [], f"열리지 않는 이미지 {len(broken)}개 (처음 10개): {broken[:10]}"


def test_product_tools_and_reports_with_real_images(monkeypatch):
    from agent_system.tools import product_tools as T

    monkeypatch.setattr(analysis_log, "DATA_DIR", OUTPUT / "report_data")
    found = T.search_products("여성 하프집업 니트", limit=10)
    assert found["available"], found["status"]
    rows = found["data"]["rows"]
    assert rows and all({"image_available", "image_path", "image_status"} <= set(r) for r in rows)
    with_image = [r["article_id"] for r in rows if r["image_available"]]
    assert with_image, "하프집업 니트 검색 결과에 이미지 있는 상품이 없음"
    assert str(hm_images.image_root()) not in str(found)                       # 실제 위치는 Tool 결과에 없음

    files = hm_images.image_files(with_image, limit=6)
    entry = analysis_log.make_entry(
        {"final_answer": f"여성 하프집업 니트 {found['data']['total_articles']}개 (앞 10개 표시)", "data_sources": ["hm"],
         "product_images": [{"article_id": f["article_id"], "label": f["article_id"], "path": f["path"]} for f in files]},
        entry_id="real_images", question="여성 하프집업 니트", user_question="여성 하프집업 니트 찾아줘",
        route="product_analysis", route_label="상품 분석")
    out = writers.export_report(builders.build_analysis_report([entry]), OUTPUT, "실데이터_이미지_분석보고서")
    assert out["errors"] == {}, out["errors"]
    docx = next(p for p in out["files"] if p.endswith(".docx"))
    pdf = next(p for p in out["files"] if p.endswith(".pdf"))
    assert docx_image_count(docx) == len(files) and pdf_image_count(pdf) == len(files)

    products = ", ".join(with_image[:2] + _no_image_ids(limit=1))
    doc = builders.build_campaign_report({"values": {"category": "니트", "products": products}}, {}, [])
    out = writers.export_report(doc, OUTPUT, "실데이터_이미지_기획전보고서")
    assert out["errors"] == {}, out["errors"]
    docx = next(p for p in out["files"] if p.endswith(".docx"))
    assert docx_image_count(docx) == len(with_image[:2])
    print(f"\n[실데이터 이미지 보고서] {OUTPUT}")
