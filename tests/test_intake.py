import json

import pytest
from fastapi.testclient import TestClient

from evals.run import align, outcome
from intake.catalogue import DATA, Catalogue
from intake.documents import read_text
from intake.erp import create_app
from intake.match import match_line
from intake.models import ExtractedLine
from intake.pipeline import process, to_erp_payload

CAT = Catalogue()
ORDER = {"customer": "Acme", "po_number": "1", "lines": [{"sku": "ELB-15-90", "quantity": 5}]}


def line(desc, qty=2, **kw):
    return ExtractedLine(raw_text=desc, description=desc, quantity=qty, **kw)


@pytest.fixture
def erp(tmp_path):
    return TestClient(create_app(str(tmp_path / "erp.db")))


def test_exact_sku_and_box_quantity():
    m = match_line(line("elbows", sku="ELB-15-90", unit="box"), CAT)
    assert (m.sku, m.quantity_each, m.needs_review) == ("ELB-15-90", 50, False)


def test_exact_description_beats_near_twins():
    m = match_line(line("Hex full nut M8 zinc plated"), CAT)
    assert (m.sku, m.needs_review) == ("NUT-M8-ZP", False)


def test_missing_finish_goes_to_review():
    assert match_line(line("M10 x 50 hex bolts"), CAT).needs_review


def test_retry_is_safe_but_changed_po_is_refused(erp):
    first = erp.post("/sales-orders", json=ORDER)
    again = erp.post("/sales-orders", json=ORDER)
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json()["id"] == again.json()["id"]
    changed = {**ORDER, "lines": [{"sku": "ELB-15-90", "quantity": 6}]}
    assert erp.post("/sales-orders", json=changed).status_code == 409


def test_erp_rejects_unknown_sku(erp):
    assert erp.post("/sales-orders", json={**ORDER, "lines": [{"sku": "NOPE", "quantity": 1}]}).status_code == 422


def test_auto_orders_reach_erp_and_review_orders_cannot(erp):
    seen = set()
    for case in json.loads((DATA / "truth.json").read_text()):
        r = process(DATA / "orders" / case["file"], "baseline", CAT)
        seen.add(r.status)
        if r.status == "auto":
            assert erp.post("/sales-orders", json=to_erp_payload(r)).status_code == 201
        else:
            with pytest.raises(ValueError):
                to_erp_payload(r)
    assert seen == {"auto", "review"}


def test_answer_key_agrees_with_documents():
    for case in json.loads((DATA / "truth.json").read_text()):
        text = " ".join(read_text(DATA / "orders" / case["file"]).split())
        assert case["po_number"] in text and case["customer"] in text
        for t in case["lines"]:
            assert " ".join(t["raw_text"].split()) in text
            assert t["sku"] is None or CAT.get(t["sku"])


def test_scorer_spots_each_kind_of_result():
    truth = {"raw_text": "x", "sku": "ELB-15-90", "quantity_each": 2}
    good = match_line(line("x", sku="ELB-15-90"), CAT)
    assert outcome(truth, good) == "correct"
    assert outcome({**truth, "quantity_each": 3}, good) == "wrong quantity"
    assert outcome({**truth, "sku": "TEE-15-EQ"}, good) == "wrong product"
    assert outcome({**truth, "sku": None}, good) == "wrong: should be reviewed"
    assert outcome(truth, None) == "missed"
    assert align([truth], [good, good])[1] == [good]
