"""Document in, sales order or review item out.

    python -m intake.pipeline data/orders/order_001.eml
"""
import sys
from pathlib import Path
from typing import Callable

from . import baseline, llm
from .catalogue import Catalogue
from .documents import read, received_on
from .match import match_line
from .models import ExtractedLine, ExtractedOrder, ExtractionError, IntakeResult

EXTRACTORS: dict[str, Callable[[str], ExtractedOrder]] = {
    "baseline": baseline.extract,
    "llm": llm.extract,
}


def not_in_document(line: ExtractedLine, text: str) -> str | None:
    """Say what an extractor made up, if anything. Ignores spacing and case."""
    document = " ".join(text.split()).lower()
    if " ".join(line.raw_text.split()).lower() not in document or not line.raw_text.strip():
        return "line is not in the document"
    if line.sku and line.sku.strip().lower() not in document:
        return "SKU is not in the document"
    return None


def process(path: Path, extractor: str, catalogue: Catalogue) -> IntakeResult:
    def failed(reason: str) -> IntakeResult:
        return IntakeResult(customer=None, po_number=None, lines=[], status="review", reasons=[reason], warnings=unread)

    unread = []
    try:
        document, received = read(path), received_on(path)
        text, unread = str(document), document.unread
    except OSError:
        raise
    except Exception as e:  # damaged files break parsers in many ways; one must not stop a batch
        return failed(f"could not read the file: {type(e).__name__}")
    try:
        order = EXTRACTORS[extractor](text)
    except ExtractionError as e:
        return failed(f"extraction failed: {e}")
    lines = [match_line(line, catalogue) for line in order.lines]
    for m in lines:
        if problem := not_in_document(m.source, text):
            m.needs_review, m.reason = True, problem
    first = {}  # an email and its attachment may list the same thing, so a repeat may be a mistake
    for i, m in enumerate(lines, 1):
        if not m.needs_review and first.setdefault(m.sku, i) != i:
            m.needs_review, m.reason = True, f"same product as line {first[m.sku]}"

    warnings = unread + ([order.problem] if order.problem else [])
    reasons = warnings + [f"{m.source.raw_text!r}: {m.reason}" for m in lines if m.needs_review]
    if not lines:
        reasons.append("no order lines found")
    if not order.po_number:
        reasons.append("no PO number")
    if not order.customer:
        reasons.append("no customer")
    # One doubtful line holds the whole order: a part-created order is harder to fix.
    return IntakeResult(
        customer=order.customer, po_number=order.po_number, lines=lines,
        status="review" if reasons else "auto", reasons=reasons,
        warnings=warnings, needed_by=order.needed_by, received=received,
    )


if __name__ == "__main__":
    name = sys.argv[2] if len(sys.argv) > 2 else "baseline"
    print(process(Path(sys.argv[1]), name, Catalogue()).model_dump_json(indent=2))
