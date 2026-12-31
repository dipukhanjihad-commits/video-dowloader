import re
import time
import random
import requests
import pandas as pd
from bs4 import BeautifulSoup
from urllib.parse import urljoin, quote_plus, urlparse, parse_qs

# ----------------------------------------------------------------------
# CONFIG
# ----------------------------------------------------------------------
OUTPUT_FILE = "dhaka_places.xlsx"
MAX_PAGES   = 30           # max pages per query (safety stop)
DELAY       = (2.0, 5.0)   # pause between pages (sec)
QUERY_GAP   = (5.0, 10.0)  # pause between queries (sec)

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

session = requests.Session()
session.headers.update(HEADERS)
session.cookies.set("CONSENT", "YES+cb", domain=".google.com")


# ----------------------------------------------------------------------
# HELPERS
# ----------------------------------------------------------------------
def txt(el):
    if el is None:
        return ""
    return el.get_text(" ", strip=True).replace("\xa0", " ").strip()


def split_parts(el):
    raw = txt(el)
    return [p.strip() for p in raw.split("·") if p.strip()]


def fetch(url, retries=3):
    for attempt in range(retries):
        try:
            r = session.get(url, timeout=30)
            if r.status_code == 200:
                low = r.text.lower()
                if "unusual traffic" in low or "recaptcha" in low:
                    print("  !! Google served a captcha / block page.")
                    return None
                return r.text
            print(f"  HTTP {r.status_code} – retrying…")
        except Exception as e:
            print(f"  Request error: {e} – retrying…")
        time.sleep(4 * (attempt + 1))
    return None


def normalize_query(s):
    """Accept either a plain query or a pasted Google URL."""
    s = s.strip()
    if s.startswith("http"):
        qs = parse_qs(urlparse(s).query)
        return qs.get("q", [s])[0]
    return s


def build_start_url(query):
    return (f"https://www.google.com/search?q={quote_plus(query)}"
            f"&udm=local&hl=en&gl=bd&num=20")


# ----------------------------------------------------------------------
# PARSING
# ----------------------------------------------------------------------
def parse_results(soup, page_no, query):
    rows = []
    for card in soup.select("div.NScEGb"):
        name = txt(card.select_one(".HjGrCb"))
        if not name:
            continue

        rating  = txt(card.select_one(".rGaJuf"))
        reviews = txt(card.select_one(".leIgTe")).strip("()")
        snippet = txt(card.select_one(".p7r4Dd"))

        price, category = "", ""
        status, area, distance = "", "", ""

        ys = card.select_one(".Ys5zlc")
        if ys:
            spans = ys.find_all("span", recursive=False)

            if len(spans) >= 1:
                s0 = spans[0]
                for junk in s0.select(".Ty81De"):
                    junk.decompose()
                parts0 = split_parts(s0)
                for p in parts0:
                    if "৳" in p or "$" in p or ("–" in p and any(c.isdigit() for c in p)):
                        price = p
                    else:
                        category = category or p

            if len(spans) >= 2:
                parts1 = split_parts(spans[1])
                if parts1:
                    status = parts1[0]
                if len(parts1) >= 2:
                    if re.search(r"\d\s*(km|m)\b", parts1[-1]):
                        distance = parts1[-1]
                        area = " · ".join(parts1[1:-1])
                    else:
                        area = " · ".join(parts1[1:])

        rows.append({
            "Search Query":   query,
            "Name":           name,
            "Rating":         rating,
            "Reviews":        reviews,
            "Price Range":    price,
            "Category":       category,
            "Status":         status,
            "Area / Address": area,
            "Distance":       distance,
            "Review Snippet": snippet,
            "Page":           page_no,
        })
    return rows


# ----------------------------------------------------------------------
# CRAWL A SINGLE QUERY (all pages)
# ----------------------------------------------------------------------
def crawl_query(query):
    all_rows = []
    seen = set()
    url = build_start_url(query)
    page = 1
    visited = set()

    while url and page <= MAX_PAGES:
        if url in visited:
            print("  Loop detected – stopping.")
            break
        visited.add(url)

        print(f"  [Page {page}] {url[:100]}…")
        html_text = fetch(url)
        if not html_text:
            print("  No HTML returned – stopping.")
            break

        soup = BeautifulSoup(html_text, "html.parser")
        if not soup.select_one("div.NScEGb"):
            print("  No result cards found – stopping.")
            break

        rows = parse_results(soup, page, query)
        new = 0
        for r in rows:
            key = (r["Name"], r["Area / Address"])
            if key not in seen:
                seen.add(key)
                all_rows.append(r)
                new += 1
        print(f"  {len(rows)} cards, {new} new (total {len(all_rows)})")

        nxt = soup.select_one("a#pnnext")
        if not nxt or not nxt.get("href"):
            print("  No 'Next' link – reached end.")
            break

        url = urljoin("https://www.google.com", nxt["href"])
        page += 1
        time.sleep(random.uniform(*DELAY))

    return all_rows


# ----------------------------------------------------------------------
# MAIN
# ----------------------------------------------------------------------
def main(raw=None):
    print("=" * 65)
    print("  Google Local Search Scraper")
    print("=" * 65)
    if raw is None:  # window.py passes the searches in
        raw = input(
            "Enter search query(ies), separated by comma or newline:\n"
            "  e.g.  cafe in dhaka, restaurant in dhaka\n> "
        ).strip()

    queries = [normalize_query(q)
               for chunk in raw.split(",")
               for q in chunk.splitlines() if q.strip()]

    if not queries:
        print("No query given – exiting.")
        return

    print(f"\nRunning {len(queries)} quer{'y' if len(queries) == 1 else 'ies'}:")
    for q in queries:
        print(f"  • {q}")

    all_rows = []
    for i, query in enumerate(queries, 1):
        print(f"\n--- [{i}/{len(queries)}] {query} ---")
        rows = crawl_query(query)
        all_rows.extend(rows)
        if i < len(queries):
            pause = random.uniform(*QUERY_GAP)
            print(f"  Pausing {pause:.1f}s before next query…")
            time.sleep(pause)

    if not all_rows:
        print("Nothing scraped – exiting.")
        return

    df = pd.DataFrame(all_rows)

    # Column order: Search Query first, then the rest
    ordered = ["Search Query", "Name", "Rating", "Reviews", "Price Range",
               "Category", "Status", "Area / Address", "Distance",
               "Review Snippet", "Page"]
    df = df[[c for c in ordered if c in df.columns] +
            [c for c in df.columns if c not in ordered]]

    df.to_excel(OUTPUT_FILE, index=False)
    df.to_csv(OUTPUT_FILE.replace(".xlsx", ".csv"),
              index=False, encoding="utf-8-sig")

    print(f"\n✅ Done. {len(df)} rows saved to {OUTPUT_FILE}")
    print("\nRows per query:")
    print(df["Search Query"].value_counts().to_string())


if __name__ == "__main__":
    main()