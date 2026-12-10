"""Local research library with source allowlists and proposal review states."""

from __future__ import annotations

import json
import html
import re
import uuid
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlparse
import urllib.request
import urllib.error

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
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return False
    try:
        if parsed.port not in (None, 443):
            return False
    except ValueError:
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


def fetch_trusted_page(root: Path, url: str, timeout_seconds: int = 10, max_bytes: int = 1_000_000) -> str:
    """Fetch one explicitly trusted HTTPS page with strict response bounds."""
    if timeout_seconds < 1 or timeout_seconds > 30:
        raise ValueError("timeout_seconds must be between 1 and 30")
    if max_bytes < 1 or max_bytes > 1_000_000:
        raise ValueError("max_bytes must be between 1 and 1000000")
    if not is_trusted_source(root, url):
        raise ValueError("Source URL must use HTTPS and match a configured trusted domain.")
    request = urllib.request.Request(url, headers={"User-Agent": "NexusResearch/0.1"})

    class TrustedRedirectHandler(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, new_url):
            if not is_trusted_source(root, new_url):
                raise ValueError("Refusing redirect to a URL outside the trusted HTTPS source allowlist.")
            return super().redirect_request(req, fp, code, msg, headers, new_url)

    try:
        opener = urllib.request.build_opener(TrustedRedirectHandler())
        with opener.open(request, timeout=timeout_seconds) as response:
            content_type = response.headers.get("Content-Type", "").lower()
            if "text/html" not in content_type and "text/plain" not in content_type:
                raise ValueError(f"Unsupported research content type: {content_type or 'unknown'}")
            data = response.read(max_bytes + 1)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Could not fetch trusted research source: {exc}") from exc
    if len(data) > max_bytes:
        raise ValueError("Research source exceeded the 1 MB response limit.")
    decoded = data.decode("utf-8", errors="replace")
    # Keep plain text for the researcher and discard scripts, styles, and markup.
    decoded = re.sub(r"(?is)<(script|style|noscript).*?>.*?</\1>", " ", decoded)
    decoded = re.sub(r"(?s)<[^>]+>", " ", decoded)
    decoded = html.unescape(decoded)
    return re.sub(r"\s+", " ", decoded).strip()[:max_bytes]


def research_topic(root: Path, topic: str, max_sources: int = 5) -> ResearchRecord:
    """Select trusted sources, fetch them, then extract source-cited findings from page text."""
    if not topic.strip() or len(topic) > 400:
        raise ValueError("Topic must contain between 1 and 400 characters.")
    if max_sources < 1 or max_sources > 5:
        raise ValueError("max_sources must be between 1 and 5")
    trusted = load_trusted_sources(root)
    if not trusted:
        raise ValueError("Configure trusted sources first with `nexus research-sources`.")
    from nexus.core.router.llm_router import load_groq_api_key

    api_key = load_groq_api_key(root)
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not configured.")
    def ask_provider(system_message: str, user_message: str, max_tokens: int) -> dict:
        request_body = {
            "model": "llama-3.3-70b-versatile",
            "messages": [
                {"role": "system", "content": system_message},
                {"role": "user", "content": user_message},
            ],
            "temperature": 0.1,
            "max_tokens": max_tokens,
        }
        provider_request = urllib.request.Request(
            "https://api.groq.com/openai/v1/chat/completions",
            data=json.dumps(request_body).encode("utf-8"),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(provider_request, timeout=30) as response:
                provider_data = response.read(256_001)
            if len(provider_data) > 256_000:
                raise ValueError("Research provider response exceeded the 256 KB limit.")
            payload = json.loads(provider_data.decode("utf-8"))
            content = payload["choices"][0]["message"]["content"]
            decoded = json.loads(content)
            if not isinstance(decoded, dict):
                raise ValueError("Provider result must be a JSON object.")
            return decoded
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError, IndexError) as exc:
            raise RuntimeError(f"Research provider failed to return a valid result: {exc}") from exc

    source_result = ask_provider(
        "Suggest up to " + str(max_sources) + " official, relevant HTTPS pages from these domains only: "
        + ", ".join(trusted)
        + '. Return JSON only: {"sources":[{"url":"https://...","title":"..."}]}. Do not write findings.',
        topic.strip(),
        600,
    )
    sources_raw = source_result.get("sources", [])
    if not isinstance(sources_raw, list):
        raise ValueError("Research source-selection response has an invalid JSON shape.")
    sources: list[ResearchSource] = []
    page_texts: list[str] = []
    seen_urls: set[str] = set()
    for candidate in sources_raw[:max_sources]:
        if not isinstance(candidate, dict):
            continue
        url = str(candidate.get("url", ""))
        if url in seen_urls or not is_trusted_source(root, url):
            continue
        seen_urls.add(url)
        page_text = fetch_trusted_page(root, url)
        page_texts.append(page_text[:12_000])
        host = urlparse(url).hostname or ""
        sources.append(ResearchSource(url=url, title=str(candidate.get("title", url))[:240], retrieved_on=date.today(), domain=host))
    if not sources:
        raise ValueError("Research provider returned no fetchable trusted source URLs.")
    source_material = "\n\n".join(
        f"SOURCE URL: {source.url}\nTITLE: {source.title}\nPAGE TEXT:\n{text}"
        for source, text in zip(sources, page_texts)
    )[:60_000]
    extraction_result = ask_provider(
        "Extract only claims directly supported by the supplied fetched page text. "
        "Every finding and proposal must cite one or more exact SOURCE URL values. "
        'Return JSON only: {"findings":[{"summary":"...","topics":["..."],"relevance":"...",'
        '"source_urls":["https://..."]}],"proposals":[{"title":"...","rationale":"...",'
        '"suggested_change":"...","source_urls":["https://..."]}]}. Do not use outside knowledge.',
        f"TOPIC: {topic.strip()}\n\n{source_material}",
        1800,
    )
    findings_raw = extraction_result.get("findings", [])
    proposals_raw = extraction_result.get("proposals", [])
    if not isinstance(findings_raw, list) or not isinstance(proposals_raw, list):
        raise ValueError("Research extraction response has an invalid JSON shape.")
    valid_urls = {str(source.url) for source in sources}
    from nexus.models.research import ResearchProposal

    findings: list[ResearchFinding] = []
    for item in findings_raw[:10]:
        if not isinstance(item, dict):
            continue
        summary = str(item.get("summary", ""))[:2000].strip()
        cited = [str(url) for url in item.get("source_urls", []) if str(url) in valid_urls] if isinstance(item.get("source_urls", []), list) else []
        if summary and cited:
            findings.append(ResearchFinding(
                summary=summary,
                topics=[str(topic)[:80] for topic in item.get("topics", [])[:20]] if isinstance(item.get("topics", []), list) else [],
                relevance=str(item.get("relevance", ""))[:1000],
                source_urls=cited,
            ))
    if not findings:
        raise ValueError("No provider findings could be matched to the fetched source text.")
    proposals = []
    for item in proposals_raw[:5]:
        if not isinstance(item, dict):
            continue
        cited = [str(url) for url in item.get("source_urls", []) if str(url) in valid_urls] if isinstance(item.get("source_urls", []), list) else []
        if not cited or not str(item.get("rationale", "")).strip() or not str(item.get("suggested_change", "")).strip():
            continue
        proposals.append(ResearchProposal(
            proposal_id="proposal-" + uuid.uuid4().hex[:10],
            created_on=date.today(),
            title=str(item.get("title", "Research recommendation"))[:240],
            rationale=str(item.get("rationale", ""))[:2000],
            suggested_change=str(item.get("suggested_change", ""))[:4000],
            source_urls=cited,
        ))
    return save_research(root, sources=sources, findings=findings, proposals=proposals)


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
