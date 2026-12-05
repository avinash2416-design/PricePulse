"""SQLite access and history analysis for PricePulse."""
import json
import sqlite3
from datetime import datetime

from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS products(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    category TEXT DEFAULT '',
    target_price REAL
);
CREATE TABLE IF NOT EXISTS prices(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    store TEXT NOT NULL,
    price REAL NOT NULL CHECK(price >= 0),
    recorded_on TEXT NOT NULL,
    url TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_prices ON prices(product_id, store, recorded_on);
"""

# Columns added when upgrading the original manual-entry version.
NEW_COLUMNS = {
    "source": "TEXT DEFAULT 'manual'",   # 'api' (fetched) or 'manual' (typed in)
    "original_price": "REAL",
    "effective_price": "REAL",
    "offer_info": "TEXT",                # JSON list of offers seen at fetch time
    "listing_title": "TEXT",
    "fetched_at": "TEXT",                # ISO date and time of the fetch
}
DEDUPE_SECONDS = 600  # an unchanged price re-fetched within 10 minutes is not stored again


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DB_PATH"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_exc=None):
    conn = g.pop("db", None)
    if conn:
        conn.close()


def init_db(path):
    """Create tables and upgrade an older database in place (existing rows are kept)."""
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    have = {r[1] for r in conn.execute("PRAGMA table_info(prices)")}
    for col, ddl in NEW_COLUMNS.items():
        if col not in have:
            conn.execute(f"ALTER TABLE prices ADD COLUMN {col} {ddl}")
    conn.commit()
    conn.close()


def find_or_create_product(name):
    db = get_db()
    row = db.execute("SELECT id FROM products WHERE LOWER(name)=LOWER(?)", (name,)).fetchone()
    if row:
        return row["id"]
    cur = db.execute("INSERT INTO products(name) VALUES(?)", (name,))
    db.commit()
    return cur.lastrowid


def save_listing(pid, store, view, fetched_at):
    """Store one successfully fetched price. Returns False if it duplicated a very recent record."""
    db = get_db()
    last = db.execute(
        "SELECT price, fetched_at FROM prices WHERE product_id=? AND LOWER(store)=LOWER(?) "
        "AND source='api' ORDER BY id DESC LIMIT 1", (pid, store)).fetchone()
    if last and last["price"] == view["price"] and last["fetched_at"]:
        age = (datetime.fromisoformat(fetched_at) - datetime.fromisoformat(last["fetched_at"])).total_seconds()
        if age < DEDUPE_SECONDS:
            return False
    offers = view["general_offers"] + view["conditional_offers"]
    db.execute(
        "INSERT INTO prices(product_id, store, price, recorded_on, url, source, original_price, "
        "effective_price, offer_info, listing_title, fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (pid, store, view["price"], fetched_at[:10], view.get("link") or "", "api",
         view.get("original_price"), view["effective_price"], json.dumps(offers),
         view.get("title") or "", fetched_at))
    db.commit()
    return True


def history(pid):
    """Series per store plus lowest / highest / average / recent changes (real records only)."""
    rows = get_db().execute(
        "SELECT store, price, source, recorded_on, fetched_at, id FROM prices WHERE product_id=? "
        "ORDER BY COALESCE(fetched_at, recorded_on || 'T00:00:00'), id", (pid,)).fetchall()
    series, stats = {}, {"count": len(rows), "low": None, "high": None, "avg": None}
    for r in rows:
        when = r["fetched_at"] or r["recorded_on"] + "T00:00:00"
        series.setdefault(r["store"], []).append({"x": when, "y": r["price"], "source": r["source"]})
        if stats["low"] is None or r["price"] < stats["low"]["price"]:
            stats["low"] = {"price": r["price"], "store": r["store"], "when": when}
        if stats["high"] is None or r["price"] > stats["high"]["price"]:
            stats["high"] = {"price": r["price"], "store": r["store"], "when": when}
    if rows:
        stats["avg"] = round(sum(r["price"] for r in rows) / len(rows), 2)
    changes = []
    for store, pts in series.items():
        if len(pts) > 1:
            a, b = pts[-2]["y"], pts[-1]["y"]
            changes.append({"store": store, "from": a, "to": b, "change": round(b - a, 2),
                            "percent": round((b - a) / a * 100, 1) if a else None, "when": pts[-1]["x"]})
    changes.sort(key=lambda c: c["when"], reverse=True)
    return {"series": series, "stats": stats, "changes": changes}
