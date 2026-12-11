"""외부 API/DB 없이 진행 상태 전달과 기존 실행 경계의 동작을 검사한다."""
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from threading import Barrier

import pytest

from agent_system.orchestrator.tools.progress import agent_progress, emit_progress, progress_scope
from agent_system.orchestrator import registry


def test_consecutive_duplicate_only():
    events = []
    with progress_scope(events.append):
        for message in ('A', 'A', 'B', 'B', 'A'):
            emit_progress(message)
    emit_progress('outside')
    assert events == ['A', 'B', 'A']


def test_callback_failure_does_not_break_work_and_can_retry():
    events = []
    def reporter(text):
        events.append(text)
        if len(events) == 1:
            raise RuntimeError('Slack unavailable')
        if len(events) == 2:
            return False
        return True
    with progress_scope(reporter):
        for _ in range(4):
            emit_progress('A')
    assert events == ['A', 'A', 'A']


def test_nested_scope_and_restore():
    outer, inner = [], []
    with progress_scope(outer.append):
        emit_progress('A')
        with progress_scope(inner.append):
            emit_progress('A')
        with progress_scope(None):
            emit_progress('hidden')
        emit_progress('A')
        emit_progress('B')
    assert outer == ['A', 'B'] and inner == ['A']


def test_graph_worker_context_shared_dedup():
    events = []
    with ThreadPoolExecutor(2) as pool, progress_scope(events.append):
        first = pool.submit(copy_context().run, emit_progress, 'A')
        second = pool.submit(copy_context().run, emit_progress, 'A')
        first.result(); second.result()
        emit_progress('B')
    assert events == ['A', 'B']


def test_parallel_requests_isolated():
    barrier = Barrier(2)
    def request():
        events = []
        with progress_scope(events.append):
            barrier.wait(timeout=5)
            emit_progress('same')
            emit_progress('same')
        return events
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.submit(request), pool.submit(request)
        assert a.result(timeout=10) == b.result(timeout=10) == ['same']


@pytest.mark.parametrize('name', ['content_generation', 'validation', 'reporting', 'campaign_execution'])
def test_real_registry_dispatch_emits_before_runner(monkeypatch, name):
    spec = registry.get_agent(name)
    action = spec.tools[0]
    events = []
    sentinel = object()
    def runner(actual_action, *args, **kwargs):
        assert events == [agent_progress(name)]
        assert actual_action == action and args == (1,) and kwargs == {'x': 2}
        return sentinel
    monkeypatch.setattr(registry.AgentSpec, 'load_runner', lambda self: runner)
    with progress_scope(events.append):
        assert registry.invoke_workflow_tool(name, action, 1, x=2) is sentinel
    assert events == [agent_progress(name)]


def test_invalid_tool_never_emits_or_loads(monkeypatch):
    events = []
    monkeypatch.setattr(registry.AgentSpec, 'load_runner', lambda self: pytest.fail('invalid tool loaded'))
    with progress_scope(events.append):
        for name, action in [('reporting', 'invalid'), ('general_analysis', 'validate_select_sql'), ('unknown', 'x')]:
            with pytest.raises(ValueError):
                registry.invoke_workflow_tool(name, action)
    assert events == []


def test_runner_exception_preserved_even_if_slack_fails(monkeypatch):
    def fail(*args, **kwargs):
        raise ValueError('business error')
    def fail_status(text):
        raise RuntimeError('Slack error')
    monkeypatch.setattr(registry.AgentSpec, 'load_runner', lambda self: fail)
    with progress_scope(fail_status), pytest.raises(ValueError, match='business error'):
        registry.invoke_workflow_tool('reporting', registry.get_agent('reporting').tools[0])
