"""H&M 상품 이미지 조회 테스트 (가짜 H&M DB + 가짜 이미지 폴더, 실제 이미지·API 키 불필요).

- db_setup.py: 이미지 폴더 → hm.article_image_paths (상대 경로·파일 크기, 이름 규칙 밖 파일 제외, 폴더 위치 주석)
- hm_images: 상태 4종(있음 / 원본에 이미지 없음 / 파일 못 찾음 / 경로 테이블 없음), 폴더 위치 우선순위, 폴더 밖 경로 차단
- 상품 분석 Tool 행에 이미지 상태, Agent 결과 product_images (실제 파일 위치는 LLM에 넘기지 않음)
- 보고서: 분석 보고서·기획전 보고서에 상품 이미지 (PDF + Word)
"""

import json
import sys
from pathlib import Path

import duckdb
import pytest
from langchain_core.messages import AIMessage
from PIL import Image as PILImage

sys.path.insert(0, str(Path(__file__).resolve().parent))
from product_fixtures import write_hm_db  # noqa: E402
from test_product_analysis_agent import fake_model, request  # noqa: E402
import db_setup  # noqa: E402
from agent_system.agents import product_analysis_agent as product_agent  # noqa: E402
from agent_system.common_tools.local_data import hm_images  # noqa: E402
from agent_system.tools.reporting import analysis_log; from agent_system.tools.reporting import builders; from agent_system.tools.reporting import writers  # noqa: E402
from agent_system.tools.reporting.document import ImageGrid  # noqa: E402
from agent_system.tools import product_tools as T  # noqa: E402

BACKEND_ENV = ("CART_SIGNAL_BACKEND_URL", "CART_SIGNAL_BACKEND_API_KEY", "CART_SIGNAL_BACKEND_TOKEN")
WITH_IMAGE = ("0100000001", "0100000002", "0300000001")   # 0200000001·0400000001·0500000001은 원본에 이미지 없음


def make_images(folder: Path, ids=WITH_IMAGE) -> Path:
    for i, article_id in enumerate(ids):
        sub = folder / article_id[:3]
        sub.mkdir(parents=True, exist_ok=True)
        PILImage.new("RGB", (60, 90), (40 * i, 80, 120)).save(sub / f"{article_id}.jpg", "JPEG")
    (folder / "010" / ".DS_Store").write_bytes(b"x")          # 이름 규칙 밖 파일 → 제외
    (folder / "010" / "notes.txt").write_text("x")
    return folder


def build_db(tmp_path, image_dir: Path | None) -> str:
    path = write_hm_db(tmp_path / "hm_data.duckdb")
    if image_dir is not None:
        con = duckdb.connect(path)
        db_setup.create_hm_image_table(con, "hm", image_dir)
        con.close()
    return path


@pytest.fixture
def env(tmp_path, monkeypatch):
    for key in BACKEND_ENV + ("CART_SIGNAL_ANALYSIS_AS_OF", hm_images.ENV_DIR):
        monkeypatch.delenv(key, raising=False)
    # 실제 프로젝트의 h-and-m-parquet/images가 있어도 테스트는 가짜 폴더만 보도록
    monkeypatch.setattr(hm_images, "DEFAULT_DIR", tmp_path / "project" / "h-and-m-parquet" / "images")
    monkeypatch.setenv("CART_SIGNAL_AMAZON_DB", str(tmp_path / "no_amazon.duckdb"))
    return tmp_path


@pytest.fixture
def with_images(env, monkeypatch):
    images = make_images(env / "WORKS" / "images")
    monkeypatch.setenv("CART_SIGNAL_HM_DB", build_db(env, images))
    return images


# ------------------------------------------------------------------ db_setup
def test_db_setup_builds_image_paths_table(env, capsys):
    images = make_images(env / "images")
    path = build_db(env, images)
    con = duckdb.connect(path, read_only=True)
    rows = con.execute("SELECT * FROM hm.article_image_paths ORDER BY article_id").fetchall()
    comment = con.execute("SELECT comment FROM duckdb_tables() WHERE table_name = 'article_image_paths'").fetchone()[0]
    columns = [r[0] for r in con.execute("DESCRIBE hm.article_image_paths").fetchall()]
    con.close()
    assert columns == ["article_id", "image_path", "file_bytes"]
    assert [r[0] for r in rows] == list(WITH_IMAGE)
    assert rows[0][1] == "010/0100000001.jpg" and rows[0][2] > 0
    assert comment == f"image_root={images.resolve().as_posix()}"
    out = capsys.readouterr().out
    assert "3행" in out and "이미지 없는 상품 3개" in out and "이름 규칙 밖 파일 2개" in out


def test_db_setup_without_image_folder_keeps_db(env, capsys):
    path = build_db(env, env / "no_such_folder")
    con = duckdb.connect(path, read_only=True)
    tables = {r[0] for r in con.execute("SELECT table_name FROM duckdb_tables()").fetchall()}
    con.close()
    assert "articles" in tables and "article_image_paths" not in tables
    assert "[건너뜀] 이미지 폴더 없음" in capsys.readouterr().out


def test_db_setup_image_dir_order(monkeypatch, tmp_path):
    monkeypatch.delenv(db_setup.HM_IMAGE_ENV, raising=False)
    assert db_setup.hm_image_dir() == db_setup.PROJECT_ROOT / "h-and-m-parquet" / "images"
    monkeypatch.setenv(db_setup.HM_IMAGE_ENV, str(tmp_path / "env"))
    assert db_setup.hm_image_dir() == tmp_path / "env"
    assert db_setup.hm_image_dir(str(tmp_path / "opt")) == tmp_path / "opt"


# ------------------------------------------------------------------ 조회
def test_lookup_statuses(with_images):
    info = hm_images.lookup(["0100000001", "0200000001", "abc", "100000002"])
    assert info["0100000001"] == {"image_available": True, "image_path": "010/0100000001.jpg",
                                  "image_status": hm_images.STATUS_OK}
    assert info["0200000001"]["image_available"] is False and info["0200000001"]["image_status"] == hm_images.STATUS_NO_IMAGE
    assert info["abc"]["image_status"] == "상품 ID 형식 아님"
    assert info["0100000002"]["image_available"] is True           # 앞자리 0 보정
    assert hm_images.image_file("0100000001") == (with_images / "010" / "0100000001.jpg").resolve()
    assert hm_images.image_file("0200000001") is None


def test_root_from_table_comment_then_env(with_images, monkeypatch, tmp_path):
    assert hm_images.image_root() == Path(with_images.resolve().as_posix())     # 기본 폴더 없으면 생성 때 폴더
    other = make_images(tmp_path / "other", ids=("0100000001",))
    monkeypatch.setenv(hm_images.ENV_DIR, str(other))
    assert hm_images.image_root() == other
    info = hm_images.lookup(["0100000001", "0100000002"])
    assert info["0100000001"]["image_available"] is True
    assert info["0100000002"]["image_status"] == hm_images.STATUS_FILE_MISSING   # 인덱스엔 있는데 파일 없음


def test_project_folder_comes_before_recorded_folder(with_images, monkeypatch, tmp_path):
    """WORKS → 프로젝트 h-and-m-parquet로 옮긴 경우: DB 주석에 옛 폴더가 남아 있어도 프로젝트 폴더를 먼저 씀."""
    project = make_images(tmp_path / "project" / "h-and-m-parquet" / "images", ids=("0100000001",))
    monkeypatch.setattr(hm_images, "DEFAULT_DIR", project)
    assert hm_images.image_root() == project
    assert hm_images.image_file("0100000001") == (project / "010" / "0100000001.jpg").resolve()


def test_db_setup_default_dir_is_parquet_folder():
    assert db_setup.HM_IMAGE_DEFAULT_DIR == "h-and-m-parquet/images"


def test_without_table_uses_file_name_rule(env, monkeypatch):
    monkeypatch.setenv("CART_SIGNAL_HM_DB", build_db(env, None))
    info = hm_images.image_info("0100000001")
    assert info == {"image_available": False, "image_path": "010/0100000001.jpg", "image_status": hm_images.STATUS_NO_TABLE}
    monkeypatch.setenv(hm_images.ENV_DIR, str(make_images(env / "rule")))
    assert hm_images.image_info("0100000001")["image_available"] is True
    assert "경로 테이블 없음" in hm_images.status()["status"]


def test_path_outside_root_is_blocked(env, monkeypatch):
    images = make_images(env / "images")
    path = build_db(env, images)
    (env / "secret.jpg").write_bytes(b"x")
    con = duckdb.connect(path)
    con.execute("UPDATE hm.article_image_paths SET image_path = '../secret.jpg' WHERE article_id = '0100000001'")
    con.close()
    monkeypatch.setenv("CART_SIGNAL_HM_DB", path)
    assert hm_images.image_info("0100000001")["image_available"] is False
    assert hm_images.image_file("0100000001") is None


def test_status_line(with_images):
    assert hm_images.status() == {"available": True,
                                  "status": "hm.article_image_paths 3개, 이미지 폴더 연결됨"}
    assert "상품 이미지: hm.article_image_paths 3개" in T.data_status()["hm"]


# ------------------------------------------------------------------ 상품 분석 Tool·Agent
def test_tools_rows_have_image_status(with_images):
    found = T.search_products("여성 하프집업 니트")["data"]["rows"]
    assert {r["article_id"]: r["image_available"] for r in found} == {"0100000001": True, "0100000002": True}
    details = T.get_product_details(["0200000001"])["data"]["rows"][0]
    assert details["image_available"] is False and details["image_status"] == hm_images.STATUS_NO_IMAGE
    compared = T.compare_product_candidates(["0100000001", "0200000001"], ["니트"])["data"]["rows"]
    assert {r["article_id"]: r["image_available"] for r in compared} == {"0100000001": True, "0200000001": False}
    matched = T.match_product_keywords(["하프집업 니트"], top_n=2)["data"]["rows"]
    assert all("image_status" in r for r in matched)
    text = json.dumps(T.get_product_details(["0100000001"]), ensure_ascii=False)
    assert str(with_images) not in text and "WORKS" not in text                   # 실제 파일 위치는 Tool 결과에 없음


def test_agent_attaches_product_images(with_images, monkeypatch):
    monkeypatch.setattr(product_agent, "get_product_model", fake_model(
        AIMessage(content="", tool_calls=[{"name": "compare_product_candidates", "id": "c1",
                                           "args": {"article_ids": ["0100000001", "0200000001", "0100000002"],
                                                    "keywords": ["하프집업 니트"]}}]),
        AIMessage(content="두 하프집업 후보를 비교했습니다."),
    ))
    result = product_agent.run(request())
    assert not result.get("error")
    images = result["product_images"]
    assert [i["article_id"] for i in images] == ["0100000001", "0100000002"]      # 이미지 없는 0200000001 제외
    assert Path(images[0]["path"]).is_file() and images[0]["label"].startswith("0100000001 · Hakan half zip")
    assert "image_path" not in result["dataframe"].columns and "image_available" in result["dataframe"].columns


# ------------------------------------------------------------------ 보고서
def test_analysis_report_includes_product_images(with_images, tmp_path):
    files = hm_images.image_files(["0100000001", "0200000001", "0300000001"])
    result = {"final_answer": "후보 2개", "data_sources": ["hm"],
              "product_images": [{"article_id": f["article_id"], "label": f["article_id"], "path": f["path"]}
                                 for f in files] + [{"article_id": "x", "path": str(tmp_path / "none.jpg")}]}
    entry = analysis_log.make_entry(result, entry_id="e1", question="q", user_question="후보 이미지",
                                    route="product_analysis", route_label="상품 분석")
    assert [i["article_id"] for i in entry["images"]] == ["0100000001", "0300000001"]   # 없는 파일 제외
    doc = builders.build_analysis_report([entry])
    grids = [b for s in doc.sections for b in s.blocks if isinstance(b, ImageGrid)]
    assert len(grids) == 1 and len(grids[0].items) == 2
    out = writers.export_report(doc, tmp_path / "out", "analysis")
    assert out["errors"] == {} and len(out["files"]) == 2 and all(Path(f).stat().st_size > 0 for f in out["files"])


def test_campaign_report_shows_confirmed_product_images(with_images, tmp_path):
    campaign = {"values": {"products": "브라운 0100000002, 네이비 0100000001, 울 니트 0200000001"}}
    doc = builders.build_campaign_report(campaign, {}, [])
    grid = next(b for s in doc.sections for b in s.blocks if isinstance(b, ImageGrid))
    assert [label for _, label in grid.items] == ["0100000002", "0100000001"]
    assert "이미지 없음: 0200000001" in grid.caption
    out = writers.export_report(doc, tmp_path / "out", "campaign")
    assert out["errors"] == {}
    no_ids = builders.build_campaign_report({"values": {"products": "브라운 하프집업"}}, {}, [])
    assert not [b for s in no_ids.sections for b in s.blocks if isinstance(b, ImageGrid)]
