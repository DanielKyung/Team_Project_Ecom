"""이미지를 쓰는 Agent 흐름 테스트 — 대화(Orchestrator 그래프)에서 상품 이미지가 보고서까지 이어지는지.

가짜 H&M DB·가짜 이미지·가짜 LLM (API 키·실제 DB 불필요)
- 상품 분석 Agent: Tool 결과 이미지 상태 → product_images → 대화 기록(analysis_log) → 분석 보고서 PDF·Word
- 후속 질문으로 다른 후보를 보면 그 후보 이미지도 따로 기록
- 워크플로(trend_planning) 단계 결과의 상품 이미지 → 기획전 실행 계획 보고서
- 이미지 파일 경로는 Slack 답변·LLM 입력에 나오지 않음
"""

import json
import sqlite3
import sys
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.sqlite import SqliteSaver

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "test_kyung_market" / "test_agents"))
from image_fixtures import docx_image_count, docx_text, pdf_image_count, prepare  # noqa: E402
from test_product_analysis_agent import FakeToolModel  # noqa: E402
from agent_system.agents import market_analysis_agent, product_analysis_agent  # noqa: E402
from agent_system.tools.reporting import analysis_log  # noqa: E402
from agent_system.orchestrator.graph import build_graph, run_turn  # noqa: E402
from agent_system.orchestrator.tools import intent, report, routing  # noqa: E402
from agent_system.orchestrator.tools.intent import IntentDecision, StateUpdate  # noqa: E402
from agent_system.orchestrator.tools.routing import RouteDecision  # noqa: E402


class Script:
    """대화 판단 LLM 대신 정해 둔 판단을 차례로 돌려줌."""

    def __init__(self):
        self.queue = []

    def push(self, **kw):
        self.queue.append(IntentDecision(reason="stub", **kw))

    def invoke(self, *a, **k):
        return {"structured_response": self.queue.pop(0)}


class ModelScript:
    """상품 분석 LLM 대신: 질문마다 부를 Tool 호출과 최종 답변을 차례로 돌려줌. LLM 입력도 기록."""

    def __init__(self):
        self.turns, self.inputs = [], []

    def add(self, tool_calls, answer):
        self.turns.append([AIMessage(content="", tool_calls=tool_calls), AIMessage(content=answer)])

    def __call__(self, cfg=None):
        messages = self.turns.pop(0)
        script = self

        class Recording(FakeToolModel):
            def _generate(self, msgs, stop=None, run_manager=None, **kwargs):
                script.inputs.append("\n".join(str(m.content) for m in msgs))
                return super()._generate(msgs, stop=stop, run_manager=run_manager, **kwargs)

        return Recording(messages=iter(messages))


@pytest.fixture
def env(tmp_path, monkeypatch):
    images = prepare(tmp_path, monkeypatch)
    monkeypatch.setattr(analysis_log, "DATA_DIR", tmp_path / "report_data")
    monkeypatch.setattr(report, "REPORT_DIR", tmp_path / "reports")
    script = Script()
    monkeypatch.setattr(intent, "get_intent_agent", lambda cfg=None: script)

    class Route:
        def invoke(self, *a, **k):
            return {"structured_response": RouteDecision(route="product_analysis")}
    monkeypatch.setattr(routing, "get_routing_agent", lambda cfg=None: Route())
    model = ModelScript()
    monkeypatch.setattr(product_analysis_agent, "get_product_model", model)
    graph = build_graph(SqliteSaver(sqlite3.connect(str(tmp_path / "m.sqlite"), check_same_thread=False)))

    def turn(text, thread="dm:U_IMAGE"):
        return run_turn(text, thread, {"provider": "stub"}, graph=graph)

    return script, model, turn, graph, images


def compare_call(ids, call_id="c1"):
    return [{"name": "compare_product_candidates", "id": call_id, "args": {"article_ids": ids, "keywords": ["하프집업 니트"]}}]


def log_of(graph, thread="dm:U_IMAGE"):
    return graph.get_state({"configurable": {"thread_id": thread}}).values.get("analysis_log") or []


def test_product_images_flow_into_analysis_report(env):
    script, model, turn, graph, images = env
    script.push(intent="analysis", standalone_question="하프집업 후보 비교")
    model.add(compare_call(["0100000001", "0100000002", "0200000001"]), "네이비 0100000001이 구매가 많습니다.")
    r = turn("하프집업 후보 비교해줘")
    assert r["turn_type"] == "analysis" and r["final_answer"].startswith("네이비")
    assert str(images) not in r["final_answer"]                                 # 실제 파일 위치는 답변에 없음
    assert all(str(images) not in text for text in model.inputs)               # LLM 입력에도 없음
    assert "image_available" in model.inputs[-1]                                # Tool 결과의 이미지 상태는 LLM이 봄

    entry = log_of(graph)[-1]
    assert [i["article_id"] for i in entry["images"]] == ["0100000001", "0100000002"]   # 이미지 없는 상품 제외

    r = turn("보고서 만들어줘")
    assert r["turn_type"] == "report" and len(r["attachments"]) == 1 and r["attachments"][0].endswith(".docx")
    docx = next(p for p in r["attachments"] if p.endswith(".docx"))
    # Word 초안에 상품 이미지 2개가 포함되었는지 확인
    assert docx_image_count(docx) == 2
    text = docx_text(docx)
    assert "0100000001 · Hakan half zip · Dark Blue" in text and "상품 분석" in text


def test_followup_keeps_images_per_analysis(env):
    script, model, turn, graph, images = env
    script.push(intent="analysis", standalone_question="하프집업 후보 비교")
    model.add(compare_call(["0100000001", "0100000002"]), "하프집업 후보 2개입니다.")
    turn("하프집업 후보 비교해줘")
    script.push(intent="analysis", standalone_question="가디건 0300000001 상세", is_followup=False)
    model.add([{"name": "get_product_details", "id": "d1", "args": {"article_ids": ["0300000001", "0400000001"]}}],
              "케이블 가디건 상세입니다. 0400000001은 원본에 이미지가 없습니다.")
    turn("가디건 0300000001이랑 0400000001 상세 보여줘")
    log = log_of(graph)
    assert [[i["article_id"] for i in e["images"]] for e in log] == [["0100000001", "0100000002"], ["0300000001"]]
    r = turn("지금까지 분석 보고서로 만들어줘")
    docx = next(p for p in r["attachments"] if p.endswith(".docx"))
    assert docx_image_count(docx) == 3 and "분석 2건" in r["final_answer"]


def test_no_images_when_folder_missing(env, monkeypatch, tmp_path):
    script, model, turn, graph, images = env
    monkeypatch.setenv("CART_SIGNAL_HM_IMAGE_DIR", str(tmp_path / "moved_away"))   # 이미지 폴더를 못 찾는 경우
    script.push(intent="analysis", standalone_question="하프집업 후보 비교")
    model.add(compare_call(["0100000001"]), "후보 1개입니다. 이미지 파일을 찾지 못했습니다.")
    r = turn("하프집업 후보 비교해줘")
    assert not r.get("error")
    assert log_of(graph)[-1]["images"] == []
    assert "이미지 파일을 찾지 못함" in model.inputs[-1]                          # 상태는 LLM에 전달
    r = turn("보고서 만들어줘")
    docx = next(p for p in r["attachments"] if p.endswith(".docx"))
    assert docx_image_count(docx) == 0


def test_workflow_step_images_in_campaign_report(env, monkeypatch):
    """워크플로 기록의 이미지 순서와 확정 상품만 첨부하는 문서 경계를 검증한다."""
    from agent_system.common_tools.local_data import hm_images
    from agent_system.workflows.base import new_run
    from agent_system.workflows.registry import get_workflow
    script, model, turn, graph, images = env
    run = new_run(get_workflow("trend_planning"), "기획전 준비")
    ids = ["0100000002", "0100000001", "0300000001"]
    files = hm_images.image_files(ids)
    result = {"final_answer": "상품 후보 3개", "data_sources": ["hm"],
              "product_images": [{"article_id": f["article_id"], "label": f["article_id"], "path": f["path"]} for f in files]}
    entry = analysis_log.make_entry(result, entry_id="workflow-images", question="상품 후보", user_question="상품 후보",
                                    route="product_analysis", route_label="상품 분석", kind="workflow_step",
                                    workflow={"run_id": run["run_id"], "workflow": "trend_planning", "step_no": 8, "step_title": "상품 찾기"})
    assert entry["kind"] == "workflow_step"
    assert [i["article_id"] for i in entry["images"]] == ids
    entries = analysis_log.append([], entry)
    campaign = {"values": {"category": "니트·스웨터", "products": ", ".join(ids[:2])}}
    # 실제 보고서 Tool과 Word writer를 사용한다. 미확정 후보는 첨부하지 않는다.
    made = report.handle_report_request("campaign", entries, campaign, run)
    assert not made["errors"]
    docx, = made["attachments"]
    assert docx.endswith(".docx") and docx_image_count(docx) == 2
    from docx import Document
    import zipfile
    with zipfile.ZipFile(docx) as archive:
        embedded = [archive.read(n) for n in archive.namelist() if n.startswith("word/media/")]
    # 파일 내용이 서로 다른 경우에만 바이트로 후보 제외를 검증할 수 있다.
    expected = [Path(f["path"]).read_bytes() for f in files[:2]]
    excluded = Path(files[2]["path"]).read_bytes()
    assert all(data in embedded for data in expected)
    if excluded not in expected:
        assert excluded not in embedded
    text = docx_text(docx)
    assert ids[0] in text and ids[1] in text and ids[2] not in text
    assert text.index(ids[0]) < text.index(ids[1])
    assert str(images) not in made["reply"] and str(images) not in text
