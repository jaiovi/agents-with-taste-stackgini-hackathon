"""Collect evidence dossiers for each product in an input CSV.

Usage: python collect.py input.csv [--force]

Reads only the `id`, `url` and (optionally) `product` / `vendor` columns from the
input CSV, so reviewer verdicts in the same file never leak into the dossier.
Writes one JSON file per row to dossiers/{id}.json for analyze.py.
"""
from __future__ import annotations

import csv
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse, urldefrag

import httpx
from bs4 import BeautifulSoup

try:
    from ddgs import DDGS
except ImportError:  # search is optional; the dossier still has the vendor site
    DDGS = None

DOSSIER_DIR = "dossiers"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
HOMEPAGE_TEXT_CHARS = 5000
SUBPAGE_TEXT_CHARS = 2000
MAX_SUBPAGES = 6
SEARCH_RESULTS_PER_QUERY = 5
SEARCH_PAUSE_SECONDS = 1.5

# Internal pages that tend to carry trust, ownership and legitimacy signals.
SUBPAGE_KEYWORDS = [
    "about", "company", "trust", "security", "privacy", "imprint", "impressum",
    "legal", "pricing", "price", "customers", "case-stud", "team", "leadership",
    "press", "news", "contact", "compliance", "gdpr",
]

# External searches covering the signals a vendor site will not show.
SEARCH_TEMPLATES = [
    "{vendor} company owner acquisition",
    "{vendor} CEO layoffs",
    "{vendor} lawsuit FTC GDPR fine regulator",
    "{name} security breach vulnerability incident",
    "{name} reviews",
    "{name} discontinued renamed end of life",
]


def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def normalize_url(url: str) -> str:
    return urldefrag(url.strip())[0]


def fetch(client: httpx.Client, url: str) -> tuple[httpx.Response | None, str | None]:
    try:
        resp = client.get(url)
        return resp, None
    except Exception as exc:  # network errors, TLS errors, timeouts
        return None, f"{type(exc).__name__}: {exc}"


def parse_page(html: str, base_url: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    title = clean_text(soup.title.get_text()) if soup.title else ""
    meta = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    meta_desc = clean_text(meta.get("content", "")) if meta else ""
    headings = [clean_text(h.get_text()) for h in soup.find_all(["h1", "h2"])]
    headings = [h for h in headings if h][:20]

    links = []
    for a in soup.find_all("a", href=True):
        href = normalize_url(urljoin(base_url, a["href"]))
        if href.startswith("http"):
            links.append((href, clean_text(a.get_text())))

    for tag in soup(["script", "style", "noscript", "svg", "template"]):
        tag.decompose()
    text = clean_text(soup.get_text(" "))

    return {
        "title": title,
        "meta_description": meta_desc,
        "headings": headings,
        "text": text,
        "links": links,
    }


def pick_subpages(links: list[tuple[str, str]], home_url: str) -> list[str]:
    home_host = urlparse(home_url).netloc.lower().removeprefix("www.")
    picked: list[str] = []
    for href, label in links:
        host = urlparse(href).netloc.lower().removeprefix("www.")
        # Same site or a subdomain of it (e.g. trust.vendor.com).
        if not (host == home_host or host.endswith("." + home_host)):
            continue
        haystack = (urlparse(href).path + " " + label).lower()
        if any(k in haystack for k in SUBPAGE_KEYWORDS):
            if href.rstrip("/") != home_url.rstrip("/") and href not in picked:
                picked.append(href)
        if len(picked) >= MAX_SUBPAGES:
            break
    return picked


def derive_names(row: dict, home: dict, url: str) -> tuple[str, str]:
    host = urlparse(url).netloc.lower().removeprefix("www.")
    domain_name = host.split(".")[0].capitalize()
    product = (row.get("product") or "").strip() or home.get("title") or domain_name
    vendor = (row.get("vendor") or "").strip() or domain_name
    return product, vendor


def short_name(name: str) -> str:
    """Strip parenthetical descriptions so search queries stay focused."""
    short = clean_text(re.sub(r"\(.*?\)", "", name))
    short = re.split(r" - | / | \| ", short)[0].strip()
    return short or name


def name_tokens(*names: str) -> set[str]:
    tokens = set()
    for n in names:
        for t in re.findall(r"[a-z0-9][a-z0-9+.\-]{3,}", n.lower()):
            tokens.add(t.strip(".-"))
    return tokens


def is_relevant(hit: dict, tokens: set[str]) -> bool:
    haystack = " ".join([hit.get("title", ""), hit.get("body", ""),
                         hit.get("href", "")]).lower()
    return any(t in haystack for t in tokens)


def web_search(queries: list[str], tokens: set[str]) -> tuple[list[dict], list[str]]:
    results: list[dict] = []
    errors: list[str] = []
    if DDGS is None:
        return results, ["ddgs not installed; web search skipped"]
    seen: set[str] = set()
    ddgs = DDGS()
    for q in queries:
        hits = []
        for attempt in range(2):
            try:
                hits = ddgs.text(q, max_results=SEARCH_RESULTS_PER_QUERY) or []
                break
            except Exception as exc:
                if attempt == 1:
                    errors.append(f"search '{q}': {type(exc).__name__}: {exc}")
                else:
                    time.sleep(SEARCH_PAUSE_SECONDS * 2)
        for h in hits:
            href = normalize_url(h.get("href") or h.get("url") or "")
            if not href or href in seen or not is_relevant(h, tokens):
                continue
            seen.add(href)
            results.append({
                "query": q,
                "url": href,
                "title": clean_text(h.get("title", "")),
                "snippet": clean_text(h.get("body", "")),
            })
        time.sleep(SEARCH_PAUSE_SECONDS)
    return results, errors


def build_dossier(client: httpx.Client, row: dict) -> dict:
    url = row["url"].strip()
    errors: list[str] = []

    homepage: dict = {"url": url}
    home_parsed: dict = {"links": []}
    resp, err = fetch(client, url)
    if err:
        errors.append(f"homepage {url}: {err}")
    else:
        homepage["final_url"] = str(resp.url)
        homepage["status"] = resp.status_code
        if "html" in resp.headers.get("content-type", "") or resp.text.lstrip().startswith("<"):
            home_parsed = parse_page(resp.text, str(resp.url))
            homepage.update({
                "title": home_parsed["title"],
                "meta_description": home_parsed["meta_description"],
                "headings": home_parsed["headings"],
                "text": home_parsed["text"][:HOMEPAGE_TEXT_CHARS],
            })

    subpages = []
    base = homepage.get("final_url", url)
    for sub_url in pick_subpages(home_parsed["links"], base):
        sresp, serr = fetch(client, sub_url)
        if serr:
            errors.append(f"subpage {sub_url}: {serr}")
            continue
        entry = {"url": sub_url, "final_url": str(sresp.url), "status": sresp.status_code}
        if "html" in sresp.headers.get("content-type", ""):
            parsed = parse_page(sresp.text, str(sresp.url))
            entry.update({"title": parsed["title"], "text": parsed["text"][:SUBPAGE_TEXT_CHARS]})
        else:
            entry["note"] = f"non-HTML content: {sresp.headers.get('content-type', 'unknown')}"
        subpages.append(entry)

    product, vendor = derive_names(row, homepage, url)
    name, vendor_name = short_name(product), short_name(vendor)
    queries = []
    for t in SEARCH_TEMPLATES:
        q = t.format(name=f'"{name}"', vendor=f'"{vendor_name}"')
        if q not in queries:
            queries.append(q)
    search_results, search_errors = web_search(queries, name_tokens(name, vendor_name))
    errors.extend(search_errors)

    # Every URL the analyst is allowed to cite.
    sources: list[str] = []
    for u in [url, homepage.get("final_url")] + \
             [p for s in subpages for p in (s["url"], s.get("final_url"))] + \
             [r["url"] for r in search_results]:
        if u and u not in sources:
            sources.append(u)

    return {
        "id": str(row["id"]).strip(),
        "url": url,
        "product": product,
        "vendor": vendor,
        "collected_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "homepage": homepage,
        "subpages": subpages,
        "search_results": search_results,
        "sources": sources,
        "errors": errors,
    }


def main(input_csv: str, force: bool = False):
    os.makedirs(DOSSIER_DIR, exist_ok=True)
    with open(input_csv, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        print(f"[ERR] No rows in {input_csv}")
        sys.exit(1)
    missing = {"id", "url"} - set(rows[0].keys())
    if missing:
        print(f"[ERR] {input_csv} is missing required columns: {', '.join(sorted(missing))}")
        sys.exit(1)

    written = 0
    with httpx.Client(
        headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"},
        follow_redirects=True,
        timeout=20.0,
    ) as client:
        for row in rows:
            dpath = os.path.join(DOSSIER_DIR, f"{row['id'].strip()}.json")
            if os.path.exists(dpath) and not force:
                print(f"[CACHE] {dpath} exists (use --force to re-collect)")
                continue
            print(f"[COLLECT] id={row['id']} {row['url']}")
            dossier = build_dossier(client, row)
            with open(dpath, "w", encoding="utf-8") as out:
                json.dump(dossier, out, ensure_ascii=False, indent=2)
            written += 1
            print(f"          {len(dossier['subpages'])} subpages, "
                  f"{len(dossier['search_results'])} search results, "
                  f"{len(dossier['errors'])} errors -> {dpath}")
    print(f"[OK] Collected {written} dossier(s) into {DOSSIER_DIR}/")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print("Usage: python collect.py input.csv [--force]")
        sys.exit(1)
    main(args[0], force="--force" in sys.argv)
