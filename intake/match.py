"""Match an extracted line to one catalogue product, or say why a person should look.

A product matches only if it has everything that was written and no other product does.
"""
from .catalogue import Catalogue, Product
from .models import ExtractedLine, MatchedLine
from .wording import is_bare_number, is_spec, same


def check_sku(product: Product, line: ExtractedLine, catalogue: Catalogue) -> str | None:
    """Say so if the description points to a different product than the SKU."""
    tokens = catalogue.tokens(line.description)
    fits = catalogue.fits(tokens)
    if (fits and product not in fits) or any(is_spec(t) for t in catalogue.lacks(product, tokens)):
        return "SKU and description disagree"
    return None


def check_wording(product: Product, tokens: list[str], line: ExtractedLine, catalogue: Catalogue) -> str | None:
    """Check the match against the customer's own words, in case the extractor changed them."""
    raw = catalogue.tokens(line.raw_text)
    written = [t for t in tokens if any(same(t, r) or same(r, t) for r in raw)]
    if catalogue.fits(written) != [product]:
        return "match relies on details the customer did not write"
    left_over = [t for t in catalogue.lacks(product, raw) if is_spec(t)]
    if len(left_over) > 1 or not all(map(is_bare_number, left_over)):  # one number is the quantity
        return "customer wrote a detail this product does not have"
    return None


def match_line(line: ExtractedLine, catalogue: Catalogue) -> MatchedLine:
    suggestions = [p for p, _ in catalogue.search(line.description)]
    if product := catalogue.get(line.sku):
        fits, reason = [product], "exact SKU"
        problem = check_sku(product, line, catalogue)
    else:
        tokens = catalogue.tokens(line.description)
        if line.sku:  # not a code we know, but maybe a detail such as "B32" or "6242Y"
            tokens += [t for t in catalogue.tokens(line.sku) if t not in tokens]
        fits, reason = catalogue.fits(tokens), "only product that fits"
        product = fits[0] if fits else suggestions[0]
        if line.sku and not fits:
            problem = "SKU is not in the catalogue"
        elif not fits:
            problem = "no product fits"
        elif len(fits) > 1:
            problem = f"{len(fits)} products fit"
        else:
            problem = check_wording(product, tokens, line, catalogue)
    problem = line.problem or problem

    return MatchedLine(
        source=line,
        sku=product.sku,
        quantity_each=line.quantity * (product.pack_size if line.unit == "box" else 1),
        confidence=round(1 / len(fits), 2) if fits else 0.0,
        needs_review=problem is not None,
        reason=problem or reason,
        candidates=[p.sku for p in dict.fromkeys(fits + suggestions)][:5],
    )
