"""Everything in an email is read, known to be harmless, or reported."""
import io
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from intake import pipeline
from intake.catalogue import Catalogue
from intake.documents import html_to_text, read
from intake.erp import create_app
from intake.erp_clients import MockERP
from intake.models import ExtractedOrder
from intake.pipeline import process
from intake.review import Reviewer, ReviewError
from intake.run import run
from intake.store import Store

CAT = Catalogue()


def pdf(*pages, picture=False, password=None):
    out = io.BytesIO()
    c = canvas.Canvas(out, encrypt=password)
    for text in pages:
        if text:
            c.drawString(60, 700, text)
        elif picture:
            from PIL import Image
            from reportlab.lib.utils import ImageReader
            c.drawImage(ImageReader(Image.new("RGB", (50, 50), "red")), 60, 600)
        c.showPage()
    c.save()
    return out.getvalue()


@pytest.fixture
def mail(tmp_path):
    def make(body="See attached.", *files, html=None, edit=None):
        msg = EmailMessage()
        msg["From"], msg["Subject"] = "Acme <a@example.com>", "PO 45001"
        if body is not None:
            msg.set_content(body)
        if html:
            msg.set_content(html, subtype="html") if body is None else msg.add_alternative(html, subtype="html")
        for data, kind, name in files:
            main, sub = kind.split("/")
            msg.add_attachment(data, maintype=main, subtype=sub, filename=name)
        if edit:
            edit(msg)
        path = tmp_path / "order.eml"
        path.write_bytes(msg.as_bytes())
        return path
    return make


def test_body_and_every_pdf_are_read(mail):
    doc = read(mail("Two files", (pdf("page one", "page two"), "application/pdf", "a.pdf"),
                    (pdf("other"), "application/octet-stream", "B.PDF")))
    for words in ("Two files", "page one", "page two", "other", "--- Attachment: a.pdf ---"):
        assert words in str(doc)
    assert not doc.unread


@pytest.mark.parametrize("data, kind, name, problem", [
    (b"PK..", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "po.xlsx", "can't read this type"),
    (b"x" * 10, "image/jpeg", "photo.jpg", "can't read this type"),
    (b"%PDF-damaged", "application/pdf", "po.pdf", "could not open"),
    (pdf("secret", password="pw"), "application/pdf", "locked.pdf", "could not open"),
    (pdf("typed", None, picture=True), "application/pdf", "mixed.pdf", "page 2 of mixed.pdf"),
    (b"\xff\xfe\xfa", "text/csv", "po.csv", "could not open"),
])
def test_unreadable_attachments_are_reported(mail, data, kind, name, problem):
    (unread,) = read(mail("5 elbows", (data, kind, name))).unread
    assert problem in unread and name in unread


def test_blank_page_is_fine(mail):
    assert not read(mail("hi", (pdf("typed", None), "application/pdf", "a.pdf"))).unread


def test_logo_and_signature_are_ignored_but_a_large_inline_picture_is_not(mail):
    def inline(size):
        return lambda m: m.add_related(b"x" * size, "image", "png", cid="<1>")
    signature = (b"sig", "application/pkcs7-signature", "smime.p7s")
    assert not read(mail("hi", signature)).unread
    assert not read(mail(None, html="<p>hi</p>", edit=inline(900))).unread
    assert read(mail(None, html="<p>hi</p>", edit=inline(90_000))).unread


def test_html_is_read_only_when_there_is_no_plain_version(mail):
    assert str(read(mail("plain", html="<p>html</p>"))).count("html") == 0
    assert "html body" in str(read(mail(None, html="<p>html body</p>")))


def test_html_to_text():
    page = ("<style>x</style><table><tr><td>ELB-15-90</td><td>5</td></tr><tr><td>A &amp; B</td></tr></table>"
            "<s>2 tees</s>")
    assert html_to_text(page) == "ELB-15-90   5\nA & B\n[crossed out: 2 tees]"


def test_forwarded_email_is_read_with_its_attachments(mail):
    inner = EmailMessage()
    inner["From"], inner["Subject"] = "Brent <b@example.com>", "PO 777"
    inner.set_content("inner body")
    inner.add_attachment(pdf("inner pdf"), maintype="application", subtype="pdf", filename="i.pdf")
    text = str(read(mail("fyi", edit=lambda m: m.add_attachment(inner))))
    assert all(words in text for words in ("fyi", "Subject: PO 777", "inner body", "inner pdf"))


def test_repeated_product_is_held(mail):
    r = process(mail("ELB-15-90 - 5\nELB-15-90 - 5"), "baseline", CAT)
    assert [m.needs_review for m in r.lines] == [False, True] and "same product as line 1" in r.reasons[0]


def test_unread_attachment_must_be_checked_before_approval(mail, tmp_path):
    path = mail("ELB-15-90 - 5", (b"PK", "application/zip", "more.zip"))
    store, erp = Store(str(tmp_path / "i.db")), MockERP(TestClient(create_app(str(tmp_path / "e.db"))))
    assert run(path, "baseline", store, erp, CAT)["review"] == 1
    reviewer = Reviewer(store, CAT, "sam")
    with pytest.raises(ReviewError, match="more.zip"):
        reviewer.approve(1, erp)
    assert reviewer.approve(1, erp, checked=True).status == "sent"
    assert "having checked" in store.history(1)[-2][2]
    store.close()


def test_problem_with_the_whole_order_holds_it(mail, monkeypatch):
    monkeypatch.setitem(pipeline.EXTRACTORS, "llm", lambda text: ExtractedOrder(
        customer="Acme", po_number="1", problem="two purchase orders", lines=[]))
    assert "two purchase orders" in process(mail("x"), "llm", CAT).reasons
