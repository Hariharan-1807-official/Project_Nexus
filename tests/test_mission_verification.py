import subprocess

from nexus.core.swarm.verification import establish_execution_baseline, verify_mission_changes
from nexus.core.missions import MissionStore
from nexus.models.planner import MissionPlan, TaskStep
from nexus.models.planner import SwarmResult, StepStatus
from nexus.models.warden import ActionCategory


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)


def _repo(root):
    _git(root, "init")
    _git(root, "config", "user.email", "nexus-tests@example.invalid")
    _git(root, "config", "user.name", "Nexus Tests")
    (root / "README.md").write_text("initial\n", encoding="utf-8")
    _git(root, "add", "README.md")
    _git(root, "commit", "-m", "initial")


def _plan(action=ActionCategory.write_source):
    return MissionPlan(
        mission_id="mission-verify",
        goal="Add a feature",
        steps=[TaskStep(
            step_id="step-1",
            description="Add feature",
            preferred_agent="codex",
            action_category=action,
        )],
    )


def test_verification_excludes_preexisting_files_and_checks_new_files(tmp_path):
    _repo(tmp_path)
    (tmp_path / "README.md").write_text("user changes\n", encoding="utf-8")
    plan = _plan()
    assert establish_execution_baseline(plan, tmp_path)
    (tmp_path / "feature.py").write_text("def feature():\n    return True\n", encoding="utf-8")

    evidence = verify_mission_changes(plan, tmp_path)

    assert evidence.changed_files == ["feature.py"]
    assert evidence.overlapping_preexisting_files == []
    assert evidence.checks[0].status == "passed"
    assert evidence.can_complete is True


def test_verification_flags_when_agent_modifies_a_preexisting_dirty_file(tmp_path):
    _repo(tmp_path)
    readme = tmp_path / "README.md"
    readme.write_text("user changes\n", encoding="utf-8")
    plan = _plan()
    establish_execution_baseline(plan, tmp_path)
    readme.write_text("agent changed a user edit\n", encoding="utf-8")
    (tmp_path / "feature.py").write_text("def feature():\n    return True\n", encoding="utf-8")

    evidence = verify_mission_changes(plan, tmp_path)

    assert evidence.overlapping_preexisting_files == ["README.md"]
    assert evidence.can_complete is False


def test_verification_fails_when_code_changes_are_expected_but_missing(tmp_path):
    _repo(tmp_path)
    plan = _plan()
    establish_execution_baseline(plan, tmp_path)

    evidence = verify_mission_changes(plan, tmp_path)

    assert evidence.changed_files == []
    assert evidence.can_complete is False
    assert "no new attributable files" in evidence.summary


def test_verification_flags_whitespace_errors_in_new_files(tmp_path):
    _repo(tmp_path)
    plan = _plan()
    establish_execution_baseline(plan, tmp_path)
    (tmp_path / "feature.py").write_text("value = 1  \n", encoding="utf-8")

    evidence = verify_mission_changes(plan, tmp_path)

    assert evidence.changed_files == ["feature.py"]
    assert evidence.checks[0].status == "failed"
    assert evidence.can_complete is False


def test_read_only_mission_can_complete_without_source_diff(tmp_path):
    _repo(tmp_path)
    plan = _plan(ActionCategory.execute_commands)
    establish_execution_baseline(plan, tmp_path)

    evidence = verify_mission_changes(plan, tmp_path)

    assert evidence.can_complete is True
    assert evidence.checks[0].status == "skipped"


def test_mission_store_persists_execution_baseline_and_verification(tmp_path):
    _repo(tmp_path)
    plan = _plan()
    establish_execution_baseline(plan, tmp_path)
    store = MissionStore(tmp_path)
    store.save_plan(plan, status="running")
    evidence = verify_mission_changes(plan, tmp_path)
    result = SwarmResult(
        mission_id=plan.mission_id,
        status=StepStatus.failed,
        steps_completed=0,
        total_steps=1,
        handoffs_logged=0,
        verification=evidence,
        summary=evidence.summary,
    )
    store.save_result(result)

    saved = store.get(plan.mission_id)
    assert saved["plan"]["execution_baseline_captured"] is True
    assert saved["result"]["verification"]["can_complete"] is False
