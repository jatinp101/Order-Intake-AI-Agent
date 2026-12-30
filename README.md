# Order-intake agent

Takes messy purchase orders (emails and PDFs), extracts the lines, matches them to a
product catalogue and creates sales orders in ERPNext or a mock ERP. Orders with any
doubtful line are held for a person.

**Status:** works end to end on the test data, including against a real ERPNext. Not ready for
real customer orders: see [Not done yet](#not-done-yet).

```
email / PDF -> read text -> extract lines -> match to catalogue -> only one fits? -> ERP (mock | ERPNext)
                            (baseline | llm)                          \-> review -> approve or reject
```

## Run it

```
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pytest
python -m evals.run                                    # score the baseline
python -m evals.run --extractor llm                    # score the LLM (calls OpenAI)
python -m intake.pipeline data/orders/order_001.eml    # follow one order through
uvicorn intake.erp:app --reload                        # mock ERP, docs at /docs
```

With the ERP running, in a second terminal:

```
python -m intake.run data/orders                       # process a folder and send clear orders
python -m intake.review list                           # orders waiting for a person
python -m intake.review show 2                         # why it was held, and the closest products
python -m intake.review set 2 2 NUT-M12-ZP 12          # order 2, line 2: SKU and single items
python -m intake.review approve 2                      # or: reject 2 "reason"
python -m intake.review approve 2 --checked            # if part of the document couldn't be read
```

The LLM extractor needs `OPENAI_API_KEY` in `.env`. It uses `gpt-6-luna` unless `OPENAI_MODEL`
is set. Document text is sent to OpenAI.

### Use ERPNext instead of the mock

[ERPNext](https://github.com/frappe/erpnext) is a free, open-source ERP. With Docker running:

```
docker compose -p erpnext -f erpnext/compose.yml up -d   # first time: a large download
python scripts/setup_erpnext.py                          # test company, products, customers, agent keys
python -m intake.run data/orders
```

Then sign in at http://localhost:8080 (`Administrator` / `admin`) and open Sales Orders. The setup
script puts `ERP=erpnext` in `.env`; change it to `ERP=mock` to go back. To stop ERPNext and keep
its data: `docker compose -p erpnext -f erpnext/compose.yml stop`.

This install is for testing only. It can be reached from this PC only, because its passwords are public.

- Orders are created as **drafts** with ERPNext's own prices. A person submits them.
- The customer must match exactly one ERPNext customer. "Ltd", case and punctuation don't matter.
- ERPNext allows a repeated PO number, so the agent looks for the PO before creating an order.
- If no clear delivery date is given, the draft gets one 14 days ahead and a note asking to check it.

## Results

| Extractor | Split | Lines handled correctly | Orders sent with no human | ...of which wrong |
|---|---|---|---|---|
| Regex baseline | dev | 98/149 (66%) | 23/40 | 7 |
| Regex baseline | holdout | 59/74 (80%) | 13/20 | 5 |
| LLM (`gpt-6-luna`) | dev | 147-149/149 (99-100%) | 23-24/40 | 0 |
| LLM (`gpt-6-luna`) | holdout | 69-73/74 (93-99%) | 13-14/20 | 0 |

LLM scores are the range over three runs on dev and three on holdout. The most that can go through
is 24 dev orders and 15 holdout orders: the rest contain a line that nobody could resolve without
asking the customer. Every holdout line the LLM version got wrong was held for review, not sent.
The holdout runs are from before delivery dates, attachments and the last matcher fix were added.

On a real ERPNext, two runs over the dev orders created 23 drafts in all. Every product, quantity
and price was right, and the second run created no duplicates.

**Expect lower scores on real orders.** The shorthand table in `intake/wording.py` was written
with the test data's templates in view, so neither split tests unseen shorthand.

A line counts as correct if the product and quantity are right, or if it can't be
resolved and was sent to review. An automatic order counts as wrong if anything in it
is wrong or missing.

### Known failure: corrections further down the email

`order_046.eml` lists 50 elbows, then ends by changing that to 55. The baseline reads
line by line, misses the change and sends 50 to the ERP with full confidence. The LLM extractor
reads the correction. Don't use the baseline for real orders.

## Test data

`scripts/generate_data.py` builds 74 products, 60 orders (36 emails, 24 PDFs) and the
answer key in `data/truth.json`. Line types: SKU, clean description, trade shorthand,
typos, box quantities, late corrections, ambiguous items and items not in the catalogue.

- **Synthetic data flatters the scores.** The orders come from templates and are tidier
  than real ones. PDFs contain real text, not scans.
- **Holdout discipline.** Tune on `dev` only. Run `holdout` for numbers to publish.

## Design choices

- **A product must be the only one that fits.** It needs every size and word the customer wrote.
  If several products fit, or none, a person decides. Similar is never good enough: M16 is not M12.
- **One doubtful line holds the whole order.** A part-created order is harder to unpick.
- **Every document is remembered** in `intake.db`, with who decided what. Running a folder again
  skips finished documents and retries anything an ERP or OpenAI outage interrupted.
- **A reviewer can't wave through a guess.** Each held line needs an explicit SKU and quantity.
- **Creating an order is safe to retry.** The same PO sent twice returns the same order;
  the same PO with different lines is refused and goes to review.
- **Nothing goes through half-read.** PDF, text and attached-email attachments are read with the
  email. Any other type, a locked or damaged file, or a scanned page holds the order, and a
  person must confirm they checked it. Only small inline pictures (logos), contact cards and
  signature files are ignored.
- **A product listed twice is held**, since an email and its attachment may repeat each other.
- **Extracted lines are checked against the document.** A line or SKU that isn't written there,
  or a SKU that contradicts its description, goes to review.
- **The ERP checks every SKU itself**, so an invented product code can't get through.

## Not done yet

- **It hasn't been tried on real orders.** Do that with a person checking every draft first.
- Scans, photos, Excel and Word files can't be read. They go to review.
- An email with several purchase orders goes to review; it isn't split up.
- Orders come from a folder, not an inbox, and review is command line only.
- Dependency versions aren't pinned, and tests don't run automatically on a push.
