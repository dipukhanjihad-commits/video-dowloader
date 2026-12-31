import re
import subprocess
import time
import random
import pandas as pd
from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.common.exceptions import (InvalidSessionIdException, NoSuchWindowException,
                                        TimeoutException, WebDriverException)
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from urllib.parse import urljoin, quote_plus, urlparse, parse_qs

# ----------------------------------------------------------------------
# CONFIG
# ----------------------------------------------------------------------
OUTPUT_FILE = "dhaka_places.xlsx"
MAX_PAGES   = 30           # max pages per query (safety stop)
DELAY       = (2.0, 5.0)   # pause between pages (sec)
QUERY_GAP   = (5.0, 10.0)  # pause between queries (sec)

CAPTCHA_WAIT = 600         # time to solve a CAPTCHA in Chrome (sec)
CARD = "div.NScEGb"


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


def make_driver():
    # Without this, ChromeDriver opens its own black window when the exe has no console.
    hidden = Service(popen_kw={"creation_flags": getattr(subprocess, "CREATE_NO_WINDOW", 0)})
    return webdriver.Chrome(service=hidden)


def is_captcha(driver):
    return "/sorry/" in driver.current_url


def decline_cookies(driver):
    for button in driver.find_elements(By.XPATH, "//button[contains(., 'Reject all')]"):
        driver.execute_script("arguments[0].click();", button)
        time.sleep(1.5)
        return


def fetch(driver, url):
    """Load a results page in Chrome and return its HTML, or None if blocked."""
    try:
        driver.get(url)
        decline_cookies(driver)
        if is_captcha(driver):
            print("  Google shows a CAPTCHA. Please solve it in the Chrome window…")
            WebDriverWait(driver, CAPTCHA_WAIT, 2).until(lambda d: not is_captcha(d))
            print("  CAPTCHA solved.")
        try:
            WebDriverWait(driver, 15).until(
                lambda d: d.find_elements(By.CSS_SELECTOR, CARD))
            time.sleep(1.5)  # let the remaining cards fill in
        except TimeoutException:
            pass  # crawl_query reports a page without cards
        return driver.page_source
    except TimeoutException:
        print("  The CAPTCHA was not solved in time.")
    except (InvalidSessionIdException, NoSuchWindowException):
        print("  The Chrome window was closed. Keep it open while the search runs.")
    except WebDriverException as e:
        print(f"  Chrome error: {(e.msg or '').splitlines()[0] if e.msg else e}")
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
    for card in soup.select(CARD):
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
def crawl_query(driver, query):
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
        html_text = fetch(driver, url)
        if not html_text:
            print("  No HTML returned – stopping.")
            break

        soup = BeautifulSoup(html_text, "html.parser")
        if not soup.select_one(CARD):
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
    print("Opening Chrome…")
    driver = make_driver()
    try:
        for i, query in enumerate(queries, 1):
            print(f"\n--- [{i}/{len(queries)}] {query} ---")
            rows = crawl_query(driver, query)
            all_rows.extend(rows)
            if i < len(queries):
                pause = random.uniform(*QUERY_GAP)
                print(f"  Pausing {pause:.1f}s before next query…")
                time.sleep(pause)
    finally:
        driver.quit()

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