"""Mock ERP. Run with: uvicorn intake.erp:app --reload  (docs at /docs)"""
import os
import sqlite3

from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel, Field

from .catalogue import Catalogue


class OrderLine(BaseModel):
    sku: str
    quantity: int = Field(gt=0)


class SalesOrder(BaseModel):
    customer: str = Field(min_length=1)
    po_number: str = Field(min_length=1)
    lines: list[OrderLine] = Field(min_length=1)


def create_app(db_path: str) -> FastAPI:
    app = FastAPI(title="Mock ERP")
    catalogue = Catalogue()

    def connect() -> sqlite3.Connection:
        db = sqlite3.connect(db_path)
        db.execute("""CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY, customer TEXT, po_number TEXT, body TEXT,
            UNIQUE (customer, po_number))""")
        return db

    @app.post("/sales-orders", status_code=201)
    def create(order: SalesOrder, response: Response):
        unknown = [l.sku for l in order.lines if not catalogue.get(l.sku)]
        if unknown:
            raise HTTPException(422, f"Unknown SKUs: {unknown}")
        body = order.model_dump_json()
        db = connect()
        try:
            with db:
                cur = db.execute(
                    "INSERT INTO orders (customer, po_number, body) VALUES (?, ?, ?)",
                    (order.customer, order.po_number, body))
            return {"id": cur.lastrowid, "duplicate": False}
        except sqlite3.IntegrityError:
            order_id, existing = db.execute(
                "SELECT id, body FROM orders WHERE customer = ? AND po_number = ?",
                (order.customer, order.po_number)).fetchone()
            if existing != body:  # same PO, different contents: a person must decide
                raise HTTPException(409, f"PO already exists as order {order_id} with different lines")
            response.status_code = 200  # safe retry
            return {"id": order_id, "duplicate": True}
        finally:
            db.close()

    @app.get("/sales-orders/{order_id}")
    def read(order_id: int):
        db = connect()
        try:
            row = db.execute("SELECT body FROM orders WHERE id = ?", (order_id,)).fetchone()
        finally:
            db.close()
        if not row:
            raise HTTPException(404, "Order not found")
        return SalesOrder.model_validate_json(row[0])

    return app


app = create_app(os.environ.get("ERP_DB", "erp.db"))
