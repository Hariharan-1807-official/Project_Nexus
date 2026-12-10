"""Typed inputs and previews for guided project creation."""

from __future__ import annotations

import re
from pydantic import BaseModel, Field, field_validator


class ProjectBrief(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=500)
    stack: str = Field(default="python-cli", pattern=r"^python-(cli|api)$")
    package_name: str = ""
    features: list[str] = Field(default_factory=list, max_length=12)
    target_users: str = Field(default="", max_length=240)
    constraints: list[str] = Field(default_factory=list, max_length=12)

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        normalized = value.strip()
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9 _-]{0,63}", normalized):
            raise ValueError("Use letters, numbers, spaces, hyphens, or underscores; start with a letter.")
        return normalized

    @field_validator("description")
    @classmethod
    def clean_description(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Description cannot be blank.")
        return normalized

    @field_validator("features")
    @classmethod
    def clean_features(cls, values: list[str]) -> list[str]:
        cleaned = [item.strip() for item in values if item.strip()]
        if any(len(item) > 120 for item in cleaned):
            raise ValueError("Each feature must be 120 characters or fewer.")
        return cleaned

    @field_validator("constraints")
    @classmethod
    def clean_constraints(cls, values: list[str]) -> list[str]:
        cleaned = [item.strip() for item in values if item.strip()]
        if any(len(item) > 120 for item in cleaned):
            raise ValueError("Each constraint must be 120 characters or fewer.")
        return cleaned


class ProjectFilePreview(BaseModel):
    path: str
    content: str


class ProjectPreview(BaseModel):
    brief: ProjectBrief
    template: str
    files: list[ProjectFilePreview]
    setup_commands: list[list[str]] = Field(default_factory=list)
    architecture: list[str] = Field(default_factory=list)
