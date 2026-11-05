"""Shapes the AI must return. Validated with pydantic; invalid output is retried once."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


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
    group: str = ""  # the feature it belongs to, e.g. "Share flow"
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


class CaseChecks(BaseModel):
    """Review pass (s3_classify): yes/no facts about one drafted case. Code turns them into a rubric rule."""
    case: int
    needs_human_judgement: bool = False
    outside_system: str = ""
    needs_real_hardware: bool = False
    backend_or_logic_only: bool = False
    priority: Literal["P0", "P1", "P2", "P3"]
    reason: str = Field(min_length=3)


class ExploratoryItem(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    requirement_ids: list[str] = Field(default_factory=list)
    focus: list[str] = Field(min_length=1)
    open_questions: list[str] = Field(default_factory=list)


class ClassifyOut(BaseModel):
    cases: list[CaseChecks]
    exploratory: list[ExploratoryItem] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _bare(cls, v):
        """Small models sometimes reply with one case object, or a bare list of them."""
        if isinstance(v, list):
            return {"cases": v}
        if isinstance(v, dict) and "cases" not in v and "case" in v:
            return {"cases": [v]}
        return v


# ---------------------------------------------------------------- step 5: element IDs


class ElementItem(BaseModel):
    screen: str = ""
    element: str
    semantics_id: str
    existing: bool = False  # the model's guess; code checks it against the app code

    @field_validator("semantics_id")
    @classmethod
    def _id(cls, v: str) -> str:
        v = v.strip()
        if not re.fullmatch(r"[a-z0-9_]+(\{[a-z_]+\}[a-z0-9_]*)?", v):
            raise ValueError(f"semantics_id must be snake_case (got {v!r})")
        return v


class CaseElements(BaseModel):
    tc_id: str
    elements: list[ElementItem]


class IdsOut(BaseModel):
    cases: list[CaseElements]


# ---------------------------------------------------------------- step 7: why a flow is blocked

BLOCK_CAUSES = ("missing_id", "app_bug", "test_data", "environment")


class FailureLabel(BaseModel):
    cause: str
    reason: str

    @field_validator("cause")
    @classmethod
    def _cause(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in BLOCK_CAUSES:
            raise ValueError(f"cause must be one of {', '.join(BLOCK_CAUSES)}")
        return v
