"""LangChain 호출 단위 수집. 응답 전체 사용량을 우선해 중복 집계를 피합니다."""
from threading import Lock
from time import perf_counter
from langchain_core.callbacks import BaseCallbackHandler
from common.llm_usage.collector import record, request_id, normalize


class UsageCallback(BaseCallbackHandler):
    # 호출 시작 컨텍스트에서 요청 ID를 확보합니다.
    run_inline = True

    def __init__(self, provider, model):
        self.provider, self.model = provider, model
        self._calls = {}
        self._lock = Lock()

    def on_chat_model_start(self, serialized, messages, *, run_id, metadata=None, **kwargs):
        meta = metadata or {}
        agent = meta.get("agent_name") or meta.get("langgraph_node") or "unknown"
        # 자유 텍스트가 아닌 노드 이름만 허용
        if not isinstance(agent, str) or not agent.replace("_", "").replace("-", "").isalnum() or len(agent) > 80:
            agent = "unknown"
        with self._lock:
            self._calls[run_id] = (perf_counter(), request_id(), agent)

    def _finish(self, run_id, usage, status):
        with self._lock:
            state = self._calls.pop(run_id, None)
        if state is None:
            return
        start, req, agent = state
        record(self.provider, self.model, agent, usage, status=status,
               latency_ms=(perf_counter()-start)*1000, call_id=run_id, run_id=req)

    def on_llm_end(self, response, *, run_id, **kwargs):
        usage = (response.llm_output or {}).get("token_usage")
        if not any(v is not None for v in normalize(usage).values()):
            # 단일 생성 결과만 사용; 다중 후보를 무조건 합치면 중복될 수 있습니다.
            usage = None
            if len(response.generations) == 1 and response.generations[0]:
                usage = getattr(getattr(response.generations[0][0], "message", None), "usage_metadata", None)
        self._finish(run_id, usage, "success")

    def on_llm_error(self, error, *, run_id, **kwargs):
        self._finish(run_id, None, "error")
