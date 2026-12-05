
import os
import requests
from dotenv import load_dotenv
from shopping import title_score, pick_product

load_dotenv()

# Product to search
q = "Samsung Galaxy S25"

key = os.getenv("SERPAPI_KEY")

response = requests.get(
    "https://serpapi.com/search.json",
    params={
        "engine": "google_shopping",
        "q": q,
        "gl": "in",
        "hl": "en",
        "api_key": key
    },
    timeout=30
)

data = response.json()

print("Status:", response.status_code)
print("API Error:", data.get("error"))

results = data.get("shopping_results", [])

print("Result count:", len(results))

for item in results[:5]:
    print(
        item.get("title"),
        "|",
        item.get("source"),
        "|",
        item.get("price")
    )

print("\nMATCHING TEST:")

for item in results[:10]:
    title = item.get("title", "")
    print(title, "Score:", title_score(q, title))

print("\nSAMSUNG S24 SEARCH RESULTS:")

for item in results:
    title = item.get("title", "")
    if "s24" in title.lower():
        print(title, "|", item.get("source"), "|", item.get("price"))

print("\nBest match:", pick_product(q, results))
