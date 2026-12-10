# /// script
# requires-python = ">=3.11"
# ///
"""Validate the hand-curated GTIN map against the recall list.

The official recall PDFs carry no barcodes and no open source exposes consumer
EANs for these Taiwan brands, so the barcode->product map in
tools/oil-recall/data/gtin_map.json is hand-curated from physical products.
A food-safety tool must not act on a wrong barcode, so this script guards every
entry before it ships:

  - EAN-8 / EAN-13 / UPC-A check digit must pass.
  - canonical GTIN (EAN-13 / EAN-8) must be unique across entries.
  - vendor must be a non-empty substring of some recall vendor name; an entry
    whose vendor matches nothing in the recall list can never produce a hit, so
    it is a hard error (the spelling is wrong, not just rare).
  - name, if present, must be a non-empty string.

Exit 0 if clean, 1 on any hard error. Run from the repo root.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
MAP_PATH = REPO_ROOT / "tools" / "oil-recall" / "data" / "gtin_map.json"
RECALLS_PATH = REPO_ROOT / "tools" / "oil-recall" / "data" / "recalls.json"


def canonical(code: str) -> str:
    code = "".join(c for c in code if c.isdigit())
    if len(code) == 14:
        return code[1:]
    if len(code) == 12:
        return "0" + code
    return code


def check_digit_ok(code: str) -> bool:
    code = "".join(c for c in code if c.isdigit())
    if len(code) == 0:
        return False
    if len(code) == 8:
        s = [int(c) for c in code]
        total = sum(s[i] * (3 if i % 2 == 0 else 1) for i in range(7))
        return (10 - total % 10) % 10 == s[7]
    if len(code) not in (12, 13, 14):
        return False
    d = [int(c) for c in code.zfill(14)]
    total = sum(d[i] * (3 if i % 2 == 0 else 1) for i in range(13))
    return (10 - total % 10) % 10 == d[13]


def main() -> int:
    if not MAP_PATH.exists():
        print(f"gtin map not found: {MAP_PATH}", file=sys.stderr)
        return 1
    map_data = json.loads(MAP_PATH.read_text("utf-8"))
    entries = map_data.get("entries") or []

    vendors: set[str] = set()
    if RECALLS_PATH.exists():
        recalls = json.loads(RECALLS_PATH.read_text("utf-8"))
        vendors = {p.get("vendor", "") for p in recalls.get("products", []) if p.get("vendor")}

    errors: list[str] = []
    seen: dict[str, int] = {}
    for i, e in enumerate(entries):
        where = f"entry[{i}] gtin={e.get('gtin')!r}"
        gtin = str(e.get("gtin", "")).strip()
        if not gtin:
            errors.append(f"{where}: missing gtin")
            continue
        if not check_digit_ok(gtin):
            errors.append(f"{where}: check digit fails")
        key = canonical(gtin)
        if key in seen:
            errors.append(f"{where}: duplicate of entry[{seen[key]}]")
        else:
            seen[key] = i
        vendor = str(e.get("vendor", "")).strip()
        if not vendor:
            errors.append(f"{where}: missing vendor")
        elif vendors and not any(vendor in v for v in vendors):
            errors.append(
                f"{where}: vendor {vendor!r} not found as substring of any "
                f"recall vendor — won't match anything"
            )
        name = e.get("name")
        if name is not None and not str(name).strip():
            errors.append(f"{where}: name present but empty")

    print(f"gtin map: {len(entries)} entries, {len(seen)} unique canonical")
    if entries:
        print("  vendors:", ", ".join(sorted({str(e.get('vendor', '')) for e in entries})))
    if errors:
        print(f"\n{len(errors)} error(s):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())