"""Transactional documents partitioned by shop and record type."""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path


class SQLiteTransaction:
    def __init__(self, conn):
        self.conn = conn

    def get(self, shop, kind, key):
        row = self.conn.execute(
            "SELECT payload FROM records WHERE shop=? AND kind=? AND id=?",
            (shop, kind, key),
        ).fetchone()
        return json.loads(row[0]) if row else None

    def overdue_totals(self, shop, today):
        count, balance = self.conn.execute(
            """SELECT count(*), coalesce(sum(json_extract(payload,'$.balance')),0)
               FROM records WHERE shop=? AND kind='invoices'
               AND json_extract(payload,'$.due') < ? AND json_extract(payload,'$.balance') > 0""",
            (shop,today)).fetchone()
        return {"count":count,"balance":balance}

    def put(self, shop, kind, key, value):
        self.conn.execute(
            "INSERT INTO records VALUES(?,?,?,?) ON CONFLICT(shop,kind,id) DO UPDATE SET payload=excluded.payload",
            (shop, kind, key, json.dumps(value, ensure_ascii=False)),
        )

    def items(self, shop, kind, fields=(), customer=None):
        # Projection paths are bound parameters, including field names.
        parts = ", ".join("?, json_extract(payload, ?)" for _ in fields)
        value = f"json_object({parts})" if fields else "payload"
        args = [v for field in fields for v in (field, "$." + field)] + [shop, kind]
        query = f"SELECT {value} FROM records WHERE shop=? AND kind=?"
        if customer is not None:
            query += " AND json_extract(payload,'$.customer')=?"
            args.append(customer)
        rows = self.conn.execute(query + " ORDER BY id", args)
        return [json.loads(row[0]) for row in rows]


class SQLiteStore:
    def __init__(self, path):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute(
                "CREATE TABLE IF NOT EXISTS records(shop TEXT,kind TEXT,id TEXT,payload TEXT,PRIMARY KEY(shop,kind,id))"
            )
            c.execute(
                "CREATE INDEX IF NOT EXISTS customer_records ON records(shop,kind,json_extract(payload,'$.customer'))"
            )

    def run(self, fn):
        with closing(sqlite3.connect(self.path, timeout=20)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            return fn(SQLiteTransaction(conn))

    def running(self):
        with closing(sqlite3.connect(self.path)) as c:
            return c.execute(
                "SELECT shop,id FROM records WHERE kind='flows' AND json_extract(payload,'$.status')='running'"
            ).fetchall()


class FirestoreTransaction:
    def __init__(self, db, txn):
        self.db, self.txn = db, txn

    def collection(self, shop, kind):
        return self.db.collection("shops").document(shop).collection(kind)

    def get(self, shop, kind, key):
        return (
            self.collection(shop, kind)
            .document(key)
            .get(transaction=self.txn)
            .to_dict()
        )

    def overdue_totals(self, shop, today):
        from google.cloud.firestore_v1.base_query import FieldFilter
        rows = self.collection(shop,"invoices").where(filter=FieldFilter("due","<",today)).select(["balance"])
        balances = [r.get("balance") for r in rows.stream(transaction=self.txn) if r.get("balance") > 0]
        return {"count":len(balances), "balance":sum(balances)}

    def put(self, shop, kind, key, value):
        self.txn.set(self.collection(shop, kind).document(key), value)

    def items(self, shop, kind, fields=(), customer=None):
        from google.cloud.firestore_v1.base_query import FieldFilter

        query = self.collection(shop, kind)
        if customer is not None:
            query = query.where(filter=FieldFilter("customer", "==", customer))
        if fields:
            query = query.select(fields)
        return [r.to_dict() for r in query.stream(transaction=self.txn)]


class FirestoreStore:
    def __init__(self):
        from google.cloud import firestore

        self.db = firestore.Client(project=os.environ.get("GOOGLE_CLOUD_PROJECT"))
        self.transactional = firestore.transactional

    def run(self, fn):
        def call(tx):
            return fn(FirestoreTransaction(self.db, tx))

        return self.transactional(call)(self.db.transaction())

    def running(self):
        from google.cloud.firestore_v1.base_query import FieldFilter

        docs = (
            self.db.collection_group("flows")
            .where(filter=FieldFilter("status", "==", "running"))
            .stream()
        )
        return [(d.reference.parent.parent.id, d.id) for d in docs]
