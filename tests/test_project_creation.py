import pytest
import subprocess
import sys
import os
from typer.testing import CliRunner

from nexus.cli.main import app
from nexus.core.project_creation import apply_project_preview, clarification_questions, preview_project
from nexus.core.swarm.verification import check_config_fingerprint, run_project_checks
from nexus.models.project import ProjectBrief


def _brief(**overrides):
    values = {
        "name": "Tiny Ledger",
        "description": "Track personal expenses from the command line.",
        "features": ["Add an expense", "List monthly totals"],
    }
    values.update(overrides)
    return ProjectBrief(**values)


def test_python_cli_preview_has_expected_files_and_tests():
    preview = preview_project(_brief(target_users="Bookkeepers", constraints=["Offline-first"]))

    paths = {item.path for item in preview.files}
    assert "README.md" in paths
    assert "pyproject.toml" in paths
    assert "src/tiny_ledger/cli.py" in paths
    assert "tests/test_cli.py" in paths
    assert ".nexus/project/brief.json" in paths
    assert ".nexus/project/architecture.md" in paths
    assert "[project.scripts]" in next(item.content for item in preview.files if item.path == "pyproject.toml")
    assert "Offline-first" in next(item.content for item in preview.files if item.path == "README.md")
    assert preview.setup_commands[-1] == ["python", "-m", "pytest"]


def test_apply_preview_creates_files_without_running_commands(tmp_path):
    preview = preview_project(_brief())
    destination = tmp_path / "tiny-ledger"

    created = apply_project_preview(preview, destination)

    assert "README.md" in created
    assert (destination / "src/tiny_ledger/cli.py").is_file()
    assert (destination / "tests/test_cli.py").is_file()
    assert (destination / ".nexus/config/checks.json").is_file()
    assert (destination / ".nexus/project/context.json").is_file()


def test_apply_refuses_nonempty_destination_without_overwriting(tmp_path):
    destination = tmp_path / "existing"
    destination.mkdir()
    marker = destination / "README.md"
    marker.write_text("keep me", encoding="utf-8")

    with pytest.raises(FileExistsError):
        apply_project_preview(preview_project(_brief()), destination)

    assert marker.read_text(encoding="utf-8") == "keep me"


def test_apply_git_refuses_destination_inside_existing_worktree(tmp_path):
    destination = tmp_path / "nested"

    with pytest.raises(ValueError, match="already inside a Git worktree"):
        apply_project_preview(preview_project(_brief()), destination, initialize_git=True)

    assert not destination.exists()


def test_brief_rejects_invalid_project_names():
    with pytest.raises(ValueError):
        _brief(name="../outside")


def test_unknown_template_is_rejected():
    with pytest.raises(ValueError, match="Unknown template"):
        preview_project(_brief(), template="unmaintained-stack")


def test_python_api_template_generates_runnable_health_endpoint(tmp_path):
    preview = preview_project(_brief(), template="python-api")
    paths = {item.path for item in preview.files}
    assert "src/tiny_ledger/api.py" in paths
    assert "tests/test_api.py" in paths
    assert "tests/test_cli.py" not in paths
    assert "python-api" == preview.brief.stack

    apply_project_preview(preview, tmp_path / "api-project")
    project = tmp_path / "api-project"
    env = dict(os.environ, PYTHONPATH=str(project / "src"))
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"], cwd=project, env=env,
        capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("template", ["python-cli", "python-api"])
def test_each_template_project_checks_pass_in_isolation(tmp_path, template):
    preview = preview_project(_brief(), template=template)
    project = tmp_path / template
    apply_project_preview(preview, project)
    env = dict(os.environ, PYTHONPATH=str(project / "src"))

    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"], cwd=project, env=env,
        capture_output=True, text=True, timeout=20,
    )

    assert result.returncode == 0, result.stdout + result.stderr

    checks = run_project_checks(
        project,
        check_config_fingerprint(project),
        lambda name, command: (True, "test-approved"),
    )
    assert checks
    assert checks[0].status == "passed", checks[0].detail


def test_clarification_questions_only_report_missing_brief_fields():
    sparse = ProjectBrief(name="Starter", description="A useful app")
    complete = _brief(target_users="Accountants", constraints=["Offline first"])

    assert len(clarification_questions(sparse)) == 3
    assert clarification_questions(complete) == []


def test_apply_rolls_back_files_if_preview_contains_duplicate_paths(tmp_path):
    preview = preview_project(_brief())
    preview.files.append(preview.files[0].model_copy())
    destination = tmp_path / "duplicate"

    with pytest.raises(ValueError, match="duplicate"):
        apply_project_preview(preview, destination)
    assert not destination.exists()


def test_cli_preview_does_not_create_destination(tmp_path):
    destination = tmp_path / "preview-only"
    result = CliRunner().invoke(app, [
        "project-create", "Tiny Ledger", "--description", "Track expenses",
        "--destination", str(destination),
    ])

    assert result.exit_code == 0, result.output
    assert "Preview only" in result.output
    assert not destination.exists()


def test_cli_apply_creates_project(tmp_path):
    destination = tmp_path / "created"
    result = CliRunner().invoke(app, [
        "project-create", "Tiny Ledger", "--description", "Track expenses",
        "--destination", str(destination), "--apply",
    ])

    assert result.exit_code == 0, result.output
    assert (destination / "README.md").is_file()
    assert (destination / ".nexus/config/checks.json").is_file()
