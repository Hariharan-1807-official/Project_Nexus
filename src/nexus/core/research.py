"""Local research library with source allowlists and proposal review states."""

from __future__ import annotations

import json
import re
import uuid
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlparse

from nexus.models.research import (
    ProposalStatus,
    ProposalDecision,
    ResearchFinding,
    ResearchProposal,
    ResearchRecord,
    ResearchSource,
)


def _library_paths(root: Path) -> tuple[Path, Path]:
    base = root / ".nexus" / "research"
    return base / "trusted-sources.json", base / "records"


def load_trusted_sources(root: Path) -> list[str]:
    config_path, _ = _library_paths(root)
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
        domains = payload.get("trusted_domains", []) if isinstance(payload, dict) else []
        return sorted({str(domain).lower().strip().removeprefix("www.") for domain in domains if domain})
    except (OSError, json.JSONDecodeError):
        return []


def set_trusted_sources(root: Path, domains: list[str]) -> list[str]:
    normalized: set[str] = set()
    for domain in domains:
        candidate = domain.lower().strip().removeprefix("www.")
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", candidate) or ".." in candidate:
            raise ValueError(f"Invalid trusted domain: {domain}")
        normalized.add(candidate)
    config_path, _ = _library_paths(root)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(json.dumps({"trusted_domains": sorted(normalized)}, indent=2) + "\n", encoding="utf-8")
    return sorted(normalized)


def is_trusted_source(root: Path, url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower().removeprefix("www.")
    return any(host == domain or host.endswith("." + domain) for domain in load_trusted_sources(root))


def save_research(
    root: Path,
    *,
    sources: list[ResearchSource],
    findings: list[ResearchFinding],
    proposals: list[ResearchProposal] | None = None,
    require_trusted_sources: bool = True,
) -> ResearchRecord:
    if require_trusted_sources:
        untrusted = [str(source.url) for source in sources if not is_trusted_source(root, str(source.url))]
        if untrusted:
            raise ValueError("Research contains untrusted sources: " + ", ".join(untrusted))
    record = ResearchRecord(
        research_id="research-" + uuid.uuid4().hex[:10],
        created_on=date.today(),
        sources=sources,
        findings=findings,
        proposals=proposals or [],
    )
    _, records_dir = _library_paths(root)
    records_dir.mkdir(parents=True, exist_ok=True)
    (records_dir / f"{record.research_id}.json").write_text(
        record.model_dump_json(indent=2) + "\n",
        encoding="utf-8",
    )
    return record


def list_research(root: Path) -> list[ResearchRecord]:
    _, records_dir = _library_paths(root)
    records: list[ResearchRecord] = []
    if not records_dir.is_dir():
        return records
    for path in sorted(records_dir.glob("research-*.json")):
        try:
            records.append(ResearchRecord.model_validate_json(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return records


def source_freshness(record: ResearchRecord, max_age_days: int = 180, today: date | None = None) -> dict[str, bool]:
    """Map each source URL to whether its recorded retrieval date has expired."""
    if max_age_days < 1:
        raise ValueError("max_age_days must be positive")
    current = today or date.today()
    cutoff = current - timedelta(days=max_age_days)
    return {str(source.url): source.retrieved_on < cutoff for source in record.sources}


def update_proposal_status(
    root: Path,
    proposal_id: str,
    status: ProposalStatus,
    note: str = "",
) -> ResearchRecord:
    for record in list_research(root):
        updated = False
        for index, proposal in enumerate(record.proposals):
            if proposal.proposal_id == proposal_id:
                decision = ProposalDecision(status=status, decided_on=date.today(), note=note)
                record.proposals[index] = proposal.model_copy(
                    update={"status": status, "decisions": [*proposal.decisions, decision]}
                )
                updated = True
        if updated:
            _, records_dir = _library_paths(root)
            _append_decision_event(root, record.research_id, proposal_id, status, note)
            (records_dir / f"{record.research_id}.json").write_text(
                record.model_dump_json(indent=2) + "\n",
                encoding="utf-8",
            )
            return record
    raise KeyError(f"Unknown research proposal: {proposal_id}")


def _append_decision_event(
    root: Path,
    research_id: str,
    proposal_id: str,
    status: ProposalStatus,
    note: str,
) -> None:
    _, records_dir = _library_paths(root)
    events_path = records_dir.parent / "proposal-decisions.jsonl"
    event = {
        "research_id": research_id,
        "proposal_id": proposal_id,
        "status": status.value,
        "decided_on": date.today().isoformat(),
        "note": note,
    }
    with events_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, ensure_ascii=False) + "\n")
