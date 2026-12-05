"""Offer detection and effective-price calculation.

Rules (nothing is invented):
- A discount that the store itself lists (original price above current price) is "generally available"
  and is already inside the listed price.
- Coupons, bank/card offers, cashback, exchange, EMI and other promotions are "conditional": they may
  depend on the buyer, so they never change the main price or the "lowest price" ranking.
- A conditional offer's rupee value is used only when the text states a flat amount (for example
  "₹2,000 off"). Percentages, "up to" offers and offers below their minimum order value are shown
  as text only, because their real value cannot be verified.
"""
import re

LOGISTIC = re.compile(r"\b(in stock|out of stock|delivery|returns?|shipping|pick ?up|nearby|dispatch|ships?)\b", re.I)
OFFER_WORDS = re.compile(r"(\boff\b|\bdiscount\b|cashback|coupon|promo|\boffer\b|\bdeal\b|\bsave\b|\bemi\b|exchange|%|bank|\bcard\b|\bupi\b)", re.I)
BANK = re.compile(r"(bank|card|hdfc|icici|sbi|axis|kotak|upi|credit|debit|amex|idfc|rbl|indusind|federal)", re.I)
MONEY = r"(?:₹|rs\.?|inr)\s*([\d,]+(?:\.\d+)?)"
FLAT_A = re.compile(MONEY + r"\s*(?:instant\s*)?(?:off|discount|cashback)", re.I)
FLAT_B = re.compile(r"(?:off|discount|cashback)\s*(?:of)?\s*" + MONEY, re.I)
UPTO = re.compile(r"up\s*to|upto", re.I)
THRESHOLD = re.compile(r"(?:above|over|min(?:imum)?(?:\s+(?:purchase|order|spend))?(?:\s+of)?)\s*" + MONEY, re.I)


def _money(m):
    return float(m.group(1).replace(",", "")) if m else None


def classify(text):
    t = text.lower()
    if "cashback" in t:
        return "cashback"
    if BANK.search(t):
        return "bank"
    if "coupon" in t or "promo code" in t or re.search(r"\bcode\b", t):
        return "coupon"
    if "exchange" in t:
        return "exchange"
    if re.search(r"\bemi\b", t):
        return "emi"
    return "promo"


def parse_offer(text, price):
    kind = classify(text)
    flat = _money(FLAT_A.search(text)) or _money(FLAT_B.search(text))
    minimum = _money(THRESHOLD.search(text))
    offer = {"type": kind, "text": text, "conditional": True, "amount": None, "applicable": True, "note": ""}
    if flat is None:
        offer["note"] = "Value can’t be verified from the listing."
    elif UPTO.search(text):
        offer["note"] = f"Up to ₹{flat:,.0f}; the exact amount depends on the order, so it isn’t counted."
    elif minimum and price < minimum:
        offer["applicable"] = False
        offer["note"] = f"Needs a minimum order of ₹{minimum:,.0f}."
    else:
        offer["amount"] = flat
        offer["note"] = "Counted only if you are eligible (card, code or account)."
    return offer


def build_view(entry):
    """Turn a normalised store entry into the card data shown on the website."""
    price = entry["price"]
    shipping = entry.get("shipping") or 0.0
    effective = round(price + shipping, 2)
    general, conditional = [], []

    orig = entry.get("original_price")
    if orig and orig > price:
        general.append({"type": "discount", "conditional": False, "amount": round(orig - price, 2),
                        "text": f"{round((orig - price) / orig * 100)}% off the original price"})
    elif entry.get("discount_text"):
        general.append({"type": "discount", "conditional": False, "amount": None, "text": str(entry["discount_text"])})

    if entry.get("coupon"):
        conditional.append({"type": "coupon", "conditional": True, "amount": None, "applicable": True,
                            "text": f"Coupon code {entry['coupon']}", "note": "Value can’t be verified from the listing."})
    seen = set()
    for line in entry.get("details", []):
        key = line.strip().lower()
        if not key or key in seen or (LOGISTIC.search(line) and not OFFER_WORDS.search(line)):
            continue
        seen.add(key)
        if OFFER_WORDS.search(line):
            conditional.append(parse_offer(line.strip(), price))

    usable = [o for o in conditional if o["amount"] and o["applicable"]]
    best = max(usable, key=lambda o: o["amount"]) if usable else None
    return {
        "price": price, "original_price": orig if orig and orig > price else None,
        "shipping": shipping, "effective_price": effective,
        "general_offers": general, "conditional_offers": conditional[:6],
        "price_with_offer": round(max(effective - best["amount"], 0), 2) if best else None,
        "best_offer_text": best["text"] if best else None,
        "title": entry.get("title"), "link": entry.get("link"), "link_is_google": entry.get("link_is_google", False),
        "rating": entry.get("rating"), "reviews": entry.get("reviews"),
        "details": [d for d in entry.get("details", []) if LOGISTIC.search(d)][:3],
    }


def summarize(views):
    """views: list of dicts with status/store/effective_price. Marks the best store and builds totals."""
    ok = sorted((v for v in views if v["status"] == "ok"), key=lambda v: v["effective_price"])
    for v in views:
        v["is_best"] = False
    if not ok:
        return None
    low, high = ok[0], ok[-1]
    low["is_best"] = True
    summary = {"best_store": low["store"], "lowest": {"store": low["store"], "price": low["effective_price"]},
               "highest": {"store": high["store"], "price": high["effective_price"]},
               "difference": round(high["effective_price"] - low["effective_price"], 2),
               "compared": len(ok), "best_with_offer": None}
    cheaper = [v for v in ok if v.get("price_with_offer") is not None and v["price_with_offer"] < low["effective_price"]]
    if cheaper:
        c = min(cheaper, key=lambda v: v["price_with_offer"])
        summary["best_with_offer"] = {"store": c["store"], "price": c["price_with_offer"], "offer": c["best_offer_text"]}
    return summary
