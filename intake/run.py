"""Process orders end to end: read, match, then send to the ERP or hold for review.

    python -m intake.run data/orders              # a folder, or one file
    python -m intake.review list                  # then deal with what was held

Safe to run again: finished documents are skipped, and anything interrupted is retried.
The ERP must be running. See erp_clients.py for choosing one; INTAKE_DB moves the database.
"""
import argparse
import hashlib
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .catalogue import Catalogue
from .erp_clients import ERPRefused, ERPUnavailable, open_erp
from .pipeline import EXTRACTORS, process
from .store import Document, Store


def open_store() -> Store:
    return Store(os.environ.get("INTAKE_DB", "intake.db"))


def submit(doc: Document, store: Store, erp) -> None:
    """Send one ready document. The clients make repeats safe, so an unclear outcome can be retried."""
    try:
        receipt = erp.create_order(doc.result, doc.file)
    except ERPUnavailable as e:
        return store.save(doc, "system", f"{erp.name} not available, will retry: {e}")
    except ERPRefused as e:
        reason = f"{erp.name} refused the order: {e}"
        doc.status, doc.result.status, doc.result.reasons = "review", "review", [reason]
        return store.save(doc, "system", reason)
    doc.status, doc.erp_id = "sent", receipt.order_id
    store.save(doc, "system", f"sent to {erp.name} as order {receipt.order_id}"
               + (" (already there)" if receipt.already_there else "")
               + (f"; {receipt.warning}" if receipt.warning else ""))


def unfinished(doc: Document | None) -> bool:
    """New, or the extractor was unavailable last time and nobody has dealt with it since."""
    return doc is None or (doc.status == "review" and any(
        r.startswith("extraction failed") for r in doc.result.reasons))


def run(path: Path, extractor: str, store: Store, erp, catalogue: Catalogue) -> Counter:
    files = sorted(p for p in path.iterdir() if p.suffix in (".eml", ".pdf")) if path.is_dir() else [path]
    todo = {}  # by content, so the same document saved twice is handled once
    for f in files:
        sha256 = hashlib.sha256(f.read_bytes()).hexdigest()
        if unfinished(store.by_hash(sha256)):
            todo.setdefault(sha256, f)
    with ThreadPoolExecutor(8) as pool:
        results = pool.map(lambda f: process(f, extractor, catalogue), todo.values())
        ids = {store.add(sha256, f.name, result).id for (sha256, f), result in zip(todo.items(), results)}
    ready = store.with_status("ready")  # includes any left over from earlier runs
    for doc in ready:
        submit(doc, store, erp)
    counts = Counter(store.get(i).status for i in ids | {d.id for d in ready})
    counts["skipped"] = len(files) - len(todo)
    return counts


def main():
    ap = argparse.ArgumentParser(description="Process orders and send the clear ones to the ERP.")
    ap.add_argument("path", type=Path)
    ap.add_argument("--extractor", default="llm", choices=list(EXTRACTORS))
    a = ap.parse_args()
    store, erp = open_store(), open_erp()
    print(f"Using the {erp.name}" if erp.name.startswith("mock") else f"Using {erp.name}")
    counts = run(a.path, a.extractor, store, erp, Catalogue())
    print(f"Sent to the ERP     {counts['sent']}")
    print(f"Newly held          {counts['review']}")
    print(f"Waiting for review  {len(store.with_status('review'))}   (python -m intake.review list)")
    print(f"Already handled     {counts['skipped']}")
    if counts["ready"]:
        print(f"Waiting for the ERP {counts['ready']}   (is it running? run this again to retry)")
    store.close()


if __name__ == "__main__":
    main()
