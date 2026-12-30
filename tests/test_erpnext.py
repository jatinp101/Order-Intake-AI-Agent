"""The ERPNext client against a small imitation of its REST API."""
import json
from datetime import date

import httpx
import pytest

from intake.dates import resolve
from intake.erp_clients import ERPNext, ERPRefused, ERPUnavailable, plain_name
from intake.models import ExtractedLine, IntakeResult, MatchedLine

TODAY = date(2026, 12, 29)


@pytest.mark.parametrize("text, expected", [
    ("Needed by the 14th if possible", date(2027, 1, 14)), ("on the 30th", date(2026, 12, 30)),
    ("14 January", date(2027, 1, 14)), ("Jan 14th, 2028", date(2028, 1, 14)), ("2027-02-01", date(2027, 2, 1)),
    ("30 Dec", date(2026, 12, 30)), ("ASAP", None), ("3/4/27", None), ("31 February", None), (None, None),
    ("between the 3rd and the 5th", None), ("within 14 days", None),
])
def test_dates(text, expected):
    assert resolve(text, TODAY) == expected


def test_day_missing_from_next_month_rolls_on():
    assert resolve("the 31st", date(2027, 2, 1)) == date(2027, 3, 31)


def test_company_names():
    assert plain_name("Acme Ltd.") == plain_name("ACME Limited") == "acme"
    assert plain_name("Kestrel Plumbing & Heating") == plain_name("Kestrel plumbing and heating ltd")
    assert plain_name("Acme North") != plain_name("Acme")


class FakeERPNext:
    def __init__(self, *customers):
        self.customers, self.orders, self.notes, self.fail = customers, {}, [], None
        self.fail_note = False

    def __call__(self, request):
        path = request.url.path.removeprefix("/api/resource/")
        body = json.loads(request.content) if request.content else {}
        is_note = path.endswith("add_comment")
        if self.fail and request.method == "POST" and not is_note:
            return self.fail
        if is_note and self.fail_note:
            return httpx.Response(403)
        if path == "Customer":
            data = [{"name": c, "customer_name": c} for c in self.customers]
        elif is_note:
            self.notes.append(body["content"])
            data = {}
        elif request.method == "POST":
            data = {**body, "name": f"SAL-{len(self.orders) + 1}"}
            self.orders[data["name"]] = data
        elif path == "Sales Order":
            f = {k: v for k, op, v in json.loads(request.url.params["filters"]) if op == "="}
            data = [{"name": n} for n, o in self.orders.items() if all(o[k] == v for k, v in f.items())]
        else:
            data = self.orders[path.split("/")[1]]
        return httpx.Response(200, json={"data": data})


@pytest.fixture
def fake():
    return FakeERPNext("Acme Ltd", "Brent Electrical")


def send(fake, qty=5, customer="ACME Limited", needed="by the 14th", status="auto"):
    erp = ERPNext(httpx.Client(transport=httpx.MockTransport(fake), base_url="http://erp"), today=lambda: TODAY)
    m = MatchedLine(source=ExtractedLine(raw_text="x", description="x", quantity=qty), sku="ELB-15-90",
                    quantity_each=qty, confidence=1, needs_review=False, reason="")
    return erp.create_order(IntakeResult(customer=customer, po_number="45001", lines=[m], status=status,
                                         needed_by=needed), "a.eml")


def test_order_goes_in_once_as_a_draft(fake):
    assert not send(fake).already_there
    assert send(fake, customer="Acme").already_there
    (order,) = fake.orders.values()
    assert (order["customer"], order["po_no"], order["delivery_date"]) == ("Acme Ltd", "45001", "2027-01-14")
    assert "docstatus" not in order and "placeholder" not in fake.notes[0]


def test_changed_po_is_refused(fake):
    send(fake)
    with pytest.raises(ERPRefused, match="different lines"):
        send(fake, qty=6)


def test_unknown_and_ambiguous_customers_are_refused(fake):
    with pytest.raises(ERPRefused, match="no customers"):
        send(fake, customer="Acme North")
    fake.customers += ("Acme",)
    with pytest.raises(ERPRefused, match="2 customers"):
        send(fake)


def test_unclear_date_is_flagged_on_the_order(fake):
    send(fake, needed="ASAP <b>")
    assert "placeholder" in fake.notes[0] and "&lt;b&gt;" in fake.notes[0]


def test_failed_note_does_not_fail_the_order(fake):
    fake.fail_note = True
    receipt = send(fake, needed=None)
    assert receipt.order_id == "SAL-1" and "placeholder" in receipt.warning


def test_errors(fake):
    fake.fail = httpx.Response(417, json={"exc_type": "ValidationError", "_server_messages": json.dumps(
        [json.dumps({"message": "Item <b>ELB</b> is disabled"})])})
    with pytest.raises(ERPRefused, match="^Item ELB is disabled$"):
        send(fake)
    fake.fail = httpx.Response(502)
    with pytest.raises(ERPUnavailable):
        send(fake)
    fake.fail = httpx.Response(403, json={"exc_type": "PermissionError"})
    with pytest.raises(httpx.HTTPStatusError):  # setup mistake: stop, don't blame the order
        send(fake)


def test_held_orders_cannot_be_sent(fake):
    with pytest.raises(ValueError):
        send(fake, status="review")
