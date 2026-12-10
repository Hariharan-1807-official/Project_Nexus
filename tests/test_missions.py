"""Tests for durable mission snapshots and inspectable event history."""

from typer.testing import CliRunner
from unittest.mock import patch

from nexus.core.missions import MissionStore
from nexus.core.planner.engine import decompose_mission
from nexus.cli.main import app
from nexus.models.planner import StepStatus


runner = CliRunner()


def test_mission_store_persists_plan_transitions_and_append_only_events(tmp_path):
    plan = decompose_mission("Create an inventory project", tmp_path)
    store = MissionStore(tmp_path)

    store.save_plan(plan, status="planned")
    plan.steps[0].status = StepStatus.in_progress
    store.save_plan(plan, status="running")
    plan.steps[0].status = StepStatus.completed
    plan.steps[0].output_summary = "Added inventory model"
    store.save_plan(plan, status="running")

    record = store.get(plan.mission_id)
    assert record is not None
    assert record["status"] == "running"
    assert record["plan"]["steps"][0]["status"] == "completed"
    assert record["plan"]["steps"][0]["output_summary"] == "Added inventory model"
    assert [event["event_type"] for event in record["events"]] == [
        "mission_created", "plan_updated", "plan_updated"
    ]
    assert len(store.list()) == 1


def test_mission_store_persists_final_result(tmp_path):
    from nexus.models.planner import SwarmResult

    plan = decompose_mission("Build a small API", tmp_path)
    store = MissionStore(tmp_path)
    store.save_plan(plan, status="running")
    result = SwarmResult(
        mission_id=plan.mission_id,
        status=StepStatus.failed,
        steps_completed=0,
        total_steps=len(plan.steps),
        handoffs_logged=0,
        summary="Stopped at approval gate",
    )

    store.save_result(result)
    record = store.get(plan.mission_id)
    assert record["status"] == "failed"
    assert record["result"]["summary"] == "Stopped at approval gate"
    assert record["events"][-1]["event_type"] == "mission_finished"


def test_mission_commands_show_saved_plan(tmp_path):
    created = runner.invoke(app, ["mission", "Build a notes CLI", "--path", str(tmp_path)])
    assert created.exit_code == 0, created.output
    mission_id = MissionStore(tmp_path).list()[0]["mission_id"]

    listed = runner.invoke(app, ["missions", "--path", str(tmp_path)])
    assert listed.exit_code == 0
    assert mission_id in listed.output

    shown = runner.invoke(app, ["mission-show", mission_id, "--path", str(tmp_path)])
    assert shown.exit_code == 0
    assert "History events: 1" in shown.output


def test_resume_refuses_interrupted_step_without_explicit_retry(tmp_path):
    plan = decompose_mission("Build a small API", tmp_path)
    plan.steps[0].status = StepStatus.in_progress
    store = MissionStore(tmp_path)
    store.save_plan(plan, status="running")

    with patch("nexus.cli.main.execute_swarm_plan") as execute:
        result = runner.invoke(app, ["mission-resume", plan.mission_id, "--path", str(tmp_path)])

    assert result.exit_code == 2
    assert "may have changed files" in result.output
    execute.assert_not_called()


def test_resume_refuses_failed_step_without_explicit_retry(tmp_path):
    plan = decompose_mission("Build a small API", tmp_path)
    plan.steps[0].status = StepStatus.failed
    store = MissionStore(tmp_path)
    store.save_plan(plan, status="failed")

    with patch("nexus.cli.main.execute_swarm_plan") as execute:
        result = runner.invoke(app, ["mission-resume", plan.mission_id, "--path", str(tmp_path)])

    assert result.exit_code == 2
    assert "failed steps require an explicit retry decision" in result.output
    execute.assert_not_called()


def test_resume_requires_opt_in_before_retrying_interrupted_step(tmp_path):
    from nexus.models.planner import SwarmResult

    plan = decompose_mission("Build a small API", tmp_path)
    plan.steps[0].status = StepStatus.in_progress
    MissionStore(tmp_path).save_plan(plan, status="running")
    result_model = SwarmResult(
        mission_id=plan.mission_id,
        status=StepStatus.completed,
        steps_completed=len(plan.steps),
        total_steps=len(plan.steps),
        handoffs_logged=0,
        summary="resumed",
    )

    with patch("nexus.cli.main.execute_swarm_plan", return_value=result_model) as execute:
        result = runner.invoke(app, [
            "mission-resume", plan.mission_id, "--retry-interrupted", "--path", str(tmp_path)
        ])

    assert result.exit_code == 0, result.output
    resumed_plan = execute.call_args.args[0]
    assert resumed_plan.steps[0].status == StepStatus.pending
