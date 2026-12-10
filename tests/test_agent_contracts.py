from unittest.mock import patch

from nexus.core.missions import MissionStore
from nexus.core.swarm.contracts import validate_mission_plan
from nexus.core.swarm.orchestrator import execute_swarm_plan
from nexus.models.planner import MissionPlan, TaskStep, StepStatus
from nexus.models.warden import ActionCategory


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
