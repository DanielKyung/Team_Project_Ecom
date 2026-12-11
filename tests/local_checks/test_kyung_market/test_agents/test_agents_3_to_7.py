"""현재 전문 Agent 등록 및 워크플로 실행 안전성 검증."""

import pytest

from agent_system.orchestrator import registry
from agent_system.tools.execution import mail_tools


ANALYSIS_AGENTS = {
    "general_analysis",
    "market_analysis",
    "product_analysis",
    "targeting",
}

WORKFLOW_AGENTS = {
    "content_generation",
    "validation",
    "reporting",
    "campaign_execution",
}


def test_registered_agents():
    specs = registry.get_agents(enabled_only=False)

    assert len(specs) == 8
    assert {spec.name for spec in specs} == (
        ANALYSIS_AGENTS | WORKFLOW_AGENTS
    )
    assert all(spec.enabled for spec in specs)


def test_routable_agents():
    specs = registry.get_routable_agents()

    assert {spec.name for spec in specs} == ANALYSIS_AGENTS
    assert all(not spec.workflow_only for spec in specs)


def test_default_agent():
    assert registry.get_default_agent().name == "general_analysis"


@pytest.mark.parametrize("name", sorted(
    ANALYSIS_AGENTS | WORKFLOW_AGENTS
))
def test_agent_runner_exists(name):
    spec = registry.get_agent(name)

    assert spec is not None
    assert callable(spec.load_runner())


def test_targeting_uses_purchase_model_agent():
    spec = registry.get_agent("targeting")

    assert spec.runner == (
        "agent_system.agents.model_targeting_agent:run"
    )


@pytest.mark.parametrize("name", sorted(WORKFLOW_AGENTS))
def test_workflow_only_agents(name):
    spec = registry.get_agent(name)

    assert spec.enabled
    assert spec.workflow_only

    module_name = spec.runner.split(":")[0]
    from importlib import import_module
    module = import_module(module_name)

    # 일반 업무 Agent와 실행 Tool 등록부의 일치 여부 확인
    if hasattr(module, "WORKFLOW_TOOLS"):
        assert set(spec.tools) == set(module.WORKFLOW_TOOLS)


@pytest.mark.parametrize("name", sorted(WORKFLOW_AGENTS))
def test_unknown_workflow_tool_is_blocked(name):
    with pytest.raises(ValueError):
        registry.invoke_workflow_tool(
            name,
            "__unregistered_action__"
        )


@pytest.mark.parametrize("name", sorted(ANALYSIS_AGENTS))
def test_analysis_agents_cannot_use_workflow_dispatch(name):
    spec = registry.get_agent(name)

    with pytest.raises(ValueError):
        registry.invoke_workflow_tool(name, spec.tools[0])


def test_unknown_agent_is_blocked():
    with pytest.raises(ValueError):
        registry.invoke_workflow_tool(
            "__unknown_agent__",
            "run"
        )


def test_customer_bulk_delivery_is_not_registered():
    spec = registry.get_agent("campaign_execution")

    assert "send_campaign_messages" not in spec.tools
    assert "schedule_campaign_followup" not in spec.tools


def test_email_requires_explicit_confirmation(monkeypatch, tmp_path):
    # 승인하지 않은 경우 메일 서버에 접근하면 안 됨
    def unexpected_smtp(*args, **kwargs):
        pytest.fail("승인 없이 SMTP에 접근했습니다.")

    monkeypatch.setattr(
        mail_tools.smtplib,
        "SMTP",
        unexpected_smtp
    )

    with pytest.raises(PermissionError):
        mail_tools.send_team_approval(
            tmp_path / "review.json",
            confirm=False
        )
