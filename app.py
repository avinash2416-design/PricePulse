"""PricePulse - Smart Multi-Store Price Comparison System (Flask + SQLite)."""
import csv
import io
import os
from datetime import date

from dotenv import load_dotenv

load_dotenv()
API_KEY = os.getenv("SERPAPI_KEY")
print("API Key loaded:", bool(API_KEY))

from flask import (Flask, Response, abort, flash, jsonify, redirect, render_template,
                   request, url_for)

import db
import offers
import shopping

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY") or os.urandom(16).hex()
app.config["DB_PATH"] = os.getenv("DATABASE_PATH", "pricepulse.db")
app.teardown_appcontext(db.close_db)

MAX_STORES = 8


def valid_date(s):
    try:
        date.fromisoformat(s)
        return True
    except (ValueError, TypeError):
        return False


# ---------- pages ----------
@app.route("/")
def index():
    tracked = db.get_db().execute(
        "SELECT p.id, p.name, COUNT(r.id) AS records, MAX(COALESCE(r.fetched_at, r.recorded_on)) AS last_seen "
        "FROM products p JOIN prices r ON r.product_id = p.id GROUP BY p.id ORDER BY last_seen DESC LIMIT 12"
    ).fetchall()
    return render_template("index.html", tracked=tracked, prefill=request.args.get("product", "")[:100])


@app.route("/product/<int:pid>")
def product(pid):
    p = db.get_db().execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
    if not p:
        abort(404)
    records = db.get_db().execute(
        "SELECT * FROM prices WHERE product_id=? ORDER BY COALESCE(fetched_at, recorded_on) DESC, id DESC LIMIT 200",
        (pid,)).fetchall()
    return render_template("product.html", p=p, records=records, today=date.today().isoformat())


# ---------- compare API ----------
@app.post("/api/compare")
def api_compare():
    data = request.get_json(silent=True) or {}
    product_name = " ".join(str(data.get("product") or "").split())[:100]
    stores, seen = [], set()
    for s in data.get("stores") or []:
        s = " ".join(str(s).split())[:40]
        if s and s.lower() not in seen:
            seen.add(s.lower())
            stores.append(s)
    if len(product_name) < 2:
        return jsonify(error="Enter a product name, for example “iPhone 17”."), 400
    if not stores:
        return jsonify(error="Add at least one store, for example Amazon."), 400
    if len(stores) > MAX_STORES:
        return jsonify(error=f"Please compare at most {MAX_STORES} stores at a time."), 400

    try:
        raw = shopping.fetch_listings(product_name, stores)
    except shopping.NotConfigured as exc:
        return jsonify(error=str(exc), code="not_configured"), 503
    except shopping.ShoppingError as exc:
        return jsonify(error=str(exc)), 502

    notes, views = [], []
    if not raw["matched"]:
        notes.append("No matching product was found. Try the full model name, for example “Apple iPhone 17 256GB”.")
    for requested in stores:
        base = {"store": requested, "status": "not_found", "message": ""}
        cands = [e for e in raw["entries"] if shopping.store_matches(requested, e["store"])]
        if not raw["matched"]:
            base["message"] = "Not compared: no matching product was found."
        elif not cands:
            base["message"] = (f"No {requested} listing was found for this product in the shopping data, "
                               "so it was not compared.")
        else:
            priced = [e for e in cands if e["price"] is not None]
            if not priced:
                base.update(status="no_price", message=f"{requested} lists this product but no price was available.")
            else:
                entry = min(priced, key=lambda e: e["price"])
                base.update(offers.build_view(entry), status="ok", listed_as=entry["store"])
        views.append(base)

    ok = [v for v in views if v["status"] == "ok"]
    notes += shopping.flag_variants(product_name, ok)
    for v in ok:
        if v["variant_mismatch"]:
            v.update(status="variant_mismatch", message=f"Different storage variant ({v['capacity_gb']} GB) "
                     "from the one you searched for, so it was not compared.")
    summary = offers.summarize(views)
    if summary and summary["compared"] == 1:
        notes.append("Only one store had a comparable price, so there is nothing to compare it with yet.")

    pid, saved = None, 0
    if summary:
        pid = db.find_or_create_product(product_name)
        if not raw["cached"]:
            for v in views:
                if v["status"] == "ok" and db.save_listing(pid, v["store"], v, raw["fetched_at"]):
                    saved += 1
    return jsonify(product=product_name, product_id=pid, matched=raw["matched"], stores=views,
                   summary=summary, notes=notes, fetched_at=raw["fetched_at"], cached=raw["cached"], saved=saved)


@app.route("/api/history/<int:pid>")
def api_history(pid):
    return jsonify(db.history(pid))


# ---------- manual entry, import and export (kept from the original version) ----------
@app.post("/product/<int:pid>/price")
def add_price(pid):
    store = request.form.get("store", "").strip()
    price = request.form.get("price", type=float)
    when = request.form.get("recorded_on", "")
    if not store or price is None or price < 0 or not valid_date(when):
        flash("Enter a store, a valid price and a date.", "error")
    else:
        d = db.get_db()
        d.execute("INSERT INTO prices(product_id, store, price, recorded_on, source, effective_price) "
                  "VALUES(?,?,?,?,'manual',?)", (pid, store, price, when, price))
        d.commit()
        flash("Price saved.", "ok")
    return redirect(url_for("product", pid=pid))


@app.post("/price/<int:rid>/delete")
def delete_price(rid):
    row = db.get_db().execute("SELECT product_id FROM prices WHERE id=?", (rid,)).fetchone()
    if not row:
        abort(404)
    db.get_db().execute("DELETE FROM prices WHERE id=?", (rid,))
    db.get_db().commit()
    return redirect(url_for("product", pid=row["product_id"]))


@app.post("/product/<int:pid>/delete")
def delete_product(pid):
    db.get_db().execute("DELETE FROM products WHERE id=?", (pid,))
    db.get_db().commit()
    flash("Product removed.", "ok")
    return redirect(url_for("index"))


@app.post("/import")
def import_csv():
    """CSV columns: product,store,price,date (YYYY-MM-DD). Rows are stored as manual records."""
    f = request.files.get("file")
    if not f:
        flash("Choose a CSV file.", "error")
        return redirect(url_for("index"))
    d, added, skipped = db.get_db(), 0, 0
    for row in csv.DictReader(io.StringIO(f.read().decode("utf-8-sig"))):
        try:
            name, store = row["product"].strip(), row["store"].strip()
            price, when = float(row["price"]), row["date"].strip()
            if not name or not store or price < 0 or not valid_date(when):
                raise ValueError
        except (KeyError, ValueError, AttributeError):
            skipped += 1
            continue
        pid = db.find_or_create_product(name)
        d.execute("INSERT INTO prices(product_id, store, price, recorded_on, source, effective_price) "
                  "VALUES(?,?,?,?,'manual',?)", (pid, store, price, when, price))
        added += 1
    d.commit()
    flash(f"Imported {added} records, skipped {skipped}.", "ok" if added else "error")
    return redirect(url_for("index"))


@app.route("/export.csv")
def export_csv():
    rows = db.get_db().execute(
        "SELECT p.name, r.store, r.price, COALESCE(r.fetched_at, r.recorded_on), r.source FROM prices r "
        "JOIN products p ON p.id = r.product_id ORDER BY p.name, COALESCE(r.fetched_at, r.recorded_on)").fetchall()
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["product", "store", "price", "date", "source"])
    w.writerows([tuple(r) for r in rows])
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=pricepulse.csv"})


@app.template_filter("inr")
def inr(v):
    return "–" if v is None else "₹{:,.2f}".format(v).replace(".00", "")


@app.template_filter("offer_text")
def offer_text(raw):
    import json
    try:
        items = json.loads(raw or "[]")
    except ValueError:
        return "–"
    return "; ".join(o.get("text", "") for o in items[:3]) or "–"


@app.template_filter("when")
def when(v):
    return (v or "").replace("T", " ")[:16]


db.init_db(app.config["DB_PATH"])

if __name__ == "__main__":
    app.run(debug=True)
