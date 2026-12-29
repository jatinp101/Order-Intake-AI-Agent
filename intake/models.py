"""The shapes passed between stages. Any extractor must return an ExtractedOrder."""
from pydantic import BaseModel, Field


class ExtractedLine(BaseModel):
    raw_text: str = Field(description="The line exactly as written in the document")
    sku: str | None = Field(None, description="Product code, if one is written")
    description: str
    quantity: int = Field(gt=0)
    unit: str = Field("each", description="'each' or 'box'")


class ExtractedOrder(BaseModel):
    customer: str | None = None
    po_number: str | None = None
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
    status: str  # "auto" or "review"
    reasons: list[str] = []
