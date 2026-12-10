"""Collect mission-scoped change evidence and run deterministic diff checks."""

from __future__ import annotations

import subprocess
import hashlib
from pathlib import Path

from nexus.models.planner import (
    MissionPlan,
    VerificationArtifact,
    VerificationCheck,
)
from nexus.models.warden import ActionCategory


def capture_changed_paths(root: Path) -> tuple[bool, list[str]]:
    """Return tracked and untracked dirty paths, or unavailable if Git cannot report."""
    available, state = capture_worktree_state(root)
    return available, sorted(state)


def capture_worktree_state(root: Path) -> tuple[bool, dict[str, str]]:
    """Capture dirty path fingerprints without retaining their source contents."""
    if not (root / ".git").exists():
        return False, {}
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain=v1", "--untracked-files=all"],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False, {}
    if result.returncode != 0:
        return False, {}

    state: dict[str, str] = {}
    for line in result.stdout.splitlines():
        if len(line) < 4:
            continue
        path = line[3:].split(" -> ")[-1].replace("\\", "/")
        if path and not _is_nexus_runtime_data(path):
            target = root / path
            try:
                if target.is_symlink():
                    content_id = "link:" + str(target.readlink())
                elif target.is_file():
                    content_id = hashlib.sha256(target.read_bytes()).hexdigest()
                else:
                    content_id = "missing"
            except OSError:
                content_id = "unreadable"
            state[path] = line[:2] + ":" + content_id
    return True, state


def _is_nexus_runtime_data(path: str) -> bool:
    return (
        path.startswith(".nexus/memory/")
        or path in {
            ".nexus/missions.sqlite3",
            ".nexus/missions.sqlite3-shm",
            ".nexus/missions.sqlite3-wal",
        }
    )


def establish_execution_baseline(plan: MissionPlan, root: Path) -> bool:
    """Persist the dirty-file set before the first agent starts."""
    if plan.execution_baseline_captured:
        return True
    available, state = capture_worktree_state(root)
    plan.execution_baseline_captured = available
    plan.baseline_changed_paths = sorted(state)
    plan.baseline_path_fingerprints = state
    return available


def verify_mission_changes(plan: MissionPlan, root: Path) -> VerificationArtifact:
    """Verify only files that became dirty after the persisted mission baseline."""
    available, current_state = capture_worktree_state(root)
    baseline = set(plan.baseline_changed_paths)
    current = set(current_state)
    changed = sorted(current - baseline)
    if plan.baseline_path_fingerprints:
        overlap = sorted(
            path for path, fingerprint in plan.baseline_path_fingerprints.items()
            if current_state.get(path) != fingerprint
        )
    else:
        overlap = sorted(current & baseline)
    expects_source_changes = any(
        step.action_category == ActionCategory.write_source for step in plan.steps
    )

    checks: list[VerificationCheck] = []
    if not available or not plan.execution_baseline_captured:
        checks.append(VerificationCheck(
            name="git_diff_check",
            status="unavailable",
            summary="Git change evidence is unavailable.",
        ))
        return VerificationArtifact(
            baseline_available=False,
            changed_files=changed,
            overlapping_preexisting_files=overlap,
            checks=checks,
            can_complete=not expects_source_changes,
            summary="Could not establish a Git baseline for this mission.",
        )

    if not changed:
        checks.append(VerificationCheck(
            name="git_diff_check",
            status="skipped",
            summary="No new attributable files changed during this mission.",
        ))
    else:
        errors: list[str] = []
        tracked: list[str] = []
        untracked: list[str] = []
        for path in changed:
            try:
                listed = subprocess.run(
                    ["git", "ls-files", "--error-unmatch", "--", path],
                    cwd=root,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=15,
                )
            except (OSError, subprocess.TimeoutExpired):
                errors.append(f"{path}: could not determine Git tracking status")
                continue
            (tracked if listed.returncode == 0 else untracked).append(path)

        if tracked:
            try:
                checked = subprocess.run(
                    ["git", "diff", "--check", "HEAD", "--", *tracked],
                    cwd=root,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=30,
                )
                if checked.returncode != 0:
                    errors.append(checked.stdout.strip() or checked.stderr.strip() or "git diff --check failed")
            except (OSError, subprocess.TimeoutExpired):
                errors.append("git diff --check could not finish")

        for path in untracked:
            file_path = root / path
            try:
                if file_path.is_symlink() or not file_path.resolve().is_relative_to(root.resolve()):
                    errors.append(f"{path}: unsafe file target; skipped")
                    continue
                if file_path.stat().st_size > 2_000_000:
                    errors.append(f"{path}: too large for local whitespace inspection")
                    continue
                content = file_path.read_bytes()
                if b"\0" in content:
                    continue
                text = content.decode("utf-8")
                for line_number, line in enumerate(text.splitlines(), start=1):
                    if line.endswith((" ", "\t")):
                        errors.append(f"{path}:{line_number}: trailing whitespace")
            except (OSError, UnicodeDecodeError):
                errors.append(f"{path}: could not inspect new file")

        checks.append(VerificationCheck(
            name="git_diff_check",
            status="failed" if errors else "passed",
            summary="Diff whitespace check failed." if errors else "Changed files passed the diff whitespace check.",
            detail="\n".join(errors)[:2000] if errors else None,
        ))

    if expects_source_changes and not changed:
        summary = "Source changes were expected, but no new attributable files changed."
    elif expects_source_changes and overlap:
        summary = "Some dirty files predated the mission and overlap with its work; inspect them before accepting completion."
    elif any(check.status == "failed" for check in checks):
        summary = "Changed files failed verification."
    elif expects_source_changes:
        summary = f"Verified {len(changed)} mission-attributable file(s) with git diff --check."
    else:
        summary = "No source changes were expected; available checks passed or were skipped."

    can_complete = (
        not expects_source_changes
        or (bool(changed) and not overlap and all(check.status in ("passed", "skipped") for check in checks))
    )
    return VerificationArtifact(
        baseline_available=True,
        changed_files=changed,
        overlapping_preexisting_files=overlap,
        checks=checks,
        can_complete=can_complete,
        summary=summary,
    )
