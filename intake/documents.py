"""Turn a .eml or .pdf file into plain text."""
from email import policy
from email.parser import BytesParser
from pathlib import Path

from pypdf import PdfReader


def read_text(path: Path) -> str:
    if path.suffix == ".pdf":
        return "\n".join(page.extract_text() for page in PdfReader(path).pages)
    if path.suffix == ".eml":
        msg = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
        body = msg.get_body(preferencelist=("plain",))
        return f"From: {msg['From']}\nSubject: {msg['Subject']}\n\n{body.get_content() if body else ''}"
    raise ValueError(f"Unsupported file type: {path.suffix}")
