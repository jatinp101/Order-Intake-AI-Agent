"""Process orders end to end: read, match, then send to the ERP or hold for review.

    python -m intake.run data/orders              # a folder, or one file
    python -m intake.review list                  # then deal with what was held

Safe to run again: finished documents are skipped, and anything interrupted is retried.
The ERP must be running. ERP_URL and INTAKE_DB override the defaults.
"""
import argparse
import hashlib
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from .catalogue import Catalogue
from .pipeline import EXTRACTORS, process, to_erp_payload
from .store import Document, Store


def open_store() -> Store:
    return Store(os.environ.get("INTAKE_DB", "intake.db"))


def open_erp() -> httpx.Client:
    return httpx.Client(base_url=os.environ.get("ERP_URL", "http://127.0.0.1:8000"), timeout=15)


def submit(doc: Document, store: Store, erp) -> None:
    """Send one ready document. The ERP makes repeats safe, so an unclear outcome can be retried."""
    try:
        response = erp.post("/sales-orders", json=to_erp_payload(doc.result))
    except httpx.TransportError as e:
        return store.save(doc, "system", f"ERP not reachable, will retry: {type(e).__name__}")
    if response.status_code >= 500:
        return store.save(doc, "system", f"ERP error {response.status_code}, will retry")
    if response.status_code in (409, 422):
        reason = f"ERP refused the order: {response.json()['detail']}"
        doc.status, doc.result.status, doc.result.reasons = "review", "review", [reason]
        return store.save(doc, "system", reason)
    response.raise_for_status()  # anything else is a setup mistake, such as a wrong ERP_URL
    body = response.json()
    doc.status, doc.erp_id = "sent", body["id"]
    store.save(doc, "system", f"sent as ERP order {body['id']}" + (" (already there)" if body["duplicate"] else ""))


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
    store = open_store()
    with open_erp() as erp:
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
