"""Source-linked research records and human-reviewable proposals."""

from __future__ import annotations

from datetime import date
from enum import Enum
from pydantic import BaseModel, Field, HttpUrl, field_validator


class ProposalStatus(str, Enum):
    proposed = "proposed"
    accepted = "accepted"
    rejected = "rejected"


class ResearchSource(BaseModel):
    url: HttpUrl
    title: str = Field(min_length=1, max_length=240)
    retrieved_on: date
    domain: str


class ResearchFinding(BaseModel):
    summary: str = Field(min_length=1, max_length=2000)
    topics: list[str] = Field(default_factory=list, max_length=20)
    relevance: str = Field(default="", max_length=1000)
    source_urls: list[HttpUrl] = Field(default_factory=list, max_length=10)


class ResearchProposal(BaseModel):
    proposal_id: str
    created_on: date
    status: ProposalStatus = ProposalStatus.proposed
    title: str = Field(min_length=1, max_length=240)
    rationale: str = Field(min_length=1, max_length=2000)
    suggested_change: str = Field(min_length=1, max_length=4000)
    source_urls: list[HttpUrl] = Field(min_length=1)
    decisions: list["ProposalDecision"] = Field(default_factory=list)


class ProposalDecision(BaseModel):
    status: ProposalStatus
    decided_on: date
    note: str = ""


class ResearchRecord(BaseModel):
    research_id: str
    created_on: date
    sources: list[ResearchSource] = Field(min_length=1)
    findings: list[ResearchFinding] = Field(min_length=1)
    proposals: list[ResearchProposal] = Field(default_factory=list)

    @field_validator("sources")
    @classmethod
    def require_unique_source_urls(cls, sources: list[ResearchSource]) -> list[ResearchSource]:
        urls = [str(source.url) for source in sources]
        if len(set(urls)) != len(urls):
            raise ValueError("Research source URLs must be unique within a record.")
        return sources
