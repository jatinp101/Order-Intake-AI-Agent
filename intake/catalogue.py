import csv
from dataclasses import dataclass
from pathlib import Path

from rapidfuzz import fuzz, process
from rapidfuzz.distance import OSA

from .wording import is_spec, tokenise, unmatched

DATA = Path(__file__).resolve().parent.parent / "data"


@dataclass(frozen=True)
class Product:
    sku: str
    description: str
    pack_size: int
    price_pence: int


class Catalogue:
    def __init__(self, path: Path = DATA / "catalogue.csv"):
        with open(path, newline="") as f:
            self.products = {
                r["sku"]: Product(r["sku"], r["description"], int(r["pack_size"]), int(r["price_pence"]))
                for r in csv.DictReader(f)
            }

        self._tokens = {sku: tokenise(p.description) for sku, p in self.products.items()}
        self._words = sorted({t for ts in self._tokens.values() for t in ts if t.isalpha() and len(t) > 3})

    def tokens(self, text: str) -> list[str]:
        """Tokenise, and correct words one slip away from a single catalogue word. Never sizes."""
        out = []
        for t in tokenise(text):
            if len(t) > 3 and not is_spec(t) and t not in self._words:
                near = [w for w in self._words if OSA.distance(t, w) == 1]
                t = near[0] if len(near) == 1 else t
            out.append(t)
        return out

    def fits(self, tokens: list[str]) -> list[Product]:
        """Every product that has everything written."""
        return [p for sku, p in self.products.items() if tokens and not unmatched(tokens, self._tokens[sku])]

    def lacks(self, product: Product, tokens: list[str]) -> list[str]:
        """What was written that this product doesn't have."""
        return unmatched(tokens, self._tokens[product.sku])

    def get(self, sku: str | None) -> Product | None:
        return self.products.get(sku.strip().upper()) if sku else None

    def search(self, query: str, limit: int = 5) -> list[tuple[Product, float]]:
        """Fuzzy text search, best first, scores 0-100. For suggestions, not for decisions."""
        hits = process.extract(
            " ".join(self.tokens(query)),
            {s: " ".join(t) for s, t in self._tokens.items()},
            scorer=fuzz.token_sort_ratio,
            limit=limit,
        )
        return [(self.products[sku], score) for _, score, sku in hits]
