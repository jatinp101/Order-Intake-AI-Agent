"""Build the catalogue, the messy orders and the answer key. Same seed, same data."""
import csv
import json
import random
from email.message import EmailMessage
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

DATA = Path(__file__).resolve().parent.parent / "data"
rng = random.Random(7)
N_ORDERS, N_DEV = 60, 40


def build_products():
    """Each product: sku, description, pack, price, shorthand, and a vague form (or None)."""
    out = []

    def add(sku, desc, pack, price, short, vague=None):
        out.append(dict(sku=sku, description=desc, pack=pack, price=price, short=short, vague=vague))

    for d in (15, 22, 28):
        add(f"CUT-{d}-3M", f"Copper tube {d}mm x 3m", 10, 40 * d, f"{d} mil copper pipe 3m", "copper pipe 3m lengths")
        add(f"ELB-{d}-90", f"Copper end feed elbow {d}mm 90 degree", 25, 4 * d, f"{d}mm 90 elbows", "copper elbows 90 deg")
        add(f"TEE-{d}-EQ", f"Copper end feed equal tee {d}mm", 25, 6 * d, f"{d}mm equal tees", "equal tees copper")
        add(f"CPL-{d}-ST", f"Copper end feed straight coupler {d}mm", 25, 3 * d, f"{d}mm str couplers", "straight couplers")
    for m in (6, 8, 10, 12):
        for length in (30, 50, 80):
            for code, fin, s in (("ZP", "zinc plated", "BZP"), ("A2", "stainless steel A2", "SS")):
                add(f"HXB-M{m}{length}-{code}", f"Hex bolt M{m} x {length}mm {fin}", 100, m * length // 20 + 5,
                    f"M{m}x{length} {s} bolts", f"M{m} x {length} hex bolts")
        for code, fin, s in (("ZP", "zinc plated", "BZP"), ("A2", "stainless steel A2", "SS")):
            add(f"NUT-M{m}-{code}", f"Hex full nut M{m} {fin}", 100, m, f"M{m} {s} nuts", f"M{m} full nuts")
            add(f"WSH-M{m}-{code}", f"Flat washer M{m} form A {fin}", 100, m // 2, f"M{m} {s} washers", f"M{m} flat washers")
    for size in ("1.5", "2.5", "4.0", "6.0"):
        for length in (50, 100):
            n = size.replace(".", "")
            add(f"TNE-{n}-{length}", f"Twin and earth cable 6242Y {size}mm2 {length}m drum", 1, int(float(size) * length * 40),
                f"{size.removesuffix('.0')}mm T&E {length}m", f"{size.removesuffix('.0')}mm twin and earth")
    for amp in (6, 10, 16, 20, 32):
        for curve in "BC":
            add(f"MCB-{curve}{amp}-1P", f"MCB single pole {amp}A type {curve} 6kA", 12, 350, f"{curve}{amp} breakers SP", f"{amp} amp MCBs")
    for length in (200, 300):
        for code, colour in (("BK", "black"), ("WH", "white")):
            add(f"CTY-{length}-{code}", f"Nylon cable tie {length}mm x 4.8mm {colour}", 100, 4,
                f"{length}mm {colour} zip ties", f"{length}mm cable ties")
    return out


UNKNOWN = ["GU10 fire rated downlight white", "SDS drill bit set 10 piece", "Flexible conduit 25mm grey 10m",
           "M16 x 100 hex bolts BZP", "35mm copper end feed elbow", "10mm twin and earth 50m", "PTFE tape 12mm x 12m"]
CUSTOMERS = ["Harrow Mechanical Ltd", "Brent Electrical Supplies", "Northgate Fit-Out", "Kestrel Plumbing & Heating",
             "Aldwych Facilities", "Tamworth Switchgear"]
WORDS = {5: "five", 10: "ten", 12: "a dozen", 20: "twenty", 50: "fifty"}


def typo(text):
    """Swap two neighbouring letters in two words. Numbers stay intact."""
    words = text.split()
    for i in rng.sample([i for i, w in enumerate(words) if w.isalpha() and len(w) > 3], 2):
        w = words[i]
        j = rng.randrange(1, len(w) - 2)
        words[i] = w[:j] + w[j + 1] + w[j] + w[j + 2:]
    return " ".join(words)


def make_line(products, used):
    """Return (written item, quantity, unit, truth)."""
    kind = rng.choices(["sku", "clean", "shorthand", "typo", "box", "ambiguous", "unknown"],
                       [22, 16, 22, 12, 12, 10, 6])[0]
    if kind == "unknown":
        text = rng.choice([u for u in UNKNOWN if u not in used])
        used.add(text)
        qty = rng.choice([1, 2, 5, 10])
        return text, qty, "each", dict(kind=kind, sku=None, quantity_each=qty)
    pool = [p for p in products if p["sku"] not in used and p["vague"] not in used
            and (kind != "box" or p["pack"] > 1)
            and (kind != "typo" or sum(w.isalpha() and len(w) > 3 for w in p["description"].split()) >= 2)]
    p = rng.choice(pool)
    used |= {p["sku"], p["vague"]}
    if kind == "box":
        qty = rng.randint(1, 6)
        return p["short"], qty, "box", dict(kind=kind, sku=p["sku"], quantity_each=qty * p["pack"])
    qty = rng.choice([5, 10, 12, 20, 25, 50, 75])
    text = {"sku": f"{p['sku']} {p['description']}" if rng.random() < .5 else p["sku"],
            "clean": p["description"], "shorthand": p["short"],
            "typo": typo(p["description"]), "ambiguous": p["vague"]}[kind]
    sku = None if kind == "ambiguous" else p["sku"]
    return text, qty, "each", dict(kind=kind, sku=sku, quantity_each=qty)


def write_line(style, text, qty, unit):
    box = ("box" if qty == 1 else "boxes") if unit == "box" else ""
    if style == "leading":
        return f"{qty} {box} of {text}" if box else f"{qty} x {text}"
    if style == "trailing":
        return f"- {text} - {qty} {box}".rstrip()
    if style == "words":
        return f"{qty} {box} of {text}" if box else f"{WORDS.get(qty, qty)} {text}"
    return f"{text}   {qty} {box or 'each'}"


def make_order(n, products):
    customer, po = rng.choice(CUSTOMERS), str(45000 + n * 7)
    used, truth, written = set(), [], []
    is_pdf = n % 5 in (0, 3)
    style = "table" if is_pdf else rng.choice(["leading", "trailing", "words", "prose"])
    for _ in range(rng.randint(2, 6)):
        text, qty, unit, t = make_line(products, used)
        raw = write_line("words" if style == "prose" else style, text, qty, unit)
        written.append(raw)
        truth.append(dict(raw_text=raw, **t))

    note = ""
    fixable = [t for t in truth if t["kind"] in ("sku", "clean", "shorthand")]
    if not is_pdf and fixable and rng.random() < .3:
        t = rng.choice(fixable)
        item = next(p for p in products if p["sku"] == t["sku"])
        new = t["quantity_each"] + rng.choice([5, 15, 30])
        note = f"\n\nSorry, one change: make the {item['short']} {new} instead of {t['quantity_each']}."
        t.update(quantity_each=new, kind="correction")

    name = f"order_{n:03d}"
    if is_pdf:
        file = f"{name}.pdf"
        c = canvas.Canvas(str(DATA / "orders" / file), pagesize=A4, invariant=1)
        head = ["PURCHASE ORDER", f"Customer: {customer}", f"PO Number: {po}", "Deliver to: Unit 4, Goods In", "", "Item   Qty"]
        for i, row in enumerate(head + written + ["", "Please confirm receipt and lead time."]):
            c.drawString(60, 780 - i * 20, row)
        c.save()
    else:
        file = f"{name}.eml"
        items = "; ".join(written) if style == "prose" else "\n".join(written)
        lead = "Can you send over " if style == "prose" else "Please can we order the following:\n\n"
        msg = EmailMessage()
        msg["From"] = f'"{customer}" <orders{n}@example.com>'
        msg["Subject"] = rng.choice([f"PO {po}", f"Order - PO {po}", f"Urgent: PO {po} for site"])
        msg.set_content(f"Hi,\n\n{lead}{items}{note}\n\nNeeded by the 14th if possible.\n\nThanks\nPurchasing, {customer}\n")
        (DATA / "orders" / file).write_bytes(msg.as_bytes())
    return dict(file=file, split="dev" if n <= N_DEV else "holdout", customer=customer, po_number=po,
                format="pdf" if is_pdf else f"email-{style}", lines=truth)


def main():
    (DATA / "orders").mkdir(parents=True, exist_ok=True)
    products = build_products()
    with open(DATA / "catalogue.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["sku", "description", "pack_size", "price_pence"])
        w.writerows([p["sku"], p["description"], p["pack"], p["price"]] for p in products)
    truth = [make_order(n, products) for n in range(1, N_ORDERS + 1)]
    (DATA / "truth.json").write_text(json.dumps(truth, indent=2) + "\n")
    print(f"{len(products)} products, {len(truth)} orders, {sum(len(t['lines']) for t in truth)} lines")


if __name__ == "__main__":
    main()
