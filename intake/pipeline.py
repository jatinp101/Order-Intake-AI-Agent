"""Document in, sales order or review item out.

    python -m intake.pipeline data/orders/order_001.eml
"""
import sys
from pathlib import Path
from typing import Callable

from . import baseline, llm
from .catalogue import Catalogue
from .documents import read_text
from .match import match_line
from .models import ExtractedOrder, IntakeResult

EXTRACTORS: dict[str, Callable[[str], ExtractedOrder]] = {
    "baseline": baseline.extract,
    "llm": llm.extract,
}


def process(path: Path, extractor: str, catalogue: Catalogue) -> IntakeResult:
    order = EXTRACTORS[extractor](read_text(path))
    lines = [match_line(line, catalogue) for line in order.lines]

    reasons = [f"{m.source.raw_text!r}: {m.reason}" for m in lines if m.needs_review]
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
    )


def to_erp_payload(result: IntakeResult) -> dict:
    if result.status != "auto":
        raise ValueError("Orders in review must not be sent to the ERP")
    return {
        "customer": result.customer,
        "po_number": result.po_number,
        "lines": [{"sku": m.sku, "quantity": m.quantity_each} for m in result.lines],
    }


if __name__ == "__main__":
    name = sys.argv[2] if len(sys.argv) > 2 else "baseline"
    print(process(Path(sys.argv[1]), name, Catalogue()).model_dump_json(indent=2))
