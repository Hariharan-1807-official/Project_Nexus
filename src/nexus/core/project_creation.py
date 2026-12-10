"""Preview and safely materialize small, maintained starter projects."""

from __future__ import annotations

import keyword
import json
import re
from pathlib import Path

from nexus.models.project import ProjectBrief, ProjectFilePreview, ProjectPreview


def available_templates() -> list[str]:
    return ["python-cli"]


def clarification_questions(brief: ProjectBrief) -> list[str]:
    """Return missing high-value decisions before generating a project preview."""
    questions: list[str] = []
    if not brief.target_users:
        questions.append("Who will use this project first?")
    if not brief.features:
        questions.append("What is the first end-to-end feature it should support?")
    if not brief.constraints:
        questions.append("Are there important constraints such as offline use, platform, or data storage?")
    return questions


def _package_name(brief: ProjectBrief) -> str:
    candidate = brief.package_name.strip() or brief.name.lower().replace("-", "_").replace(" ", "_")
    candidate = re.sub(r"[^a-zA-Z0-9_]", "_", candidate)
    if not candidate or candidate[0].isdigit():
        candidate = "project_" + candidate
    if keyword.iskeyword(candidate):
        candidate += "_app"
    return candidate


def preview_project(brief: ProjectBrief, template: str = "python-cli") -> ProjectPreview:
    if template not in available_templates():
        raise ValueError(f"Unknown template '{template}'. Available templates: {', '.join(available_templates())}.")

    package = _package_name(brief)
    feature_lines = "\n".join(f"- {feature}" for feature in brief.features) or "- Define the first feature here"
    constraint_lines = "\n".join(f"- {constraint}" for constraint in brief.constraints) or "- None specified"
    architecture = [
        "Keep the CLI as a thin entry point over independently testable functions.",
        f"Place application code in `src/{package}/` and automated checks in `tests/`.",
        "Use the standard library first; add runtime dependencies only when a feature requires them.",
    ]
    files = [
        ProjectFilePreview(
            path="README.md",
            content=(
                f"# {brief.name}\n\n{brief.description}\n\n"
                f"## Intended users\n\n{brief.target_users or 'To be clarified'}\n\n"
                f"## Planned features\n\n{feature_lines}\n\n"
                f"## Constraints\n\n{constraint_lines}\n\n"
                "## Architecture\n\n" + "\n".join(f"- {item}" for item in architecture) + "\n\n"
                "## Development\n\n"
                "```powershell\npython -m venv .venv\n.venv\\Scripts\\Activate.ps1\n"
                "python -m pip install -e .[dev]\npython -m pytest\n```\n"
            ),
        ),
        ProjectFilePreview(
            path="pyproject.toml",
            content=(
                f'[build-system]\nrequires = ["setuptools>=68"]\nbuild-backend = "setuptools.build_meta"\n\n'
                f'[project]\nname = "{package.replace("_", "-")}"\nversion = "0.1.0"\n'
                f'description = "{brief.description.replace(chr(34), chr(39))}"\nrequires-python = ">=3.11"\n\n'
                f'[project.scripts]\n{package.replace("_", "-")} = "{package}.cli:main"\n\n'
                '[project.optional-dependencies]\ndev = ["pytest>=8"]\n\n'
                '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
            ),
        ),
        ProjectFilePreview(path=f"src/{package}/__init__.py", content='"""Application package."""\n'),
        ProjectFilePreview(
            path=f"src/{package}/cli.py",
            content=(
                '"""Command line entry point."""\n\n'
                "def main() -> int:\n"
                f'    print("{brief.name}: {brief.description.replace(chr(34), chr(39))}")\n'
                "    return 0\n\n\n"
                'if __name__ == "__main__":\n'
                "    raise SystemExit(main())\n"
            ),
        ),
        ProjectFilePreview(path="tests/test_cli.py", content=f"from {package}.cli import main\n\n\ndef test_main(capsys):\n    assert main() == 0\n    assert {brief.name!r} in capsys.readouterr().out\n"),
        ProjectFilePreview(
            path=".nexus/project/brief.json",
            content=json.dumps(brief.model_dump(), indent=2, ensure_ascii=False) + "\n",
        ),
        ProjectFilePreview(
            path=".nexus/project/architecture.md",
            content=(
                f"# Architecture proposal: {brief.name}\n\n"
                "This is an initial proposal generated from the project brief. Review it before implementation.\n\n"
                f"## Purpose\n\n{brief.description}\n\n"
                f"## Intended users\n\n{brief.target_users or 'To be clarified'}\n\n"
                "## Suggested boundaries\n\n"
                + "\n".join(f"- {item}" for item in architecture)
                + "\n\n## Milestones\n\n"
                "1. Confirm the brief and project constraints.\n"
                "2. Implement the smallest end-to-end feature.\n"
                "3. Add automated tests and validate the documented setup.\n"
            ),
        ),
        ProjectFilePreview(path=".gitignore", content=".venv/\n__pycache__/\n.pytest_cache/\ndist/\nbuild/\n*.egg-info/\n"),
        ProjectFilePreview(path=".nexus/config/checks.json", content='{"checks": [{"name": "pytest", "command": ["python", "-m", "pytest"], "timeout_seconds": 300}]}\n'),
    ]
    return ProjectPreview(
        brief=brief,
        template=template,
        files=files,
        setup_commands=[["python", "-m", "pip", "install", "-e", ".[dev]"], ["python", "-m", "pytest"]],
        architecture=architecture,
    )


def apply_project_preview(preview: ProjectPreview, destination: Path) -> list[str]:
    """Write preview files to a new/empty directory; never overwrite existing paths."""
    root = destination.expanduser().resolve()
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise FileExistsError(f"Destination must be a new or empty directory: {root}")
    for item in preview.files:
        relative = Path(item.path)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"Unsafe generated path: {item.path}")
    normalized = [Path(item.path).as_posix() for item in preview.files]
    if len(set(normalized)) != len(normalized):
        raise ValueError("Preview contains duplicate output paths.")
    root.mkdir(parents=True, exist_ok=True)
    created: list[Path] = []
    created_dirs: list[Path] = []
    for item in preview.files:
        target = root / item.path
        missing_dirs: list[Path] = []
        parent = target.parent
        while parent != root and not parent.exists():
            missing_dirs.append(parent)
            parent = parent.parent
        target.parent.mkdir(parents=True, exist_ok=True)
        created_dirs.extend(reversed(missing_dirs))
        if target.exists():
            _rollback_generated(created, created_dirs)
            raise FileExistsError(f"Refusing to overwrite existing file: {target}")
        try:
            target.write_text(item.content, encoding="utf-8")
            created.append(target)
        except OSError:
            _rollback_generated(created, created_dirs)
            raise
    return [path.relative_to(root).as_posix() for path in created]


def _rollback_generated(files: list[Path], directories: list[Path]) -> None:
    for path in reversed(files):
        path.unlink(missing_ok=True)
    for path in reversed(directories):
        try:
            path.rmdir()
        except OSError:
            pass
