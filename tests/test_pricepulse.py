"""Tests use mocked SerpApi responses (shaped like SerpApi's documented JSON). No real network calls."""
import os
import sqlite3
import sys

import pytest
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as app_module  # noqa: E402
import db  # noqa: E402
import offers  # noqa: E402
import shopping  # noqa: E402

SEARCH = {"shopping_results": [
    {"position": 1, "title": "Apple iPhone 17 Pro 256GB", "extracted_price": 134900, "source": "Amazon.in",
     "immersive_product_page_token": "TOK_PRO"},
    {"position": 2, "title": "Apple iPhone 17 Silicone Case", "extracted_price": 2500, "source": "Shop",
     "immersive_product_page_token": "TOK_CASE"},
    {"position": 3, "title": "Apple iPhone 17 (256 GB) - Black", "extracted_price": 79900, "source": "Amazon.in",
     "thumbnail": "https://img.example/p.png", "product_link": "https://www.google.com/shopping/product/3",
     "immersive_product_page_token": "TOK_17"}]}
STORES = {"product_results": {"stores": [
    {"name": "Amazon.in", "title": "Apple iPhone 17 256GB", "link": "https://amazon.example/iphone17",
     "extracted_price": 79900, "extracted_original_price": 82900, "discount": "3% off",
     "details_and_offers": ["In stock online", "Free delivery", "10% instant discount with HDFC Bank cards"]},
    {"name": "Flipkart", "title": "Apple iPhone 17 256GB", "link": "https://flipkart.example/iphone17",
     "extracted_price": 80500,
     "details_and_offers": ["₹2,000 off with Axis Bank credit cards on orders above ₹50,000", "Free delivery"]},
    {"name": "Croma", "title": "Apple iPhone 17 256GB", "link": "https://croma.example/iphone17",
     "extracted_price": 81990, "coupon": "SAVE500"}]}}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("SERPAPI_KEY", "TESTKEY123")
    app_module.app.config.update(DB_PATH=str(tmp_path / "t.db"), TESTING=True)
    db.init_db(app_module.app.config["DB_PATH"])
    shopping._CACHE.clear()
    calls = []

    def fake_get(params):
        calls.append(params)
        if params["engine"] == "google_shopping":
            return SEARCH
        assert params["page_token"] == "TOK_17"   # the case and the Pro model must not be chosen
        return STORES
    monkeypatch.setattr(shopping, "_get", fake_get)
    c = app_module.app.test_client()
    c.calls = calls
    return c


def compare(c, product="iPhone 17", stores=("Amazon", "Flipkart", "Croma", "Reliance Digital")):
    return c.post("/api/compare", json={"product": product, "stores": list(stores)})


def test_best_price_savings_and_not_found(client):
    d = compare(client).get_json()
    by = {s["store"]: s for s in d["stores"]}
    assert d["matched"]["title"].startswith("Apple iPhone 17 (256")
    assert by["Amazon"]["is_best"] and by["Amazon"]["effective_price"] == 79900
    assert d["summary"]["difference"] == 81990 - 79900 and d["summary"]["highest"]["store"] == "Croma"
    assert by["Reliance Digital"]["status"] == "not_found" and "not compared" in by["Reliance Digital"]["message"]
    assert all(by[s]["link"].startswith("https://") for s in ("Amazon", "Flipkart", "Croma"))


def test_offers_are_split_into_general_and_conditional(client):
    by = {s["store"]: s for s in compare(client).get_json()["stores"]}
    amazon, flip, croma = by["Amazon"], by["Flipkart"], by["Croma"]
    assert amazon["original_price"] == 82900 and amazon["general_offers"][0]["amount"] == 3000
    assert amazon["conditional_offers"][0]["type"] == "bank" and amazon["price_with_offer"] is None  # % not counted
    assert flip["price_with_offer"] == 78500 and flip["effective_price"] == 80500  # listed price unchanged
    assert croma["conditional_offers"][0]["text"] == "Coupon code SAVE500" and croma["price_with_offer"] is None
    s = compare(client).get_json()["summary"]
    assert s["best_store"] == "Amazon" and s["best_with_offer"]["store"] == "Flipkart"


def test_history_saved_and_not_duplicated(client):
    d = compare(client).get_json()
    assert d["saved"] == 3
    assert compare(client).get_json()["cached"] is True                     # served from cache, nothing new saved
    shopping._CACHE.clear()
    assert compare(client).get_json()["saved"] == 0                         # same price within 10 minutes
    h = client.get(f"/api/history/{d['product_id']}").get_json()
    assert h["stats"]["low"]["price"] == 79900 and h["stats"]["high"]["price"] == 81990
    assert h["stats"]["count"] == 3 and set(h["series"]) == {"Amazon", "Flipkart", "Croma"}
    assert client.get(f"/product/{d['product_id']}").status_code == 200 and client.get("/").status_code == 200


def test_requested_storage_variant_is_excluded(client, monkeypatch):
    mixed = {"product_results": {"stores": [
        {"name": "Amazon.in", "title": "Apple iPhone 17 256GB", "extracted_price": 79900, "link": "https://a.example"},
        {"name": "Croma", "title": "Apple iPhone 17 512GB", "extracted_price": 99900, "link": "https://c.example"}]}}
    monkeypatch.setattr(shopping, "_get", lambda p: SEARCH if p["engine"] == "google_shopping" else mixed)
    d = compare(client, "iPhone 17 256GB", ("Amazon", "Croma")).get_json()
    by = {s["store"]: s for s in d["stores"]}
    assert by["Croma"]["status"] == "variant_mismatch" and d["summary"]["compared"] == 1


def test_mixed_variants_warn_when_storage_not_requested(client, monkeypatch):
    mixed = {"product_results": {"stores": [
        {"name": "Amazon.in", "title": "Apple iPhone 17 256GB", "extracted_price": 79900},
        {"name": "Croma", "title": "Apple iPhone 17 512GB", "extracted_price": 99900}]}}
    monkeypatch.setattr(shopping, "_get", lambda p: SEARCH if p["engine"] == "google_shopping" else mixed)
    d = compare(client, "iPhone 17", ("Amazon", "Croma")).get_json()
    assert any("differ in storage" in n for n in d["notes"])


def test_no_matching_product_saves_nothing(client, monkeypatch):
    monkeypatch.setattr(shopping, "_get", lambda p: {"shopping_results": []})
    d = compare(client, "Nonexistent Gadget 9000").get_json()
    assert d["matched"] is None and d["product_id"] is None and d["summary"] is None
    assert all(s["status"] == "not_found" for s in d["stores"])


def test_missing_price_is_reported_not_invented(client, monkeypatch):
    nop = {"product_results": {"stores": [{"name": "Croma", "title": "Apple iPhone 17", "link": "https://c.example"}]}}
    monkeypatch.setattr(shopping, "_get", lambda p: SEARCH if p["engine"] == "google_shopping" else nop)
    d = compare(client, "iPhone 17", ("Croma",)).get_json()
    assert d["stores"][0]["status"] == "no_price" and d["summary"] is None


def test_missing_api_key(client, monkeypatch):
    monkeypatch.undo()
    monkeypatch.delenv("SERPAPI_KEY", raising=False)
    shopping._CACHE.clear()
    r = compare(client)
    assert r.status_code == 503 and r.get_json()["code"] == "not_configured"


def test_service_failure_and_key_never_leaks(client, monkeypatch):
    monkeypatch.undo()
    monkeypatch.setenv("SERPAPI_KEY", "SECRETKEY999")
    shopping._CACHE.clear()

    def boom(*a, **k):
        raise requests.ConnectionError("failed for https://serpapi.com/search.json?api_key=SECRETKEY999")
    monkeypatch.setattr(requests, "get", boom)
    r = compare(client)
    assert r.status_code == 502 and "SECRETKEY999" not in r.get_data(as_text=True)


def test_input_validation(client):
    assert client.post("/api/compare", json={"product": "", "stores": ["Amazon"]}).status_code == 400
    assert client.post("/api/compare", json={"product": "iPhone 17", "stores": []}).status_code == 400
    assert client.post("/api/compare", data="nope").status_code == 400


def test_offer_parsing_rules():
    assert offers.parse_offer("Up to ₹5,000 off with HDFC Bank", 50000)["amount"] is None
    o = offers.parse_offer("₹1,500 off on orders above ₹60,000", 50000)
    assert o["amount"] is None and o["applicable"] is False
    assert offers.parse_offer("Flat ₹1,500 cashback with UPI", 50000)["amount"] == 1500
    assert offers.parse_offer("No cost EMI available", 50000)["type"] == "emi"


def test_upgrade_keeps_existing_manual_records(tmp_path):
    path = str(tmp_path / "old.db")
    conn = sqlite3.connect(path)
    conn.executescript("""CREATE TABLE products(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,
        category TEXT DEFAULT '', target_price REAL);
        CREATE TABLE prices(id INTEGER PRIMARY KEY AUTOINCREMENT, product_id INTEGER NOT NULL, store TEXT NOT NULL,
        price REAL NOT NULL, recorded_on TEXT NOT NULL, url TEXT DEFAULT '');
        INSERT INTO products(name) VALUES('Old product'); INSERT INTO prices(product_id,store,price,recorded_on)
        VALUES(1,'Amazon',100,'2026-01-01');""")
    conn.commit(); conn.close()
    db.init_db(path)
    conn = sqlite3.connect(path)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(prices)")}
    assert {"source", "effective_price", "offer_info", "fetched_at"} <= cols
    assert conn.execute("SELECT price FROM prices").fetchone()[0] == 100
