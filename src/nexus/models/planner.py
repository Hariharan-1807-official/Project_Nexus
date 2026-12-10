"""Phase 6 Planner, Swarm & Review Pydantic Models."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field

from nexus.models.warden import ActionCategory


class StepStatus(str, Enum):
    pending     = "pending"
    in_progress = "in_progress"
    completed   = "completed"
    failed      = "failed"
    skipped     = "skipped"


class ReviewVerdict(str, Enum):
    approve         = "approve"
    request_changes = "request_changes"
    comment         = "comment"


class TaskStep(BaseModel):
    """Single step in a decomposed mission plan."""
    step_id:         str
    description:     str
    preferred_agent: str
    action_category: ActionCategory = ActionCategory.execute_commands
    status:          StepStatus = StepStatus.pending
    output_summary:  Optional[str] = None


class MissionPlan(BaseModel):
    """A decomposed multi-step plan for a high-level goal."""
    mission_id:  str
    goal:        str
    steps:       list[TaskStep]
    created_at:  datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    notes:       Optional[str] = None
    execution_baseline_captured: bool = False
    baseline_changed_paths: list[str] = Field(default_factory=list)
    baseline_path_fingerprints: dict[str, str] = Field(default_factory=dict)
    baseline_check_config_fingerprint: Optional[str] = None


class VerificationCheck(BaseModel):
    name: str
    status: str
    summary: str
    detail: Optional[str] = None


class VerificationArtifact(BaseModel):
    baseline_available: bool
    changed_files: list[str] = Field(default_factory=list)
    overlapping_preexisting_files: list[str] = Field(default_factory=list)
    checks: list[VerificationCheck] = Field(default_factory=list)
    can_complete: bool = False
    summary: str


class ReviewFinding(BaseModel):
    file:           str
    line:           int = Field(gt=0)
    severity:       str
    issue:          str
    recommendation: str


class ReviewArtifact(BaseModel):
    """Result of cross-agent peer review."""
    review_id:      str
    task_id:        Optional[str] = None
    author_agent:   str
    reviewer_agent: str
    verdict:        ReviewVerdict
    feedback:       str
    review_status:  str = "completed"
    evidence_status: str = "available"
    changed_files:  list[str] = Field(default_factory=list)
    findings:       list[ReviewFinding] = Field(default_factory=list)
    reviewed_at:    datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class SwarmResult(BaseModel):
    """Result of multi-agent swarm plan execution."""
    mission_id:          str
    status:              StepStatus
    steps_completed:     int
    total_steps:         int
    handoffs_logged:     int
    review_artifact:     Optional[ReviewArtifact] = None
    verification:        Optional[VerificationArtifact] = None
    summary:             str
    completed_at:        datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
