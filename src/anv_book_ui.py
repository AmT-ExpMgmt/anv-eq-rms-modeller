"""
anv_book_ui.py - the screen for one in-force portfolio: exposure, losses, accounts and locations, RDS events, Excel. The figures come from anv_book.
"""
from __future__ import annotations

import re
from datetime import datetime

import streamlit as st

from anv_book import split, workbook
from rms_results import EVENT_MAP, RP_LIST
from rms_results_ui import (C_BLUE, C_ORANGE, PERSP_LABEL, XLSX_MIME, _bar, _chart, _curves_chart, _e, _ep, _events_chart, _fmt, _kpis, _md, _pct, _sec, _stat, _table)
from rms_workbook import TARGET_RP

YEARS = ["Pre-1990", "1990-2000", "2000-2010", "2010-2020", "2020-2030", "Unknown"]
STORIES = ["1-2", "3-5", "6-10", ">10", "Unknown"]


def _stories(d) -> str:
    from rms_results import to_num
    n = to_num(d.get("# of Stories"))
    return "Unknown" if not n or n <= 0 else "1-2" if n <= 2 else "3-5" if n <= 5 else "6-10" if n <= 10 else ">10"


def _block(title: str, rows: list, tiv: float) -> None:
    aal = sum(r[3] for r in rows)
    trs = [[_e(k), f"{n:,}", _fmt(v, True), (_pct(v / tiv, 0) if tiv else "&ndash;", "", _bar(v / tiv if tiv else 0)),
            (_pct(a / aal, 0) if aal else "&ndash;", "", _bar(a / aal, "183,121,31") if aal else "")] for k, n, v, a in rows]
    _md(_sec(title) + _table(["", "Locs", "TIV", "% TIV", "% AAL"], trs, ["l", "r", "r", "r", "r"]))


def render_book(b: dict, title: str = "", key: str = "book") -> None:
    d, rows, tiv = b["data"], b["rows"], b["tiv"]
    cur = d.get("currencyCode") or "USD"
    _md(f'<div class="rms-head"><div class="rms-meta">' + " &nbsp;·&nbsp; ".join(_e(x) for x in (title, d.get("peril"), cur, d.get("engineVersion"), b["edm"], d.get("analysisName")) if x)
        + f'</div><div><span class="rms-pill">Analysis {_e(b["analysis_id"])}</span></div></div>')
    persps = [p for p in ("GR", "GU", "RL") if _ep(d, p, "OEP") or _ep(d, p, "AEP") or _stat(d, p)[0] is not None] or ["GR"]
    c1, c2, c3 = st.columns([2.4, 1.2, 1.4], vertical_alignment="bottom")
    persp = c1.radio("Perspective", persps, horizontal=True, key=f"{key}_persp", format_func=lambda x: PERSP_LABEL.get(x, x))
    ept = c2.radio("EP type", ["OEP", "AEP"], horizontal=True, key=f"{key}_ept")
    rp = c3.selectbox("Return period", RP_LIST, index=RP_LIST.index(TARGET_RP), key=f"{key}_rp", format_func=lambda x: f"1 in {x:,}")
    lp = "GU" if persp == "GU" else "GR"                                  # the perspective of the AAL by location (RMS gives it for these two)
    aal, sd, _cv = _stat(d, persp)
    curve = _ep(d, persp, ept)
    loss = curve[RP_LIST.index(rp)] if curve else None
    _md(_kpis([("Total insured value", _fmt(tiv, True) if rows else "&ndash;", cur, C_BLUE), ("Average annual loss", _fmt(aal, True), f"AAL · {persp}", C_BLUE),
               (f"1 in {rp:,} loss", _fmt(loss, True), f"{ept} · {persp}", C_BLUE)], "big"))
    prem = b["premium"]
    _md(_kpis([("Locations", f"{len(rows):,}" if rows else "&ndash;", f"{_fmt(tiv / len(rows), True)} on average" if rows else "", C_BLUE),
               ("Accounts", f"{len(b['accounts']):,}" if rows else "&ndash;", "in the analysed portfolio", C_BLUE),
               ("Blanket premium", _fmt(prem, True), "from the policies in RMS", C_BLUE),
               ("AAL to premium", _pct(aal / prem, 0) if aal is not None and prem else "&ndash;", persp, C_BLUE),
               ("AAL per 100 of TIV", f"{aal / tiv * 100:.3f}" if aal is not None and tiv else "&ndash;", persp, C_BLUE)]))
    if rows:
        k, _n, v, a = max((r for r in split(rows, "Admin2", lp, 10_000)), key=lambda r: r[2])
        tot = sum(x["AAL_" + lp] for x in rows)
        say = f"<b>{_e(k)}</b> county holds {v / tiv:.0%} of the TIV" + (f" and {a / tot:.0%} of the AAL" if tot else "") + "." if tiv and k != "Unknown" else ""
        if len(b["accounts"]) > 10 and tiv:
            say += f" The ten largest accounts hold {sum(x['TIV'] for x in b['accounts'][:10]) / tiv:.0%} of the TIV."
        if say:
            _md(f'<div class="rms-say">{say}</div>')
    if b["notes"]:
        with st.expander(f"Notes ({len(b['notes'])})"):
            for n in b["notes"]:
                st.caption(n)

    t1, t2, t3, t4, t5 = st.tabs(["Exposure", "EP curve", "Accounts and locations", "RDS events", "Export"])
    with t1:
        if not rows:
            st.info("No exposure was read for this analysis - see the notes above.")
        else:
            st.caption(f"AAL shares are {'ground-up' if lp == 'GU' else 'gross'}.")
            for pair in ((("County", "Admin2"), ("CRESTA", "CRESTA")), (("Construction", "Construction Name"), ("Occupancy", "Occupancy Name"))):
                for col, (t, f) in zip(st.columns(2), pair):
                    with col:
                        _block(t, split(rows, f, lp), tiv)
            for col, (t, f, o) in zip(st.columns(3), (("Year built", "Year Built Band", YEARS), ("Stories", _stories, STORIES), ("Geocode resolution", "Geocoding Resolution", None))):
                with col:
                    _block(t, split(rows, f, lp, order=o), tiv)
    with t2:
        oep, aep = _ep(d, persp, "OEP"), _ep(d, persp, "AEP")
        curves = {n: v for n, v in (("OEP", oep), ("AEP", aep)) if v}
        if curves:
            _chart(_curves_chart(curves, {"OEP": C_BLUE, "AEP": C_ORANGE}))
            trs = [[f"1 in {r:,}", _fmt(oep[j] if oep else None), _fmt(aep[j] if aep else None)] for j, r in enumerate(RP_LIST)]
            trs += [[("AAL (pure premium)", "b", ""), (_fmt(aal), "b", ""), (_fmt(aal), "b", "")], ["Std dev", _fmt(sd), _fmt(sd)]]
            _md(_table(["Return period", "OEP", "AEP"], trs, ["l", "r", "r"], ["hl" if r == rp else "" for r in RP_LIST] + ["", ""]))
        else:
            st.info("RMS returned no EP curve for this perspective.")
    with t3:
        if rows:
            who = {a["id"]: a["number"] or a["id"] for a in b["accounts"]}
            top = b["accounts"][:10]
            _md(_sec("Ten largest accounts", "by TIV") + _table(
                ["Account", "Name", "Locs", "TIV", "% TIV", "Premium", "AAL", "AAL to premium"],
                [[_e(a["number"] or a["id"]), _e(a["name"]), f"{a['locations']:,}", _fmt(a["TIV"], True), (_pct(a["TIV"] / tiv, 1) if tiv else "&ndash;", "", _bar(a["TIV"] / tiv if tiv else 0)),
                  _fmt(a["premium"], True), _fmt(a["AAL_" + lp], True), _pct(a["AAL_" + lp] / a["premium"], 0) if a["premium"] else "&ndash;"] for a in top],
                ["l", "l", "r", "r", "r", "r", "r", "r"]))
            for t, f in (("Ten largest locations by TIV", "Location TIV"), ("Ten locations with the most AAL", "AAL_" + lp)):
                _md(_sec(t) + _table(
                    ["Account", "Address", "Construction", "Occupancy", "Year", "TIV", "AAL"],
                    [[_e(who.get(r["account"], "")), _e(", ".join(str(x) for x in (r["Street Address"], r["City"], r["Postal Code"]) if x)), _e(r["Construction Name"]), _e(r["Occupancy Name"]),
                      "Unknown" if str(r["Year Built"] or "") in ("", "0", "9999") else _e(r["Year Built"]), _fmt(r["Location TIV"], True), _fmt(r["AAL_" + lp], True)]
                     for r in sorted(rows, key=lambda r: -(r[f] or 0))[:10]], ["l", "l", "l", "l", "r", "r", "r"]))
        else:
            st.info("No exposure was read for this analysis - see the notes above.")
    with t4:
        ev = sorted(((EVENT_MAP[k], v) for k, v in b["rds"].items()), key=lambda x: -x[1])
        if ev:
            c1, c2 = st.columns([2, 3])
            with c1:
                _md(_sec("Realistic disaster scenarios", "gross loss") + _table(["Event", "Loss"], [[_e(n), (_fmt(v, True), "", _bar(v / ev[0][1]))] for n, v in ev], ["l", "r"]))
            with c2:
                _chart(_events_chart(ev))
        else:
            st.info("None of the tracked RDS events has a gross loss for this portfolio.")
    with t5:
        st.caption("Summary, EP curves, every account and location with its AAL, the splits and the RDS events.")
        if "xlsx" not in b:
            b["xlsx"] = workbook(b)
        st.download_button("Download the portfolio (.xlsx)", data=b["xlsx"], mime=XLSX_MIME, key=f"{key}_xlsx",
                           file_name=f"{re.sub(r'[^A-Za-z0-9._-]+', '_', b['edm'] or 'portfolio')}_{b['analysis_id']}_{datetime.now():%Y%m%d}.xlsx")
