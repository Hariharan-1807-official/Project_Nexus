"""
Cross-Agent Review Engine — Production-grade peer review inspecting live working tree git diff.

Selected peer reviewer agent analyzes actual code diffs via Groq API (llama-3.3-70b-versatile).
Follows ADR-006 (qualitative verdict and line-by-line feedback, no numeric scores).
"""

from __future__ import annotations

import json
import subprocess
import uuid
from pathlib import Path
from typing import Optional

from nexus.models.planner import ReviewArtifact, ReviewFinding, ReviewVerdict
from nexus.core.router.llm_router import load_groq_api_key
from nexus.models.warden import ActionCategory, PermissionRequest, PermissionState
from nexus.core.warden.engine import WardenEngine
from nexus.core.warden.prompt import prompt_approval
import urllib.request
import urllib.error

from nexus.core.review.evidence import MAX_REVIEW_DIFF_CHARS

_REVIEWER_PAIRING = {
    "codex":       "antigravity",
    "antigravity": "codex",
    "kiro":        "codex",
    "cursor":      "antigravity",
}


def perform_review(
    author_agent: str,
    summary_of_changes: str = "",
    task_id: Optional[str] = None,
    root: Optional[Path] = None,
    diff_text: Optional[str] = None,
    changed_files: Optional[list[str]] = None,
) -> ReviewArtifact:
    """
    Select a peer reviewer agent (different from author) and analyze actual working tree diff.
    
    Calls Groq API to perform static analysis and qualitative code review.
    """
    project_root = root or Path(".")
    review_id = f"review-{uuid.uuid4().hex[:8]}"

    reviewer = _REVIEWER_PAIRING.get(author_agent.lower(), "antigravity")
    if reviewer == author_agent.lower():
        reviewer = "codex"

    # Capture real live git diff of working tree
    review_diff = diff_text if diff_text is not None else _get_live_git_diff(project_root)
    files = changed_files or _extract_diff_files(review_diff)
    if not review_diff.strip() or not files:
        return _unavailable_review(
            review_id, task_id, author_agent, reviewer,
            "Peer review unavailable: no diff evidence with file paths was found.",
            evidence_status="unavailable",
        )

    api_key = load_groq_api_key(project_root)
    if not api_key:
        return _unavailable_review(
            review_id, task_id, author_agent, reviewer,
            "Peer review unavailable: no review provider is configured. Diff evidence was captured; manual review is required.",
            changed_files=files,
        )
    if not _authorize_network_review(project_root, task_id, author_agent, reviewer, files):
        return _unavailable_review(
            review_id, task_id, author_agent, reviewer,
            "Peer review unavailable: Warden did not authorize sending the mission diff to the review provider.",
            changed_files=files,
        )
    try:
        artifact = _review_with_llm(
            review_id, task_id, author_agent, reviewer, review_diff, api_key,
            project_root=project_root,
            changed_files=files,
        )
        if artifact:
            return artifact
    except Exception as exc:
        return _unavailable_review(
            review_id, task_id, author_agent, reviewer,
            f"Peer review unavailable: provider request failed ({exc}).",
            changed_files=files,
        )
    return _unavailable_review(
        review_id, task_id, author_agent, reviewer,
        "Peer review unavailable: provider returned no review result.",
        changed_files=files,
    )


def _unavailable_review(
    review_id: str,
    task_id: Optional[str],
    author: str,
    reviewer: str,
    feedback: str,
    changed_files: Optional[list[str]] = None,
    evidence_status: str = "available",
) -> ReviewArtifact:
    return ReviewArtifact(
        review_id=review_id,
        task_id=task_id,
        author_agent=author,
        reviewer_agent=reviewer,
        verdict=ReviewVerdict.comment,
        feedback=feedback,
        review_status="unavailable",
        evidence_status=evidence_status,
        changed_files=changed_files or [],
    )


def _extract_diff_files(diff_text: str) -> list[str]:
    return sorted({line[6:] for line in diff_text.splitlines() if line.startswith("+++ b/")})


def _authorize_network_review(
    root: Path,
    task_id: Optional[str],
    author: str,
    reviewer: str,
    changed_files: list[str],
) -> bool:
    request = PermissionRequest(
        agent="nexus",
        action_category=ActionCategory.network,
        description=(
            f"Send mission diff for {', '.join(changed_files)} to the configured peer review provider "
            f"(author: {author}, reviewer: {reviewer})."
        ),
        task_id=task_id,
    )
    engine = WardenEngine(root)
    result = engine.evaluate(request)
    try:
        if (root / ".nexus").exists():
            from nexus.core.memory import Memory
            from nexus.core.warden.audit import log_warden_evaluation
            log_warden_evaluation(Memory(root), request, result)
    except Exception:
        pass
    if result.state == PermissionState.deny:
        return False
    if result.state == PermissionState.allow:
        return True
    approved, session_grant = prompt_approval(request)
    if approved and session_grant and task_id:
        engine.grant_session_approval(task_id, ActionCategory.network)
    return approved


def _get_live_git_diff(root: Path) -> str:
    """Run `git diff HEAD` to capture uncommitted changes."""
    try:
        res = subprocess.run(
            ["git", "diff", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res.returncode == 0 and res.stdout.strip():
            diff_text = res.stdout.strip()
            return diff_text if len(diff_text) <= MAX_REVIEW_DIFF_CHARS else ""
    except Exception:
        pass
    return ""


def _review_with_llm(
    review_id: str,
    task_id: Optional[str],
    author: str,
    reviewer: str,
    diff_text: str,
    api_key: str,
    project_root: Path,
    changed_files: list[str],
) -> Optional[ReviewArtifact]:
    """Call Groq API for qualitative peer review of code diff."""
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "Nexus-Control-Plane/1.0",
    }

    system_prompt = (
        f"You are AI Peer Reviewer '{reviewer}' reviewing code changes produced by '{author}'.\n"
        "Inspect only the supplied diff. Provide a qualitative verdict ('approve' or 'request_changes') and actionable feedback.\n"
        "Every finding MUST cite a changed file and a positive line number visible in that file. Never invent references.\n"
        "Do NOT provide numeric confidence scores (ADR-006 compliance).\n"
        "Respond ONLY with a valid JSON object matching:\n"
        "{\n"
        '  "verdict": "<approve|request_changes>",\n'
        '  "feedback": "<detailed review feedback>",\n'
        '  "findings": [{"file":"<changed file>","line":<positive integer>,"severity":"<high|medium|low>","issue":"<problem>","recommendation":"<specific fix>"}]\n'
        "}\n"
    )

    payload = {
        "model": "llama-3.3-70b-versatile",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"Changed files: {json.dumps(changed_files)}\nDiff:\n{diff_text}"},
        ],
        "temperature": 0.2,
        "max_tokens": 400,
        "response_format": {"type": "json_object"},
    }

    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=12) as resp:
        body = json.loads(resp.read().decode("utf-8"))
        content = body["choices"][0]["message"]["content"]
        parsed = json.loads(content)

        v_str = str(parsed.get("verdict", "comment")).lower()
        if v_str == ReviewVerdict.request_changes.value:
            verdict = ReviewVerdict.request_changes
        elif v_str == ReviewVerdict.approve.value:
            verdict = ReviewVerdict.approve
        else:
            verdict = ReviewVerdict.comment

        findings: list[ReviewFinding] = []
        invalid_reference = False
        for item in parsed.get("findings", []):
            if not isinstance(item, dict):
                invalid_reference = True
                continue
            file = str(item.get("file", "")).replace("\\", "/")
            try:
                line = int(item.get("line", 0))
            except (TypeError, ValueError):
                line = 0
            target = project_root / file
            try:
                line_count = len(target.read_text(encoding="utf-8").splitlines()) if target.is_file() else 0
            except (OSError, UnicodeDecodeError):
                line_count = 0
            if (
                file not in changed_files
                or Path(file).is_absolute()
                or ".." in Path(file).parts
                or line < 1
                or not line_count
                or line > line_count
                or not str(item.get("issue", "")).strip()
                or not str(item.get("recommendation", "")).strip()
            ):
                invalid_reference = True
                continue
            findings.append(ReviewFinding(
                file=file,
                line=line,
                severity=str(item.get("severity", "medium")),
                issue=str(item.get("issue", "")),
                recommendation=str(item.get("recommendation", "")),
            ))

        feedback = str(parsed.get("feedback", "Peer review completed."))
        if invalid_reference or (verdict == ReviewVerdict.request_changes and not findings):
            verdict = ReviewVerdict.comment
            feedback += " Review findings lacked verifiable file/line references; manual review is required."
        elif findings and verdict == ReviewVerdict.approve:
            verdict = ReviewVerdict.request_changes

        return ReviewArtifact(
            review_id=review_id,
            task_id=task_id,
            author_agent=author,
            reviewer_agent=reviewer,
            verdict=verdict,
            feedback=feedback,
            review_status="completed",
            evidence_status="available",
            changed_files=changed_files,
            findings=findings,
        )

    return None
