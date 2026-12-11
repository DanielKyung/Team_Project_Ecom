"""② Product Analysis Agent 테스트 (가짜 H&M DB·가짜 LLM·가짜 백엔드, API 키·실제 DB 불필요).

- 로컬 모드: H&M DuckDB 읽기 전용 + shared_analysis/product 계산
- 백엔드 모드: CART_SIGNAL_BACKEND_URL → /products/* API 호출
- Agent: LLM이 Tool을 고르고, 답변 끝에 근거 출처(기간)가 붙는지 / Orchestrator 라우팅
"""

import json
import sqlite3
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlparse

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

sys.path.insert(0, str(Path(__file__).resolve().parent))
from product_fixtures import write_hm_db  # noqa: E402
from agent_system.agents import product_analysis_agent as product_agent  # noqa: E402
from agent_system.orchestrator.registry import AgentRequest  # noqa: E402
from agent_system.tools import product_tools as T  # noqa: E402

BACKEND_ENV = ("CART_SIGNAL_BACKEND_URL", "CART_SIGNAL_BACKEND_API_KEY", "CART_SIGNAL_BACKEND_TOKEN")


@pytest.fixture
def local_mode(tmp_path, monkeypatch):
    for key in BACKEND_ENV + ("CART_SIGNAL_ANALYSIS_AS_OF",):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CART_SIGNAL_HM_DB", write_hm_db(tmp_path / "hm_data.duckdb"))
    monkeypatch.setenv("CART_SIGNAL_AMAZON_DB", str(tmp_path / "no_amazon.duckdb"))
    # 실제 h-and-m-parquet/images가 있어도 테스트는 가짜 DB 기준 (이미지 폴더 없음)
    from agent_system.common_tools.local_data import hm_images
    monkeypatch.delenv(hm_images.ENV_DIR, raising=False)
    monkeypatch.setattr(hm_images, "DEFAULT_DIR", tmp_path / "no_images")


# ------------------------------------------------------------------ Tool: 로컬 모드
def test_search_products(local_mode):
    r = T.search_products("여성 하프집업 니트")
    assert r["available"] and r["data"]["total_articles"] == 2 and r["data"]["total_products"] == 1
    assert {row["article_id"] for row in r["data"]["rows"]} == {"0100000001", "0100000002"}
    assert r["data"]["style_tag_counts"]["하프집업"] == 2 and r["evidence"][0]["source_type"] == "hm_product"
    brown = T.search_products("브라운 니트")
    assert {row["article_id"] for row in brown["data"]["rows"]} == {"0100000002", "0200000001"}
    assert T.search_products("니트", name_contains="wool")["data"]["total_articles"] == 1
    none = T.search_products("요즘 뜨는 거")
    assert none["data"]["total_articles"] == 0 and "조건을 만들지 못했습니다" in none["data"]["note"]


def test_match_product_keywords(local_mode):
    r = T.match_product_keywords(["하프집업 니트", "퍼플 니트"], base_query="여성")
    by = {k["keyword"]: k for k in r["data"]["keywords"]}
    assert by["하프집업 니트"]["full_match_articles"] == 2      # 남성 하프집업은 base_query로 제외
    assert by["퍼플 니트"]["full_match_articles"] == 1 and "여성" in r["data"]["scope"]


def test_analyze_product_sales_same_period(local_mode):
    r = T.analyze_product_sales(article_ids=["100000001", "0100000002", "0200000001", "9999999999"])
    d = r["data"]
    assert d["period"]["start"] == "2020-08-26" and d["period"]["end"] == "2020-09-22" and d["channel"] == "온라인"
    rows = {row["article_id"]: row for row in d["rows"]}
    assert rows["0100000001"]["purchases"] == 30 and rows["0100000001"]["customers"] == 20   # 매장 5건 제외
    assert rows["0100000001"]["growth_rate"] == 1.0 and rows["0100000002"]["growth_rate"] is None
    assert rows["0200000001"]["growth_rate"] == 0.0 and d["total_purchases"] == 60
    assert d["unknown_ids"] == ["9999999999"] and "0100000002" in d["small_sample"]
    assert sum(w["purchases"] for w in rows["0100000001"]["weekly"]) == 30
    assert T.analyze_product_sales(article_ids=["0100000001"], channel="all")["data"]["rows"][0]["purchases"] == 35
    model = T.analyze_product_sales(product_codes=["0100000"])["data"]
    assert model["rows"][0]["purchases"] == 40 and "상품 모델" in model["level"]


def test_get_product_details(local_mode):
    r = T.get_product_details(["0100000001"])
    row = r["data"]["rows"][0]
    assert row["materials"] == ["코튼"] and "하프집업" in row["design_features"]
    assert row["other_colours"] == [{"article_id": "0100000002", "colour_group_name": "Yellowish Brown"}]
    assert row["image_path"] == "010/0100000001.jpg" and row["image_available"] is False


def test_compare_product_candidates(local_mode):
    r = T.compare_product_candidates(["0100000001", "0100000002", "0200000001"], ["브라운 하프집업 니트"])
    d = r["data"]
    # 0100000002만 3요소(카테고리·색상·하프집업) 모두 일치, 나머지 둘은 2/3로 같아 구매 건수(30 > 20) 순
    assert [row["article_id"] for row in d["rows"]] == ["0100000002", "0100000001", "0200000001"]
    assert d["best_by"]["purchases"] == "0100000001" and d["period"]["end"] == "2020-09-22"
    assert {e["source_type"] for e in r["evidence"]} == {"hm_product", "hm_sales"}


def test_local_mode_without_db(tmp_path, monkeypatch):
    for key in BACKEND_ENV:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CART_SIGNAL_HM_DB", str(tmp_path / "none.duckdb"))
    r = T.search_products("니트")
    assert r["available"] is False and "미연결" in r["status"]


# ------------------------------------------------------------------ Tool: 백엔드 모드
class FakeBackend(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *args):
        pass

    def _send(self, code, body):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        FakeBackend.seen.append(("GET", urlparse(self.path).path))
        if urlparse(self.path).path.startswith("/products/"):
            return self._send(200, {"data": {"article_id": urlparse(self.path).path.split("/")[-1]}})
        self._send(404, {"detail": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        FakeBackend.seen.append(("POST", self.path, body))
        if self.path == "/products/sales":
            return self._send(503, {"detail": "분석 데이터 갱신 중"})
        self._send(200, {"data": {"rows": []}})


@pytest.fixture
def backend_mode(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), FakeBackend)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("CART_SIGNAL_BACKEND_URL", f"http://127.0.0.1:{server.server_port}")
    FakeBackend.seen.clear()
    yield
    server.shutdown()


def test_local_product_tools_do_not_use_legacy_backend(local_mode, backend_mode):
    r = T.match_product_keywords(["하프집업 니트"], base_query="여성")
    assert r["available"]
    assert r["data"]["keywords"][0]["full_match_articles"] == 2
    sales = T.analyze_product_sales(article_ids=["100000001"])
    assert sales["available"] and sales["data"]["rows"][0]["article_id"] == "0100000001"
    assert sales["data"]["rows"][0]["purchases"] == 30
    details = T.get_product_details(["0100000001", "0100000002"])
    assert [r["article_id"] for r in details["data"]["rows"]] == ["0100000001", "0100000002"]
    assert FakeBackend.seen == []


# ------------------------------------------------------------------ Agent (가짜 LLM)
class FakeToolModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def fake_model(*messages):
    return lambda cfg=None: FakeToolModel(messages=iter(list(messages)))


def request(question="브라운이랑 네이비 하프집업 후보 최근 4주 온라인 구매 비교해줘"):
    return AgentRequest(question=question, user_question=question, llm_config={"provider": "stub"})


def test_agent_run_local(local_mode, monkeypatch, capsys):
    monkeypatch.setattr(product_agent, "get_product_model", fake_model(
        AIMessage(content="", tool_calls=[
            {"name": "compare_product_candidates", "id": "c1",
             "args": {"article_ids": ["0100000001", "0100000002"], "keywords": ["하프집업 니트"]}},
            {"name": "search_products", "id": "c2", "args": {"query": "하프집업 니트"}},
        ]),
        AIMessage(content="네이비(0100000001)가 같은 기간 온라인 구매 30건으로 많습니다."),
    ))
    result = product_agent.run(request())
    assert not result.get("error") and result["final_answer"].startswith("네이비")
    assert "근거 출처·데이터 상태" in result["final_answer"] and "기간 2020-08-26~2020-09-22 온라인" in result["final_answer"]
    assert result["data_sources"] == ["hm"]
    assert list(result["dataframe"]["article_id"]) == ["0100000001", "0100000002"]   # 비교 표가 우선
    assert isinstance(result["dataframe"]["style_tags"].iloc[0], str)
    pr = result["product_result"]
    assert [t["name"] for t in pr["tools"]] == ["search_products", "compare_product_candidates"]
    assert pr["article_ids"] == ["0100000001", "0100000002"] and pr["keywords"] == ["하프집업 니트"]
    log = capsys.readouterr().out
    assert "[Tool 호출]" in log and "[Tool 요약]" in log and "product_analysis" in log


def test_agent_llm_failure(local_mode, monkeypatch):
    def broken(cfg=None):
        raise RuntimeError("no key")
    monkeypatch.setattr(product_agent, "get_product_model", broken)
    result = product_agent.run(request())
    assert result["error"].startswith("RuntimeError") and "상품 분석을 완료하지 못했습니다" in result["final_answer"]


def test_prompt_has_status_and_rules(local_mode):
    prompt = product_agent.build_system_prompt({"values": {"category": "니트"}})
    assert "category=니트" in prompt and "데이터 마지막 날 2020-09-22" in prompt and "매출액" in prompt


def test_tool_names_follow_design():
    assert list(T.PRODUCT_TOOLS) == ["search_products", "match_product_keywords", "analyze_product_sales",
                                     "get_product_details", "compare_product_candidates"]
    from agent_system.orchestrator import registry
    spec = next(s for s in registry.get_agents() if s.name == "product_analysis")
    assert tuple(T.PRODUCT_TOOLS) == spec.tools and spec.enabled


# ------------------------------------------------------------------ Orchestrator 연결
def test_orchestrator_routes_to_product(local_mode, monkeypatch, tmp_path):
    from langgraph.checkpoint.sqlite import SqliteSaver
    from agent_system.orchestrator.graph import build_graph, run_turn
    from agent_system.orchestrator.tools import intent, routing
    from agent_system.orchestrator.tools.intent import IntentDecision
    from agent_system.orchestrator.tools.routing import RouteDecision

    class Stub:
        def __init__(self, value):
            self.value = value

        def invoke(self, *a, **k):
            return {"structured_response": self.value}

    monkeypatch.setattr(intent, "get_intent_agent", lambda cfg=None: Stub(IntentDecision(
        intent="analysis", standalone_question="하프집업 니트 중 우리 상품 후보 찾아줘", reason="stub")))
    monkeypatch.setattr(routing, "get_routing_agent", lambda cfg=None: Stub(RouteDecision(route="product_analysis")))
    monkeypatch.setattr(product_agent, "get_product_model", fake_model(
        AIMessage(content="", tool_calls=[{"name": "match_product_keywords", "id": "c1",
                                           "args": {"keywords": ["하프집업 니트"]}}]),
        AIMessage(content="하프집업 니트에 맞는 상품은 3개입니다."),
    ))
    graph = build_graph(SqliteSaver(sqlite3.connect(str(tmp_path / "m.sqlite"), check_same_thread=False)))
    result = run_turn("하프집업 니트 후보 찾아줘", "dm:U_PRODUCT", {"provider": "stub", "model": "stub"}, graph=graph)
    assert "3개입니다" in result["final_answer"]
    state = graph.get_state({"configurable": {"thread_id": "dm:U_PRODUCT"}}).values
    assert state["last_analysis"].get("route") == "product_analysis"


# ------------------------------------------------------------------ 후속 질문 · 캐시 (CodeRabbit 리뷰 반영)
def test_followup_input_has_previous_preview(local_mode, monkeypatch):
    seen = []

    class Recorder(FakeToolModel):
        def invoke(self, messages, *args, **kwargs):
            seen.append(messages)
            return super().invoke(messages, *args, **kwargs)

    monkeypatch.setattr(product_agent, "get_product_model",
                        lambda cfg=None: Recorder(messages=iter([AIMessage(content="비교했습니다.")])))
    req = AgentRequest(question="그 후보들 4주 구매 비교해줘", user_question="그 후보들 비교해줘",
                       llm_config={"provider": "stub"}, is_followup=True,
                       last_analysis={"question": "하프집업 니트 후보", "preview": "article_id\n0100000001\n0100000002"})
    assert product_agent.run(req)["final_answer"].startswith("비교했습니다")
    text = str(seen[0])
    assert "[직전 상품 분석 요약]" in text and "0100000002" in text and "\\\\n[이번" not in text
    first = AgentRequest(question="하프집업 니트 후보", user_question="하프집업 니트 후보", llm_config={})
    assert product_agent.build_user_input(first) == "하프집업 니트 후보"      # 새 질문은 그대로


def test_articles_cache_reloads_when_db_changes(local_mode, tmp_path, monkeypatch):
    from agent_system.common_tools.local_data import hm_products as H
    first = H.articles()
    assert H.articles() is first                                   # 같은 DB면 캐시 재사용
    monkeypatch.setenv("CART_SIGNAL_HM_DB", write_hm_db(tmp_path / "other.duckdb"))
    second = H.articles()
    assert second is not first and len(first) == 6                 # 바뀌면 다시 읽고, 이전 값은 그대로
