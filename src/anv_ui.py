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

import time

import pandas as pd
import streamlit as st

import anv_locations as L
import anv_rms as A
from anv_ref import CONSTRUCTION, OCCUPANCY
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
        base = {k: v for k, v in (mem.get("mapping") or {}).items() if v in raw.columns}
        suggest = {**{k: "" for k in L.FIELD_KEYS}, **base}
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
    for g in ["Address", "Values", "Risk details", "Terms"]:
        fields = [f for f in L.FIELD_KEYS if L.FIELD_GROUP[f] == g]
        wrap = st.expander("Terms - limits and deductibles (optional)", expanded=False) if g == "Terms" else st.container()
        with wrap:
            if g != "Terms":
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
    for field in ("Construction", "Occupancy"):
        un = L.unresolved_values(raw, mapping, field)
        if not un:
            continue
        saved = ((mem or {}).get("value_maps") or {}).get(field, {})
        options = [d for _c, d in (CONSTRUCTION if field == "Construction" else OCCUPANCY)]
        with st.expander(f"{field}: check how {len(un)} value{'s' if len(un) != 1 else ''} in your file were matched",
                         expanded=True):
            st.caption("These are not an exact ATC description or code, so the closest match was guessed. Change any that "
                       "are wrong - anything left as Unknown is modelled with unknown " + field.lower() + ".")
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
    load = c4.button("Reload" if ss.get(k_rows) else "Load EDMs", key=f"{prefix}_load",
                     type="primary" if not ss.get(k_rows) else "secondary", width="stretch")
    if load or (ss.get(k_rows) is None and ss.get(f"{prefix}_auto", True)):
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
    st.caption((f"{len(view):,} of {n_anv:,} ANV EDMs ({len(rows):,} EDMs in RMS in all - use *Show all EDMs* to see the rest)"
                if not show_all else f"{len(view):,} of {len(rows):,} EDMs") + " - newest first. Select one to look inside it.")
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

    st.markdown(f"#### {ename}")
    cache = ss.setdefault(f"{prefix}_detail", {})
    d = cache.get(eid)
    r1, r2 = st.columns([1, 5])
    if r1.button("Refresh", key=f"{prefix}_refresh_{eid}", help="Read this EDM again from RMS") or d is None:
        with _pp_spinner("Reading the EDM from RMS..."):
            d = {"portfolios": [], "accounts": {}, "analyses": [], "errors": []}
            try:
                d["portfolios"] = A.list_portfolios(http, creds, eid)
                for p in d["portfolios"][:12]:
                    try:
                        d["accounts"][p["portfolio_id"]] = A.list_accounts(http, creds, eid, p["portfolio_id"])
                    except Exception as exc:                                      # noqa: BLE001
                        d["errors"].append(f"Accounts of portfolio {p['name']}: {exc}")
            except Exception as exc:                                              # noqa: BLE001
                d["errors"].append(str(exc))
            try:
                d["analyses"] = A.list_analyses_for_edm(http, creds, ename)
            except Exception as exc:                                              # noqa: BLE001
                d["errors"].append(str(exc))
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

# Shared seismic loading indicator for bundled workflows.
from contextlib import contextmanager as _pp_contextmanager
@_pp_contextmanager
def _pp_spinner(message):
    import streamlit as _pp_st
    slot = _pp_st.empty()
    slot.markdown('<div class="pp-seismogram pp-live" role="status"><div class="pp-wave-title"><span>Processing</span><strong>Working</strong></div><div class="pp-wave-frame"><div class="pp-trace"><svg viewBox="0 0 720 80" preserveAspectRatio="none" aria-hidden="true"><path class="pp-wave-ink" d="M0.0 40.0 L0.8 40.0 L1.6 40.0 L2.4 40.0 L3.2 40.0 L4.0 40.0 L4.8 40.0 L5.6 40.0 L6.4 40.0 L7.2 40.0 L8.0 40.0 L8.8 40.0 L9.6 40.0 L10.4 40.0 L11.2 40.0 L12.0 40.0 L12.8 40.0 L13.6 40.0 L14.4 40.0 L15.2 40.0 L16.0 40.0 L16.8 40.0 L17.6 40.0 L18.4 40.0 L19.2 40.0 L20.0 40.0 L20.8 40.0 L21.6 40.0 L22.4 40.0 L23.2 40.0 L24.0 40.0 L24.8 40.0 L25.6 40.0 L26.4 40.0 L27.2 40.0 L28.0 40.0 L28.8 40.0 L29.6 40.0 L30.4 40.0 L31.2 40.0 L32.0 40.0 L32.8 40.0 L33.6 40.0 L34.4 40.0 L35.2 40.0 L36.0 40.0 L36.8 40.0 L37.6 40.0 L38.4 40.0 L39.2 40.0 L40.0 40.0 L40.8 40.0 L41.6 40.0 L42.4 40.0 L43.2 40.0 L44.0 40.0 L44.8 40.0 L45.7 40.0 L46.5 40.0 L47.3 40.0 L48.1 40.0 L48.9 40.0 L49.7 40.0 L50.5 40.0 L51.3 40.0 L52.1 40.0 L52.9 40.0 L53.7 40.0 L54.5 40.0 L55.3 40.0 L56.1 40.0 L56.9 40.0 L57.7 40.0 L58.5 40.0 L59.3 40.0 L60.1 40.0 L60.9 40.0 L61.7 40.0 L62.5 40.0 L63.3 40.0 L64.1 40.0 L64.9 40.0 L65.7 40.0 L66.5 40.0 L67.3 40.0 L68.1 40.0 L68.9 40.0 L69.7 40.0 L70.5 40.0 L71.3 40.0 L72.1 40.0 L72.9 40.0 L73.7 40.0 L74.5 40.0 L75.3 40.0 L76.1 40.0 L76.9 40.0 L77.7 40.0 L78.5 40.0 L79.3 40.0 L80.1 40.0 L80.9 40.0 L81.7 40.0 L82.5 40.0 L83.3 40.0 L84.1 40.4 L84.9 40.4 L85.7 40.2 L86.5 39.7 L87.3 36.4 L88.1 39.5 L88.9 43.2 L89.7 39.8 L90.5 37.8 L91.3 38.4 L92.1 38.9 L92.9 44.5 L93.7 43.1 L94.5 36.9 L95.3 40.9 L96.1 42.6 L96.9 38.0 L97.7 38.0 L98.5 39.8 L99.3 41.6 L100.1 42.9 L100.9 40.2 L101.7 36.5 L102.5 40.9 L103.3 43.1 L104.1 39.2 L104.9 39.2 L105.7 41.3 L106.5 41.3 L107.3 40.6 L108.1 38.9 L108.9 37.7 L109.7 44.2 L110.5 45.5 L111.3 38.5 L112.1 38.1 L112.9 40.4 L113.7 41.9 L114.5 41.0 L115.3 35.3 L116.1 39.9 L116.9 42.5 L117.7 42.7 L118.5 39.6 L119.3 33.1 L120.1 41.0 L120.9 41.6 L121.7 42.2 L122.5 36.7 L123.3 42.2 L124.1 41.1 L124.9 42.1 L125.7 36.6 L126.5 40.5 L127.3 41.5 L128.1 44.8 L128.9 41.0 L129.7 35.8 L130.5 39.4 L131.3 39.7 L132.1 39.8 L132.9 40.8 L133.7 38.9 L134.5 41.4 L135.4 41.3 L136.2 37.0 L137.0 34.3 L137.8 39.7 L138.6 44.3 L139.4 41.7 L140.2 36.8 L141.0 38.9 L141.8 42.6 L142.6 42.7 L143.4 41.4 L144.2 38.8 L145.0 40.9 L145.8 40.1 L146.6 36.5 L147.4 36.1 L148.2 37.9 L149.0 40.4 L149.8 40.2 L150.6 38.3 L151.4 39.0 L152.2 41.2 L153.0 39.3 L153.8 36.4 L154.6 36.5 L155.4 40.3 L156.2 42.4 L157.0 40.9 L157.8 38.5 L158.6 40.5 L159.4 42.0 L160.2 41.2 L161.0 38.9 L161.8 37.8 L162.6 40.7 L163.4 41.0 L164.2 39.2 L165.0 37.8 L165.8 39.0 L166.6 40.6 L167.4 40.8 L168.2 40.5 L169.0 39.0 L169.8 40.2 L170.6 40.1 L171.4 41.3 L172.2 42.2 L173.0 42.1 L173.8 42.0 L174.6 41.8 L175.4 40.1 L176.2 39.4 L177.0 39.8 L177.8 41.0 L178.6 38.1 L179.4 38.5 L180.2 39.6 L181.0 41.6 L181.8 40.8 L182.6 40.0 L183.4 40.3 L184.2 42.1 L185.0 41.3 L185.8 39.3 L186.6 37.3 L187.4 39.8 L188.2 40.8 L189.0 40.2 L189.8 38.3 L190.6 42.0 L191.4 43.3 L192.2 39.0 L193.0 33.4 L193.8 36.9 L194.6 41.1 L195.4 40.5 L196.2 36.7 L197.0 33.6 L197.8 38.7 L198.6 39.6 L199.4 37.5 L200.2 37.4 L201.0 43.0 L201.8 43.3 L202.6 41.7 L203.4 37.1 L204.2 41.1 L205.0 45.0 L205.8 42.5 L206.6 38.4 L207.4 38.8 L208.2 44.9 L209.0 40.4 L209.8 33.9 L210.6 36.1 L211.4 41.2 L212.2 39.6 L213.0 41.4 L213.8 32.7 L214.6 34.7 L215.4 38.2 L216.2 41.8 L217.0 42.0 L217.8 39.3 L218.6 42.4 L219.4 43.2 L220.2 39.4 L221.0 37.8 L221.8 38.8 L222.6 43.8 L223.4 41.9 L224.2 35.0 L225.1 36.2 L225.9 39.3 L226.7 42.5 L227.5 39.8 L228.3 37.1 L229.1 40.4 L229.9 43.5 L230.7 41.7 L231.5 38.6 L232.3 39.1 L233.1 41.6 L233.9 43.0 L234.7 40.5 L235.5 36.7 L236.3 38.0 L237.1 38.1 L237.9 37.4 L238.7 36.8 L239.5 38.7 L240.3 42.0 L241.1 41.8 L241.9 39.5 L242.7 37.5 L243.5 39.8 L244.3 41.6 L245.1 40.3 L245.9 38.5 L246.7 38.1 L247.5 41.3 L248.3 41.8 L249.1 39.6 L249.9 39.2 L250.7 40.5 L251.5 41.0 L252.3 39.8 L253.1 39.4 L253.9 39.6 L254.7 41.5 L255.5 40.9 L256.3 40.2 L257.1 42.2 L257.9 41.9 L258.7 40.0 L259.5 37.9 L260.3 38.0 L261.1 41.3 L261.9 43.2 L262.7 40.8 L263.5 38.4 L264.3 38.3 L265.1 40.4 L265.9 40.4 L266.7 39.5 L267.5 38.8 L268.3 40.9 L269.1 41.5 L269.9 39.7 L270.7 36.8 L271.5 39.0 L272.3 42.1 L273.1 42.3 L273.9 40.0 L274.7 39.6 L275.5 40.1 L276.3 38.6 L277.1 36.2 L277.9 36.1 L278.7 41.2 L279.5 41.9 L280.3 39.1 L281.1 37.6 L281.9 39.3 L282.7 41.8 L283.5 39.1 L284.3 38.5 L285.1 39.1 L285.9 39.8 L286.7 42.8 L287.5 39.0 L288.3 38.4 L289.1 39.8 L289.9 43.5 L290.7 41.1 L291.5 37.5 L292.3 38.5 L293.1 38.5 L293.9 37.3 L294.7 39.1 L295.5 39.5 L296.3 41.2 L297.1 41.2 L297.9 39.1 L298.7 37.0 L299.5 39.1 L300.3 41.0 L301.1 40.3 L301.9 38.5 L302.7 37.2 L303.5 40.1 L304.3 39.7 L305.1 38.4 L305.9 38.8 L306.7 41.7 L307.5 41.9 L308.3 39.2 L309.1 38.7 L309.9 38.5 L310.7 39.3 L311.5 41.1 L312.3 41.1 L313.1 40.3 L313.9 40.9 L314.7 39.6 L315.6 40.6 L316.4 37.5 L317.2 41.1 L318.0 41.0 L318.8 42.6 L319.6 40.2 L320.4 38.0 L321.2 41.6 L322.0 40.0 L322.8 40.5 L323.6 41.1 L324.4 40.2 L325.2 39.8 L326.0 39.2 L326.8 36.3 L327.6 36.3 L328.4 41.0 L329.2 41.7 L330.0 38.9 L330.8 37.0 L331.6 39.0 L332.4 40.8 L333.2 40.0 L334.0 37.1 L334.8 39.3 L335.6 42.0 L336.4 42.4 L337.2 39.2 L338.0 37.7 L338.8 42.6 L339.6 43.0 L340.4 39.6 L341.2 38.7 L342.0 41.7 L342.8 40.0 L343.6 37.7 L344.4 38.0 L345.2 40.2 L346.0 41.0 L346.8 42.8 L347.6 40.7 L348.4 38.5 L349.2 40.2 L350.0 39.9 L350.8 40.3 L351.6 38.5 L352.4 40.8 L353.2 40.7 L354.0 40.6 L354.8 37.3 L355.6 38.7 L356.4 40.1 L357.2 40.2 L358.0 41.1 L358.8 39.4 L359.6 39.5 L360.4 40.7 L361.2 41.5 L362.0 39.6 L362.8 39.0 L363.6 38.5 L364.4 39.7 L365.2 40.0 L366.0 41.0 L366.8 40.0 L367.6 39.0 L368.4 38.2 L369.2 38.6 L370.0 38.8 L370.8 39.3 L371.6 40.0 L372.4 39.5 L373.2 39.5 L374.0 40.0 L374.8 41.1 L375.6 40.3 L376.4 39.4 L377.2 39.8 L378.0 39.6 L378.8 39.3 L379.6 40.5 L380.4 39.6 L381.2 39.4 L382.0 39.8 L382.8 38.8 L383.6 40.0 L384.4 40.2 L385.2 39.5 L386.0 40.1 L386.8 39.1 L387.6 40.0 L388.4 39.7 L389.2 40.2 L390.0 39.9 L390.8 40.3 L391.6 39.7 L392.4 39.9 L393.2 40.4 L394.0 40.1 L394.8 40.1 L395.6 40.1 L396.4 40.1 L397.2 40.0 L398.0 40.0 L398.8 40.4 L399.6 40.4 L400.4 40.2 L401.2 40.1 L402.0 40.7 L402.8 40.2 L403.6 40.5 L404.4 40.5 L405.3 40.2 L406.1 40.6 L406.9 39.7 L407.7 40.1 L408.5 40.6 L409.3 39.7 L410.1 39.8 L410.9 40.4 L411.7 39.8 L412.5 40.1 L413.3 40.1 L414.1 39.5 L414.9 39.9 L415.7 41.0 L416.5 40.5 L417.3 38.8 L418.1 40.4 L418.9 40.8 L419.7 37.1 L420.5 39.7 L421.3 44.5 L422.1 40.4 L422.9 34.1 L423.7 34.1 L424.5 37.0 L425.3 38.7 L426.1 47.0 L426.9 37.4 L427.7 31.6 L428.5 38.9 L429.3 36.3 L430.1 38.5 L430.9 44.4 L431.7 31.5 L432.5 37.0 L433.3 31.0 L434.1 21.9 L434.9 32.0 L435.7 23.3 L436.5 34.5 L437.3 29.7 L438.1 29.8 L438.9 34.9 L439.7 26.6 L440.5 39.8 L441.3 23.0 L442.1 35.0 L442.9 22.8 L443.7 36.8 L444.5 30.2 L445.3 44.4 L446.1 44.2 L446.9 42.9 L447.7 34.4 L448.5 34.4 L449.3 29.5 L450.1 53.7 L450.9 47.2 L451.7 46.8 L452.5 54.2 L453.3 38.8 L454.1 20.5 L454.9 26.9 L455.7 46.5 L456.5 61.7 L457.3 73.6 L458.1 68.4 L458.9 53.6 L459.7 42.6 L460.5 41.6 L461.3 51.2 L462.1 54.9 L462.9 52.1 L463.7 39.0 L464.5 28.4 L465.3 34.2 L466.1 45.5 L466.9 40.4 L467.7 46.3 L468.5 69.9 L469.3 52.8 L470.1 39.6 L470.9 33.0 L471.7 17.1 L472.5 30.2 L473.3 28.3 L474.1 51.6 L474.9 51.2 L475.7 38.8 L476.5 41.8 L477.3 20.5 L478.1 31.3 L478.9 42.8 L479.7 38.9 L480.5 42.6 L481.3 50.5 L482.1 30.8 L482.9 19.6 L483.7 23.8 L484.5 44.6 L485.3 62.7 L486.1 62.7 L486.9 40.0 L487.7 27.3 L488.5 21.2 L489.3 27.4 L490.1 44.3 L490.9 54.6 L491.7 52.2 L492.5 42.9 L493.3 32.4 L494.1 26.1 L494.9 23.5 L495.8 32.0 L496.6 52.1 L497.4 65.0 L498.2 61.3 L499.0 46.5 L499.8 29.1 L500.6 18.0 L501.4 21.0 L502.2 29.1 L503.0 45.2 L503.8 57.4 L504.6 56.1 L505.4 41.6 L506.2 26.0 L507.0 30.4 L507.8 44.5 L508.6 54.2 L509.4 42.8 L510.2 34.1 L511.0 37.6 L511.8 32.3 L512.6 24.3 L513.4 47.3 L514.2 49.3 L515.0 53.1 L515.8 50.8 L516.6 33.6 L517.4 35.1 L518.2 25.9 L519.0 37.4 L519.8 43.2 L520.6 43.7 L521.4 52.7 L522.2 42.0 L523.0 34.2 L523.8 40.5 L524.6 43.4 L525.4 40.2 L526.2 42.5 L527.0 38.9 L527.8 36.7 L528.6 31.9 L529.4 33.2 L530.2 35.7 L531.0 41.7 L531.8 46.8 L532.6 45.5 L533.4 45.2 L534.2 42.7 L535.0 36.7 L535.8 30.0 L536.6 39.2 L537.4 44.7 L538.2 39.7 L539.0 45.9 L539.8 34.7 L540.6 41.3 L541.4 33.9 L542.2 42.4 L543.0 46.7 L543.8 43.2 L544.6 43.7 L545.4 37.7 L546.2 29.5 L547.0 27.4 L547.8 36.2 L548.6 45.4 L549.4 48.4 L550.2 50.0 L551.0 47.1 L551.8 42.3 L552.6 38.3 L553.4 37.7 L554.2 37.7 L555.0 39.0 L555.8 39.1 L556.6 39.8 L557.4 38.2 L558.2 31.9 L559.0 35.5 L559.8 47.8 L560.6 49.7 L561.4 47.5 L562.2 47.0 L563.0 36.9 L563.8 35.8 L564.6 37.3 L565.4 35.6 L566.2 44.2 L567.0 42.7 L567.8 47.5 L568.6 38.1 L569.4 40.8 L570.2 36.2 L571.0 43.3 L571.8 42.8 L572.6 42.3 L573.4 40.3 L574.2 32.7 L575.0 34.4 L575.8 29.5 L576.6 40.7 L577.4 41.0 L578.2 47.7 L579.0 45.7 L579.8 41.0 L580.6 37.8 L581.4 32.4 L582.2 39.6 L583.0 36.2 L583.8 44.6 L584.6 39.4 L585.5 43.1 L586.3 37.1 L587.1 40.0 L587.9 39.6 L588.7 43.8 L589.5 46.0 L590.3 38.2 L591.1 39.3 L591.9 35.5 L592.7 28.3 L593.5 33.7 L594.3 43.1 L595.1 45.8 L595.9 43.6 L596.7 42.1 L597.5 41.5 L598.3 38.6 L599.1 39.5 L599.9 41.7 L600.7 44.3 L601.5 44.3 L602.3 42.5 L603.1 37.6 L603.9 33.7 L604.7 35.0 L605.5 42.0 L606.3 48.7 L607.1 45.2 L607.9 42.9 L608.7 41.4 L609.5 34.8 L610.3 37.7 L611.1 34.8 L611.9 44.3 L612.7 40.9 L613.5 45.2 L614.3 45.5 L615.1 35.4 L615.9 35.7 L616.7 39.9 L617.5 44.0 L618.3 45.9 L619.1 45.9 L619.9 42.6 L620.7 38.2 L621.5 37.0 L622.3 40.2 L623.1 41.2 L623.9 44.7 L624.7 47.4 L625.5 46.9 L626.3 36.1 L627.1 35.0 L627.9 35.8 L628.7 35.6 L629.5 44.0 L630.3 42.9 L631.1 44.5 L631.9 43.2 L632.7 35.3 L633.5 38.8 L634.3 43.1 L635.1 42.5 L635.9 42.3 L636.7 41.6 L637.5 40.3 L638.3 36.2 L639.1 36.5 L639.9 41.5 L640.7 44.9 L641.5 49.0 L642.3 46.9 L643.1 47.0 L643.9 42.4 L644.7 39.1 L645.5 37.7 L646.3 37.1 L647.1 38.8 L647.9 40.9 L648.7 42.2 L649.5 39.0 L650.3 36.0 L651.1 36.3 L651.9 45.3 L652.7 47.7 L653.5 44.3 L654.3 41.0 L655.1 40.7 L655.9 37.5 L656.7 33.2 L657.5 38.6 L658.3 46.9 L659.1 45.4 L659.9 44.7 L660.7 44.2 L661.5 43.2 L662.3 40.4 L663.1 37.2 L663.9 43.0 L664.7 45.7 L665.5 41.1 L666.3 34.6 L667.1 30.7 L667.9 31.4 L668.7 37.5 L669.5 45.2 L670.3 48.4 L671.1 48.3 L671.9 43.4 L672.7 39.0 L673.5 36.8 L674.3 37.0 L675.2 42.1 L676.0 43.3 L676.8 41.9 L677.6 38.0 L678.4 36.7 L679.2 38.7 L680.0 39.1 L680.8 41.3 L681.6 45.6 L682.4 41.2 L683.2 39.4 L684.0 34.3 L684.8 33.5 L685.6 32.6 L686.4 41.7 L687.2 42.8 L688.0 44.8 L688.8 47.6 L689.6 43.4 L690.4 36.5 L691.2 34.4 L692.0 34.0 L692.8 37.1 L693.6 39.4 L694.4 38.9 L695.2 40.4 L696.0 40.6 L696.8 40.3 L697.6 40.3 L698.4 47.3 L699.2 47.8 L700.0 44.9 L700.8 43.6 L701.6 35.5 L702.4 34.0 L703.2 38.3 L704.0 38.2 L704.8 44.7 L705.6 48.8 L706.4 47.0 L707.2 42.4 L708.0 38.2 L708.8 38.7 L709.6 40.1 L710.4 43.9 L711.2 43.5 L712.0 41.2 L712.8 37.4 L713.6 33.0 L714.4 34.5 L715.2 40.7 L716.0 41.7 L716.8 46.6 L717.6 45.5 L718.4 36.9 L719.2 35.2 L720.0 32.3"/></svg></div></div></div>', unsafe_allow_html=True)
    try:
        with _pp_st.spinner(message):
            yield
    finally:
        slot.empty()
