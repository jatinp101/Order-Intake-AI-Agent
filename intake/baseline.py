"""Regex extractor: no LLM. It exists to be beaten, and to show what the LLM adds."""
import re

from .models import ExtractedLine, ExtractedOrder

SKU = re.compile(r"\b[A-Z]{3}-[A-Z0-9]+(?:-[A-Z0-9]+)*\b")
PO = re.compile(r"\bPO[-\s#:]*(?:number|no\.?)?[-\s#:]*(\d{4,})", re.I)
CUSTOMER = re.compile(r"^(?:From|Customer):\s*\"?([^\"<\n]+)", re.M)
LEADING = re.compile(r"^[-*\s]*(\d+)\s*(x\s|boxes of\s|box of\s|no\.\s)?\s*(.+)$", re.I)
TRAILING = re.compile(r"^[-*\s]*(.+?)\s*(?:-|x|qty:?|\s)\s*(\d+)\s*(boxes|box|each|ea)?$", re.I)


def extract(text: str) -> ExtractedOrder:
    customer, po = CUSTOMER.search(text), PO.search(text)
    lines = []
    for raw in text.splitlines():
        raw = raw.strip()
        if not raw or re.match(r"(from|subject|customer|date|deliver|po)\b", raw, re.I):
            continue
        if m := TRAILING.match(raw):
            desc, qty, unit = m[1], int(m[2]), m[3] or ""
        elif m := LEADING.match(raw):
            qty, unit, desc = int(m[1]), m[2] or "", m[3]
        else:
            continue
        if qty < 1:
            continue
        code = SKU.search(desc)
        lines.append(ExtractedLine(
            raw_text=raw,
            sku=code[0] if code else None,
            description=desc.replace(code[0], "").strip(" -") if code else desc,
            quantity=qty,
            unit="box" if unit.lower().startswith("box") else "each",
        ))
    return ExtractedOrder(
        customer=customer[1].strip() if customer else None,
        po_number=po[1] if po else None,
        lines=lines,
    )
