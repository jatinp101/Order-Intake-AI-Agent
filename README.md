# Order-intake agent

Takes messy purchase orders (emails and PDFs), extracts the lines, matches them to a
product catalogue and creates sales orders in a mock ERP. Orders with any doubtful
line are held for a person.

**Status:** the regex baseline and the LLM extractor both run. Clear
orders go to the mock ERP, and a person deals with the rest from the command line.

```
email / PDF -> read text -> extract lines -> match to catalogue -> confident? -> ERP
                            (baseline | llm)                          \-> review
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
```

The LLM extractor needs `OPENAI_API_KEY` in `.env`. It uses `gpt-6-luna` unless `OPENAI_MODEL`
is set. Document text is sent to OpenAI.

## Results

| Extractor | Split | Lines handled correctly | Orders sent with no human | ...of which wrong |
|---|---|---|---|---|
| Regex baseline | dev | 98/149 (66%) | 23/40 | 7 |
| Regex baseline | holdout | 59/74 (80%) | 13/20 | 5 |
| LLM (`gpt-6-luna`) | dev | 147-149/149 (99-100%) | 23-24/40 | 0 |
| LLM (`gpt-6-luna`) | holdout | 69-73/74 (93-99%) | 13-14/20 | 0 |

LLM scores are the range over six runs on dev and three on holdout. The most that can go through
is 24 dev orders and 15 holdout orders: the rest contain a line that nobody could resolve without
asking the customer. Every holdout line the LLM version got wrong was held for review, not sent.

**Expect lower scores on real orders.** The shorthand table in `intake/wording.py` was written
with the test data's templates in view, so neither split tests unseen shorthand.

A line counts as correct if the product and quantity are right, or if it can't be
resolved and was sent to review. An automatic order counts as wrong if anything in it
is wrong or missing.

### Known failure: corrections further down the email

`order_046.eml` lists 50 elbows, then ends by changing that to 55. The baseline reads
line by line, misses the change and sends 50 to the ERP with full confidence.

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
  the same PO with different lines is refused with a 409.
- **Extracted lines are checked against the document.** A line or SKU that isn't written there,
  or a SKU that contradicts its description, goes to review.
- **The ERP checks every SKU itself**, so an invented product code can't get through.
