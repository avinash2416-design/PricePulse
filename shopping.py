"""Fetches real store listings through SerpApi (Google Shopping + Google Immersive Product).

Why this source: Amazon, Flipkart, Croma and Reliance Digital do not offer open public product-price
APIs (Amazon and Flipkart only give access to approved affiliates). Google Shopping aggregates their
listings, and SerpApi returns them as JSON. Only data returned by this service is ever shown.
"""
import os
import re
import time
from datetime import datetime

import requests

SERP_URL = "https://serpapi.com/search.json"
_CACHE = {}


class ShoppingError(Exception):
    """An error whose message is safe to show to the user."""


class NotConfigured(ShoppingError):
    pass


def _get(params):
    """One SerpApi request. Never puts the API key or request URL into an error message."""
    key = os.getenv("SERPAPI_KEY", "").strip()
    if not key:
        raise NotConfigured("No SerpApi key is configured. Add SERPAPI_KEY to your .env file and restart the app.")
    try:
        resp = requests.get(SERP_URL, params={**params, "api_key": key}, timeout=30)
    except requests.RequestException:
        raise ShoppingError("Could not reach the shopping data service. Check your internet connection and try again.")
    if resp.status_code in (401, 403):
        raise ShoppingError("The shopping data service rejected the API key. Check SERPAPI_KEY in your .env file.")
    if resp.status_code == 429:
        raise ShoppingError("The shopping data service request limit has been reached. Try again later or check your plan.")
    try:
        data = resp.json()
    except ValueError:
        raise ShoppingError("The shopping data service returned an unreadable response.")
    err = data.get("error") if isinstance(data, dict) else None
    if err:
        if "hasn't returned any results" in err or "no results" in err.lower():
            return {}
        raise ShoppingError("The shopping data service reported a problem: " + str(err)[:160])
    if resp.status_code >= 400:
        raise ShoppingError("The shopping data service is temporarily unavailable.")
    return data


# ---------- matching ----------
ACCESSORY = {"case", "cover", "charger", "protector", "guard", "tempered", "glass", "strap", "cable", "adapter",
             "skin", "stand", "holder", "pouch", "sleeve", "bag", "mount", "dock", "film", "flip", "bumper"}
USED = {"refurbished", "renewed", "used", "preowned", "pre-owned", "secondhand", "open-box"}
QUALIFIERS = {"pro", "max", "plus", "ultra", "mini", "fe", "air", "lite", "se", "edge", "fold", "neo"}


def tokens(text):
    text = re.sub(r"(\d+)\s*-?\s*(gb|tb)\b", r"\1\2", (text or "").lower())  # "256 GB" and "256GB" match
    return re.findall(r"[a-z0-9]+\+?", text)



def title_score(query, title):
    """Reject different models, accessories and used products."""
    q_tokens = set(tokens(query))
    t_tokens = set(tokens(title))

    if not q_tokens:
        return 0.0

    if (t_tokens & ACCESSORY) - q_tokens:
        return 0.0

    if (t_tokens & USED) - q_tokens:
        return 0.0

    if (t_tokens & QUALIFIERS) - q_tokens:
        return 0.0

    # Product model numbers must match
    model_tokens = {x for x in q_tokens if any(c.isdigit() for c in x)}

    if not model_tokens.issubset(t_tokens):
        return 0.0

    return len(q_tokens & t_tokens) / len(q_tokens)



def pick_product(query, results):
    best, best_key = None, None
    for pos, r in enumerate(results):
        s = title_score(query, r.get("title"))
        if s >= 0.8 and (best_key is None or (s, -pos) > best_key):
            best, best_key = r, (s, -pos)
    return best


def _norm(s):
    s = re.sub(r"[^a-z0-9]", "", (s or "").lower())
    return re.sub(r"(seller|official|india|store|com|in)$", "", s) or s


def store_matches(requested, listed):
    a, b = _norm(requested), _norm(listed)
    return len(a) >= 3 and len(b) >= 3 and (a in b or b in a)


def capacity_gb(text):
    """Largest storage-style figure in a title (e.g. '8GB RAM 256GB' -> 256). None when absent."""
    vals = [int(n) * (1024 if u == "tb" else 1) for n, u in re.findall(r"(\d+)\s?(gb|tb)", (text or "").lower())]
    return max(vals) if vals else None


def flag_variants(query, picked):
    """Mark listings whose storage differs from the requested one; return notes about mixed variants."""
    notes, want = [], capacity_gb(query)
    for v in picked:
        v["capacity_gb"] = capacity_gb(v.get("title"))
        v["variant_mismatch"] = bool(want and v["capacity_gb"] and v["capacity_gb"] != want)
    if not want:
        caps = sorted({v["capacity_gb"] for v in picked if v["capacity_gb"]})
        if len(caps) > 1:
            notes.append("Listings differ in storage (" + ", ".join(f"{c} GB" for c in caps) + "). Add the storage to "
                         "your search, for example “iPhone 17 256GB”, for a like-for-like comparison.")
    return notes


# ---------- normalising API entries ----------
def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _http(u):
    return u if isinstance(u, str) and u.startswith(("http://", "https://")) else None


def _entry_from_store(e):
    return {"store": e.get("name") or "", "title": e.get("title") or "", "link": _http(e.get("link")),
            "link_is_google": False, "price": _num(e.get("extracted_price")),
            "original_price": _num(e.get("extracted_original_price")), "discount_text": e.get("discount"),
            "coupon": e.get("coupon"), "details": [str(x) for x in e.get("details_and_offers") or []],
            "shipping": _num(e.get("shipping_extracted")) or 0.0, "rating": e.get("rating"),
            "reviews": e.get("reviews")}


def _entry_from_result(r):
    direct = _http(r.get("link"))
    details = [str(x) for x in r.get("extensions") or []]
    if r.get("delivery"):
        details.append(str(r["delivery"]))
    return {"store": r.get("source") or "", "title": r.get("title") or "",
            "link": direct or _http(r.get("product_link")), "link_is_google": not direct,
            "price": _num(r.get("extracted_price")), "original_price": _num(r.get("extracted_old_price")),
            "discount_text": r.get("tag"), "coupon": None, "details": details, "shipping": 0.0,
            "rating": r.get("rating"), "reviews": r.get("reviews")}


def fetch_listings(product, stores):
    """Return {'matched': {...} | None, 'entries': [...], 'fetched_at': ...}. Cached to save API credits."""
    ttl = float(os.getenv("CACHE_MINUTES", "15")) * 60
    key = (" ".join(tokens(product)), tuple(sorted(_norm(s) for s in stores)))
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < ttl:
        return {**hit[1], "cached": True}

    base = {"gl": os.getenv("SERP_COUNTRY", "in"), "hl": "en"}
    data = _get({**base, "engine": "google_shopping", "q": product})
    results = data.get("shopping_results") or []
    best = pick_product(product, results)
    out = {"matched": None, "entries": [], "cached": False}
    if best:
        out["matched"] = {"title": best.get("title"), "thumbnail": _http(best.get("thumbnail")),
                          "link": _http(best.get("product_link"))}
        token = best.get("immersive_product_page_token")
        if token:
            d2 = _get({"engine": "google_immersive_product", "page_token": token, "more_stores": "true"})
            pr = d2.get("product_results") or {}
            entries = [_entry_from_store(e) for e in pr.get("stores") or []]
            nxt = pr.get("stores_next_page_token")
            if nxt and any(not any(store_matches(s, e["store"]) for e in entries) for s in stores):
                try:  # one extra page, only when a requested store is still missing
                    d3 = _get({"engine": "google_immersive_product", "page_token": token, "next_page_token": nxt})
                    entries += [_entry_from_store(e) for e in (d3.get("product_results") or {}).get("stores") or []]
                except ShoppingError:
                    pass
            out["entries"] = entries
        if not out["entries"]:  # no store breakdown available: use the matching search results themselves
            out["entries"] = [_entry_from_result(r) for r in results if title_score(product, r.get("title")) >= 0.8]
    out["fetched_at"] = datetime.now().isoformat(timespec="seconds")
    _CACHE[key] = (time.time(), out)
    return out 
