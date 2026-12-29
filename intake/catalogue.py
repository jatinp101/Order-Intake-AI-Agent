import csv
from dataclasses import dataclass
from pathlib import Path

from rapidfuzz import fuzz, process, utils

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

    def get(self, sku: str | None) -> Product | None:
        return self.products.get(sku.strip().upper()) if sku else None

    def search(self, query: str, limit: int = 5) -> list[tuple[Product, float]]:
        """Fuzzy text search, best first, scores 0-100. A natural tool to give the LLM."""
        hits = process.extract(
            query,
            {s: p.description for s, p in self.products.items()},
            scorer=fuzz.token_sort_ratio,
            processor=utils.default_process,
            limit=limit,
        )
        return [(self.products[sku], score) for _, score, sku in hits]
