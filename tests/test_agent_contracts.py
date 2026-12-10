from unittest.mock import patch

from nexus.core.missions import MissionStore
from nexus.core.swarm.contracts import resolve_step_agent, validate_mission_plan
from nexus.core.swarm.orchestrator import execute_swarm_plan
from nexus.models.planner import MissionPlan, TaskStep, StepStatus
from nexus.models.warden import ActionCategory
from nexus.models.agent import AgentCapabilities, AgentStatus, InvocationMode


def _plan(agent: str = "codex") -> MissionPlan:
    return MissionPlan(
        mission_id="mission-contract",
        goal="Implement a feature",
        steps=[TaskStep(
            step_id="step-1",
            description="Implement the feature",
            preferred_agent=agent,
            action_category=ActionCategory.write_source,
        )],
    )


def test_valid_plan_satisfies_execution_contract():
    assert validate_mission_plan(_plan()) == []


def test_plan_rejects_unknown_agent_and_duplicate_step_ids():
    plan = _plan("unknown-agent")
    plan.steps.append(plan.steps[0].model_copy())

    issues = validate_mission_plan(plan)

    assert any("unknown agent 'unknown-agent'" in issue for issue in issues)
    assert any("duplicates step ID 'step-1'" in issue for issue in issues)


def test_invalid_plan_is_recorded_without_invoking_agent(tmp_path):
    plan = _plan("unknown-agent")
    with patch("nexus.core.swarm.orchestrator.prompt_approval") as approval:
        result = execute_swarm_plan(plan, tmp_path)

    assert result.status == StepStatus.failed
    assert "unknown agent" in result.summary
    approval.assert_not_called()
    saved = MissionStore(tmp_path).get(plan.mission_id)
    assert saved["status"] == "failed"
    assert "unknown agent" in saved["result"]["summary"]


def test_router_skips_unavailable_preference_and_selects_capable_ready_agent():
    def adapter(name: str, status: AgentStatus, terminal: bool):
        class FakeAgent:
            NAME = name

            def status(self):
                return status

            def capabilities(self):
                return AgentCapabilities(
                    repo_reasoning=True,
                    terminal_access=terminal,
                    multi_file_edit=True,
                    max_context_tokens=1000,
                    supports_streaming=False,
                    invocation_mode=InvocationMode.cli,
                )

        return FakeAgent

    registry = {
        "codex": adapter("codex", AgentStatus.unreachable, True),
        "antigravity": adapter("antigravity", AgentStatus.ready, True),
        "kiro": adapter("kiro", AgentStatus.ready, False),
    }
    step = _plan("codex").steps[0].model_copy(
        update={"action_category": ActionCategory.execute_commands}
    )

    selected, reason = resolve_step_agent(step, registry)

    assert selected == "antigravity"
    assert "routed to ready agent 'antigravity'" in reason


def test_router_fails_clearly_when_no_agent_supports_required_capability():
    def non_terminal_agent(name: str):
        class FakeAgent:
            NAME = name

            def status(self):
                return AgentStatus.ready

            def capabilities(self):
                return AgentCapabilities(
                    repo_reasoning=True,
                    terminal_access=False,
                    multi_file_edit=True,
                    max_context_tokens=1000,
                    supports_streaming=False,
                    invocation_mode=InvocationMode.cli,
                )

        return FakeAgent

    step = _plan("codex").steps[0].model_copy(
        update={"action_category": ActionCategory.execute_commands}
    )
    selected, reason = resolve_step_agent(
        step, {"codex": non_terminal_agent("codex"), "kiro": non_terminal_agent("kiro")}
    )

    assert selected is None
    assert "No ready agent supports terminal_access" in reason
