"""From a folder of documents to the ERP, by way of a reviewer."""
import pytest
from fastapi.testclient import TestClient

from intake import pipeline
from intake.catalogue import Catalogue
from intake.erp import create_app
from intake.erp_clients import ERPUnavailable, MockERP
from intake.models import ExtractionError
from intake.review import Reviewer, ReviewError
from intake.run import run
from intake.store import Store

CAT = Catalogue()


class DownERP:
    name = "mock ERP"

    def create_order(self, *args):
        raise ERPUnavailable("down")


@pytest.fixture
def world(tmp_path):
    class World:
        inbox = tmp_path / "inbox"
        store = Store(str(tmp_path / "intake.db"))
        http = TestClient(create_app(str(tmp_path / "erp.db")))
        erp = MockERP(http)
        reviewer = Reviewer(store, CAT, "sam")

        def mail(self, name, lines, po="45001"):
            (self.inbox / name).write_text(f"From: Acme <a@example.com>\nSubject: PO {po}\n\n{lines}\n")

        def run(self, erp=None):
            return dict(run(self.inbox, "baseline", self.store, erp or self.erp, CAT))
    World.inbox.mkdir()
    yield World()
    World.store.close()


def test_clear_order_is_sent_once(world):
    world.mail("a.eml", "ELB-15-90 - 5")
    assert world.run() == {"sent": 1, "skipped": 0}
    assert world.run() == {"skipped": 1}
    assert world.http.get("/sales-orders/1").json()["lines"] == [{"sku": "ELB-15-90", "quantity": 5}]


def test_erp_outage_is_retried_without_reading_again(world, monkeypatch):
    world.mail("a.eml", "ELB-15-90 - 5")
    assert world.run(DownERP()) == {"ready": 1, "skipped": 0}
    monkeypatch.setitem(pipeline.EXTRACTORS, "baseline", None)  # would crash if used
    assert world.run() == {"sent": 1, "skipped": 1}


def test_extractor_outage_is_retried(world, monkeypatch):
    def down(text):
        raise ExtractionError("APIConnectionError")
    world.mail("a.eml", "ELB-15-90 - 5")
    with monkeypatch.context() as m:
        m.setitem(pipeline.EXTRACTORS, "baseline", down)
        assert world.run() == {"review": 1, "skipped": 0}
    assert world.run() == {"sent": 1, "skipped": 0}


def test_changed_po_is_held(world):
    world.mail("a.eml", "ELB-15-90 - 5")
    world.mail("b.eml", "ELB-15-90 - 6")
    assert world.run() == {"sent": 1, "review": 1, "skipped": 0}
    assert "PO already exists" in world.store.with_status("review")[0].result.reasons[0]


def test_damaged_file_does_not_stop_the_batch(world):
    (world.inbox / "a.pdf").write_bytes(b"not a pdf")
    world.mail("b.eml", "ELB-15-90 - 5")
    assert world.run() == {"sent": 1, "review": 1, "skipped": 0}


def test_reviewer_settles_and_approves(world):
    world.mail("a.eml", "ELB-15-90 - 5\n20 x M8 full nuts\n1 x sofa")
    world.run()
    with pytest.raises(ReviewError, match="line 2 is not settled .* line 3 is not settled"):
        world.reviewer.approve(1, world.erp)
    with pytest.raises(ReviewError, match="not in the catalogue"):
        world.reviewer.set_line(1, 2, "NOPE", 20)
    with pytest.raises(ReviewError, match="no line 9"):
        world.reviewer.drop_line(1, 9)
    world.reviewer.set_line(1, 2, "nut-m8-zp", 20)
    world.reviewer.drop_line(1, 3)
    world.reviewer.add_line(1, "TEE-15-EQ", 4)
    assert world.reviewer.approve(1, world.erp).status == "sent"
    assert world.http.get("/sales-orders/1").json()["lines"] == [
        {"sku": "ELB-15-90", "quantity": 5}, {"sku": "NUT-M8-ZP", "quantity": 20}, {"sku": "TEE-15-EQ", "quantity": 4}]
    assert {actor for _, actor, _ in world.store.history(1)} == {"system", "sam"}
    with pytest.raises(ReviewError, match="it is sent"):
        world.reviewer.approve(1, world.erp)


def test_missing_header_can_be_filled_in(world):
    (world.inbox / "a.eml").write_text("From: Acme <a@example.com>\nSubject: order\n\nELB-15-90 - 5\n")
    world.run()
    with pytest.raises(ReviewError, match="no PO number"):
        world.reviewer.approve(1, world.erp)
    world.reviewer.set_header(1, None, "777")
    assert world.reviewer.approve(1, world.erp).status == "sent"


def test_rejected_order_stays_out(world):
    world.mail("a.eml", "1 x sofa")
    world.run()
    world.reviewer.reject(1, "not ours")
    assert world.run() == {"skipped": 1}
    assert world.http.get("/sales-orders/1").status_code == 404


def test_approval_during_erp_outage_is_sent_later(world):
    world.mail("a.eml", "1 x sofa")
    world.run()
    world.reviewer.set_line(1, 1, "ELB-15-90", 1)
    assert world.reviewer.approve(1, DownERP()).status == "ready"
    assert world.run() == {"sent": 1, "skipped": 1}
