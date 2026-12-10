"""Build bounded, mission-only diff evidence for peer review."""

from __future__ import annotations

import difflib
import subprocess
from pathlib import Path


MAX_REVIEW_DIFF_CHARS = 100_000


def collect_mission_diff(root: Path, changed_files: list[str]) -> tuple[str | None, str | None]:
    """Return an isolated diff, or a reason when the evidence cannot be reviewed safely."""
    if not changed_files:
        return None, "No mission-attributable files are available for review."

    tracked: list[str] = []
    untracked: list[str] = []
    expected = {Path(path).as_posix() for path in changed_files}
    for rel_path in changed_files:
        try:
            result = subprocess.run(
                ["git", "ls-files", "--error-unmatch", "--", rel_path],
                cwd=root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None, f"Could not determine Git tracking state for {rel_path}."
        (tracked if result.returncode == 0 else untracked).append(rel_path)

    parts: list[str] = []
    included: set[str] = set()
    if tracked:
        try:
            result = subprocess.run(
                ["git", "diff", "--no-ext-diff", "--no-color", "--unified=3", "HEAD", "--", *tracked],
                cwd=root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None, "Could not collect tracked mission changes for review."
        if result.returncode != 0:
            return None, result.stderr.strip() or "Git could not collect tracked mission changes."
        if result.stdout.strip():
            sections = result.stdout.split("diff --git ")[1:]
            for section in sections:
                patch = "diff --git " + section
                header = next((line for line in patch.splitlines() if line.startswith("+++ ")), "")
                if header.startswith("+++ b/"):
                    included.add(header[6:])
                    parts.append(patch)

    for rel_path in untracked:
        path = root / rel_path
        try:
            if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
                return None, f"Refusing to include unsafe review path: {rel_path}."
            if path.stat().st_size > 2_000_000:
                return None, f"Review input is too large to inspect safely: {rel_path}."
            content = path.read_bytes()
            if b"\0" in content:
                return None, f"Binary file cannot be reviewed as source text: {rel_path}."
            text = content.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return None, f"Could not read new mission file: {rel_path}."
        patch = "".join(difflib.unified_diff(
            [],
            text.splitlines(keepends=True),
            fromfile="/dev/null\n",
            tofile=f"b/{rel_path}\n",
            lineterm="\n",
        ))
        if patch:
            included.add(Path(rel_path).as_posix())
            parts.append(f"diff --git a/{rel_path} b/{rel_path}\n{patch}")

    diff_text = "".join(parts).strip()
    if not diff_text:
        return None, "No diff content was found for the mission-attributable files."
    if included != expected:
        return None, "The collected diff does not match the mission's changed-file evidence."
    if len(diff_text) > MAX_REVIEW_DIFF_CHARS:
        return None, "Mission diff exceeds the review input limit; no partial review was sent."
    return diff_text, None
