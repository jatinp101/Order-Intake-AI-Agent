"""Score an extractor against the answer key.

    python -m evals.run                       # baseline, dev split
    python -m evals.run --extractor llm
    python -m evals.run --split holdout       # only for numbers you will publish
"""
import argparse
import json
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from rapidfuzz import fuzz

from intake.catalogue import DATA, Catalogue
from intake.pipeline import process

ALIGN_MIN = 70


def align(truth_lines, predicted):
    """Pair each true line with the predicted line quoting the most similar text."""
    pairs = sorted(((fuzz.ratio(t["raw_text"], p.source.raw_text), i, j)
                    for i, t in enumerate(truth_lines) for j, p in enumerate(predicted)),
                   key=lambda x: (-x[0], x[1], x[2]))
    found, taken = {}, set()
    for score, i, j in pairs:
        if score >= ALIGN_MIN and i not in found and j not in taken:
            found[i] = j
            taken.add(j)
    return found, [p for j, p in enumerate(predicted) if j not in taken]


def outcome(truth, pred):
    """What happened to one true line."""
    if pred is None:
        return "missed"
    if pred.needs_review:
        return "correct review" if truth["sku"] is None else "needless review"
    if truth["sku"] is None:
        return "wrong: should be reviewed"
    if pred.sku != truth["sku"]:
        return "wrong product"
    if pred.quantity_each != truth["quantity_each"]:
        return "wrong quantity"
    return "correct"


GOOD = {"correct", "correct review"}


def evaluate(extractor, split):
    catalogue = Catalogue()
    cases = [c for c in json.loads((DATA / "truth.json").read_text()) if c["split"] == split]
    outcomes, by_kind, failures = Counter(), defaultdict(Counter), []
    invented = auto = auto_wrong = failed = 0
    with ThreadPoolExecutor(8) as pool:  # LLM calls are slow one at a time
        results = list(pool.map(lambda c: process(DATA / "orders" / c["file"], extractor, catalogue), cases))
    for case, result in zip(cases, results):
        failed += any(r.startswith("extraction failed") for r in result.reasons)
        found, extra = align(case["lines"], result.lines)
        invented += len(extra)
        perfect = not extra and result.customer == case["customer"] and result.po_number == case["po_number"]
        for i, t in enumerate(case["lines"]):
            pred = result.lines[found[i]] if i in found else None
            o = outcome(t, pred)
            outcomes[o] += 1
            by_kind[t["kind"]][o in GOOD] += 1
            perfect &= o in GOOD
            if o not in GOOD:
                failures.append(dict(file=case["file"], kind=t["kind"], outcome=o, text=t["raw_text"],
                                     expected=[t["sku"], t["quantity_each"]],
                                     got=[pred.sku, pred.quantity_each] if pred else None))
        failures += [dict(file=case["file"], kind="-", outcome="invented line", text=p.source.raw_text,
                          expected=None, got=[p.sku, p.quantity_each]) for p in extra]
        if result.status == "auto":
            auto += 1
            auto_wrong += not perfect
    return dict(extractor=extractor, split=split, orders=len(cases), lines=sum(outcomes.values()),
                lines_right=sum(outcomes[o] for o in GOOD), auto_orders=auto, auto_orders_wrong=auto_wrong,
                invented_lines=invented, failed_extractions=failed, outcomes=dict(outcomes.most_common()),
                by_kind={k: [v[True], v[True] + v[False]] for k, v in sorted(by_kind.items())}, failures=failures)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--extractor", default="baseline", choices=["baseline", "llm"])
    ap.add_argument("--split", default="dev", choices=["dev", "holdout"])
    ap.add_argument("--show", type=int, default=8, help="failures to print")
    a = ap.parse_args()
    r = evaluate(a.extractor, a.split)

    print(f"\n{r['extractor']} on {r['split']}: {r['orders']} orders, {r['lines']} lines")
    print(f"  Lines handled correctly   {r['lines_right']}/{r['lines']} ({r['lines_right'] / r['lines']:.0%})")
    print(f"  Orders sent with no human {r['auto_orders']}/{r['orders']}")
    print(f"  ...of which wrong         {r['auto_orders_wrong']}   <- the number that matters most")
    print(f"  Invented lines            {r['invented_lines']}")
    print(f"  Failed extractions        {r['failed_extractions']}")
    print("\nOutcomes:", ", ".join(f"{k} {v}" for k, v in r["outcomes"].items()))
    print("\nCorrect by line type:")
    for k, (ok, n) in r["by_kind"].items():
        print(f"  {k:<11}{ok:>3}/{n}")
    print(f"\nFirst {min(a.show, len(r['failures']))} of {len(r['failures'])} failures:")
    for f in r["failures"][:a.show]:
        print(f"  {f['file']} [{f['kind']}] {f['outcome']}: {f['text']!r} expected {f['expected']} got {f['got']}")
    out = Path(__file__).parent / "results"
    out.mkdir(exist_ok=True)
    (out / f"{a.extractor}_{a.split}.json").write_text(json.dumps(r, indent=2))


if __name__ == "__main__":
    main()
