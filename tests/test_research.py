from datetime import date
import json
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from nexus.cli.main import app
from nexus.core.research import (
    is_trusted_source,
    list_research,
    save_research,
    set_trusted_sources,
    source_freshness,
    update_proposal_status,
    fetch_trusted_page,
    research_topic,
)
from nexus.core.scaffold import init_project
from nexus.models.research import (
    ProposalStatus,
    ResearchFinding,
    ResearchProposal,
    ResearchSource,
)


def _source(url="https://docs.python.org/3/library/venv.html"):
    return ResearchSource(url=url, title="Python venv documentation", retrieved_on=date.today(), domain=url.split("/")[2])


def test_trusted_domains_are_https_domain_scoped(tmp_path):
    set_trusted_sources(tmp_path, ["www.python.org"])

    assert is_trusted_source(tmp_path, "https://docs.python.org/3/library/venv.html")
    assert not is_trusted_source(tmp_path, "http://docs.python.org/3/library/venv.html")
    assert not is_trusted_source(tmp_path, "https://python.org.attacker.invalid/page")
    assert not is_trusted_source(tmp_path, "https://evilpython.org/page")
    assert not is_trusted_source(tmp_path, "https://user:secret@docs.python.org/page")
    assert not is_trusted_source(tmp_path, "https://docs.python.org:8443/page")


def test_invalid_trusted_domain_rejected(tmp_path):
    with pytest.raises(ValueError):
        set_trusted_sources(tmp_path, ["https://python.org/path"])


def test_nexus_init_creates_research_allowlist_and_records_directory(tmp_path):
    init_project(tmp_path)

    assert (tmp_path / ".nexus/research/trusted-sources.json").is_file()
    assert (tmp_path / ".nexus/research/records").is_dir()


def test_research_record_and_proposal_are_persisted(tmp_path):
    set_trusted_sources(tmp_path, ["python.org"])
    proposal = ResearchProposal(
        proposal_id="proposal-test",
        created_on=date.today(),
        title="Refresh Python starter guidance",
        rationale="The official docs describe a better standard-library workflow.",
        suggested_change="Add a venv setup note to the template.",
        source_urls=["https://docs.python.org/3/library/venv.html"],
    )
    record = save_research(
        tmp_path,
        sources=[_source()],
        findings=[ResearchFinding(summary="venv isolates dependencies", topics=["python", "tooling"], relevance="starter onboarding")],
        proposals=[proposal],
    )

    loaded = list_research(tmp_path)
    assert loaded[0].research_id == record.research_id
    assert loaded[0].sources[0].retrieved_on == date.today()
    assert loaded[0].proposals[0].status == ProposalStatus.proposed


def test_untrusted_source_cannot_be_saved(tmp_path):
    with pytest.raises(ValueError, match="untrusted"):
        save_research(
            tmp_path,
            sources=[_source("https://example.invalid/advisory")],
            findings=[ResearchFinding(summary="A finding")],
        )


def test_proposal_decision_is_auditable_and_does_not_apply_changes(tmp_path):
    set_trusted_sources(tmp_path, ["python.org"])
    record = save_research(
        tmp_path,
        sources=[_source()],
        findings=[ResearchFinding(summary="A finding")],
        proposals=[ResearchProposal(
            proposal_id="proposal-review",
            created_on=date.today(),
            title="Update template",
            rationale="Supported by official source.",
            suggested_change="Change the README.",
            source_urls=["https://docs.python.org/3/library/venv.html"],
        )],
    )
    before = (tmp_path / "README.md").write_text("unchanged", encoding="utf-8")

    updated = update_proposal_status(tmp_path, "proposal-review", ProposalStatus.accepted)

    assert updated.proposals[0].status == ProposalStatus.accepted
    assert len(updated.proposals[0].decisions) == 1
    assert updated.proposals[0].decisions[0].decided_on == date.today()
    decision_log = tmp_path / ".nexus/research/proposal-decisions.jsonl"
    first_event = decision_log.read_text(encoding="utf-8")
    update_proposal_status(tmp_path, "proposal-review", ProposalStatus.rejected, note="Reconsidered after follow-up")
    events = decision_log.read_text(encoding="utf-8").splitlines()
    assert len(events) == 2
    assert events[0] + "\n" == first_event
    assert '"status": "rejected"' in events[1]
    assert (tmp_path / "README.md").read_text(encoding="utf-8") == "unchanged"
    assert before == len("unchanged")


def test_source_freshness_marks_old_sources(tmp_path):
    set_trusted_sources(tmp_path, ["python.org"])
    record = save_research(
        tmp_path,
        sources=[ResearchSource(
            url="https://docs.python.org/3/library/venv.html",
            title="venv docs",
            retrieved_on=date(2024, 1, 1),
            domain="docs.python.org",
        )],
        findings=[ResearchFinding(summary="A finding")],
    )

    assert list(source_freshness(record, max_age_days=90, today=date(2026, 12, 10)).values()) == [True]


def test_research_cli_requires_trusted_domain(tmp_path):
    runner = CliRunner()
    configured = runner.invoke(app, ["research-sources", "python.org", "--path", str(tmp_path)])
    assert configured.exit_code == 0, configured.output
    denied = runner.invoke(app, [
        "research-add", "--url", "https://example.invalid/page", "--title", "Example",
        "--summary", "Finding", "--path", str(tmp_path),
    ])
    assert denied.exit_code == 2
    assert "trusted domain" in denied.output


def test_trusted_fetch_strips_markup_and_enforces_response_limit(tmp_path):
    set_trusted_sources(tmp_path, ["python.org"])

    class Response:
        headers = {"Content-Type": "text/html; charset=utf-8"}
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self, size): return b"<html><script>ignore()</script><p>Virtual environments isolate dependencies.</p></html>"

    opener = MagicMock()
    opener.open.return_value = Response()
    with patch("nexus.core.research.urllib.request.build_opener", return_value=opener):
        page_text = fetch_trusted_page(tmp_path, "https://docs.python.org/page")
    assert "Virtual environments isolate dependencies." in page_text
    assert "ignore()" not in page_text

    oversized = MagicMock()
    oversized.headers = {"Content-Type": "text/plain"}
    oversized.__enter__.return_value = oversized
    oversized.read.return_value = b"x" * 101
    opener.open.return_value = oversized
    with patch("nexus.core.research.urllib.request.build_opener", return_value=opener):
        with pytest.raises(ValueError, match="1 MB response limit"):
            fetch_trusted_page(tmp_path, "https://docs.python.org/page", max_bytes=100)


def test_trusted_fetch_rejects_untrusted_redirect(tmp_path):
    set_trusted_sources(tmp_path, ["python.org"])
    captured = {}

    class Opener:
        def open(self, request, timeout):
            handler = captured["handler"]
            return handler.redirect_request(request, None, 302, "Found", {}, "https://attacker.invalid/steal")

    def build_opener(handler):
        captured["handler"] = handler
        return Opener()

    with patch("nexus.core.research.urllib.request.build_opener", side_effect=build_opener):
        with pytest.raises(ValueError, match="outside the trusted"):
            fetch_trusted_page(tmp_path, "https://docs.python.org/page")


def test_research_topic_filters_untrusted_urls_and_matches_fetched_evidence(tmp_path):
    set_trusted_sources(tmp_path, ["python.org"])
    source_result = {
        "sources": [
            {"url": "https://docs.python.org/3/library/venv.html", "title": "Python venv"},
            {"url": "https://attacker.invalid/page", "title": "Untrusted"},
        ],
    }
    extraction_result = {
        "findings": [
            {"summary": "Virtual environments isolate dependencies", "topics": ["python"], "relevance": "starter setup", "source_urls": ["https://docs.python.org/3/library/venv.html"]},
            {"summary": "Unsubstantiated unrelated claim", "topics": [], "relevance": "", "source_urls": ["https://attacker.invalid/page"]},
        ],
        "proposals": [{
            "title": "Improve setup docs",
            "rationale": "The official docs support isolated dependencies.",
            "suggested_change": "Add venv instructions to starter README.",
            "source_urls": ["https://docs.python.org/3/library/venv.html"],
        }],
    }
    provider_responses = []
    for result in (source_result, extraction_result):
        provider_response = MagicMock()
        provider_response.__enter__.return_value = provider_response
        provider_response.read.return_value = json.dumps({
            "choices": [{"message": {"content": json.dumps(result)}}],
        }).encode("utf-8")
        provider_responses.append(provider_response)
    page_response = MagicMock()
    page_response.headers = {"Content-Type": "text/html"}
    page_response.__enter__.return_value = page_response
    page_response.read.return_value = b"Virtual environments isolate dependencies. Use python -m venv to create them."
    opener = MagicMock()
    opener.open.return_value = page_response

    with patch("nexus.core.router.llm_router.load_groq_api_key", return_value="test-key"), \
         patch("nexus.core.research.urllib.request.urlopen", side_effect=provider_responses) as provider_call, \
         patch("nexus.core.research.urllib.request.build_opener", return_value=opener):
        record = research_topic(tmp_path, "How do Python virtual environments isolate dependencies?")

    assert len(record.sources) == 1
    assert len(record.findings) == 1
    assert record.findings[0].summary == "Virtual environments isolate dependencies"
    assert len(record.proposals) == 1
    assert record.proposals[0].status == ProposalStatus.proposed
    assert opener.open.call_count == 1
    extraction_request = json.loads(provider_call.call_args_list[1].args[0].data)
    assert "Virtual environments isolate dependencies" in extraction_request["messages"][1]["content"]
    assert "https://docs.python.org/3/library/venv.html" in extraction_request["messages"][1]["content"]


def test_research_topic_does_not_fetch_urls_from_untrusted_domains(tmp_path):
    set_trusted_sources(tmp_path, ["python.org"])
    response = MagicMock()
    response.__enter__.return_value = response
    response.read.return_value = json.dumps({"choices": [{"message": {"content": json.dumps({
        "sources": [{"url": "https://evil.invalid/page", "title": "bad"}],
    })}}]}).encode("utf-8")
    with patch("nexus.core.router.llm_router.load_groq_api_key", return_value="test-key"), \
         patch("nexus.core.research.urllib.request.urlopen", return_value=response), \
         patch("nexus.core.research.urllib.request.build_opener") as build_opener:
        with pytest.raises(ValueError, match="no fetchable trusted"):
            research_topic(tmp_path, "bounded test topic")
    build_opener.assert_not_called()


def test_research_cli_warden_denial_blocks_provider_request(tmp_path):
    config = tmp_path / ".nexus/config/permissions.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"nexus": {"network": "deny"}}), encoding="utf-8")
    with patch("nexus.core.research.research_topic") as researcher:
        result = CliRunner().invoke(app, ["research-topic", "new Python release", "--path", str(tmp_path)])

    assert result.exit_code == 2
    assert "denied" in result.output
    researcher.assert_not_called()
