"""Deal with held orders.

    python -m intake.review list
    python -m intake.review show 3
    python -m intake.review set 3 2 NUT-M8-ZP 50     # line 2 is 50 single items of this SKU
    python -m intake.review add 3 NUT-M8-ZP 50       # a line that was missed
    python -m intake.review drop 3 2
    python -m intake.review header 3 --customer "Acme Ltd" --po 45001
    python -m intake.review approve 3                # send it to the ERP
    python -m intake.review approve 3 --checked      # ...after checking what the agent couldn't read
    python -m intake.review reject 3 "duplicate"
"""
import argparse
import getpass

from .catalogue import Catalogue, Product
from .models import ExtractedLine, MatchedLine
from .erp_clients import open_erp
from .run import open_store, submit
from .store import Document, Store


class ReviewError(Exception):
    """The reviewer asked for something that can't be done. The message says why."""


class Reviewer:
    def __init__(self, store: Store, catalogue: Catalogue, actor: str):
        self.store, self.catalogue, self.actor = store, catalogue, actor

    def _held(self, doc_id: int) -> Document:
        doc = self.store.get(doc_id)
        if doc is None:
            raise ReviewError(f"There is no order {doc_id}")
        if doc.status != "review":
            raise ReviewError(f"Order {doc_id} is not waiting for review (it is {doc.status})")
        return doc

    def _product(self, sku: str, quantity: int) -> Product:
        product = self.catalogue.get(sku)
        if product is None:
            raise ReviewError(f"{sku} is not in the catalogue")
        if quantity < 1:
            raise ReviewError("Quantity must be at least 1")
        return product

    @staticmethod
    def _check_line(doc: Document, number: int) -> None:
        if not 1 <= number <= len(doc.result.lines):
            raise ReviewError(f"Order {doc.id} has no line {number}")

    def set_line(self, doc_id: int, number: int, sku: str, quantity: int) -> None:
        """Settle a line. Both values are always given, so a guess is never approved by accident."""
        doc, product = self._held(doc_id), self._product(sku, quantity)
        self._check_line(doc, number)
        m = doc.result.lines[number - 1]
        before = f"{m.sku} x {m.quantity_each}"
        m.sku, m.quantity_each, m.confidence = product.sku, quantity, 1.0
        m.needs_review, m.reason = False, "set by a person"
        self.store.save(doc, self.actor, f"line {number}: {before} -> {product.sku} x {quantity}")

    def add_line(self, doc_id: int, sku: str, quantity: int) -> None:
        doc, product = self._held(doc_id), self._product(sku, quantity)
        doc.result.lines.append(MatchedLine(
            source=ExtractedLine(raw_text="", description=product.description, quantity=quantity),
            sku=product.sku, quantity_each=quantity, confidence=1.0, needs_review=False, reason="added by a person"))
        self.store.save(doc, self.actor, f"added {product.sku} x {quantity}")

    def drop_line(self, doc_id: int, number: int) -> None:
        doc = self._held(doc_id)
        self._check_line(doc, number)
        m = doc.result.lines.pop(number - 1)
        self.store.save(doc, self.actor, f"dropped line {number}: {m.source.raw_text!r}")

    def set_header(self, doc_id: int, customer: str | None, po_number: str | None) -> None:
        doc = self._held(doc_id)
        doc.result.customer = customer or doc.result.customer
        doc.result.po_number = po_number or doc.result.po_number
        self.store.save(doc, self.actor, f"header: {doc.result.customer}, PO {doc.result.po_number}")

    def approve(self, doc_id: int, erp, checked: bool = False) -> Document:
        doc = self._held(doc_id)
        r = doc.result
        todo = [f"line {i} is not settled ({m.reason})" for i, m in enumerate(r.lines, 1) if m.needs_review]
        todo += [f"no {name}" for name, value in
                 (("lines", r.lines), ("customer", r.customer), ("PO number", r.po_number)) if not value]
        if r.warnings and not checked:
            todo.append(f"check the original document, then approve with --checked ({'; '.join(r.warnings)})")
        if todo:
            raise ReviewError("Can't approve yet: " + "; ".join(todo))
        doc.status, r.status, r.reasons = "ready", "approved", []
        self.store.save(doc, self.actor, "approved" + (f", having checked: {'; '.join(r.warnings)}" if r.warnings else ""))
        submit(doc, self.store, erp)
        return doc

    def reject(self, doc_id: int, reason: str) -> None:
        doc = self._held(doc_id)
        doc.status = "rejected"
        self.store.save(doc, self.actor, f"rejected: {reason}")


def show(doc: Document, store: Store, catalogue: Catalogue) -> None:
    r = doc.result
    print(f"Order {doc.id} [{doc.status}]  {doc.file}\nCustomer: {r.customer}   PO: {r.po_number}   Needed: {r.needed_by or 'not stated'}")
    for reason in r.reasons:
        print(f"  ! {reason}")
    for i, m in enumerate(r.lines, 1):
        print(f"\n{i}. {m.source.raw_text or '(added by a person)'}")
        if not m.needs_review:
            print(f"   OK    {m.sku} x {m.quantity_each}  {catalogue.get(m.sku).description}")
            continue
        print(f"   HELD  {m.reason}\n   Closest products, best first:")
        for sku in m.candidates:
            p = catalogue.get(sku)
            print(f"     {sku:<14}{p.description} (box of {p.pack_size})")
    print("\nHistory (UTC):")
    for at, actor, event in store.history(doc.id):
        print(f"  {at}  {actor}: {event}")


def main():
    ap = argparse.ArgumentParser(description="Deal with orders held for review.")
    sub = ap.add_subparsers(dest="command", required=True)

    def command(name, *numbers):
        p = sub.add_parser(name)
        for n in numbers:
            p.add_argument(n, type=int)
        return p
    command("list")
    command("show", "order")
    command("approve", "order").add_argument("--checked", action="store_true")
    command("drop", "order", "line")
    command("reject", "order").add_argument("reason")
    for p in (command("set", "order", "line"), command("add", "order")):
        p.add_argument("sku")
        p.add_argument("quantity", type=int, help="in single items, not boxes")
    header = command("header", "order")
    header.add_argument("--customer")
    header.add_argument("--po")
    a = ap.parse_args()

    store, catalogue = open_store(), Catalogue()
    reviewer = Reviewer(store, catalogue, getpass.getuser())
    try:
        if a.command == "list":
            held = store.with_status("review")
            for d in held:
                n = sum(m.needs_review for m in d.result.lines)
                held_lines = [f"{n} of {len(d.result.lines)} lines held"] if n else []
                why = "; ".join(held_lines + d.result.warnings) or "; ".join(d.result.reasons)
                print(f"{d.id:>4}  {d.file:<16} {d.result.customer or '?':<28} PO {d.result.po_number or '?':<8} {why}")
            print(f"{len(held)} waiting for review")
            return
        if a.command == "set":
            reviewer.set_line(a.order, a.line, a.sku, a.quantity)
        elif a.command == "add":
            reviewer.add_line(a.order, a.sku, a.quantity)
        elif a.command == "drop":
            reviewer.drop_line(a.order, a.line)
        elif a.command == "header":
            reviewer.set_header(a.order, a.customer, a.po)
        elif a.command == "reject":
            reviewer.reject(a.order, a.reason)
        elif a.command == "approve":
            reviewer.approve(a.order, open_erp(), a.checked)
        doc = store.get(a.order)
        if doc is None:
            raise ReviewError(f"There is no order {a.order}")
        show(doc, store, catalogue)
    except ReviewError as e:
        raise SystemExit(str(e))
    finally:
        store.close()


if __name__ == "__main__":
    main()
