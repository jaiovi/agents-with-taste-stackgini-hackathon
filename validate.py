"""Validate the verdict CSV produced by analyze.py.

Usage: python validate.py stackgini-verdicts.csv [--reference solutions.csv]

Checks structure, allowed values, citation presence, and that every cited URL
is grounded in the corresponding dossiers/{id}.json `sources` list. With
--reference, also reports agreement of `overall` with a labelled CSV
(informational only; does not affect the exit code).
"""
from __future__ import annotations

import csv
import json
import os
import re
import sys
from urllib.parse import urldefrag

EXPECTED_FIELDS = ["id", "url", "product", "vendor", "overall",
                   "green_flags", "yellow_flags", "red_flags", "reasoning"]
FLAG_FIELDS = ["green_flags", "yellow_flags", "red_flags"]
ALLOWED_OVERALL = {"Green", "Yellow", "Red"}
NONE_MARKER = "none identified"
URL_RE = re.compile(r"https?://[^\s)\]\"'<>]+")
DOSSIER_DIR = "dossiers"


def norm(url: str) -> str:
    url = urldefrag(url.strip())[0].rstrip(".,;:")
    return url.rstrip("/").lower()


def is_none(text: str) -> bool:
    return text.strip().lower().startswith(NONE_MARKER)


def load_sources(row_id: str) -> set[str] | None:
    path = os.path.join(DOSSIER_DIR, f"{row_id}.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        dossier = json.load(f)
    urls = set(dossier.get("sources", []))
    urls.add(dossier.get("url", ""))
    return {norm(u) for u in urls if u}


def validate_row(row: dict, line: int) -> list[str]:
    errs = []
    rid = (row.get("id") or "").strip()
    where = f"row {line} (id={rid or '?'})"

    for field in ["id", "url", "product", "vendor", "overall", "reasoning"] + FLAG_FIELDS:
        if not (row.get(field) or "").strip():
            errs.append(f"{where}: '{field}' is empty")

    overall = (row.get("overall") or "").strip()
    if overall and overall not in ALLOWED_OVERALL:
        errs.append(f"{where}: overall='{overall}' not in {sorted(ALLOWED_OVERALL)}")

    red = row.get("red_flags") or ""
    if overall == "Green" and red.strip() and not is_none(red):
        errs.append(f"{where}: Green verdict must have red_flags 'None identified.'")
    if overall == "Red" and is_none(red):
        errs.append(f"{where}: Red verdict must list at least one red flag")

    sources = load_sources(rid) if rid else None
    if rid and sources is None:
        errs.append(f"{where}: dossier {DOSSIER_DIR}/{rid}.json not found")

    for field in FLAG_FIELDS + ["reasoning"]:
        text = row.get(field) or ""
        if not text.strip() or (field in FLAG_FIELDS and is_none(text)):
            continue
        cited = URL_RE.findall(text)
        if not cited:
            errs.append(f"{where}: '{field}' has no inline (https://...) citation")
        if sources is not None:
            for u in cited:
                if norm(u) not in sources:
                    errs.append(f"{where}: '{field}' cites URL not in dossier: {u}")
    return errs


def report_agreement(rows: list[dict], reference_csv: str):
    with open(reference_csv, newline="", encoding="utf-8") as f:
        ref = {r["id"].strip(): r["overall"].strip() for r in csv.DictReader(f)}
    matched = [(r["id"].strip(), r["overall"].strip(), ref.get(r["id"].strip()))
               for r in rows if r["id"].strip() in ref]
    if not matched:
        print("[INFO] No overlapping ids with reference")
        return
    hits = sum(1 for _, got, exp in matched if got == exp)
    print(f"[INFO] Agreement with {reference_csv}: {hits}/{len(matched)}")
    for rid, got, exp in matched:
        mark = "ok " if got == exp else "DIFF"
        print(f"       {mark} id={rid}: got {got}, expected {exp}")


def main(path: str, reference: str | None = None) -> int:
    if not os.path.exists(path):
        print(f"[FAIL] {path} not found")
        return 1
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        header = reader.fieldnames or []
        rows = list(reader)

    errors = []
    if header != EXPECTED_FIELDS:
        errors.append(f"header mismatch: expected {EXPECTED_FIELDS}, got {header}")
    if not rows:
        errors.append("no verdict rows")

    seen = set()
    for i, row in enumerate(rows, start=2):
        rid = (row.get("id") or "").strip()
        if rid in seen:
            errors.append(f"row {i}: duplicate id {rid}")
        seen.add(rid)
        errors.extend(validate_row(row, i))

    if reference:
        report_agreement(rows, reference)

    if errors:
        print(f"[FAIL] {len(errors)} problem(s) in {path}:")
        for e in errors:
            print(f"  - {e}")
        return 1
    print(f"[PASS] {path}: {len(rows)} verdict(s) valid and grounded")
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    ref = None
    if "--reference" in args:
        i = args.index("--reference")
        ref = args[i + 1] if i + 1 < len(args) else None
        args = args[:i] + args[i + 2:]
    sys.exit(main(args[0] if args else "stackgini-verdicts.csv", ref))
