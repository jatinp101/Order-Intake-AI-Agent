"""Read a delivery date from the customer's words, or admit that it isn't clear."""
import re
from datetime import date

MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
MONTH = "|".join(m + r"[a-z]*" for m in MONTHS)


def _date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def resolve(text: str | None, received: date) -> date | None:
    """Understands "2027-01-14", "14 January [2027]", "January 14" and "the 14th".

    Without a month or year it means the next such date from when the order was received.
    Anything else, such as "ASAP" or "3/4/27" (which month?), gives None.
    """
    text = (text or "").lower()
    if m := re.search(r"\b(\d{4})-(\d\d)-(\d\d)\b", text):
        return _date(*map(int, m.groups()))
    m = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?(?:\s+of)?\s+({MONTH})\b\.?,?(?:\s+(\d{{4}}))?", text)
    if m:
        day, month, year = m.groups()
    elif m := re.search(rf"\b({MONTH})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b,?(?:\s+(\d{{4}}))?", text):
        month, day, year = m.groups()
    elif len(days := re.findall(r"\b(\d{1,2})(?:st|nd|rd|th)\b", text)) == 1:
        for i in range(12):  # skip months too short to have this day
            years, month0 = divmod(received.month - 1 + i, 12)
            d = _date(received.year + years, month0 + 1, int(days[0]))
            if d and d >= received:
                return d
        return None
    else:
        return None
    number = MONTHS.index(month[:3]) + 1
    if year:
        return _date(int(year), number, int(day))
    d = _date(received.year, number, int(day))
    return d if d is None or d >= received else _date(received.year + 1, number, int(day))
