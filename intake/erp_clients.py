"""One way to create an order, whichever ERP is behind it.

ERP=mock (default) uses the mock in intake/erp.py. ERP=erpnext uses ERPNext, and needs
ERPNEXT_KEY and ERPNEXT_SECRET. ERP_URL overrides the address. All can live in .env.
"""
import html
import json
import os
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import httpx
from dotenv import load_dotenv

from .dates import resolve
from .models import IntakeResult

DEFAULT_LEAD_DAYS = 14  # delivery date when the customer gives none we can read


class ERPRefused(Exception):
    """The ERP won't take this order as it is. A person must look."""


class ERPUnavailable(Exception):
    """The ERP can't answer now. The same order can be sent again later."""


@dataclass
class Receipt:
    order_id: str
    already_there: bool = False
    warning: str | None = None  # the order is in, but someone should know this


def _lines(result: IntakeResult) -> list[dict]:
    if result.status not in ("auto", "approved"):
        raise ValueError("Orders in review must not be sent to the ERP")
    return [{"sku": m.sku, "quantity": m.quantity_each} for m in result.lines]


def _call(client: httpx.Client, method: str, url: str, **kwargs):
    try:
        response = client.request(method, url, **kwargs)
    except httpx.TransportError as e:
        raise ERPUnavailable(type(e).__name__) from e
    if response.status_code >= 500 or response.status_code == 429:
        raise ERPUnavailable(f"error {response.status_code}")
    return response


class MockERP:
    name = "mock ERP"

    def __init__(self, client):
        self.client = client

    def create_order(self, result: IntakeResult, source: str) -> Receipt:
        payload = {"customer": result.customer, "po_number": result.po_number, "lines": _lines(result)}
        response = _call(self.client, "POST", "/sales-orders", json=payload)
        if response.status_code in (409, 422):
            raise ERPRefused(str(response.json()["detail"]))
        response.raise_for_status()  # anything else is a setup mistake, such as a wrong address
        return Receipt(str(response.json()["id"]), response.json()["duplicate"])


def plain_name(name: str) -> str:
    """"Acme Limited" and "ACME Ltd." are the same company. "Acme North" is not."""
    words = re.findall(r"[a-z0-9]+", name.lower().replace("&", " and ").replace("'", ""))
    while len(words) > 1 and words[-1] in ("ltd", "limited", "plc", "llp"):
        words.pop()
    return " ".join(words)


class ERPNext:
    """Creates draft sales orders. A person submits them in ERPNext."""
    name = "ERPNext"

    def __init__(self, client: httpx.Client, today=date.today):
        self.client, self.today = client, today

    def _api(self, method: str, path: str, **kwargs):
        response = _call(self.client, method, f"/api/resource/{path}", **kwargs)
        if response.status_code in (404, 409, 417):
            try:
                body = response.json()
            except ValueError:
                body = {}
            if body.get("exc_type"):  # ERPNext itself objects, as opposed to a wrong address
                raise ERPRefused(_message(body))
        response.raise_for_status()
        return response.json()["data"]

    def _find(self, doctype: str, fields: list[str], filters: list) -> list[dict]:
        return self._api("GET", doctype, params={
            "fields": json.dumps(fields), "filters": json.dumps(filters), "limit_page_length": 0})

    def _customer(self, written: str) -> str:
        customers = self._find("Customer", ["name", "customer_name"], [["disabled", "=", 0]])
        hits = [c["name"] for c in customers if plain_name(c["customer_name"]) == plain_name(written)]
        if len(hits) != 1:
            raise ERPRefused(f"{len(hits) or 'no'} customers in ERPNext match {written!r}")
        return hits[0]

    def create_order(self, result: IntakeResult, source: str) -> Receipt:
        lines, customer = _lines(result), self._customer(result.customer)

        # ERPNext accepts the same PO twice, so look first. This also makes a retry safe if
        # the connection dropped after the order was created.
        existing = self._find("Sales Order", ["name"], [
            ["customer", "=", customer], ["po_no", "=", result.po_number], ["docstatus", "!=", 2]])
        if existing:
            name = existing[0]["name"]
            there = Counter()
            for item in self._api("GET", f"Sales Order/{name}")["items"]:
                there[item["item_code"]] += item["qty"]
            wanted = Counter()
            for line in lines:
                wanted[line["sku"]] += line["quantity"]
            if there != wanted:
                raise ERPRefused(f"PO already exists as order {name} with different lines")
            return Receipt(name, already_there=True)

        wanted_on = resolve(result.needed_by, result.received or self.today())
        deliver = max(wanted_on or self.today() + timedelta(DEFAULT_LEAD_DAYS), self.today())
        name = self._api("POST", "Sales Order", json={
            "customer": customer, "po_no": result.po_number, "delivery_date": deliver.isoformat(),
            "transaction_date": self.today().isoformat(),
            "items": [{"item_code": l["sku"], "qty": l["quantity"], "delivery_date": deliver.isoformat()}
                      for l in lines],
        })["name"]
        return Receipt(name, warning=self._note(name, source, result, deliver, wanted_on))

    def _note(self, name: str, source: str, result: IntakeResult, deliver: date, wanted_on: date | None) -> str | None:
        """Tell whoever submits the draft where it came from and how sure the date is."""
        text = f"Entered automatically from {source}. "
        if result.needed_by:
            text += f'Customer wrote: "{result.needed_by}". '
        if deliver != wanted_on:
            text += f"Delivery date {deliver:%d %b %Y} is a placeholder: please check it."
        try:
            # Not /api/resource/Comment: that needs more rights than the agent should have
            _call(self.client, "POST", "/api/method/frappe.desk.form.utils.add_comment", json={
                "reference_doctype": "Sales Order", "reference_name": name, "content": html.escape(text),
                "comment_email": "", "comment_by": "Intake agent"}).raise_for_status()
        except (ERPUnavailable, httpx.HTTPStatusError) as e:
            # The order itself is in, so don't fail it. The history keeps what the note said.
            return f"could not add this note in ERPNext ({type(e).__name__}): {text}"
        return None


def _message(body: dict) -> str:
    """Dig the readable part out of an ERPNext error."""
    try:
        texts = [json.loads(m)["message"] for m in json.loads(body["_server_messages"])]
    except (KeyError, ValueError, TypeError):
        texts = [str(body.get("exception") or body["exc_type"])]
    return "; ".join(html.unescape(re.sub(r"<[^>]+>", "", t)) for t in texts)


def open_erp():
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    kind = os.environ.get("ERP") or "mock"
    if kind == "mock":
        return MockERP(httpx.Client(base_url=os.environ.get("ERP_URL") or "http://127.0.0.1:8000", timeout=15))
    if kind == "erpnext":
        key, secret = os.environ.get("ERPNEXT_KEY"), os.environ.get("ERPNEXT_SECRET")
        if not (key and secret):
            raise SystemExit("ERP=erpnext needs ERPNEXT_KEY and ERPNEXT_SECRET in .env")
        return ERPNext(httpx.Client(base_url=os.environ.get("ERP_URL") or "http://127.0.0.1:8080", timeout=60,
                                    headers={"Authorization": f"token {key}:{secret}"}))
    raise SystemExit(f"ERP must be mock or erpnext, not {kind!r}")
