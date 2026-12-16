"""
rms_preflight.py - checks run BEFORE geocoding / building the ACC+LOC files (pure Python, no Streamlit).

    issues = preflight(account, locations, inception, expiry)
    each issue: {"level": "error" | "warn" | "info", "where": "...", "msg": "..."}

'error'  = would produce a wrong / rejected import -> the app stops and asks you to fix it first
'warn'   = probably wrong, the app still lets you continue
'info'   = FYI
"""
from __future__ import annotations

import math
import re
import unicodedata
from datetime import date

US_STATE_CODES = {
    "AK", "AL", "AR", "AZ", "CA", "CO", "CT", "DC", "DE", "FL", "GA", "HI", "IA", "ID", "IL", "IN", "KS", "KY", "LA",
    "MA", "MD", "ME", "MI", "MN", "MO", "MS", "MT", "NC", "ND", "NE", "NH", "NJ", "NM", "NV", "NY", "OH", "OK", "OR",
    "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VA", "VT", "WA", "WI", "WV", "WY",
}
US_STATE_NAMES = {
    "ALASKA", "ALABAMA", "ARKANSAS", "ARIZONA", "CALIFORNIA", "COLORADO", "CONNECTICUT", "DISTRICT OF COLUMBIA",
    "DELAWARE", "FLORIDA", "GEORGIA", "HAWAII", "IOWA", "IDAHO", "ILLINOIS", "INDIANA", "KANSAS", "KENTUCKY",
    "LOUISIANA", "MASSACHUSETTS", "MARYLAND", "MAINE", "MICHIGAN", "MINNESOTA", "MISSOURI", "MISSISSIPPI", "MONTANA",
    "NORTH CAROLINA", "NORTH DAKOTA", "NEBRASKA", "NEW HAMPSHIRE", "NEW JERSEY", "NEW MEXICO", "NEVADA", "NEW YORK",
    "OHIO", "OKLAHOMA", "OREGON", "PENNSYLVANIA", "RHODE ISLAND", "SOUTH CAROLINA", "SOUTH DAKOTA", "TENNESSEE",
    "TEXAS", "UTAH", "VIRGINIA", "VERMONT", "WASHINGTON", "WISCONSIN", "WEST VIRGINIA", "WYOMING",
}

MONEY_FIELDS = ["Building Value", "Contents", "BI", "Site Limit", "Site Deductible", "Combined Limit",
                "Combined Deductible", "Buildings Deductible", "Contents Deductible", "BI deductible",
                "Floor Area (SQ FT)", "Current Replacement Cost", "Required Min $/sf", "Evaluated Building Value"]
COUNT_FIELDS = ["Number of Buildings", "Number of Stories", "Year Built (YYYY)", "Year Upgraded (YYYY)"]
LOC_TEXT_FIELDS = ["STREETNAME", "CITY", "COUNTY", "STATE", "ZIPCODE"]
ACC_TEXT_FIELDS = ["Layer Name", "Underwriter Initials", "Line of Business"]

_SOFT_OK = re.compile(r"^[A-Za-z0-9 .,\-_#/&'():+@]*$")
_ACCOUNT_OK = re.compile(r"^[A-Za-z0-9 ._\-]+$")


def _issue(level, where, msg):
    return {"level": level, "where": where, "msg": msg}


def _num(v):
    """-> (value, kind) with kind in {'ok','blank','bad'}."""
    if v is None:
        return None, "blank"
    if isinstance(v, str):
        if not v.strip():
            return None, "blank"
        try:
            f = float(v.replace(",", ""))
        except ValueError:
            return None, "bad"
        return (None, "bad") if math.isnan(f) or math.isinf(f) else (f, "ok")
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None, "bad"
    if math.isnan(f):
        return None, "blank"
    return (None, "bad") if math.isinf(f) else (f, "ok")


def _describe(ch):
    name = unicodedata.name(ch, f"U+{ord(ch):04X}")
    return f"{ch!r} ({name.lower()})"


def text_issues(where, label, value, strict_account=False):
    """Special-character checks for one text value."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return []
    t = str(value)
    out = []
    hard = sorted({ch for ch in t if ord(ch) < 32 or ord(ch) == 127 or ch == '"'})
    if hard:
        shown = ", ".join(repr(ch) for ch in hard)
        out.append(_issue("error", where, f"{label} contains characters that break the CSV import: {shown}. "
                                          "Remove them (line breaks and double quotes are the usual culprits)."))
    if strict_account:
        if t.strip() and not _ACCOUNT_OK.match(t):
            bad = sorted({ch for ch in t if not re.match(r"[A-Za-z0-9 ._\-]", ch)})
            out.append(_issue("warn", where, f"{label} has characters other than letters, digits, space . _ - "
                                              f"({', '.join(repr(c) for c in bad[:6])}). They are dropped from the "
                                              "portfolio name, which can make results harder to find."))
    elif not _SOFT_OK.match(t):
        bad = [ch for ch in dict.fromkeys(t) if not re.match(r"[A-Za-z0-9 .,\-_#/&'():+@]", ch) and ch not in hard]
        if bad:
            out.append(_issue("warn", where, f"{label} has special characters: {', '.join(_describe(c) for c in bad[:5])}. "
                                              "Pasted smart quotes, dashes and non-breaking spaces are the usual cause - "
                                              "retype them as plain characters."))
    if t != t.strip() and t.strip():
        out.append(_issue("info", where, f"{label} has leading/trailing spaces."))
    return out


def preflight(account: dict, locations: list, inception, expiry, today: date | None = None) -> list:
    """Run every check. `locations` = list of dicts (one per table row, keys as in the app's location table)."""
    today = today or date.today()
    out = []

    # ---------------- account ----------------
    key = str(account.get("Account Key", "") or "")
    if not key.strip():
        out.append(_issue("error", "Account", "Account Key is empty."))
    else:
        out += text_issues("Account", "Account Key", key, strict_account=True)
        if len(key.strip()) > 20:
            out.append(_issue("warn", "Account", f"Account Key is {len(key.strip())} characters; the portfolio name "
                                                  "is cut to 20, so the portfolio may not be unique to this account."))
    for f in ACC_TEXT_FIELDS:
        out += text_issues("Account", f, account.get(f))

    if not isinstance(inception, date) or not isinstance(expiry, date):
        out.append(_issue("error", "Account", "Inception / Expiry date is not a valid date."))
    else:
        days = (expiry - inception).days
        if days <= 0:
            out.append(_issue("error", "Account", f"Expiry date ({expiry:%d %b %Y}) must be AFTER the inception date "
                                                   f"({inception:%d %b %Y})."))
        elif days not in (364, 365, 366):
            out.append(_issue("info", "Account", f"Policy period is {days} days (not a standard year)."))

    for f in ("Premium", "Policy Limit", "Attachment", "Min Ded", "Max Ded"):
        v, k = _num(account.get(f))
        if k != "ok":
            out.append(_issue("error", "Account", f"{f} is not a number."))
        elif v < 0:
            out.append(_issue("error", "Account", f"{f} is negative."))
    share, k = _num(account.get("Share"))
    if k != "ok" or share <= 0:
        out.append(_issue("error", "Account", "Share must be greater than 0%."))
    mn, mx = _num(account.get("Min Ded"))[0], _num(account.get("Max Ded"))[0]
    if mn and mx and mn > mx:
        out.append(_issue("warn", "Account", "Min Ded is larger than Max Ded."))
    if (_num(account.get("Policy Limit"))[0] or 0) == 0:
        out.append(_issue("info", "Account", "Policy Limit is 0 (treated as no limit)."))

    # ---------------- locations ----------------
    rows = [(i + 1, r) for i, r in enumerate(locations or [])]
    used = [(n, r) for n, r in rows if str(r.get("STREETNAME") or "").strip()]
    if not used:
        out.append(_issue("error", "Locations", "No location has a Street Name - add at least one."))

    seen, unknown_con, unknown_occ = {}, 0, 0
    for n, r in rows:
        street = str(r.get("STREETNAME") or "").strip()
        if not street:
            has_data = any((_num(r.get(f))[0] or 0) > 0 for f in MONEY_FIELDS) or str(r.get("CITY") or "").strip()
            if has_data:
                out.append(_issue("warn", f"Row {n}", "has values but no Street Name - this row is ignored."))
            continue
        where = f"Row {n} ({street[:28]})"

        for f in LOC_TEXT_FIELDS:
            out += text_issues(where, f, r.get(f))

        city, st = str(r.get("CITY") or "").strip(), str(r.get("STATE") or "").strip()
        zp = str(r.get("ZIPCODE") or "").strip()
        if not st:
            out.append(_issue("warn", where, "STATE is blank - the geocoder will have to guess the state."))
        elif st.upper() not in US_STATE_CODES and st.upper() not in US_STATE_NAMES:
            out.append(_issue("warn", where, f"STATE '{st}' is not a US state code or name."))
        if not city and not zp:
            out.append(_issue("warn", where, "CITY and ZIPCODE are both blank - the geocode may be poor."))
        if zp:
            if re.fullmatch(r"\d{4}", zp):
                out.append(_issue("warn", where, f"ZIPCODE '{zp}' has 4 digits - a leading zero was probably lost "
                                                  f"(should it be 0{zp}?)."))
            elif not re.fullmatch(r"\d{5}(-\d{4})?", zp):
                out.append(_issue("warn", where, f"ZIPCODE '{zp}' is not a 5-digit (or 5+4) US ZIP."))

        vals = {}
        for f in MONEY_FIELDS + COUNT_FIELDS:
            v, kind = _num(r.get(f))
            if kind == "bad":
                out.append(_issue("error", where, f"{f} is not a number."))
            elif kind == "blank":
                if f in ("Building Value", "Contents", "BI"):
                    out.append(_issue("warn", where, f"{f} is blank - treated as 0."))
            elif v < 0:
                out.append(_issue("error", where, f"{f} is negative ({v:,.0f})."))
            vals[f] = v or 0.0

        tiv = vals["Building Value"] + vals["Contents"] + vals["BI"]
        if tiv <= 0:
            out.append(_issue("error", where, "Building, Contents and BI are all 0 - RMS would model zero loss."))
        elif max(vals["Site Deductible"], vals["Combined Deductible"]) > tiv:
            out.append(_issue("warn", where, "A deductible is larger than the location's total value."))
        yb = vals["Year Built (YYYY)"]
        if yb and not (1800 <= yb <= today.year + 1):
            out.append(_issue("warn", where, f"Year Built {yb:.0f} looks wrong (use 0 for unknown)."))
        yu = vals["Year Upgraded (YYYY)"]
        if yu and not (1800 <= yu <= today.year + 1):
            out.append(_issue("warn", where, f"Year Upgraded {yu:.0f} looks wrong (use 0 for none)."))
        if yb and yu and yu < yb:
            out.append(_issue("warn", where, "Year Upgraded is earlier than Year Built."))
        if vals["Number of Stories"] > 120:
            out.append(_issue("warn", where, f"Number of Stories ({vals['Number of Stories']:.0f}) looks too high."))

        if str(r.get("Construction", "")).strip().endswith("Unknown"):
            unknown_con += 1
        if str(r.get("Occupancy", "")).strip().endswith("Unknown"):
            unknown_occ += 1
        dup = (street.lower(), city.lower(), zp)
        if dup in seen:
            out.append(_issue("warn", where, f"is the same address as row {seen[dup]}."))
        else:
            seen[dup] = n

    if used and unknown_con:
        out.append(_issue("info", "Locations", f"{unknown_con} location(s) have Construction = Unknown."))
    if used and unknown_occ:
        out.append(_issue("info", "Locations", f"{unknown_occ} location(s) have Occupancy = Unknown."))

    order = {"error": 0, "warn": 1, "info": 2}
    out.sort(key=lambda i: order[i["level"]])
    return out


def summarize(issues: list) -> dict:
    return {lv: sum(1 for i in issues if i["level"] == lv) for lv in ("error", "warn", "info")}


_ICON = {"error": ":red[Error]", "warn": ":orange[Warning]", "info": ":gray[Note]"}


def issues_markdown(issues: list, levels=("error", "warn", "info")) -> str:
    """Markdown bullet list (dollar signs escaped so Streamlit doesn't treat them as LaTeX)."""
    lines = []
    for i in issues:
        if i["level"] in levels:
            lines.append(f"- {_ICON[i['level']]} **{i['where']}** - {i['msg']}".replace("$", "\\$"))
    return "\n".join(lines)
