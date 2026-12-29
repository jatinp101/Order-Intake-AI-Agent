"""Turn trade wording into comparable tokens: "M12x50 SS bolts" -> m12 50 stainless steel bolt."""
import re

# Extend this table when real orders bring new shorthand. Unknown shorthand goes to review.
SHORTHAND = {
    "bzp": "zinc plated", "zp": "zinc plated", "ss": "stainless steel", "str": "straight",
    "pipe": "tube", "zip": "cable", "breaker": "mcb", "sp": "single pole", "deg": "degree",
}
IGNORED = {"x", "a", "an", "and", "of", "the"}
REWRITES = [(re.compile(pattern), new) for pattern, new in [
    (r"\bt\s?[&+]\s?e\b", "twin and earth"),
    (r"mm²", "mm2"),
    (r"°", " degree "),
    (r"(?<=\d)x(?=\d)|\bx(?=\d)|(?<=\d)x\b", " x "),    # M12x50, x3, 3x
    (r"(\d)\s?(?:mil|mm2|mm)\b", r"\1mm"),              # 15 mil, 1.5mm2: trade usage drops the 2
    (r"(\d)\s?(?:metres?|meters?|m)\b", r"\1m"),
    (r"(\d)\s?(?:amps?|a)\b", r"\1a"),
    (r"\b([bcd])(\d+)\b", r"\2a type \1"),              # C32 breaker
    (r"(\d)\.0+(?!\d)", r"\1"),                         # 4.0mm
    (r"(\d)(deg)", r"\1 \2"),
]]
TOKEN = re.compile(r"\d+\.\d+[a-z]*|[a-z0-9]+")


def tokenise(text: str) -> list[str]:
    text = text.lower()
    for pattern, new in REWRITES:
        text = pattern.sub(new, text)
    out = []
    for token in TOKEN.findall(text):
        if len(token) > 3 and token.isalpha() and token.endswith("s") and not token.endswith("ss"):
            token = token[:-1]
        out += [t for t in SHORTHAND.get(token, token).split() if t not in IGNORED]
    return out


def is_spec(token: str) -> bool:
    """Sizes, ratings, grades and type letters. These must match exactly."""
    return len(token) == 1 or any(c.isdigit() for c in token)


def is_bare_number(token: str) -> bool:
    return token.replace(".", "", 1).isdigit()


def same(written: str, product: str) -> bool:
    """A number with no unit matches the same number with one: "M8 x 30" and "30mm"."""
    return written == product or (
        is_bare_number(written) and re.fullmatch(re.escape(written) + r"(mm|m|a)", product) is not None)


def unmatched(written: list[str], product: list[str]) -> list[str]:
    """What was written that the product doesn't have. Each size can be used only once."""
    left, missing = list(product), []
    for token in sorted(written, key=is_bare_number):  # sizes with units claim theirs first
        hit = next((p for p in left if same(token, p)), None)
        if hit is None:
            missing.append(token)
        elif is_spec(token):
            left.remove(hit)
    return missing
