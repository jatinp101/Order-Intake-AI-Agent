import json
from types import SimpleNamespace

import httpx
import openai
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from evals.run import align, outcome
from intake import llm
from intake.catalogue import DATA, Catalogue
from intake.documents import read_text
from intake.erp import create_app
from intake.match import match_line
from intake.models import ExtractedLine, ExtractedOrder
from intake.erp_clients import MockERP
from intake.pipeline import process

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
            assert not MockERP(erp).create_order(r, "test").already_there
        else:
            with pytest.raises(ValueError):
                MockERP(erp).create_order(r, "test")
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


def test_box_spellings_multiply_and_unknown_units_are_errors():
    for unit in ("box", "Boxes", " BOX "):
        assert match_line(line("elbows", sku="ELB-15-90", unit=unit), CAT).quantity_each == 50
    with pytest.raises(ValidationError):
        line("elbows", unit="pallet")


def test_sku_that_contradicts_description_goes_to_review():
    assert match_line(line("Copper tube 15mm x 3m", sku="ELB-15-90"), CAT).needs_review
    assert match_line(line("Hex full nut M10 zinc plated", sku="NUT-M12-ZP"), CAT).needs_review


def test_extractor_can_flag_a_line():
    m = match_line(line("Hex full nut M8 zinc plated", problem="no quantity written"), CAT)
    assert (m.needs_review, m.reason) == (True, "no quantity written")


@pytest.fixture
def ask(monkeypatch, tmp_path):
    """Run the pipeline on an email with canned model answers (an exception is raised)."""
    def run(body, *answers):
        queue, calls = list(answers), []

        def parse(**kwargs):
            calls.append(kwargs)
            answer = queue.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        monkeypatch.setattr(llm, "_client", lambda: SimpleNamespace(responses=SimpleNamespace(parse=parse)))
        path = tmp_path / "order.eml"
        path.write_text(f"From: Acme <a@example.com>\nSubject: PO 12345\n\n{body}\n")
        return process(path, "llm", CAT), calls
    return run


def answer(*lines, status="completed"):
    order = ExtractedOrder(customer="Acme", po_number="12345", lines=lines) if lines else None
    return SimpleNamespace(status=status, output_parsed=order)


ELBOWS = ExtractedLine(raw_text="2 boxes of ELB-15-90", sku="ELB-15-90", description="", quantity=2, unit="box")


def test_llm_order_goes_through(ask):
    result, calls = ask("2 boxes of ELB-15-90", answer(ELBOWS))
    assert [(m.sku, m.quantity_each) for m in result.lines] == [("ELB-15-90", 50)] and result.status == "auto"
    assert len(calls) == 1 and "2 boxes" in calls[0]["input"] and "2 boxes" not in calls[0]["instructions"]


def test_llm_retries_once_then_goes_to_review(ask):
    result, calls = ask("2 boxes of ELB-15-90", answer(status="incomplete"), answer(ELBOWS))
    assert (result.status, len(calls)) == ("auto", 2)
    result, calls = ask("2 boxes of ELB-15-90", answer(), answer())
    assert (result.status, len(calls)) == ("review", 2)


def test_api_outage_goes_to_review(ask):
    down = openai.APIConnectionError(request=httpx.Request("POST", "https://example.com"))
    result, _ = ask("2 boxes of ELB-15-90", down)
    assert result.reasons == ["extraction failed: APIConnectionError"]


def test_invented_line_or_sku_goes_to_review(ask):
    """Covers a model fooled by an instruction hidden in the document, too."""
    result, _ = ask("some elbows please", answer(ELBOWS))
    assert result.reasons == ["'2 boxes of ELB-15-90': line is not in the document"]
    guessed = ELBOWS.model_copy(update={"raw_text": "2 boxes of elbows"})
    result, _ = ask("2 boxes of elbows", answer(guessed))
    assert result.reasons == ["'2 boxes of elbows': SKU is not in the document"]


@pytest.mark.parametrize("text, sku", [
    ("M12x50 SS bolts", "HXB-M1250-A2"), ("M10 BZP washers", "WSH-M10-ZP"),
    ("1.5mm T&E 100m", "TNE-15-100"), ("4mm twin & earth 50 metre drum", "TNE-40-50"), ("C32 breakers SP", "MCB-C32-1P"),
    ("2.5mm T+E 50m", "TNE-25-50"), ("15 mil copper pipe 3m", "CUT-15-3M"), ("22mm str couplers", "CPL-22-ST"),
    ("300mm white zip ties", "CTY-300-WH"), ("Hex blot M6 x 30mm stainless setel A2", "HXB-M630-A2"),
    # Too vague: several products fit
    ("M8 x 30 hex bolts", None), ("6 amp MCBs", None), ("4mm twin and earth", None), ("elbows", None),
    # Near misses that must never be rounded to a stocked product
    ("M16 x 50 SS bolts", None), ("M12 x 55 SS bolts", None), ("15mm copper reducing tee", None),
    ("15mm compression elbow", None), ("M8 x 8 SS bolts", None), ("D32 breakers SP", None),
    ("M10 SS A4 nuts", None), ("200mm red cable ties", None), ("10mm twin and earth 50m", None),
])
def test_wording(text, sku):
    m = match_line(line(text), CAT)
    assert (None if m.needs_review else m.sku) == sku


def test_every_catalogue_description_matches_itself():
    for sku, p in CAT.products.items():
        m = match_line(line(p.description), CAT)
        assert (m.sku, m.needs_review) == (sku, False)


@pytest.mark.parametrize("raw, description", [
    ("5 M12 full nuts", "Hex full nut M12 zinc plated"),    # finish added
    ("5 M16 SS nuts", "Hex full nut M12 stainless steel"),  # size changed
    ("5 15mm x 28mm elbows", "Copper elbow 15mm"),          # size dropped
])
def test_details_changed_by_the_extractor_go_to_review(raw, description):
    assert match_line(ExtractedLine(raw_text=raw, description=description, quantity=5), CAT).needs_review


@pytest.mark.parametrize("raw", ["3x 1.5mm T&E 100m", "1.5mm T&E 100m x3", "3 x 1.5mm T&E 100m"])
def test_quantity_is_not_mistaken_for_a_size(raw):
    m = match_line(ExtractedLine(raw_text=raw, description="1.5mm twin and earth 100m", quantity=3), CAT)
    assert (m.sku, m.needs_review) == ("TNE-15-100", False)


def test_cable_standard_is_not_mistaken_for_an_unknown_sku():
    m = match_line(line("Twin and earth cable 6242Y 2.5mm2 50m drum", sku="6242Y"), CAT)
    assert (m.sku, m.needs_review) == ("TNE-25-50", False)


def test_rating_labelled_as_a_sku_still_counts():
    def breaker(description):
        return match_line(ExtractedLine(raw_text=f"B32 {description} 50 each", sku="B32", description=description,
                                        quantity=50), CAT)
    assert (breaker("breakers SP").sku, breaker("breakers SP").needs_review) == ("MCB-B32-1P", False)
    assert breaker("elbows").needs_review


def test_unknown_sku_goes_to_review():
    assert match_line(line("Hex full nut M8 zinc plated", sku="NUT-M8-XX"), CAT).needs_review
