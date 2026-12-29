# Order-intake agent

Takes messy purchase orders (emails and PDFs), extracts the lines, matches them to a
product catalogue and creates sales orders in a mock ERP. Orders with any doubtful
line are held for a person.

**Status:** the pipeline runs with a regex baseline. The LLM extractor is not written yet.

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
python -m intake.pipeline data/orders/order_001.eml    # follow one order through
uvicorn intake.erp:app --reload                        # mock ERP, docs at /docs
```

## Results

| Extractor | Split | Lines handled correctly | Orders sent with no human | ...of which wrong |
|---|---|---|---|---|
| Regex baseline | dev | 50/149 (34%) | 3/40 | 1 |
| Regex baseline | holdout | 30/74 (41%) | 2/20 | 2 |
| LLM | dev | | | |
| LLM | holdout | | | |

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

- **One doubtful line holds the whole order.** A part-created order is harder to unpick.
- **Creating an order is safe to retry.** The same PO sent twice returns the same order;
  the same PO with different lines is refused with a 409.
- **The ERP checks every SKU itself**, so an invented product code can't get through.
