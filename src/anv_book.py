"""
anv_book.py - the in-force portfolio on its own (no Streamlit): what is in it and what its analysis says. After RMS Controller's exposure report.

    read_book(http, creds, analysis_id, edm_name)  -> everything the screen shows (kept in memory: an analysis does not change once it has run)
    split(rows, field, persp)                      -> TIV, locations and AAL by one field
    workbook(book)                                 -> the tables as an Excel file

WHAT IT COVERS.  The accounts of the ONE portfolio that was analysed, not the whole EDM: an EDM can hold the same accounts in several portfolios.
The portfolio's accounts are asked of RMS; if it does not say, the accounts with a loss are used, and the notes say so.
PREMIUM.  The blanket premiums of the policies. If an account holds the same premium on every one of several perils it is counted once.
"""
from __future__ import annotations

import io
import threading
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime

import pandas as pd

from rms_results import (EVENT_MAP, LOC_HEADERS, RP_LIST, Creds, Http, _as_list, _json, build_location_row, fetch_analysis_data, fetch_meta, gj, gobj, gv,
                         pull_rds, resolve_exposure_id, resolve_inforce_analysis, riskdata_base, to_num)

PAGE = 1000
KEEP = 6                                       # books kept in memory
_BOOKS: dict = {}
_LOCK = threading.Lock()


def held(host: str, analysis_id: str) -> dict | None:
    return _BOOKS.get((host, str(analysis_id)))


def _paged(http: Http, c: Creds, url: str, ident, count=None) -> tuple:
    """Every row of a list, each once. Goes on until a page brings nothing new, so a server that sends smaller pages than asked is followed.
    -> (rows, what went wrong)."""
    out, seen, size, offset = [], set(), PAGE, 0
    while True:
        r = http.get(f"{url}{'&' if '?' in url else '?'}limit={size}&offset={offset}", c.riskdata_key)
        if r.status == 400 and size > 100 and not out:
            size = 100
            continue
        if r.status != 200:
            return out, f"HTTP {r.status}" + (f" after {len(out):,} rows" if out else "")
        page = [it for it in _as_list(_json(r.text)) if isinstance(it, dict)]
        new = [it for it in page if ident(it) not in seen]
        seen.update(ident(it) for it in new)
        out += new
        if count:
            count(len(out))
        if not new:
            return out, ""
        offset += len(page)


def _loc_id(lw) -> str:
    return gj(gobj(gobj(lw, "location"), "property"), "locationId")


def _policy(it: dict) -> dict:
    raw = gobj(it, "policy") or it
    acc = gobj(raw, "account")
    prem = gv(raw, "blanketPremium")
    if isinstance(prem, dict):
        prem = gv(prem, "amount") if gv(prem, "amount") is not None else gv(prem, "value")
    peril = gv(raw, "peril") or gv(raw, "policyType") or gv(raw, "perilCode")
    if isinstance(peril, dict):
        peril = gj(peril, "name") or gj(peril, "code")
    return {"account": gj(raw, "accountId") or gj(it, "accountId") or gj(acc, "accountId") or gj(acc, "id"), "number": gj(raw, "policyNumber"),
            "id": gj(raw, "policyId") or gj(raw, "id"), "peril": str(peril or "").upper(), "premium": to_num(prem)}


def premiums(policies: list) -> tuple:
    """-> ({account id: premium}, how many accounts had the same premium on several perils, counted once)."""
    by: dict = {}
    for p in policies:
        if p["premium"] is not None:
            d = by.setdefault(p["account"], {})
            d[p["peril"]] = d.get(p["peril"], 0.0) + p["premium"]
    out, once = {}, 0
    for a, d in by.items():
        same = len(d) > 1 and max(d.values()) > 0 and max(d.values()) - min(d.values()) <= 0.005
        once += same
        out[a] = max(d.values()) if same else sum(d.values())
    return out, once


def read_book(http: Http, c: Creds, analysis_id: str, edm_name: str = "", tick=None, fresh: bool = False) -> dict:
    """Read one portfolio analysis and its exposure. tick(text) is called from this thread while it works. Raises RuntimeError if the analysis
    itself cannot be read; anything else that is missing is said in book['notes']."""
    tick = tick or (lambda _t: None)
    if not fresh and held(c.host, analysis_id):
        return held(c.host, analysis_id)
    tick("Reading the analysis")
    aid = str(resolve_inforce_analysis(http, c, str(analysis_id))["analysisId"])
    meta = fetch_meta(http, c, aid)
    if not meta:
        raise RuntimeError(f"RMS has no analysis {aid}, or would not describe it.")
    edm = gj(meta, "exposureName") or edm_name
    kind, pid = gj(meta, "exposureResourceType").upper(), gj(meta, "exposureResourceId")
    exp = resolve_exposure_id(http, c, edm) if edm else ""
    notes: list = []
    base = f"{riskdata_base(c)}/exposures/{exp}"
    seen = {"n": 0}
    dbg: list = []
    none = ([], "")

    def aal(p):
        return _paged(http, c, f"{riskdata_base(c)}/analyses/{aid}/location-aal?perspectiveCode={p}&sort=aal%20DESC", lambda it: gj(it, "locationId"))
    with ThreadPoolExecutor(max_workers=8) as pool:
        f_data = pool.submit(fetch_analysis_data, http, c, aid, ("GU", "GR", "RL"), meta)
        f_rds = pool.submit(pull_rds, http, c, aid, gj(meta, "appAnalysisId"), "", dbg)
        f_aal = {p: pool.submit(aal, p) for p in ("GR", "GU")}
        if exp:
            f_loc = pool.submit(_paged, http, c, f"{base}/locations", _loc_id, lambda n: seen.update(n=n))
            f_ports = pool.submit(_paged, http, c, f"{base}/portfolios", lambda it: gj(it, "portfolioId") or gj(it, "id"))
            f_own = pool.submit(_paged, http, c, f"{base}/portfolios/{pid}/accounts", lambda it: gj(it, "accountId") or gj(it, "id")) if pid else None
            f_pol = pool.submit(_paged, http, c, f"{base}/policies", lambda it: _policy(it)["id"] or str(it))
            fs = [f for f in (f_data, f_rds, *f_aal.values(), f_loc, f_ports, f_own, f_pol) if f is not None]
        else:
            fs = [f_data, f_rds, *f_aal.values()]
        while wait(fs, timeout=0.4).not_done:
            tick(f"Reading the exposure: {seen['n']:,} locations" if seen["n"] else "Reading the exposure and the results")
        data, (_l, rds) = f_data.result(), f_rds.result()
        aals = {p: f.result() for p, f in f_aal.items()}
        locs, loc_err = f_loc.result() if exp else none
        ports, _perr = f_ports.result() if exp else none
        own_rows, own_err = f_own.result() if exp and f_own else none
        pols, pol_err = f_pol.result() if exp else none
    if not data:
        raise RuntimeError(f"Could not read the results of analysis {aid}.")

    if not exp:
        notes.append(f"The EDM {edm or 'behind this analysis'} was not found, so only the results are shown." + (" Grouped analyses have no exposure of their own." if not edm else ""))
    elif loc_err:
        notes.append(f"The locations could not all be read ({loc_err}), so the exposure is too low.")
    by_loc = {p: {gj(it, "locationId"): to_num(gv(it, "aal")) or 0.0 for it in rows} for p, (rows, _e) in aals.items()}
    for p, (_rows, err) in aals.items():
        if err:
            notes.append(f"The {'gross' if p == 'GR' else 'ground-up'} AAL by location could not be read in full ({err}), so the AAL shares are not complete.")
    if dbg and dbg[-1][5] != 200:
        notes.append(f"The RDS events could not be read (HTTP {dbg[-1][5]}).")

    rows = []
    for lw in locs:
        d = dict(zip(LOC_HEADERS, build_location_row(lw, None, "", {})))
        lid = _loc_id(lw)
        d.update(id=lid, account=gj(gobj(gobj(lw, "location"), "property"), "accountId"), AAL_GR=by_loc["GR"].get(lid, 0.0), AAL_GU=by_loc["GU"].get(lid, 0.0))
        rows.append(d)
    info = {gj(a, "accountId") or gj(a, "id"): {"number": gj(a, "accountNumber"), "name": gj(a, "accountName")} for a in own_rows}
    if exp and rows and kind not in ("", "PORTFOLIO", "8017"):
        notes.append("This is not a portfolio analysis, so the exposure below is the whole EDM.")
    elif rows and info and not own_err:
        rows = [d for d in rows if d["account"] in info]
        if not rows:
            notes.append("RMS returned no locations for the accounts of this portfolio.")
    elif rows and len(ports) > 1:
        hit = {d["account"] for d in rows if d["AAL_GR"] or d["AAL_GU"]}
        rows = [d for d in rows if d["account"] in hit] if hit else rows
        notes.append("RMS did not list the portfolio's accounts, so the exposure covers " +
                     ("the accounts with a loss in this analysis." if hit else f"the whole EDM ({len(ports)} portfolios); accounts in more than one are counted twice."))

    accts: dict = {}
    for d in rows:
        a = accts.setdefault(d["account"], {"id": d["account"], "number": "", "name": "", "locations": 0, "TIV": 0.0, "AAL_GR": 0.0, "AAL_GU": 0.0, "premium": None,
                                            **info.get(d["account"], {})})
        a["locations"] += 1
        a["TIV"] += d["Location TIV"] or 0.0
        a["AAL_GR"] += d["AAL_GR"]
        a["AAL_GU"] += d["AAL_GU"]
    mine = [p for p in map(_policy, pols) if p["account"] in accts]
    premium = None
    if exp and rows:
        by_acc, once = premiums(mine)
        if pol_err:
            notes.append(f"The policies could not be read in full ({pol_err}), so there is no premium.")
        elif not by_acc:
            notes.append("RMS returned no blanket premium for these accounts.")
        else:
            premium = sum(by_acc.values())
            for k, v in by_acc.items():
                accts[k]["premium"] = v
            if len(by_acc) < len(accts):
                notes.append(f"{len(accts) - len(by_acc):,} account(s) have no premium in RMS.")
            if once:
                notes.append(f"{once:,} account(s) hold the same premium on several perils; it is counted once.")

    # the layers of one account are separate RMS accounts on the same locations: their TIV is in the total more than once
    first, again = {}, 0.0
    for d in rows:
        k = (str(d["Street Address"] or "").strip().lower(), str(d["Postal Code"] or "").strip(), d["Location TIV"])
        if k[0] and k[2] and first.setdefault(k, d["account"]) != d["account"]:
            again += k[2]
    tiv = sum(d["Location TIV"] or 0.0 for d in rows)
    if again:
        notes.append(f"{again / 1e6:,.1f}M of the TIV ({again / tiv:.0%}) is at an address, with the same value, that is also in another account (layers of one account, say). "
                     "The total counts it each time.")
    pp = (data["statsDict"].get("GR") or (None,))[0]
    placed = sum(d["AAL_GR"] for d in rows)
    if rows and pp and not aals["GR"][1] and abs(placed - pp) > 0.02 * pp:
        notes.append(f"The AAL of these locations adds up to {placed / pp:.0%} of the analysis total.")
    book = {"analysis_id": aid, "app_id": gj(meta, "appAnalysisId"), "edm": edm, "data": data, "rds": rds, "rows": rows, "notes": notes, "tiv": tiv, "premium": premium,
            "accounts": sorted(accts.values(), key=lambda a: -a["TIV"]), "read_at": datetime.now().strftime("%d/%m/%Y %H:%M")}
    with _LOCK:
        for k in {str(analysis_id), aid}:
            _BOOKS.pop((c.host, k), None)
            _BOOKS[(c.host, k)] = book
        while len(_BOOKS) > KEEP:
            _BOOKS.pop(next(iter(_BOOKS)))
    return book


def split(rows: list, field, persp: str = "GR", top: int = 8, order: list | None = None) -> list:
    """[(label, locations, TIV, AAL)] by one field (a column name, or a function of the row): the largest `top` by TIV and the rest as 'Other',
    or every one of `order` that occurs."""
    acc: dict = {}
    for d in rows:
        k = str((field(d) if callable(field) else d.get(field)) or "").strip() or "Unknown"
        a = acc.setdefault(k, [0, 0.0, 0.0])
        a[0] += 1
        a[1] += d["Location TIV"] or 0.0
        a[2] += d["AAL_GU" if persp == "GU" else "AAL_GR"]
    out = [(k, *v) for k, v in acc.items()]
    if order:
        return sorted(out, key=lambda r: order.index(r[0]) if r[0] in order else len(order))
    out.sort(key=lambda r: -r[2])
    if len(out) > top + 1:
        rest = out[top:]
        out = out[:top] + [(f"Other ({len(rest)})", *(sum(r[i] for r in rest) for i in (1, 2, 3)))]
    return out


def workbook(b: dict) -> bytes:
    """The tables behind the screen. Text is written as text: a name that starts with '=' does not become a formula."""
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    d = b["data"]
    first = [("Analysis", d["analysisName"]), ("Analysis ID", b["analysis_id"]), ("App ID", b["app_id"]), ("EDM", b["edm"]), ("Peril", d["peril"]), ("Currency", d["currencyCode"]),
             ("Run on", str(d["createDate"])[:10]), ("Read on", b["read_at"]), ("TIV", b["tiv"]), ("Locations", len(b["rows"])), ("Accounts", len(b["accounts"])),
             ("Blanket premium", b["premium"])]
    for p in ("GR", "GU", "RL"):
        s = d["statsDict"].get(p) or (None, None, None)
        first += [(f"AAL {p}", s[0]), (f"Std deviation {p}", s[1])]
    ep = pd.DataFrame({"Return period": RP_LIST, **{k.replace("_", " "): v for k, v in d["epDict"].items()}})
    cols = ["LocID", "Location Name", "Street Address", "City", "Postal Code", "Admin2", "Admin1", "CRESTA", "Latitude", "Longitude", "Geocoding Resolution", "Construction Name",
            "Occupancy Name", "# of Stories", "Year Built", "Location TIV", "AAL_GR", "AAL_GU"]
    num = {a["id"]: a["number"] or a["id"] for a in b["accounts"]}
    sheets = {"Summary": pd.DataFrame(first, columns=["Item", "Value"]), "EP": ep,
              "Accounts": pd.DataFrame([{"Account": a["number"] or a["id"], "Name": a["name"], "Locations": a["locations"], "TIV": a["TIV"], "Blanket premium": a["premium"],
                                         "AAL gross": a["AAL_GR"], "AAL ground-up": a["AAL_GU"]} for a in b["accounts"]]),
              "Locations": pd.DataFrame([{"Account": num.get(r["account"], ""), **{k: r.get(k) for k in cols}} for r in sorted(b["rows"], key=lambda r: -(r["Location TIV"] or 0))]),
              "RDS events": pd.DataFrame([(EVENT_MAP[k], k, v) for k, v in b["rds"].items()], columns=["Event", "Event ID", "Gross loss"]),
              "Notes": pd.DataFrame({"Note": b["notes"]})}
    for title, f in (("Counties", "Admin2"), ("Construction", "Construction Name"), ("Occupancy", "Occupancy Name"), ("Year built", "Year Built Band")):
        sheets[title] = pd.DataFrame(split(b["rows"], f, top=10_000), columns=[title, "Locations", "TIV", "AAL gross"])
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        for name, df in sheets.items():
            df = df.map(lambda v: ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v) if len(df) else df
            df.to_excel(w, sheet_name=name, index=False)
            ws = w.sheets[name]
            ws.freeze_panes = "A2"
            for j, col in enumerate(df.columns, 1):
                ws.column_dimensions[ws.cell(1, j).column_letter].width = min(46, max(12, len(str(col)) + 3, *(len(str(v)) + 2 for v in df[col].head(60)), 12))
            for line in ws.iter_rows(min_row=2):
                for cell in line:
                    if cell.data_type == "f":
                        cell.data_type = "s"
                    elif isinstance(cell.value, float) and abs(cell.value) >= 1000:
                        cell.number_format = "#,##0"
    return buf.getvalue()
