"""Fill a new local ERPNext with the test company, products and customers. Safe to run again.

    docker compose -p erpnext -f erpnext/compose.yml up -d      # first time: allow several minutes
    python scripts/setup_erpnext.py

Creates a limited user for the intake agent and saves its keys in .env. Only for the test
install in erpnext/compose.yml: it signs in with that file's "admin" password.
"""
import json
import re
import sys
from datetime import date
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from intake.catalogue import DATA, Catalogue  # noqa: E402

URL = "http://127.0.0.1:8080"  # fixed on purpose: never point this at a real ERP
AGENT = "intake-agent@example.com"
COMPANY = "Test Trade Supplies"


def main():
    http = httpx.Client(base_url=URL, timeout=300)

    def call(method, path, **kwargs):
        r = http.request(method, path, **kwargs)
        if r.is_error:
            raise SystemExit(f"{method} {path} failed ({r.status_code}): {r.text[-1500:]}")
        return r.json()

    def exists(doctype, name):
        r = http.get(f"/api/resource/{doctype}/{name}")
        if r.status_code not in (200, 404):
            raise SystemExit(f"Looking up {doctype} {name} failed ({r.status_code})")
        return r.status_code == 200

    def ensure(doctype, name, **fields):
        if not exists(doctype, name):
            call("POST", f"/api/resource/{doctype}", json=fields)

    call("POST", "/api/method/login", json={"usr": "Administrator", "pwd": "admin"})

    if not call("GET", "/api/resource/Company")["data"]:
        print("Creating the company (takes a few minutes)...")
        year = date.today().year
        call("POST", "/api/method/frappe.desk.page.setup_wizard.setup_wizard.setup_complete", json={"args": json.dumps({
            "language": "English", "country": "United Kingdom", "timezone": "Europe/London", "currency": "GBP",
            "company_name": COMPANY, "company_abbr": "TTS", "chart_of_accounts": "Standard",
            "fy_start_date": f"{year}-01-01", "fy_end_date": f"{year}-12-31", "setup_demo": 0})})
    if not exists("Company", COMPANY):
        raise SystemExit(f"This ERPNext has no company called {COMPANY!r}, so it isn't the test install. Stopping.")

    products = Catalogue().products.values()
    for i, p in enumerate(products, 1):
        ensure("Item", p.sku, item_code=p.sku, item_name=p.description, description=p.description,
               item_group="Products", stock_uom="Nos", is_stock_item=1)
        price = {"item_code": p.sku, "price_list": "Standard Selling"}
        filters = json.dumps([[k, "=", v] for k, v in price.items()])
        if not call("GET", "/api/resource/Item Price", params={"filters": filters})["data"]:
            call("POST", "/api/resource/Item Price", json={**price, "price_list_rate": p.price_pence / 100})
        print(f"\rProducts: {i}/{len(products)}", end="", flush=True)
    names = sorted({c["customer"] for c in json.loads((DATA / "truth.json").read_text())})
    for name in names:
        ensure("Customer", name, customer_name=name, customer_type="Company",
               customer_group="Commercial", territory="United Kingdom")
    print(f"\nCustomers: {len(names)}")

    # Sales User can read products and customers and create sales orders. It can't change settings.
    ensure("User", AGENT, email=AGENT, first_name="Intake agent", send_welcome_email=0,
           user_type="System User", roles=[{"role": "Sales User"}])
    env = ROOT / ".env"
    text = env.read_text(encoding="utf-8") if env.exists() else ""
    if not re.search(r"^ERPNEXT_SECRET=.+", text, re.M):
        secret = call("POST", "/api/method/frappe.core.doctype.user.user.generate_keys",
                      json={"user": AGENT})["message"]["api_secret"]
        key = call("GET", f"/api/resource/User/{AGENT}")["data"]["api_key"]
        with env.open("a", encoding="utf-8") as f:
            f.write(("" if text.endswith("\n") or not text else "\n")
                    + f"\n# Which ERP to use: mock or erpnext\nERP=erpnext\nERPNEXT_KEY={key}\nERPNEXT_SECRET={secret}\n")
        print("Saved the agent's keys in .env")
    print(f"Ready: {URL} (Administrator / admin)")


if __name__ == "__main__":
    main()
