"""CodeRabbit 리뷰(2026-11-19, 13건) 수정 확인 테스트.

각 테스트 이름 앞 번호 = 리뷰 순서
 1 backend_client: 다른 오리진으로의 리디렉션에 인증 헤더를 보내지 않음
 2·3 context: 원문 출처 유지 / 같은 그룹의 다른 조건이 붙어도 되돌림 (동의어·부분 문자열은 같은 조건)
 4 workflow: 메시지 전체가 계속 명령일 때만 재개
 5 market common.records: object 열의 date도 문자열
 6 db_setup: 교체 전에 이전 DB의 WAL을 옮겨 둠
 7·11 keyword_matching: 무늬 pd.NA여도 태그 추출 / 성별 열 없으면 성별 조건 미충족
 8·10 review_analysis: 선택 응답·브랜드 pd.NA
 9 product_analysis: 세 표의 상품 키 형식 통일
 12·13 trend_analysis: 수집일 없는 여러 요청은 비교 불가 / 요청 ID·수집일은 같은 행에서
"""

import json
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer

import duckdb
import pandas as pd
import pytest

import db_setup
from agent_system import backend_client
from agent_system.orchestrator.tools import workflow
from agent_system.orchestrator.tools.context import drop_inherited_conditions
from shared_analysis.market import review_analysis, trend_analysis
from shared_analysis.market.common import records
from shared_analysis.product import keyword_matching as KM
from shared_analysis.product import product_analysis as PA


# ------------------------------------------------------------------ 1
def _server(handler):
    server = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_01_cross_origin_redirect_is_refused(monkeypatch):
    seen = {}

    class Other(BaseHTTPRequestHandler):
        def do_GET(self):
            seen["other"] = dict(self.headers)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"data": {"leak": true}}')

        def log_message(self, *a):
            pass

    other = _server(Other)

    class Backend(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.setdefault("backend", []).append(self.path)
            if self.path.startswith("/same"):
                self.send_response(302)
                self.send_header("Location", "/ok")
            elif self.path.startswith("/ok"):
                seen["ok_headers"] = dict(self.headers)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"data": {"ok": 1}}')
                return
            else:
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{other.server_port}/steal")
            self.end_headers()

        def log_message(self, *a):
            pass

    backend = _server(Backend)
    try:
        monkeypatch.setenv("CART_SIGNAL_BACKEND_URL", f"http://127.0.0.1:{backend.server_port}")
        monkeypatch.setenv("CART_SIGNAL_BACKEND_API_KEY", "secret-key")
        monkeypatch.setenv("CART_SIGNAL_BACKEND_TOKEN", "secret-token")
        result = backend_client.call("GET", "/cross", source="t")
        assert result["available"] is False and "리디렉션 거부" in result["status"]
        assert "other" not in seen                                          # 다른 서버에는 요청 자체가 가지 않음
        same = backend_client.call("GET", "/same", source="t")              # 같은 오리진은 따라감
        assert same["available"] is True and same["data"] == {"ok": 1}
        assert seen["ok_headers"].get("X-Api-Key") == "secret-key"
    finally:
        backend.shutdown()
        other.shutdown()


# ------------------------------------------------------------------ 2·3
def test_02_original_source_is_kept():
    question, reason = drop_inherited_conditions("H&M 월별 구매 건수 추이", "아마존 여성 월별 구매 건수 추이", False)
    assert question == "H&M 월별 구매 건수 추이" and "여성" in reason
    question, _ = drop_inherited_conditions("월별 구매 건수 추이 보여줘", "H&M 여성 월별 구매 건수 추이", False)
    assert question == "H&M 월별 구매 건수 추이 보여줘"                    # 원문에 출처가 없으면 재작성 출처 유지


def test_03_added_condition_in_same_group():
    question, reason = drop_inherited_conditions("여성 월별 구매 건수 추이", "여성·아동 월별 구매 건수 추이", False)
    assert question == "여성 월별 구매 건수 추이" and "아동" in reason
    # 동의어·부분 문자열은 같은 조건 → 되돌리지 않음
    assert drop_inherited_conditions("여성 니트 월별 구매", "여자 스웨터 월별 구매", False)[1] == ""
    assert drop_inherited_conditions("티셔츠 월별 구매 건수 추이", "H&M 티셔츠 월별 구매 건수 추이", False)[1] == ""
    assert drop_inherited_conditions("온라인 니트 월별 구매", "H&M 온라인 여성 니트 월별 구매", False)[1] != ""


# ------------------------------------------------------------------ 4
@pytest.mark.parametrize("text, ok", [
    ("워크플로 계속", True), ("워크플로 계속해줘", True), ("워크플로 재개", True), ("기획전 준비 이어서 해줘", True),
    ("워크플로 다시 시도", True), ("워크플로 계속하지 마", False), ("워크플로 계속해도 돼?", False),
    ("워크플로 계속 진행하면 뭐가 돼?", False),
])
def test_04_continue_only_full_command(text, ok):
    run = {"run_id": "r1", "workflow": "trend_planning", "status": "blocked", "blocked_reason": "미구현",
           "step_index": 0, "history": [], "events": []}
    reply, changed, resume = workflow.handle_command(text, run, {})
    assert resume is ok
    if not ok:
        assert changed is None and run["blocked_reason"] == "미구현"


# ------------------------------------------------------------------ 5
def test_05_records_object_dates_are_strings():
    df = pd.DataFrame({"t": pd.to_datetime(["2020-09-01", None])})
    df["d"] = df["t"].dt.date
    df["name"] = ["a", None]
    rows = records(df)
    assert rows[0] == {"t": "2020-09-01", "d": "2020-09-01", "name": "a"}
    assert rows[1]["d"] is None and rows[1]["name"] is None
    json.dumps(rows)


# ------------------------------------------------------------------ 6
def test_06_old_wal_set_aside_before_replace(tmp_path, monkeypatch):
    source = tmp_path / "Amazon_parquet"
    source.mkdir()
    for value, name in ((1, "meta_Clothing_Shoes_and_Jewelry.parquet"), (2, "Clothing_Shoes_and_Jewelry.parquet")):
        duckdb.sql(f"COPY (SELECT {value} AS a) TO '{(source / name).as_posix()}' (FORMAT parquet)")
    monkeypatch.setattr(db_setup, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(db_setup, "DB_DIR", tmp_path / "database")
    (tmp_path / "database").mkdir()
    target = tmp_path / "database" / "amazon_data.duckdb"
    target.write_bytes(b"old")
    db_setup.wal_path(target).write_bytes(b"old wal")                      # 이전 프로세스가 남긴 WAL
    assert db_setup.create_database("amazon", None, overwrite=True)
    assert not db_setup.wal_path(target).exists()
    kept = list((tmp_path / "database").glob("amazon_data.duckdb.wal.*.old"))
    assert len(kept) == 1 and kept[0].read_bytes() == b"old wal"            # 지우지 않고 옮겨 둠
    con = duckdb.connect(str(target), read_only=True)
    assert con.execute("SELECT a FROM amazon.meta").fetchone()[0] == 1
    con.close()
    assert not list((tmp_path / "database").glob("*.building.duckdb*"))   # 임시 파일 정리


# ------------------------------------------------------------------ 7·11
def test_07_style_tags_with_na_appearance():
    assert "하프집업" in KM.extract_style_tags("Half-zip sweater", pd.NA, pd.NA)
    assert "스트라이프" in KM.extract_style_tags("Top", "Striped jersey", "Stripe")
    frame = pd.DataFrame({"prod_name": ["Half-zip sweater"], "detail_desc": [pd.NA],
                          "graphical_appearance_name": pd.array([pd.NA], dtype="string")})
    assert "하프집업" in KM.add_style_tags(frame)["style_tags"].iloc[0]


def test_11_gender_unknown_is_not_full_match():
    no_gender = pd.DataFrame({"product_type_name": ["Sweater"]})
    assert not KM.gender_mask(no_gender, ["여성"]).iloc[0]
    with_gender = pd.DataFrame({"index_group_name": ["Ladieswear", "Menswear"]})
    assert list(KM.gender_mask(with_gender, ["여성"])) == [True, False]


# ------------------------------------------------------------------ 8·10
def test_08_10_reviews_with_na():
    assert review_analysis.parse_satisfaction(pd.NA) == {}
    products = pd.DataFrame({"item_id": ["1", "2"], "name": ["하프집업 니트", "하프집업 니트 울"],
                             "brand": pd.array([pd.NA, "B"], dtype="string"), "ranking": [1, 2]})
    reviews = pd.DataFrame({"item_id": ["1", "2"], "review": ["사이즈가 커요", "두께 적당"],
                            "satisfaction": pd.array([pd.NA, "사이즈 정사이즈"], dtype="string")})
    result = review_analysis.analyze_reviews(products, reviews, ["하프집업 니트"])
    assert result["reviews"] == 2                                          # 결측 응답 리뷰도 분모에 포함
    assert [p["brand"] for p in result["top_similar_products"]] == ["", "B"]


# ------------------------------------------------------------------ 9
def test_09_integer_keys_match():
    totals = pd.DataFrame({"article_id": [123, 123], "period": ["current", "previous"], "purchases": [12, 6],
                           "customers": [10, 5], "price_index": [0.1, 0.1]})
    weekly = pd.DataFrame({"article_id": [123], "week_start": [date(2020, 9, 1)], "purchases": [12]})
    info = pd.DataFrame({"article_id": [123], "prod_name": ["x"]})
    result = PA.summarize_sales(totals, weekly, info)
    row = result["rows"][0]
    assert row["article_id"] == "123" and row["purchases"] == 12
    keep = PA.summarize_sales(totals.assign(article_id="0108775015"), weekly.assign(article_id="0108775015"),
                              info.assign(article_id="0108775015"))
    assert keep["rows"][0]["article_id"] == "0108775015" and keep["rows"][0]["purchases"] == 12   # 앞자리 0 보존


# ------------------------------------------------------------------ 12·13
def _series(rows):
    return pd.DataFrame(rows, columns=["keyword", "period", "ratio", "request_id", "collected_at"])


def test_12_multiple_requests_without_dates_not_comparable():
    s = _series([("니트", "2026-01-01", 50, "A", None), ("니트", "2026-02-01", 80, "B", None)])
    df, info = trend_analysis.prepare_series(s, ["니트"])
    assert df.empty and info["니트"]["comparable"] is False
    out = trend_analysis.summarize_trends(s, ["니트"])
    assert out["missing_keywords"] == ["니트"] and any("비교 불가" in n for n in out["notes"])
    one = _series([("니트", "2026-01-01", 50, "A", None), ("니트", "2026-02-01", 80, "A", None)])
    df, info = trend_analysis.prepare_series(one, ["니트"])
    assert len(df) == 2 and info["니트"]["request_id"] == "A"              # 요청 하나면 그대로


def test_13_request_and_date_from_same_row():
    s = _series([("니트", "2026-01-01", 50, "A", "2026-03-01"), ("니트", "2026-02-01", 60, "A", "2026-03-01"),
                 ("니트", "2026-01-01", 10, "B", None), ("니트", "2026-02-01", 90, "B", None)])
    df, info = trend_analysis.prepare_series(s, ["니트"])
    assert info["니트"]["request_id"] == "A" and info["니트"]["collected_at"].startswith("2026-03-01")
    assert list(df["ratio"]) == [50, 60]                                    # B의 값이 섞이지 않음
