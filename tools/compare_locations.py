#!/usr/bin/env python
"""
compare_locations.py - compare the 'Locations' sheets of two results workbooks, location by location.

Use it to see why two runs of the same account give different losses, for example one run that sent the app's
coordinates and one where RMS geocoded the addresses itself:

    python tools/compare_locations.py run_A.xlsx run_B.xlsx
    python tools/compare_locations.py run_A.xlsx run_B.xlsx --out differences.csv

For every location it reports how far apart the two points are, and whether the geocode resolution, soil,
liquefaction, landslide or 100-year MMI differ. Locations are matched on LocID, or on the street address when the
LocIDs do not line up. Only reads the workbooks; nothing is sent anywhere.
"""
from __future__ import annotations

import argparse
import csv
import math
import sys

from openpyxl import load_workbook

KEY_FIELDS = ["Geocoding Resolution", "soilDescription", "liquefactionDescription", "landslideDescription",
              "mmi100yr", "Admin1", "Admin2", "Postal Code", "CRESTA"]
FT_PER_M = 3.280839895
FAR_FT = 500.0


def read_locations(path: str) -> list[dict]:
    wb = load_workbook(path, read_only=True, data_only=True)
    if "Locations" not in wb.sheetnames:
        sys.exit(f"{path}: no 'Locations' sheet (tick 'Locations + Map' and hazard lookups when pulling results).")
    rows = wb["Locations"].iter_rows(values_only=True)
    head = [str(h or "").strip() for h in next(rows, [])]
    out = [dict(zip(head, r)) for r in rows if any(v not in (None, "") for v in r)]
    wb.close()
    return out


def _num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _txt(v) -> str:
    n = _num(v)
    if n is not None:
        return f"{n:g}"
    return str(v or "").strip()


def distance_ft(a: dict, b: dict):
    la1, lo1, la2, lo2 = (_num(a.get("Latitude")), _num(a.get("Longitude")),
                          _num(b.get("Latitude")), _num(b.get("Longitude")))
    if None in (la1, lo1, la2, lo2):
        return None
    p1, p2 = math.radians(la1), math.radians(la2)
    dp, dl = p2 - p1, math.radians(lo2 - lo1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6_371_008.8 * math.asin(min(1.0, math.sqrt(h))) * FT_PER_M


def _addr(d: dict) -> str:
    return " ".join(_txt(d.get(k)).upper() for k in ("Street Address", "City", "Postal Code"))


def pair_up(a_rows: list[dict], b_rows: list[dict]) -> list[tuple]:
    """[(a, b)] - by LocID when every LocID matches, else by address, else by row order."""
    for key in (lambda d: _txt(d.get("LocID")), _addr):
        a_map = {key(d): d for d in a_rows}
        b_map = {key(d): d for d in b_rows}
        if len(a_map) == len(a_rows) and set(a_map) == set(b_map) and all(a_map):
            return [(a_map[k], b_map[k]) for k in a_map]
    return list(zip(a_rows, b_rows))


def compare(a_rows: list[dict], b_rows: list[dict]) -> list[dict]:
    out = []
    for a, b in pair_up(a_rows, b_rows):
        d = distance_ft(a, b)
        diff = [f for f in KEY_FIELDS if _txt(a.get(f)) != _txt(b.get(f))]
        rec = {"LocID": _txt(a.get("LocID")), "Street Address": _txt(a.get("Street Address")),
               "City": _txt(a.get("City")), "Location TIV": _num(a.get("Location TIV")),
               "Distance (ft)": None if d is None else round(d, 1), "Differs in": ", ".join(diff)}
        for f in ["Latitude", "Longitude"] + KEY_FIELDS:
            rec[f"A {f}"], rec[f"B {f}"] = _txt(a.get(f)), _txt(b.get(f))
        out.append(rec)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("workbook_a")
    ap.add_argument("workbook_b")
    ap.add_argument("--out", help="also write every location's comparison to this CSV file")
    args = ap.parse_args()

    a_rows, b_rows = read_locations(args.workbook_a), read_locations(args.workbook_b)
    if len(a_rows) != len(b_rows):
        print(f"Note: A has {len(a_rows)} locations, B has {len(b_rows)} - only matching ones are compared.")
    recs = compare(a_rows, b_rows)

    far = [r for r in recs if (r["Distance (ft)"] or 0) > FAR_FT]
    differ = [r for r in recs if r["Differs in"]]
    tiv = sum(r["Location TIV"] or 0 for r in recs)
    tiv_differ = sum(r["Location TIV"] or 0 for r in differ)
    print(f"A: {args.workbook_a}\nB: {args.workbook_b}\n")
    print(f"Locations compared:                    {len(recs):,}")
    print(f"More than {FAR_FT:,.0f} ft apart:                 {len(far):,}")
    print(f"Resolution or hazard differs:          {len(differ):,}"
          + (f"  ({tiv_differ / tiv:.0%} of TIV)" if tiv else ""))
    for f in KEY_FIELDS:
        n = sum(1 for r in recs if f in r["Differs in"].split(", "))
        if n:
            print(f"   {f:<34} {n:,}")
    if differ:
        print("\nLargest locations that differ (by TIV):")
        for r in sorted(differ, key=lambda r: -(r["Location TIV"] or 0))[:15]:
            dist = "?" if r["Distance (ft)"] is None else f"{r['Distance (ft)']:,.0f} ft"
            bits = [f"{f}: {r['A ' + f] or '-'} -> {r['B ' + f] or '-'}" for f in r["Differs in"].split(", ")]
            print(f"  {r['LocID']:>5}  {r['Street Address'][:32]:<32} {dist:>10}  " + "; ".join(bits))
    if args.out:
        with open(args.out, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(recs[0].keys()) if recs else ["LocID"])
            w.writeheader()
            w.writerows(recs)
        print(f"\nWrote {args.out}")


if __name__ == "__main__":
    main()
