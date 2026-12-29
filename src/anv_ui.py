"""
anv_ui.py - reusable screens for the ANV EQ Quote Desk (Streamlit):

    location_import_panel(...)   paste from Excel / upload an SOV, map the columns, hand back a locations table
    render_edm_browser(...)      look through EDMs already in RMS (ANV ones by default), their portfolios, accounts and
                                 analyses; pull results, run again, replace the locations, start a new quote in the EDM,
                                 or empty it

Both are self-contained: they take plain values, keep their own state under a key prefix, and return what the user
asked for.  The caller (streamlit_app) decides what to do with it.
"""
from __future__ import annotations

import html
import time
from contextlib import contextmanager

import pandas as pd
import streamlit as st

import anv_locations as L
import anv_rms as A
from anv_style import wave_markup
from rms_results import Creds, Http

NONE_OPT = "(not in my file)"
CORE_SHOW = ["LOCNAME", "STREETNAME", "CITY", "STATE", "ZIPCODE", "Building Value", "Contents", "BI", "Construction", "Occupancy",
             "Number of Stories", "Year Built (YYYY)", "Floor Area (SQ FT)"]
DEDUCTIBLES = ["Site Deductible", "Combined Deductible", "Buildings Deductible", "Contents Deductible", "BI deductible"]


def _money(v) -> str:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "-"
    a = abs(v)
    return f"{v / 1e9:,.2f}B" if a >= 1e9 else f"{v / 1e6:,.2f}M" if a >= 1e6 else f"{v:,.0f}"


# ====================================================================================================================
# 1. LOCATIONS: paste / upload / map
# ====================================================================================================================
def _mapping_ui(raw: pd.DataFrame, header_found: bool, key: str, memory_path, current_rows: int):
    """Mapping + preview for one raw table.  -> {'df', 'mode'} when the user presses a button, else None."""
    if raw is None or raw.empty:
        return None
    sig = L.layout_signature(raw.columns)
    mem = L.load_memory(memory_path).get(sig) if memory_path else None
    remembered = bool(mem)
    if mem:
        suggest = L.remembered_mapping(mem, raw.columns)
    else:
        suggest = L.suggest_mapping(raw.columns, positional=not header_found)
    matched = sum(1 for v in suggest.values() if v)

    st.caption(f"Read **{len(raw):,}** rows and **{len(raw.columns)}** columns."
               + (" Column layout recognised from last time." if remembered else
                  f" {matched} columns were matched automatically - check them below."
                  + ("" if header_found else " (No header row was found, so the columns are taken in this order: "
                                              "street, city, state, ZIP, building, contents, BI, construction, "
                                              "occupancy, year built, stories.)")))
    with st.expander("Preview of your data", expanded=False):
        st.dataframe(raw.head(8), hide_index=True, width="stretch")

    opts = [NONE_OPT] + list(raw.columns)
    mapping = {}
    for g in ["Address", "Values", "Risk details", "Terms", "Modifiers"]:
        fields = [f for f in L.FIELD_KEYS if L.FIELD_GROUP[f] == g]
        n_on = sum(1 for f in fields if suggest.get(f))
        fold = {"Terms": "Terms - limits and deductibles (optional)", "Modifiers": "Secondary modifiers and sprinklers (optional)"}.get(g)
        wrap = st.expander(fold + (f" - {n_on} matched" if n_on else ""), expanded=False) if fold else st.container()
        with wrap:
            if not fold:
                st.markdown(f"**{g}**")
            cols = st.columns(3 if g != "Address" else 5)
            for i, f in enumerate(fields):
                cur = suggest.get(f, "")
                idx = opts.index(cur) if cur in opts else 0
                pick = cols[i % len(cols)].selectbox(L.FIELD_LABEL[f], opts, index=idx, key=f"{key}_map_{sig}_{f}")
                mapping[f] = "" if pick == NONE_OPT else pick

    problems = []
    if not mapping.get("STREETNAME"):
        problems.append("No street address column is selected - locations cannot be geocoded without one.")
    if not any(mapping.get(f) for f in ("Building Value", "Contents", "BI")):
        problems.append("No value column (building, contents or BI) is selected.")
    used = [v for v in mapping.values() if v]
    dups = sorted({v for v in used if used.count(v) > 1})
    if dups:
        problems.append("The same column is used for more than one field: " + ", ".join(dups) + ".")
    for p in problems:
        st.warning(p)

    value_maps = {}
    for field in L.SELECT_FIELDS:
        un = L.unresolved_values(raw, mapping, field)
        if not un:
            continue
        saved = ((mem or {}).get("value_maps") or {}).get(field, {})
        options = [d for _c, d in L.SELECT_FIELDS[field]]
        atc = field in ("Construction", "Occupancy")
        with st.expander(f"{field}: check how {len(un)} value{'s' if len(un) != 1 else ''} in your file were matched",
                         expanded=True):
            st.caption("These are not an exact ATC description or code, so the closest match was guessed. Change any that "
                       "are wrong - anything left as Unknown is modelled with unknown " + field.lower() + "." if atc else
                       "A number is read as the RMS code. Text that is not one of the options is left as shown here - pick the right "
                       "one if it is wrong.")
            tbl = pd.DataFrame({"Your value": [u[0] for u in un], "Rows": [u[1] for u in un],
                                "Treat as": [saved.get(u[0], u[2]) for u in un]})
            ed = st.data_editor(
                tbl, hide_index=True, width="stretch", key=f"{key}_vm_{field}_{sig}", disabled=["Your value", "Rows"],
                column_config={"Treat as": st.column_config.SelectboxColumn(options=options, required=True)})
            value_maps[field] = {r["Your value"]: r["Treat as"] for _i, r in ed.iterrows()}

    built = L.build_locations(raw, mapping, value_maps)
    s = L.frame_summary(built)
    flags = []
    if s["no_zip"]:
        flags.append(f"{s['no_zip']} without a ZIP")
    if s["no_state"]:
        flags.append(f"{s['no_state']} without a state")
    if s["no_value"]:
        flags.append(f"{s['no_value']} with no value")
    if s["no_street"]:
        flags.append(f"{s['no_street']} with values but no street (a totals line?)")
    if s["review"]:
        flags.append(f"{s['review']} flagged to review the value (below the minimum $/sq ft)")
    st.markdown(f"**{s['rows']:,} locations** · total value **{_money(s['tiv'])}**" + (" · " + ", ".join(flags) if flags else ""))
    if len(built):
        show = [c for c in CORE_SHOW if c in built.columns]
        at = show.index("BI") + 1
        show[at:at] = [c for c in DEDUCTIBLES if mapping.get(c)]             # beside the values, so they are in view
        show += [c for c in L.FIELD_KEYS if L.FIELD_GROUP[c] == "Modifiers" and mapping.get(c)]
        st.dataframe(built[show].head(10), hide_index=True, width="stretch",
                     column_config={c: st.column_config.NumberColumn(step=0.0001, format="%g") for c in DEDUCTIBLES})

    remember = st.checkbox("Remember this column layout for next time", value=True, key=f"{key}_remember_{sig}")
    out = None
    can = len(built) > 0 and not problems
    if current_rows > 0:
        b1, b2, _ = st.columns([2.2, 2, 3])
        if b1.button(f"Add {len(built):,} to the locations already in the quote", key=f"{key}_add_{sig}", disabled=not can,
                     type="primary"):
            out = {"df": built, "mode": "add"}
        if b2.button(f"Replace the quote's {current_rows:,} with these", key=f"{key}_rep_{sig}", disabled=not can):
            out = {"df": built, "mode": "replace"}
    else:
        if st.button(f"Use these {len(built):,} locations", key=f"{key}_use_{sig}", disabled=not can, type="primary"):
            out = {"df": built, "mode": "replace"}
    if out and remember and memory_path:
        L.save_memory(memory_path, sig, mapping, value_maps)
    return out


def location_import_panel(*, key: str, memory_path, current_rows: int):
    """Paste / upload.  -> {'df': DataFrame, 'mode': 'add' | 'replace'} when the user chose to load, else None."""
    t_paste, t_file = st.tabs(["Paste from Excel", "Upload an SOV file"])
    result = None
    with t_paste:
        st.caption("In Excel, select the rows (include the header row if you have one), copy, and paste below. "
                   "Order does not matter when there is a header row.")
        txt = st.text_area("Pasted rows", key=f"{key}_paste", height=150, label_visibility="collapsed",
                           placeholder="Address\tCity\tState\tZIP\tBuilding\tContents\tBI\t...")
        if txt.strip():
            raw, hdr = L.parse_pasted(txt)
            if raw.empty:
                st.warning("Nothing readable was found in what was pasted.")
            else:
                result = _mapping_ui(raw, hdr, f"{key}_p", memory_path, current_rows) or result
    with t_file:
        up = st.file_uploader("SOV file (.xlsx or .csv)", type=["xlsx", "xlsm", "csv", "txt"], key=f"{key}_file")
        if up is not None:
            data = up.getvalue()
            try:
                sheets = L.sheet_names(data, up.name)
                sheet = st.selectbox("Sheet", sheets, key=f"{key}_sheet") if len(sheets) > 1 else (sheets[0] if sheets else None)
                _df0, _s, auto_hdr = L.read_sov(data, up.name, sheet=sheet)
                hdr_row = auto_hdr
                if sheets:
                    hdr_row = int(st.number_input("Header row", min_value=1, max_value=200, value=int(auto_hdr),
                                                  step=1, key=f"{key}_hdr_{up.name}_{sheet}",
                                                  help="The row that holds the column names (found automatically)."))
                raw, _s, _h = L.read_sov(data, up.name, sheet=sheet, header_row=hdr_row)
            except Exception as exc:                                             # noqa: BLE001
                raw = None
                st.error(f"Could not read that file: {exc}")
            if raw is not None:
                if raw.empty:
                    st.warning("No rows were found under that header row.")
                else:
                    result = _mapping_ui(raw, True, f"{key}_f", memory_path, current_rows) or result
    return result


# ====================================================================================================================
# 2. EDM BROWSER
# ====================================================================================================================
def _pick_row(df: pd.DataFrame, key: str, height: int):
    ev = st.dataframe(df, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
                      key=key, height=height)
    sel = list(getattr(getattr(ev, "selection", None), "rows", []) or [])
    return sel[0] if sel else None


def _clear_edm_panel(http, creds, ename: str, eid: str, ports: list, prefix: str, cache: dict) -> None:
    """Confirm + delete every portfolio (and its accounts) in the EDM. Same call as the Excel's 'Delete Portfolios'."""
    if not ports:
        st.caption("This EDM has no portfolios - nothing to delete.")
        return
    names = ", ".join(f"{p['name'] or p['number']} ({p['portfolio_id']})" for p in ports[:12]) + (" ..." if len(ports) > 12 else "")
    st.warning(f"This permanently deletes **all {len(ports)} portfolio(s)** and the accounts and locations in them from "
               f"**{ename}**: {names}. It cannot be undone.")
    ok = st.checkbox(f"Yes, delete all {len(ports)} portfolio(s) from {ename}", key=f"{prefix}_clr_ok_{eid}")
    if st.button("Delete all portfolios", key=f"{prefix}_clr_go_{eid}", disabled=not ok, type="primary"):
        box = st.status("Deleting the portfolios...", expanded=True)
        res = A.delete_portfolios(http, creds, eid, [p["portfolio_id"] for p in ports], log=box.write)
        bad = [r for r in res if not r[1]]
        if bad:
            box.update(label=f"{len(bad)} delete(s) failed - nothing more was changed", state="error")
            return
        gone = A.wait_portfolios_gone(http, creds, eid, [p["portfolio_id"] for p in ports], timeout=300,
                                      tick=lambda s, n: box.update(label=f"RMS is deleting... {n} left ({s}s)"))
        box.update(label=("The EDM is empty." if gone else "RMS is still deleting - refresh in a minute."),
                   state="complete" if gone else "error")
        cache.pop(eid, None)
        if gone:
            st.rerun()


def render_edm_browser(*, host: str, risk_key: str, verify: bool, library_edms: set, prefix: str = "edmb"):
    """Look through RMS.  -> a request dict when the user presses an action button, else None:
       {'action': 'open' | 'run' | 'update' | 'newquote', 'edm_name', 'exposure_id', 'portfolio_id', 'portfolio_name',
        'portfolio_number', 'account_id', 'account_number', 'analysis_id', 'analysis_name', 'clear_first'}"""
    ss = st.session_state
    if not risk_key:
        st.warning("The Risk Data key is not set - add RISKDATA_API_KEY (Posit Connect: Vars tab) or paste it on the Settings page.")
        return None
    creds = Creds(host=host, riskdata_key=risk_key, riskmodeler_key=risk_key, verify=verify)
    http = Http(verify)
    k_rows, k_at = f"{prefix}_rows", f"{prefix}_at"

    c1, c2, c3, c4 = st.columns([3, 1.5, 1.4, 1.3])
    q = c1.text_input("Search EDMs", key=f"{prefix}_q", placeholder="Part of the EDM name, e.g. 25M_1234 or Y26",
                      label_visibility="collapsed")
    show_all = c2.toggle("Show all EDMs", key=f"{prefix}_showall", help="Off: only the ANV quote EDMs (EDM-ANV_...).")
    only_lib = c3.checkbox("Only my library", key=f"{prefix}_onlylib")
    first = ss.get(k_rows) is None and ss.get(f"{prefix}_auto", True)            # the first visit loads the list by itself
    load = c4.button("Reload" if first or ss.get(k_rows) else "Load EDMs", key=f"{prefix}_load",
                     type="secondary" if first or ss.get(k_rows) else "primary", width="stretch")
    if load or first:
        ss[f"{prefix}_auto"] = False
        with _pp_spinner("Listing the EDMs in RMS (this can take a few seconds)..."):
            try:
                ss[k_rows] = A.list_exposures(http, creds)
                ss[k_at] = time.time()
                ss.pop(f"{prefix}_err", None)
            except Exception as exc:                                              # noqa: BLE001
                ss[f"{prefix}_err"] = str(exc)
                ss[k_rows] = []
    if ss.get(f"{prefix}_err"):
        st.error(ss[f"{prefix}_err"])
    rows = ss.get(k_rows) or []
    if not rows:
        if not ss.get(f"{prefix}_err"):
            st.info("No EDMs found.")
        return None

    ql = (q or "").strip().lower()
    n_anv = sum(1 for r in rows if A.is_anv_edm(r["name"]))
    view = [r for r in rows if (not ql or ql in r["name"].lower() or ql == r["exposure_id"])
            and (show_all or A.is_anv_edm(r["name"]))
            and (not only_lib or r["name"].lower() in library_edms)]
    st.caption((f"{len(view):,} of {n_anv:,} ANV EDMs" if not show_all else f"{len(view):,} of {len(rows):,} EDMs") + ", newest first. Select one to look inside.")
    df = pd.DataFrame([{"EDM": r["name"], "Created": r["created"], "Owner": r["owner"],
                        "In my library": "yes" if r["name"].lower() in library_edms else "", "ID": r["exposure_id"]}
                       for r in view[:1500]])
    if df.empty:
        st.info("Nothing matches that search." + ("" if show_all else " Switch on *Show all EDMs* to look beyond the ANV ones."))
        return None
    if not df["Created"].astype(bool).any():
        df = df.drop(columns=["Created"])
    if not df["Owner"].astype(bool).any():
        df = df.drop(columns=["Owner"])
    idx = _pick_row(df, f"{prefix}_tbl", height=int(min(38 + 35 * len(df), 330)))
    if len(view) > 1500:
        st.caption("Only the newest 1,500 matches are shown - narrow the search to see older ones.")
    if idx is None:
        return None
    edm = view[idx]
    eid, ename = edm["exposure_id"], edm["name"]

    st.markdown(f'<div class="h-sec">{html.escape(ename)}</div>', unsafe_allow_html=True)
    cache = ss.setdefault(f"{prefix}_detail", {})
    d = cache.get(eid)
    r1, r2 = st.columns([1, 5])
    if r1.button("Refresh", key=f"{prefix}_refresh_{eid}", help="Read this EDM again from RMS") or d is None:
        with _pp_spinner("Reading the EDM from RMS..."):
            d = A.read_edm(http, creds, eid, ename)
            cache[eid] = d
    for e in d["errors"]:
        st.warning(e)

    # ---- portfolio / account ----
    ports = d["portfolios"]
    pf = acct = None
    if ports:
        labels = [f"{p['name'] or p['number'] or p['portfolio_id']}  (portfolio {p['portfolio_id']})" for p in ports]
        pi = st.selectbox("Portfolio", range(len(ports)), format_func=lambda i: labels[i], key=f"{prefix}_pf_{eid}")
        pf = ports[pi]
        accts = d["accounts"].get(pf["portfolio_id"], [])
        if accts:
            adf = pd.DataFrame([{"Account": a["number"] or a["name"], "Account ID": a["account_id"],
                                 "Locations": a["locations"], "TIV": _money(a["tiv"]), "Created": a["created"]} for a in accts])
            st.markdown("**Accounts in this portfolio**")
            st.dataframe(adf, hide_index=True, width="stretch", height=int(min(38 + 35 * len(adf), 200)))
            if len(accts) > 1:
                st.caption("More than one account means the locations were imported more than once. The app reads the newest "
                           "account (highest ID); 'Replace the locations' removes the older ones.")
            acct = accts[-1]
        else:
            st.caption("No accounts listed for this portfolio.")
        if len(ports) > 1:
            st.caption(f"{len(ports)} portfolios in this EDM - one per layer when the quote has more than one layer.")
    else:
        st.caption("No portfolios found in this EDM.")

    # ---- analyses ----
    an = d["analyses"]
    sel_an = None
    st.markdown("**Analyses run on this EDM**")
    show_every = st.checkbox("Show every analysis (including marginal-impact groups)", key=f"{prefix}_all_{eid}")
    an_view = [a for a in an if show_every or a["kind"] in ("Quote analysis", "Portfolio analysis")] or an
    if an_view:
        andf = pd.DataFrame([{"Analysis ID": a["analysis_id"], "Name": a["name"], "Peril": a["peril"],
                              "Created": a["created"], "Type": a["kind"], "By": a["user"]} for a in an_view])
        ai = _pick_row(andf, f"{prefix}_an_{eid}", height=int(min(38 + 35 * len(andf), 240)))
        sel_an = an_view[ai] if ai is not None else an_view[0]
        st.caption(("Selected: " if ai is not None else "Newest is used unless you pick one: ")
                   + f"{sel_an['name']} (analysis {sel_an['analysis_id']})")
    else:
        st.caption("No analyses have been run on this EDM yet.")

    base = {"edm_name": ename, "exposure_id": eid,
            "portfolio_id": pf["portfolio_id"] if pf else "", "portfolio_name": (pf["name"] if pf else ""),
            "portfolio_number": (pf["number"] if pf else ""),
            "account_id": acct["account_id"] if acct else "", "account_number": (acct["number"] if acct else ""),
            "analysis_id": sel_an["analysis_id"] if sel_an else "", "analysis_name": sel_an["name"] if sel_an else "",
            "clear_first": False}
    st.markdown("**What do you want to do?**")
    b1, b2, b3 = st.columns(3)
    out = None
    if b1.button("View / pull results", key=f"{prefix}_act_open_{eid}", type="primary", width="stretch",
                 disabled=not sel_an, help="Pull the selected analysis from RMS (with marginal impact) and keep it in your library."):
        out = {**base, "action": "open"}
    if b2.button("Run the analysis again", key=f"{prefix}_act_run_{eid}", width="stretch", disabled=not pf,
                 help="Geocode + hazard and the earthquake analysis on this portfolio, then pull the results."):
        out = {**base, "action": "run"}
    if b3.button("Replace the locations", key=f"{prefix}_act_upd_{eid}", width="stretch", disabled=not (pf and acct),
                 help="The account is bound and the locations have changed: load them, edit, and replace them in this EDM."):
        out = {**base, "action": "update"}
    with st.expander("New quote in this EDM, or empty this EDM"):
        st.caption("Use this EDM for a new quote (the quote is entered as usual and imported into this EDM), or delete what is in it.")
        n1, n2 = st.columns([2, 1.4])
        wipe = n1.checkbox(f"Delete all {len(ports)} portfolio(s) in this EDM first" if ports else "Delete all portfolios first (there are none)",
                           key=f"{prefix}_wipe_{eid}", disabled=not ports,
                           help="Done at the moment of import, after the new quote is ready - not before.")
        if n2.button("Start a new quote in this EDM", key=f"{prefix}_act_new_{eid}", width="stretch"):
            out = {**base, "action": "newquote", "clear_first": bool(wipe and ports)}
        st.markdown("---")
        _clear_edm_panel(http, creds, ename, eid, ports, prefix, cache)
    return out


@contextmanager
def _pp_spinner(message: str):
    """The seismograph while RMS is being read (the same one as the rest of the app)."""
    slot = st.empty()
    slot.markdown(wave_markup(label=message.rstrip(".")), unsafe_allow_html=True)
    try:
        yield
    finally:
        slot.empty()
