"""The shapes passed between stages. Any extractor must return an ExtractedOrder."""
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class ExtractionError(Exception):
    """An extractor could not read this document. The order goes to review."""


class ExtractedLine(BaseModel):
    raw_text: str = Field(description="The line exactly as written in the document")
    sku: str | None = Field(None, description="Product code, if one is written")
    description: str
    quantity: int = Field(gt=0)
    unit: Literal["each", "box"] = "each"
    problem: str | None = Field(None, description="Why a person must look at this line, if they must")

    @field_validator("unit", mode="before")
    @classmethod
    def tidy_unit(cls, value):
        """Accept "Boxes" for "box". Anything unknown is an error, never silently "each"."""
        value = value.strip().lower() if isinstance(value, str) else value
        return {"boxes": "box", "ea": "each"}.get(value, value)


class ExtractedOrder(BaseModel):
    customer: str | None = None
    po_number: str | None = None
    needed_by: str | None = Field(None, description="When the customer wants it, in their own words")
    problem: str | None = Field(None, description="Why a person must look at the whole order, if they must")
    lines: list[ExtractedLine] = []


class MatchedLine(BaseModel):
    source: ExtractedLine
    sku: str | None
    quantity_each: int
    confidence: float
    needs_review: bool
    reason: str
    candidates: list[str] = []


class IntakeResult(BaseModel):
    customer: str | None
    po_number: str | None
    lines: list[MatchedLine]
    status: str  # "auto", "review", or "approved" by a person
    reasons: list[str] = []
    warnings: list[str] = []       # a person must confirm they checked these before approving
    needed_by: str | None = None   # the customer's words
    received: date | None = None   # the email's date, if it has one
