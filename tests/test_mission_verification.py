import subprocess
import json
import sys
from typer.testing import CliRunner

from nexus.core.swarm.verification import (
    establish_execution_baseline,
    run_project_checks,
    verify_mission_changes,
)
from nexus.core.missions import MissionStore
from nexus.models.planner import MissionPlan, TaskStep
from nexus.models.planner import (
    ReviewArtifact,
    ReviewFinding,
    ReviewVerdict,
    SwarmResult,
    StepStatus,
    VerificationArtifact,
    VerificationCheck,
)
from nexus.cli.main import app
from nexus.models.warden import ActionCategory

runner = CliRunner()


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


def _configure_checks(root, command=None):
    config_path = root / ".nexus" / "config" / "checks.json"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(json.dumps({"checks": [{
        "name": "smoke",
        "command": command or [sys.executable, "-c", "print('ok')"],
        "timeout_seconds": 10,
    }]}), encoding="utf-8")
    _git(root, "add", ".nexus/config/checks.json")
    _git(root, "commit", "-m", "configure checks")
    return config_path


def test_verification_excludes_preexisting_files_and_checks_new_files(tmp_path):
    _repo(tmp_path)
    (tmp_path / "README.md").write_text("user changes\n", encoding="utf-8")
    plan = _plan()
    assert establish_execution_baseline(plan, tmp_path)
    (tmp_path / "feature.py").write_text("def feature():\n    return True\n", encoding="utf-8")

    evidence = verify_mission_changes(plan, tmp_path, project_checks=[
        VerificationCheck(name="smoke", status="passed", summary="passed")
    ])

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


def test_configured_checks_are_authorized_and_gate_completion(tmp_path):
    _repo(tmp_path)
    _configure_checks(tmp_path)
    plan = _plan()
    establish_execution_baseline(plan, tmp_path)
    authorized = []
    project_checks = run_project_checks(
        tmp_path,
        plan.baseline_check_config_fingerprint,
        lambda name, command: (authorized.append((name, command)) is None, "approved"),
    )
    (tmp_path / "feature.py").write_text("value = 1\n", encoding="utf-8")

    evidence = verify_mission_changes(plan, tmp_path, project_checks=project_checks)

    assert project_checks[0].status == "passed"
    assert authorized and authorized[0][0] == "smoke"
    assert evidence.can_complete is True


def test_changed_check_config_is_blocked_before_command_runs(tmp_path):
    _repo(tmp_path)
    check_config = _configure_checks(tmp_path)
    plan = _plan()
    establish_execution_baseline(plan, tmp_path)
    check_config.write_text(json.dumps({"checks": [{
        "name": "untrusted",
        "command": [sys.executable, "-c", "raise SystemExit(99)"],
    }]}), encoding="utf-8")
    authorize = []

    checks = run_project_checks(
        tmp_path,
        plan.baseline_check_config_fingerprint,
        lambda name, command: (authorize.append(name) is None, "approved"),
    )

    assert checks[0].status == "blocked"
    assert authorize == []


def test_unapproved_project_check_is_not_executed(tmp_path):
    _repo(tmp_path)
    _configure_checks(tmp_path)
    plan = _plan()
    establish_execution_baseline(plan, tmp_path)

    checks = run_project_checks(
        tmp_path,
        plan.baseline_check_config_fingerprint,
        lambda name, command: (False, "Approval declined."),
    )

    assert checks[0].status == "blocked"
    assert "declined" in checks[0].detail


def test_mission_show_surfaces_saved_diff_checks_and_review_findings(tmp_path):
    plan = _plan()
    store = MissionStore(tmp_path)
    store.save_plan(plan, status="completed")
    result = SwarmResult(
        mission_id=plan.mission_id,
        status=StepStatus.completed,
        steps_completed=1,
        total_steps=1,
        handoffs_logged=0,
        summary="verified",
        verification=VerificationArtifact(
            baseline_available=True,
            changed_files=["feature.py"],
            checks=[VerificationCheck(name="tests", status="passed", summary="tests passed")],
            can_complete=True,
            summary="Verified one file.",
        ),
        review_artifact=ReviewArtifact(
            review_id="review-test",
            author_agent="codex",
            reviewer_agent="antigravity",
            verdict=ReviewVerdict.request_changes,
            feedback="One issue found.",
            changed_files=["feature.py"],
            findings=[ReviewFinding(
                file="feature.py",
                line=4,
                severity="medium",
                issue="Missing validation.",
                recommendation="Validate the input before use.",
            )],
        ),
    )
    store.save_result(result)

    shown = runner.invoke(app, ["mission-show", plan.mission_id, "--path", str(tmp_path)])

    assert shown.exit_code == 0, shown.output
    assert "Verified one file" in shown.output
    assert "tests passed" in shown.output
    assert "feature.py:4" in shown.output
