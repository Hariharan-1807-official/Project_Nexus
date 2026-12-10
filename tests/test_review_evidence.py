import json
import subprocess
from unittest.mock import MagicMock, patch

from nexus.core.review.evidence import collect_mission_diff
from nexus.core.review.reviewer import _review_with_llm, perform_review
from nexus.models.planner import ReviewVerdict


def _repo(root):
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "nexus-tests@example.invalid"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Nexus Tests"], cwd=root, check=True)
    (root / "README.md").write_text("initial\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=root, check=True, capture_output=True)


def test_mission_diff_contains_only_attributable_files(tmp_path):
    _repo(tmp_path)
    (tmp_path / "README.md").write_text("unrelated existing edit\n", encoding="utf-8")
    (tmp_path / "feature.py").write_text("def feature():\n    return True\n", encoding="utf-8")

    diff_text, error = collect_mission_diff(tmp_path, ["feature.py"])

    assert error is None
    assert "feature.py" in diff_text
    assert "+++ b/feature.py" in diff_text
    assert "unrelated existing edit" not in diff_text


def test_mission_diff_refuses_binary_or_oversized_inputs(tmp_path):
    _repo(tmp_path)
    (tmp_path / "image.bin").write_bytes(b"\x00\x01")

    diff_text, error = collect_mission_diff(tmp_path, ["image.bin"])

    assert diff_text is None
    assert "Binary file" in error


def test_review_summary_without_diff_is_unavailable_not_approval(tmp_path):
    with patch("nexus.core.review.reviewer.load_groq_api_key", return_value=None):
        result = perform_review(
            "codex",
            summary_of_changes="The feature is complete.",
            root=tmp_path,
        )

    assert result.review_status == "unavailable"
    assert result.evidence_status == "unavailable"
    assert result.verdict == ReviewVerdict.comment


def test_review_provider_unavailable_is_reported_without_fallback_approval(tmp_path):
    with patch("nexus.core.review.reviewer.load_groq_api_key", return_value=None):
        result = perform_review(
            "codex",
            root=tmp_path,
            diff_text="diff --git a/app.py b/app.py\n+++ b/app.py\n@@ -0,0 +1 @@\n+value = 1",
            changed_files=["app.py"],
        )

    assert result.review_status == "unavailable"
    assert result.evidence_status == "available"
    assert result.changed_files == ["app.py"]
    assert result.verdict == ReviewVerdict.comment


def test_warden_denial_prevents_diff_upload(tmp_path):
    config_dir = tmp_path / ".nexus" / "config"
    config_dir.mkdir(parents=True)
    (config_dir / "permissions.json").write_text(
        json.dumps({"nexus": {"network": "deny"}}),
        encoding="utf-8",
    )
    with patch("nexus.core.review.reviewer.load_groq_api_key", return_value="test-key"), \
         patch("nexus.core.review.reviewer.urllib.request.urlopen") as urlopen:
        result = perform_review(
            "codex",
            root=tmp_path,
            task_id="mission-test",
            diff_text="diff --git a/app.py b/app.py\n+++ b/app.py\n@@ -0,0 +1 @@\n+value = 1",
            changed_files=["app.py"],
        )

    assert result.review_status == "unavailable"
    assert result.verdict == ReviewVerdict.comment
    urlopen.assert_not_called()


def test_review_llm_finding_must_reference_changed_file_and_existing_line(tmp_path):
    (tmp_path / "app.py").write_text("value = None\nprint(value)\n", encoding="utf-8")
    body = {
        "choices": [{"message": {"content": json.dumps({
            "verdict": "request_changes",
            "feedback": "Initialize this before use.",
            "findings": [{
                "file": "app.py",
                "line": 1,
                "severity": "medium",
                "issue": "The value can remain unset.",
                "recommendation": "Use a required initializer.",
            }],
        })}}]
    }
    response = MagicMock()
    response.__enter__.return_value = response
    response.read.return_value = json.dumps(body).encode("utf-8")
    with patch("nexus.core.review.reviewer.urllib.request.urlopen", return_value=response):
        result = _review_with_llm(
            "review-test", "mission-test", "codex", "antigravity",
            "diff --git a/app.py b/app.py", "test-key",
            project_root=tmp_path,
            changed_files=["app.py"],
        )

    assert result.review_status == "completed"
    assert result.verdict == ReviewVerdict.request_changes
    assert result.findings[0].file == "app.py"
    assert result.findings[0].line == 1


def test_review_rejects_finding_outside_verified_files(tmp_path):
    (tmp_path / "app.py").write_text("value = 1\n", encoding="utf-8")
    body = {
        "choices": [{"message": {"content": json.dumps({
            "verdict": "request_changes",
            "feedback": "Found an issue.",
            "findings": [{"file": "secret.py", "line": 1, "severity": "high", "issue": "bad", "recommendation": "fix"}],
        })}}]
    }
    response = MagicMock()
    response.__enter__.return_value = response
    response.read.return_value = json.dumps(body).encode("utf-8")
    with patch("nexus.core.review.reviewer.urllib.request.urlopen", return_value=response):
        result = _review_with_llm(
            "review-test", None, "codex", "antigravity", "diff", "test-key",
            project_root=tmp_path,
            changed_files=["app.py"],
        )

    assert result.verdict == ReviewVerdict.comment
    assert result.findings == []
    assert "manual review is required" in result.feedback
