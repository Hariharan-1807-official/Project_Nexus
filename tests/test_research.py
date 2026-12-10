from datetime import date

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
