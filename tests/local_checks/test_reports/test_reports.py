"""보고서 테스트 — 일반 분석 보고서 · 기획전 실행 계획 보고서 (PDF + Word 2부).

- 대화 중 여러 분석이 기록(analysis_log)되고 "보고서 만들어줘"로 한 문서에 묶이는지
- 기획전 보고서: 확정값·워크플로 단계 결과·남은 단계, 초안 표시
- 표·그래프·SQL이 문서에 들어가는지, 새 숫자를 만들지 않는지(기록에 있는 값만)
- Slack Delivery가 PDF·Word를 첨부하는지
"""

import sqlite3

import matplotlib
import pandas as pd
import pytest
from langgraph.checkpoint.sqlite import SqliteSaver

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from agent_system.agents import market_analysis_agent, product_analysis_agent  # noqa: E402
from agent_system.tools.reporting import analysis_log; from agent_system.tools.reporting import builders; from agent_system.tools.reporting import writers  # noqa: E402
from agent_system.orchestrator.graph import build_graph, run_turn  # noqa: E402
from agent_system.orchestrator.tools import intent, report, routing  # noqa: E402
from agent_system.orchestrator.tools.intent import IntentDecision, StateUpdate  # noqa: E402
from agent_system.orchestrator.tools.routing import RouteDecision  # noqa: E402
from agent_system.agents import general_analysis_agent  # noqa: E402


# ------------------------------------------------------------------ 요청 판단
@pytest.mark.parametrize("text, kind", [
    ("보고서 만들어줘", "analysis"), ("지금까지 분석 보고서로 정리해줘", "analysis"), ("리포트 뽑아줘", "analysis"),
    ("기획전 보고서 만들어줘", "campaign"), ("실행 계획 보고서 작성해줘", "campaign"),
    ("기획전 실행 계획 보고서 줘", "campaign"),
    ("보고서에는 뭐가 들어가?", ""), ("H&M 니트 구매 건수", ""),
])
def test_detect(text, kind):
    assert report.detect(text) == kind


# ------------------------------------------------------------------ 그래프 흐름
class Script:
    def __init__(self):
        self.queue = []

    def push(self, **kw):
        self.queue.append(IntentDecision(reason="stub", **kw))

    def invoke(self, *a, **k):
        return {"structured_response": self.queue.pop(0)}


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(analysis_log, "DATA_DIR", tmp_path / "report_data")
    monkeypatch.setattr(report, "REPORT_DIR", tmp_path / "reports")
    script = Script()
    monkeypatch.setattr(intent, "get_intent_agent", lambda cfg=None: script)

    class Route:
        def invoke(self, *a, **k):
            return {"structured_response": RouteDecision(route="general_analysis")}
    monkeypatch.setattr(routing, "get_routing_agent", lambda cfg=None: Route())

    chart = tmp_path / "chart.png"
    plt.figure(figsize=(4, 2.5))
    plt.bar(["Sweater", "Trousers"], [130, 90])
    plt.savefig(chart)
    plt.close()

    def general(request):
        rows = 30 if "Top" in request.question else 3
        df = pd.DataFrame({"product_type_name": [f"type{i}" for i in range(rows)], "purchase_count": range(rows)})
        return {"final_answer": f"**{request.question}** 결과입니다.\n- 1위: type0\n- 기간: 2018-09~2020-09",
                "dataframe": df, "sql_query": "SELECT product_type_name, COUNT(*) FROM hm.transactions",
                "data_sources": ["hm"], "data_purpose": "상품 유형별 구매 건수", "data_scope_note": "Divided 라인 제외",
                "visualization_path": str(chart), "visualization_result": {"title": "유형별 구매", "chart_type": "bar"}}

    monkeypatch.setattr(general_analysis_agent, "run", general)
    graph = build_graph(SqliteSaver(sqlite3.connect(str(tmp_path / "m.sqlite"), check_same_thread=False)))

    def turn(text, thread="dm:U_REPORT"):
        return run_turn(text, thread, {"provider": "stub"}, graph=graph)

    return script, turn, graph, tmp_path


def test_analysis_report_bundles_conversation(env):
    script, turn, graph, tmp = env
    r = turn("보고서 만들어줘")
    assert "묶을 분석 결과가 아직 없습니다" in r["final_answer"] and r["attachments"] == []

    script.push(intent="analysis", standalone_question="H&M 상품 유형별 구매 Top 30")
    turn("H&M 상품 유형별 구매 Top 30")
    script.push(intent="analysis", standalone_question="H&M 채널별 구매 비중")
    turn("채널별 비중은?")
    r = turn("지금까지 분석 보고서로 만들어줘")
    assert r["turn_type"] == "report" and len(r["attachments"]) == 1 and r["attachments"][0].endswith(".docx")
    assert {p.rsplit(".", 1)[1] for p in r["attachments"]} == {"docx"}
    assert "분석 2건" in r["final_answer"] and "Top 30" in r["final_answer"]

    from docx import Document
    word = Document(next(p for p in r["attachments"] if p.endswith(".docx")))
    text = "\n".join(p.text for p in word.paragraphs)
    assert "CART SIGNAL 분석 보고서" in text and "H&M 상품 유형별 구매 Top 30 결과입니다." in text
    assert "**" not in text and "SELECT product_type_name" in text and "전체 30행 중 앞 20행" in text
    assert len(word.inline_shapes) == 2 and len(word.tables) >= 3          # 그래프 2개, 표지·목록·결과 표
    cells = {c.text for t in word.tables for row in t.rows for c in row.cells}
    assert "type19" in cells and "type20" not in cells                       # 표는 앞 20행만


def test_campaign_report_from_workflow(env, monkeypatch):
    """대표 문구 승인 전 초안 차단, 승인된 스냅샷의 초안과 Word 생성 검증."""
    import json
    from agent_system.orchestrator.tools import workflow
    from agent_system.workflows.trend_planning.workflow import WORKFLOW
    script, turn, graph, tmp = env
    r = turn("기획전 보고서 만들어줘")
    assert "만들 수 없습니다" in r["final_answer"] and not r["attachments"]
    ids = ["0775825001", "0837810001"]
    campaign = {"values": {"category": "아우터", "subtype": "경량패딩", "colors": "Black, Greenish Khaki",
                            "products": ", ".join(ids),
                            "selling_points": json.dumps({"points": ["색상별 스타일링 선택", "상품별 디자인 상세 비교"]}, ensure_ascii=False),
                            "page": json.dumps({"number": 3, "headline": "경량패딩 컬렉션"}, ensure_ascii=False)}}
    run = {"run_id": "report-test", "workflow": "trend_planning", "status": "paused",
           "step_index": next(i for i, (_, step) in enumerate(WORKFLOW.steps()) if step.no == 17),
           "verified_candidate_rows": [
               {"article_id": ids[0], "prod_name": "제품 A", "colour_group_name": "Black", "winter_online_purchases": 302},
               {"article_id": ids[1], "prod_name": "제품 B", "colour_group_name": "Greenish Khaki", "winter_online_purchases": 218}]}
    before = dict(run, status="waiting_input", waiting_key="page")
    msg, changed, resume = workflow.handle_command("기획전 보고서 초안 작성해줘", before, campaign)
    assert "대표 문구를 확정한 뒤" in msg and changed is None and not resume
    msg, changed, resume = workflow.handle_command("기획전 보고서 초안 작성해줘", run, campaign)
    assert not resume and changed["step_index"] == run["step_index"]
    assert changed["status"] == "paused" and changed["report_draft"]["status"] == "review"
    assert "기획전 운영 제안서 초안" in msg and "고객별 메시지 발송은 금지" in msg
    assert "발송 완료" not in msg
    # 상품 이미지 DB 조회는 별도 이미지 테스트에서 검증한다.
    monkeypatch.setattr(builders, "_confirmed_product_images", lambda *a, **kw: None)
    made = report.handle_report_request("campaign", [], campaign, changed)
    assert not made["errors"] and "초안" in made["reply"]
    docx, = made["attachments"]
    assert docx.endswith(".docx")
    from docx import Document
    word = Document(docx)
    text = "\n".join([p.text for p in word.paragraphs] + [c.text for t in word.tables for row in t.rows for c in row.cells])
    assert "기획전 타깃 및 운영 제안서 (초안)" in text
    assert "경량패딩 컬렉션" in text and all(i in text for i in ids)
    assert "302건" in text and "218건" in text
    assert "미확정" in text and "발송 완료" not in text



def test_log_limit_and_reset_files(tmp_path, monkeypatch):
    monkeypatch.setattr(analysis_log, "DATA_DIR", tmp_path)
    log = []
    for i in range(analysis_log.MAX_ENTRIES + 2):
        entry = analysis_log.make_entry({"final_answer": "a", "dataframe": pd.DataFrame({"x": [i]})},
                                        entry_id=f"t{i}", question="q", user_question="q", route="r", route_label="R")
        log = analysis_log.append(log, entry)
    assert len(log) == analysis_log.MAX_ENTRIES and log[0]["id"] == "t2"
    assert not (tmp_path / "t0.csv").exists() and (tmp_path / "t2.csv").exists()
    assert analysis_log.make_entry({"final_answer": "x", "error": "boom"}, entry_id="e", question="q",
                                   user_question="q", route="r", route_label="R") is None   # 실패 결과는 기록 안 함


def test_writer_reports_missing_package(monkeypatch, tmp_path):
    doc = builders.build_analysis_report([{"user_question": "q", "answer": "a", "sources": []}])

    def no_reportlab(*a, **k):
        raise ImportError("reportlab")
    monkeypatch.setattr(writers, "write_pdf", no_reportlab)
    out = writers.export_report(doc, tmp_path, "r")
    assert out["files"] == [str(tmp_path / "r.docx")] and "pip install reportlab" in out["errors"]["pdf"]


def test_slack_delivery_attaches_reports(tmp_path):
    from interfaces.slack.delivery import deliver_to_slack

    class FakeSlack:
        def __init__(self):
            self.files = []

        def chat_postMessage(self, **kw):
            return {"ok": True, "ts": "1"}

        def files_upload_v2(self, **kw):
            self.files.append(kw["filename"])
            return {"ok": True}

    (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4")
    (tmp_path / "a.docx").write_bytes(b"PK")
    slack = FakeSlack()
    out = deliver_to_slack({"turn_type": "report", "final_answer": "보고서입니다",
                            "attachments": [str(tmp_path / "a.pdf"), str(tmp_path / "a.docx"), "/etc/passwd"]},
                           slack, "C1", base_dir=tmp_path)
    assert slack.files == ["a.pdf", "a.docx"] and out["attachment_errors"]   # 프로젝트 밖 파일은 제외
