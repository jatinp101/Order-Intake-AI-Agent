"""Match an extracted line to one catalogue product, or say why a person should look."""
from .catalogue import Catalogue
from .models import ExtractedLine, MatchedLine

MIN_SCORE = 80   # best candidate must be at least this similar
MIN_MARGIN = 5   # and beat the runner-up by this much, or the line is ambiguous


def match_line(line: ExtractedLine, catalogue: Catalogue) -> MatchedLine:
    exact = catalogue.get(line.sku)
    hits = catalogue.search(line.description)
    (best, score), (_, second) = hits[0], hits[1]

    if exact:
        product, confidence, reason = exact, 1.0, "exact SKU"
    else:
        product, confidence = best, score / 100
        if score == 100 and second < 100:
            reason = "exact description"
        elif score < MIN_SCORE:
            reason = "no close match"
        elif score - second < MIN_MARGIN:
            reason = "several close matches"
        else:
            reason = "description match"

    return MatchedLine(
        source=line,
        sku=product.sku,
        quantity_each=line.quantity * (product.pack_size if line.unit == "box" else 1),
        confidence=round(confidence, 2),
        needs_review=reason in ("no close match", "several close matches"),
        reason=reason,
        candidates=[p.sku for p, _ in hits],
    )
