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
