"""Shapes the AI must return. Validated with pydantic; invalid output is retried once."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator


class ColumnMapping(BaseModel):
    mapping: dict[str, str]


class ReqItem(BaseModel):
    title: str = Field(min_length=3, max_length=160)
    text: str = Field(min_length=5)
    acceptance_criteria: list[str] = Field(min_length=1)
    source_ref: str = Field(min_length=1)
    screens: list[str] = Field(default_factory=list)

    @field_validator("acceptance_criteria")
    @classmethod
    def _non_empty(cls, v: list[str]) -> list[str]:
        v = [c.strip() for c in v if c and c.strip()]
        if not v:
            raise ValueError("acceptance_criteria must have at least one non-empty item")
        return v


class GapItem(BaseModel):
    question: str = Field(min_length=5)
    why: str = ""
    severity: Literal["high", "medium", "low"] = "medium"
    source_ref: str = ""


class RequirementsOut(BaseModel):
    requirements: list[ReqItem]
    gaps: list[GapItem] = Field(default_factory=list)


class MergePlan(BaseModel):
    """Step 2 merge: only the duplicate groups (1-based numbers); code merges the text, so the reply stays small."""
    requirement_groups: list[list[int]] = Field(default_factory=list)
    gap_groups: list[list[int]] = Field(default_factory=list)
    drop_gaps: list[int] = Field(default_factory=list)


# ------------------------------------------------------------------ step 3
CaseType = Literal["auto_e2e", "auto_lower", "auto_stubbed", "manual_assisted", "manual_exploratory"]


class CaseItem(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    requirement_ids: list[str] = Field(default_factory=list)
    priority: Literal["P0", "P1", "P2", "P3"]
    type: CaseType
    reason: str = Field(min_length=3)
    platforms: list[Literal["android", "ios", "web"]] = Field(default_factory=lambda: ["android", "ios", "web"])
    preconditions: str = ""
    steps: list[str] = Field(min_length=1)
    expected: str = Field(min_length=3)
    test_data: str = ""
    fixtures: str = ""
    automation_path: str = ""
    notes: str = ""
    from_uploaded: str | None = None

    @field_validator("steps")
    @classmethod
    def _steps(cls, v: list[str]) -> list[str]:
        v = [s.strip() for s in v if s and s.strip()]
        if not v:
            raise ValueError("steps must have at least one non-empty step")
        return v

    @field_validator("automation_path")
    @classmethod
    def _manual_needs_path(cls, v: str, info) -> str:
        if str(info.data.get("type", "")).startswith("manual_") and not v.strip():
            raise ValueError("manual cases need automation_path (what would make them automatable)")
        return v


class DroppedUploaded(BaseModel):
    id: str
    reason: str = ""


class PlanOut(BaseModel):
    cases: list[CaseItem]
    dropped_uploaded: list[DroppedUploaded] = Field(default_factory=list)
