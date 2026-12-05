# PricePulse – Smart Multi-Store Price Comparison System

Enter one product, choose several stores, and PricePulse fetches **real listings**, finds the lowest
price, separates guaranteed discounts from conditional offers, and records every successful fetch so you can
see how prices change over time.

**Stack:** Python Flask · HTML/CSS/JavaScript · SQLite · Chart.js · SerpApi (Google Shopping data)

## Where the prices come from (and the limits)
Amazon, Flipkart, Croma and Reliance Digital do not offer open public product-price APIs (Amazon and
Flipkart only give access to approved affiliates). PricePulse therefore uses **SerpApi's Google Shopping and
Google Immersive Product APIs**, which return the stores that list a product together with price, link and any
listed discount, coupon or offer text.

- Only data returned by that service is shown. There are no sample or generated prices.
- A store is shown as compared **only if a listing for it was actually returned**. Otherwise its card says
  that no listing was found and it is left out of the comparison.
- Coverage depends on Google Shopping. A store that Google does not list for a product cannot be compared.
- If you search a vague name (for example "HP Laptop") the first matching product is used and its title is
  displayed, so check it. Use a full model name, ideally with storage, for example `iPhone 17 256GB`.
- Different storage variants are flagged. If you include the storage in the search, other variants are excluded.
- Bank offers and coupons are not provided as structured data by any free source. PricePulse shows the offer
  text when the listing contains it and never invents one.

## Offers and the effective price
| Kind | Examples | How it is treated |
|---|---|---|
| Generally available | The store's own discount (original price above current price) | Already inside the listed price |
| Conditional | Bank/card offers, coupons, cashback, exchange, EMI, other promotions | Shown separately, **never** changes the lowest price |

A conditional offer's rupee value is counted only when the text states a flat amount (for example
`₹2,000 off`). Percentages, "up to" offers and offers whose minimum order value is not met are shown as text only.
The result is shown as "if you are eligible" next to the main price. **Effective final price** = listed price
+ shipping when the listing states one.

## Setup on Windows (VS Code)
1. Install Python 3.10+ from python.org (tick "Add Python to PATH").
2. Get a SerpApi key at https://serpapi.com (a free plan is available; each comparison uses 2 to 3 searches).
3. Open the `pricepulse` folder in VS Code, then open a terminal (Ctrl + `) and run:
```
py -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```
4. Open `.env` and paste your key after `SERPAPI_KEY=`. Never share or commit this file.
5. Start the app and open http://127.0.0.1:5000
```
python app.py
```
If PowerShell blocks activation, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.

## Using it
1. Type a product name. 2. Click store chips or type any store; use **Add another store** for more.
3. Click **Compare Prices**. You get the matched product, the best deal and potential savings, one card per store
(original price, discounted price, applicable offer, effective price, direct link), the comparison bar chart and
the price-history chart. Each product page shows lowest, highest and average recorded prices and recent changes.

## History
Every successful fetch is stored with product, store, price, date and time, the effective price and the offers seen.
History starts from your first fetch and is never back-filled. Re-fetching an unchanged price within 10 minutes is
not stored again, and identical comparisons within 15 minutes reuse the previous result to save API credits.
Manual price entry and CSV import from the earlier version still work; those records are labelled "Manual".

## Project structure
```
app.py          routes and compare workflow
shopping.py     SerpApi client, product matching, store matching, variant checks
offers.py       offer detection, effective price, best-deal summary
db.py           SQLite schema, upgrade of older databases, history statistics
templates/      base, home, product history pages
static/         style.css, app.js (forms, cards, Chart.js graphs)
tests/          pytest tests using mocked API responses
.env.example    settings template      requirements.txt     dependencies
```
An existing `pricepulse.db` from the earlier version is upgraded automatically and its records are kept.

## Security
The API key is read from `.env` on the server only and is never sent to the browser or included in error messages.
Text from stores is inserted into the page as plain text, SQL uses parameters, and only http/https links are shown.

## Tests
```
pip install pytest
python -m pytest -q tests
```
Tests use mocked responses shaped like SerpApi's documented JSON, so they run without a key or internet.
