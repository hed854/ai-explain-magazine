"""Pydantic schemas used as structured outputs for the mapper agent."""

from __future__ import annotations

from pydantic import BaseModel, Field


class PlannedArticle(BaseModel):
    """One article assignment produced by the mapper agent."""

    index: int = Field(
        description="1-based index of the source article this plan refers to."
    )
    topic: str = Field(description="Specific, concrete topic of the article.")
    keywords: list[str] = Field(
        default_factory=list,
        description="4 to 8 keywords describing the angle of the article.",
    )
    author: str = Field(description="Exact name of one available author voice.")
    format: str = Field(description="Exact name of one available article format.")


class MagazinePlan(BaseModel):
    """The mapper output: a title for the issue plus one plan per article."""

    title: str = Field(description="Short, specific title for this issue.")
    articles: list[PlannedArticle] = Field(
        default_factory=list,
        description="One entry per source article, in the same order.",
    )
