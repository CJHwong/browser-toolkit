# /// script
# requires-python = ">=3.11"
# dependencies = ["pdfplumber==0.11.10"]
# ///
"""Extract Taiwan FDA 中聯油脂 recall lists into one unified JSON.

Two tiers, two official sources on fda.gov.tw:

  第一層 raw oils (WITH 批號 / batch number):
    The 下游業者清單 page (siteList.aspx?sid=13708) lists dated PDF
    attachments. We download every type=2 PDF there and keep only the ones
    whose extracted tables carry a 批號 column. That self-validates the
    first-tier list and naturally skips image-only scans (PDFs with no
    extractable text are skipped silently — never OCR'd, never loaded as
    images).

  第二層 processed products (no 批號):
    The 專區 page (site.aspx?sid=13707) links the 預防性下架產品清單 PDF,
    found by anchor text (the GetFile.ashx id= param rotates per update; the
    link text does not).

有效日期 is stored as the cleaned raw official string — values mix 民國年
ranges, Western date lists, and the literal "已逾有效日期". Mis-normalizing a
date on a food-safety tool is worse than showing the raw string, so we only
flag the one unambiguous case (expired) and parse nothing.
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pdfplumber

REPO_ROOT = Path(__file__).resolve().parents[2]
ZONE_URL = "https://www.fda.gov.tw/tc/site.aspx?sid=13707"  # 稽查及下架回收情形
VENDORS_URL = "https://www.fda.gov.tw/tc/siteList.aspx?sid=13708"  # 下游業者清單
PROCESSED_ANCHOR = "預防性下架產品清單"
DATA_DIR = REPO_ROOT / "tools" / "oil-recall" / "data"
RECALLS_PATH = DATA_DIR / "recalls.json"
META_PATH = DATA_DIR / "meta.json"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) browser-toolkit-oil-recall-etl"


def fetch(url: str, referer: str | None = None) -> bytes:
    headers = {"User-Agent": UA}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def clean(cell: str | None) -> str:
    if cell is None:
        return ""
    return re.sub(r"\s+", " ", cell).strip()


def extract_rows(pdf_bytes: bytes) -> list[list[str]]:
    """All cleaned rows from all tables on all pages of a PDF."""
    rows: list[list[str]] = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages:
            for table in page.extract_tables():
                for raw in table:
                    rows.append([clean(c) for c in raw])
    return rows


def is_header(row: list[str]) -> bool:
    joined = " ".join(row)
    return "序號" in joined and "縣市" in joined


def make_record(tier, no, county, vendor, name, batch, expiry):
    return {
        "tier": tier,
        "no": int(no) if str(no).isdigit() else None,
        "county": county,
        "vendor": vendor,
        "name": name,
        "batch": batch or None,
        "expiry": expiry,
        "expired": expiry == "已逾有效日期",
    }


def parse_with_mapping(rows, tier, col):
    """col maps logical field -> column index in this tier's table."""
    records: list[dict] = []
    last_county = last_vendor = ""
    for row in rows:
        if len(row) < 6:
            continue
        if is_header(row):
            continue
        no = row[col["no"]]
        county = row[col["county"]] or last_county
        vendor = row[col["vendor"]] or last_vendor
        if county:
            last_county = county
        if vendor:
            last_vendor = vendor
        name = row[col["name"]]
        if not name:
            continue  # title / merged row
        batch = row[col["batch"]] if "batch" in col else ""
        expiry = row[col["expiry"]]
        records.append(make_record(tier, no, county, vendor, name, batch, expiry))
    return records


# 第二層: 業者序號 / 縣市 / 業者 / 產品序號 / 產品名稱 / 有效日期
PROCESSED_COLS = {
    "no": 3,
    "county": 1,
    "vendor": 2,
    "name": 4,
    "expiry": 5,
}

# 第一層: 序號 / 縣市 / 業者 / 品項 / 批號 / 有效日期
RAW_OIL_COLS = {
    "no": 0,
    "county": 1,
    "vendor": 2,
    "name": 3,
    "batch": 4,
    "expiry": 5,
}


def find_processed_pdf_url(zone_html: bytes) -> str:
    html = zone_html.decode("utf-8", errors="replace")
    pattern = re.compile(
        r'href="(/tc/includes/GetFile\.ashx\?[^"]*type=3[^"]*)"[^>]*>\s*'
        + re.escape(PROCESSED_ANCHOR),
        re.IGNORECASE,
    )
    match = pattern.search(html)
    if not match:
        raise SystemExit(
            f"Could not find anchor '{PROCESSED_ANCHOR}' in 專區 HTML. "
            "Page layout may have changed."
        )
    return "https://www.fda.gov.tw" + match.group(1)


def find_raw_oil_pdf_urls(vendor_html: bytes) -> list[str]:
    """All type=2 (PDF) attachment links on the 下游業者清單 page."""
    html = vendor_html.decode("utf-8", errors="replace")
    matches = re.findall(r'href="(/tc/includes/GetFile\.ashx\?[^"]*type=2[^"]*)"', html, re.IGNORECASE)
    # de-dup, preserve order
    seen: set[str] = set()
    urls: list[str] = []
    for m in matches:
        full = "https://www.fda.gov.tw" + m
        if full not in seen:
            seen.add(full)
            urls.append(full)
    return urls


def looks_like_raw_oil_list(rows: list[list[str]]) -> bool:
    return any("批號" in " ".join(r) and "品項" in " ".join(r) for r in rows[:5])


def extract_processed(pdf_bytes: bytes) -> list[dict]:
    return parse_with_mapping(extract_rows(pdf_bytes), "processed", PROCESSED_COLS)


def extract_raw_oil(pdf_bytes: bytes) -> list[dict]:
    rows = extract_rows(pdf_bytes)
    if not rows or not looks_like_raw_oil_list(rows):
        return []  # image-only scan, or not the oil list — skip silently
    return parse_with_mapping(rows, "raw_oil", RAW_OIL_COLS)


def dedup(records: list[dict]) -> list[dict]:
    seen: set = set()
    out: list[dict] = []
    for r in records:
        # `no` is in the key so two distinct products that happen to share
        # vendor+name+expiry (but have different 序號) are not collapsed.
        key = (r["tier"], r["no"], r["county"], r["vendor"], r["name"], r["batch"], r["expiry"])
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out


def previous_count() -> int | None:
    if not RECALLS_PATH.exists():
        return None
    try:
        return len(json.loads(RECALLS_PATH.read_text("utf-8"))["products"])
    except Exception:
        return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=RECALLS_PATH)
    parser.add_argument("--processed-pdf", type=Path, default=None)
    parser.add_argument("--raw-oil-pdf", type=Path, default=None)
    args = parser.parse_args()

    prev = previous_count() if args.out == RECALLS_PATH else None

    sources: list[dict] = []
    products: list[dict] = []

    # 第二層 processed
    if args.processed_pdf:
        p_url = f"local:{args.processed_pdf}"
        pdf_bytes = args.processed_pdf.read_bytes()
    else:
        print(f"Fetching 專區 HTML: {ZONE_URL}")
        zone_html = fetch(ZONE_URL)
        p_url = find_processed_pdf_url(zone_html)
        print(f"Found processed-list PDF: {p_url}")
        pdf_bytes = fetch(p_url, referer=ZONE_URL)
    processed = extract_processed(pdf_bytes)
    print(f"processed (第二層): {len(processed)} rows")
    products.extend(processed)
    sources.append({"tier": "processed", "url": p_url, "count": len(processed)})

    # 第一層 raw oils
    if args.raw_oil_pdf:
        r_url = f"local:{args.raw_oil_pdf}"
        raw_rows = extract_raw_oil(args.raw_oil_pdf.read_bytes())
        print(f"raw_oil (第一層): {len(raw_rows)} rows  [local file]")
        products.extend(raw_rows)
        sources.append({"tier": "raw_oil", "url": r_url, "count": len(raw_rows)})
    else:
        print(f"Fetching 下游業者清單 HTML: {VENDORS_URL}")
        vendor_html = fetch(VENDORS_URL)
        candidates = find_raw_oil_pdf_urls(vendor_html)
        print(f"Candidate type=2 attachments: {len(candidates)}")
        for url in candidates:
            pdf_bytes = fetch(url, referer=VENDORS_URL)
            rows = extract_raw_oil(pdf_bytes)
            if rows:
                print(f"  raw_oil (第一層): {len(rows)} rows  <- {url}")
                products.extend(rows)
                sources.append({"tier": "raw_oil", "url": url, "count": len(rows)})
            else:
                print(f"  skipped (image-only / not oil list): {url}")

    products = dedup(products)
    product_count = len(products)
    raw_count = sum(1 for p in products if p["tier"] == "raw_oil")
    processed_count = sum(1 for p in products if p["tier"] == "processed")
    vendor_count = len({p["vendor"] for p in products})
    county_count = len({p["county"] for p in products})

    extracted_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    payload = {
        "source_url": ZONE_URL,
        "sources": sources,
        "extracted_at": extracted_at,
        "product_count": product_count,
        "raw_oil_count": raw_count,
        "processed_count": processed_count,
        "vendor_count": vendor_count,
        "county_count": county_count,
        "products": products,
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    META_PATH.parent.mkdir(parents=True, exist_ok=True)
    META_PATH.write_text(
        json.dumps(
            {
                "source_url": ZONE_URL,
                "sources": sources,
                "extracted_at": extracted_at,
                "product_count": product_count,
                "raw_oil_count": raw_count,
                "processed_count": processed_count,
                "vendor_count": vendor_count,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    print("\n=== summary ===")
    print(f"products:  {product_count}  (raw_oil {raw_count} + processed {processed_count})")
    print(f"vendors:   {vendor_count}")
    print(f"counties:  {county_count}")
    print(f"wrote:     {args.out}")
    if prev is not None:
        delta = product_count - prev
        print(f"previous:  {prev} (delta {delta:+d})")
        if prev > 0 and product_count < prev * 0.8:
            print(
                f"ALARM: product count dropped from {prev} to {product_count} "
                f"({(product_count/prev)*100:.0f}%). Likely a PDF format change.",
                file=sys.stderr,
            )
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())