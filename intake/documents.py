"""Turn a .eml or .pdf file into plain text, and say what couldn't be read.

An order must never go through while part of it is unread, so everything in an email is
either read, known to be harmless, or reported.
"""
import io
import re
from dataclasses import dataclass, field
from datetime import date
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path

from pypdf import PdfReader

HARMLESS = {"application/pkcs7-signature", "application/x-pkcs7-signature", "application/pgp-signature",
            "text/vcard", "text/x-vcard"}
LOGO_BYTES = 50_000  # a smaller picture placed inside the email is taken for a logo


@dataclass
class Text:
    parts: list[str] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)

    def __str__(self) -> str:
        return "\n\n".join(self.parts)


def read(path: Path) -> Text:
    out = Text()
    if path.suffix == ".pdf":
        _read_pdf(path.read_bytes(), "", out)
    elif path.suffix == ".eml":
        _read_message(BytesParser(policy=policy.default).parsebytes(path.read_bytes()), out)
    else:
        raise ValueError(f"Unsupported file type: {path.suffix}")
    return out


def read_text(path: Path) -> str:
    return str(read(path))


def _read_pdf(data: bytes, name: str, out: Text) -> None:
    pages = []
    for number, page in enumerate(PdfReader(io.BytesIO(data)).pages, 1):
        text = page.extract_text()
        pages.append(text)
        if not text.strip() and "/XObject" in (page.get("/Resources") or {}):
            out.unread.append(f"page {number} of {name or 'the PDF'} is a picture or scan")
    out.parts.append((f"--- Attachment: {name} ---\n" if name else "") + "\n".join(pages))


def _read_message(msg: EmailMessage, out: Text, title: str = "") -> None:
    out.parts.append(f"{title}From: {msg['From']}\nSubject: {msg['Subject']}")
    _read_part(msg, out)


def _read_part(part: EmailMessage, out: Text, skip_html: bool = False) -> None:
    kind = part.get_content_type()
    if kind == "message/rfc822":  # an email attached to this one
        return _read_message(part.get_payload(0), out, "--- Attached email ---\n")
    if part.is_multipart():
        children = list(part.iter_parts())
        if kind == "multipart/alternative":  # the same words twice: prefer the plain version
            skip_html = skip_html or any(
                c.get_content_type() == "text/plain" and (c.get_payload(decode=True) or b"").strip() for c in children)
        for child in children:
            _read_part(child, out, skip_html)
        return

    name, data = part.get_filename(), part.get_payload(decode=True) or b""
    attached = bool(name) or part.get_content_disposition() == "attachment"
    if kind in HARMLESS or (skip_html and kind == "text/html" and not attached):
        return
    if kind.startswith("image/") and part.get_content_disposition() != "attachment" and len(data) < LOGO_BYTES:
        return
    name = name or f"unnamed {kind}"
    try:
        if data.lstrip().startswith(b"%PDF") or kind == "application/pdf" or name.lower().endswith(".pdf"):
            _read_pdf(data, name, out)
        elif kind.startswith("text/") and kind != "text/calendar":
            text = data.decode(part.get_content_charset() or "utf-8", errors="strict" if attached else "replace")
            text = html_to_text(text) if kind == "text/html" else text
            out.parts.append((f"--- Attachment: {name} ---\n" if attached else "") + text.replace("\r\n", "\n"))
        else:
            out.unread.append(f"can't read this type of attachment: {name}")
    except Exception as e:  # parsers fail in many ways on damaged or locked files
        out.unread.append(f"could not open attachment {name} ({type(e).__name__})")


class _HTMLText(HTMLParser):
    LINES = {"p", "div", "br", "tr", "li", "table", "ul", "ol", "h1", "h2", "h3", "h4", "blockquote"}
    HIDDEN = {"style", "script", "title"}
    STRUCK = {"s", "strike", "del"}

    def __init__(self):
        super().__init__()
        self.out, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        self.hidden += tag in self.HIDDEN
        if tag in self.LINES:
            self.out.append("\n")
        elif tag in ("td", "th"):
            self.out.append("   ")
        elif tag in self.STRUCK:
            self.out.append("[crossed out: ")

    def handle_endtag(self, tag):
        if tag in self.HIDDEN:
            self.hidden = max(0, self.hidden - 1)
        elif tag in self.LINES:
            self.out.append("\n")
        elif tag in self.STRUCK:
            self.out.append("]")

    def handle_data(self, data):
        if not self.hidden:
            self.out.append(re.sub(r"\s+", " ", data))


def html_to_text(html: str) -> str:
    parser = _HTMLText()
    parser.feed(html)
    parser.close()
    lines = (line.strip() for line in "".join(parser.out).splitlines())
    return "\n".join(line for line in lines if line)


def received_on(path: Path) -> date | None:
    """The date on an email. PDFs don't carry one we can trust."""
    if path.suffix != ".eml":
        return None
    header = BytesParser(policy=policy.default).parsebytes(path.read_bytes(), headersonly=True)["Date"]
    return header.datetime.date() if header and header.datetime else None
