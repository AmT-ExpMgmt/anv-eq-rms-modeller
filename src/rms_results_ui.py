"""
rms_results_ui.py - results screens for the PacificPoint DIC Quote Desk.

    render_pull_panel(...)   options + "Pull results" button + automatic grouping poll  (-> session res_state)
    render_results(state)    the results screen for ANY finished state - live or loaded from the library
    summarize(state)         one-line facts for the account library
"""
from __future__ import annotations

import html as _html
import math
from datetime import datetime

import pandas as pd
import streamlit as st

try:
    import altair as alt
except Exception:                                   # noqa: BLE001
    alt = None

from rms_results import (Creds, Http, RP_LIST, EVENT_MAP, advance_grouping, pull_quote_stage, to_num,
                         _norm_locnum, resolve_exposure_id, account_from_edm)
from rms_workbook import (build_workbook, layer_summary_rows, breakdown_data, top_data, hazard_tier,
                          _category_rows, _stories_rows, HAZ_LEVEL_ORDER, SOIL_ORDER, STORIES_ORDER,
                          YEAR_ORDER, RESOLUTION_ORDER, FLOOD_KEY_ITEMS, TARGET_RP)

try:
    from rms_pdf import build_report_pdf
except Exception:                                   # noqa: BLE001  (the PDF is optional - never break the page)
    build_report_pdf = None

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MMI_ORDER = ["Extreme", "Violent", "Severe", "Very Strong", "Strong", "Moderate", "Light", "Weak",
             "Not Felt", "Unknown"]
PERSP_LABEL = {"GR": "Gross (GR)", "GU": "Ground-up (GU)", "RL": "RL"}
C_BLUE, C_GREEN, C_ORANGE, C_RED = "#1F3A5F", "#2E7D5B", "#B7791F", "#B23A48"

_CSS = """
.rms-head{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;flex-wrap:wrap;
 padding:2px 0 14px;margin:2px 0 14px;border-bottom:1px solid rgba(128,128,128,.28)}
.rms-eyebrow{font-size:.7rem;letter-spacing:.14em;text-transform:uppercase;opacity:.6;font-weight:600}
.rms-title{font-size:1.65rem;font-weight:650;letter-spacing:-.01em;line-height:1.2;margin-top:2px}
.rms-meta{font-size:.84rem;opacity:.68;margin-top:4px}
.rms-pill{display:inline-block;border:1px solid rgba(128,128,128,.4);border-radius:4px;padding:2px 9px;
 font-size:.72rem;margin:2px 0 2px 6px;letter-spacing:.02em;opacity:.85}
.rms-pill.ok{border-color:#2E7D5B;color:#2E7D5B;opacity:1;font-weight:600}
.rms-chips{display:flex;flex-wrap:wrap;gap:8px;margin:2px 0 12px}
.rms-chip{border:1px solid rgba(128,128,128,.28);border-radius:6px;padding:6px 12px;font-size:.8rem;line-height:1.4}
.rms-chip b{font-weight:600;font-size:.68rem;letter-spacing:.08em;text-transform:uppercase;opacity:.65}
.rms-chip.good{border-left:3px solid #2E7D5B}
.rms-chip.bad{border-left:3px solid #B23A48}
.rms-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:14px;margin:6px 0 14px}
.rms-kpi{border:1px solid rgba(128,128,128,.25);border-top:3px solid #1F3A5F;border-radius:6px;padding:12px 16px}
.rms-kpi .k{font-size:.68rem;text-transform:uppercase;letter-spacing:.1em;opacity:.65;font-weight:600}
.rms-kpi .v{font-size:1.55rem;font-weight:650;line-height:1.25;margin:3px 0;font-variant-numeric:tabular-nums}
.rms-kpi .s{font-size:.78rem;opacity:.7}
.rms-kpis.big{grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:16px;margin:8px 0 10px}
.rms-kpis.big .rms-kpi{padding:16px 22px}
.rms-kpis.big .v{font-size:2.3rem;line-height:1.15;margin:5px 0}
.rms-kpis.big .s{font-size:.86rem}
.rms-say{font-size:.98rem;line-height:1.55;margin:4px 0 14px;padding:4px 0 4px 14px;border-left:3px solid #B7791F}
[role="tablist"]{gap:4px;border-bottom:1px solid rgba(128,128,128,.25)}
[role="tab"]{min-height:2.7rem !important;padding:0 1rem !important}
[role="tab"], [role="tab"] *{font-size:.98rem !important;font-weight:600 !important}
.rms-sec{font-size:.78rem;font-weight:650;letter-spacing:.09em;text-transform:uppercase;margin:18px 0 6px;opacity:.9}
.rms-sec span{font-weight:400;font-size:.76rem;opacity:.65;margin-left:10px;letter-spacing:0;text-transform:none}
.rms-tw{overflow-x:auto;border:1px solid rgba(128,128,128,.25);border-radius:6px;margin-bottom:12px}
table.rms-tbl{border-collapse:collapse;width:100%;font-size:.9rem;margin:0}
table.rms-tbl th{font-weight:600;font-size:.7rem;letter-spacing:.07em;text-transform:uppercase;padding:9px 12px;
 white-space:nowrap;background:rgba(128,128,128,.10);border-bottom:1px solid rgba(128,128,128,.3);
 border-top:none;border-left:none;border-right:none}
table.rms-tbl td{padding:7px 12px;border-bottom:1px solid rgba(128,128,128,.13);white-space:nowrap;
 border-top:none;border-left:none;border-right:none}
table.rms-tbl tr:last-child td{border-bottom:none}
table.rms-tbl .l{text-align:left}
table.rms-tbl .r{text-align:right;font-variant-numeric:tabular-nums}
table.rms-tbl td.l{white-space:normal;min-width:90px}
table.rms-tbl tr.tot td{font-weight:650;background:rgba(128,128,128,.10);border-top:1px solid rgba(128,128,128,.3)}
table.rms-tbl tr.hl td{background:rgba(31,58,95,.14);font-weight:600}
table.rms-tbl tr.dim td{opacity:.4}
.b{font-weight:750}.pos{color:#B23A48;font-weight:600}.neg{color:#2E7D5B;font-weight:600}.mut{opacity:.55}
.tag{display:inline-block;padding:1px 8px;border-radius:3px;font-weight:600;font-size:.76rem;line-height:1.4}
.t-red{background:rgba(178,58,72,.16);color:#B23A48}
.t-amber{background:rgba(183,121,31,.18);color:#B7791F}
.t-green{background:rgba(46,125,91,.16);color:#2E7D5B}
.t-pink{background:rgba(160,80,140,.18);color:#A0508C}
.rms-note{font-size:.8rem;opacity:.7;margin:-4px 0 10px}
"""


# ---------------------------------------------------------------------------
# formatting / HTML helpers   (no dollar signs anywhere - markdown would treat them as LaTeX)
# ---------------------------------------------------------------------------
def _e(x) -> str:
    return _html.escape("" if x is None else str(x))


def _n(v) -> float:
    n = to_num(v)
    return 0.0 if n is None else n


def _fmt(v, compact=False) -> str:
    n = to_num(v)
    if n is None:
        return "&ndash;"
    a = abs(n)
    if compact:
        if a >= 1e9:
            return f"{n / 1e9:,.2f}B"
        if a >= 1e6:
            return f"{n / 1e6:,.2f}M"
        if a >= 1e4:
            return f"{n / 1e3:,.1f}K"
    return f"{n:,.0f}"


def _pct(v, d=1, sign=False) -> str:
    n = to_num(v)
    if n is None:
        return "&ndash;"
    return f"{n * 100:+,.{d}f}%" if sign else f"{n * 100:,.{d}f}%"


def _bar(frac, rgb="76,120,168", alpha=0.24) -> str:
    p = max(0.0, min(1.0, frac)) * 100
    return f"background:linear-gradient(90deg,rgba({rgb},{alpha}) {p:.1f}%,transparent {p:.1f}%);"


def _table(headers, rows, aligns, row_cls=None) -> str:
    th = "".join(f'<th class="{a}">{_e(h)}</th>' for h, a in zip(headers, aligns))
    body = []
    for i, r in enumerate(rows):
        cells = []
        for c, a in zip(r, aligns):
            if isinstance(c, tuple):
                t, cl, sty = (list(c) + ["", ""])[:3]
            else:
                t, cl, sty = c, "", ""
            cells.append(f'<td class="{a} {cl}" style="{sty}">{t}</td>')
        rc = f' class="{row_cls[i]}"' if row_cls and row_cls[i] else ""
        body.append(f"<tr{rc}>{''.join(cells)}</tr>")
    return (f'<div class="rms-tw"><table class="rms-tbl"><thead><tr>{th}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div>')


def _kpis(items, cls="") -> str:
    h = "".join(f'<div class="rms-kpi" style="border-left-color:{c}"><div class="k">{_e(k)}</div>'
                f'<div class="v">{v}</div><div class="s">{s}</div></div>' for k, v, s, c in items)
    return f'<div class="rms-kpis {cls}">{h}</div>'


def _sec(title, sub="") -> str:
    return f'<div class="rms-sec">{_e(title)}<span>{_e(sub)}</span></div>' if sub else \
        f'<div class="rms-sec">{_e(title)}</div>'


def _md(html: str) -> None:
    st.markdown(html, unsafe_allow_html=True)


def _chart(c) -> None:
    if alt is None or c is None:
        return
    try:
        st.altair_chart(c, width="stretch")
    except TypeError:                                              # older Streamlit
        st.altair_chart(c, use_container_width=True)


# ---------------------------------------------------------------------------
# page-URL memory (query params) - survives a browser refresh / app sleep
# ---------------------------------------------------------------------------
def _qp(name: str) -> str:
    try:
        v = st.query_params.get(name)
        return v.strip() if isinstance(v, str) else ""
    except Exception:                                               # noqa: BLE001
        return ""


def _qp_set(**kw) -> None:
    try:
        for k, v in kw.items():
            if v:
                st.query_params[k] = v
            elif k in st.query_params:
                del st.query_params[k]
    except Exception:                                               # noqa: BLE001
        pass


# ---------------------------------------------------------------------------
# data helpers
# ---------------------------------------------------------------------------
def _ep(d, p, t):
    arr = ((d or {}).get("epDict") or {}).get(f"{p}_{t}")
    return None if arr is None else [to_num(x) or 0.0 for x in arr]


def _stat(d, p):
    return ((d or {}).get("statsDict") or {}).get(p, (None, None, None))


def _asc():
    return sorted(range(len(RP_LIST)), key=lambda i: RP_LIST[i])


def _portfolio_name(account_key: str) -> str:
    return "".join(ch for ch in account_key.strip() if ch.isalnum() or ch in "-_. ")[:20]


def _loc_fallback(loc_df, account_key: str) -> dict:
    out = {}
    if isinstance(loc_df, pd.DataFrame) and not loc_df.empty and {"LOCNUM", "STATECODE"} <= set(loc_df.columns):
        for _, r in loc_df.iterrows():
            code = str(r.get("STATECODE") or "").strip().upper()
            if code:
                out[f"{account_key.strip().upper()}|{_norm_locnum(r['LOCNUM'])}"] = code
    return out


def _attach_workbook(state) -> None:
    """Build the .xlsx; on failure keep the results and remember why."""
    try:
        state["xlsx"] = build_workbook(state["bundle"], notes=state.get("uw_notes", ""))
        state["xlsx_notes"] = state.get("uw_notes", "")
        state["xlsx_error"] = ""
    except Exception as exc:                                    # noqa: BLE001
        state["xlsx"] = None
        state["xlsx_error"] = f"{type(exc).__name__}: {exc}"


# ---------------------------------------------------------------------------
# charts (data passed inline via alt.Data, so no pandas/pyarrow conversion is involved)
# ---------------------------------------------------------------------------
_RP_TICKS = [2, 5, 10, 25, 50, 100, 250, 500, 1000, 5000, 10000]


def _curves_chart(series: dict, colors: dict, height=340):
    if alt is None:
        return None
    rows = [{"RP": RP_LIST[i], "Series": nm, "Loss": arr[i]} for nm, arr in series.items()
            for i in range(len(RP_LIST))]
    return (alt.Chart(alt.Data(values=rows)).mark_line(point=True, strokeWidth=2.5).encode(
        x=alt.X("RP:Q", scale=alt.Scale(type="log", domain=[2, 10000]),
                axis=alt.Axis(title="Return period (years)", values=_RP_TICKS, format=",.0f", labelAngle=0)),
        y=alt.Y("Loss:Q", axis=alt.Axis(title=None, format="~s")),
        color=alt.Color("Series:N", scale=alt.Scale(domain=list(colors), range=list(colors.values())),
                        legend=alt.Legend(orient="top", title=None)),
        tooltip=[alt.Tooltip("Series:N"), alt.Tooltip("RP:Q", title="Return period"),
                 alt.Tooltip("Loss:Q", format=",.0f")]).properties(height=height))


def _pct_axis_values(vals):
    """(constant, ticks) for a symmetric-log % axis - keeps 0 and negatives, spreads out tiny values."""
    pos = [abs(v) for v in vals if abs(v) > 0]
    c = 10 ** math.floor(math.log10(min(pos))) if pos else 1e-4
    hi = max((abs(v) for v in vals), default=1.0)
    cand = [0.0] + [round(m * 10.0 ** e, 9) for e in range(-6, 1) for m in (1, 3)]
    ticks = [t for t in cand if t <= hi * 3 and (t >= c * 0.99 or t == 0)]
    return c, (ticks if len(ticks) >= 3 else [0.0, hi / 2, hi])


def _marginal_bars(vals, imp, mode, sel, height=320):
    """Marginal impact by return period as BARS (one per return period, the chosen one darker), in % of in-force or currency."""
    if alt is None:
        return None
    pct = mode == "pct"
    ys = imp if pct else vals
    order = _asc()
    labels = [f"1 in {RP_LIST[i]:,}" for i in order]
    rows = [{"RP": labels[j], "Y": ys[i], "Sel": RP_LIST[i] == sel,
             "Lbl": (f"{ys[i] * 100:+.3f}%" if pct else f"{ys[i]:,.0f}")} for j, i in enumerate(order)]
    color = C_ORANGE if pct else C_RED
    light = "#E4C99A" if pct else "#E3B3BA"
    data = alt.Data(values=rows)
    base = alt.Chart(data).encode(
        x=alt.X("RP:N", sort=labels, axis=alt.Axis(title=None, labelAngle=0)),
        y=alt.Y("Y:Q", axis=alt.Axis(title=None, format=".2~%" if pct else "~s")),
        tooltip=[alt.Tooltip("RP:N", title="Return period"), alt.Tooltip("Lbl:N", title="Marginal impact")])
    bars = base.mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3).encode(
        color=alt.condition("datum.Sel", alt.value(color), alt.value(light)))
    lab = base.transform_filter("datum.Sel").mark_text(dy=-10, fontSize=15, fontWeight="bold", color=color).encode(text="Lbl:N")
    chart = (bars + lab).properties(height=height)
    try:
        chart.to_dict()                                   # validates the spec against this Altair version
    except Exception:                                     # noqa: BLE001
        chart = bars.properties(height=height)
    return chart


def _events_chart(rows, height=300):
    if alt is None or not rows:
        return None
    data = [{"Event": n_, "Loss": v_} for n_, v_ in rows]
    return (alt.Chart(alt.Data(values=data)).mark_bar(cornerRadiusTopRight=4, cornerRadiusBottomRight=4,
                                                     color=C_BLUE).encode(
        y=alt.Y("Event:N", sort="-x", axis=alt.Axis(title=None)),
        x=alt.X("Loss:Q", axis=alt.Axis(title=None, format="~s")),
        tooltip=[alt.Tooltip("Event:N"), alt.Tooltip("Loss:Q", format=",.0f")]).properties(height=height))


# ---------------------------------------------------------------------------
# category block (Report-Summary style, prettier)
# ---------------------------------------------------------------------------
_TIER = {"RED": ("t-red", "229,83,75"), "AMBER": ("t-amber", "210,153,34"),
         "GREEN": ("t-green", "63,185,80"), "PINK": ("t-pink", "219,97,162")}


def _cat_block(title, rows, total_tiv, compact, tier_fn=None, first_hdr="Category", sub="") -> str:
    head = _sec(title, sub)
    if not rows:
        return head + '<div class="rms-note">No data.</div>'
    tc = sum(r[1] for r in rows)
    tt = sum(_n(r[2]) for r in rows)
    denom = total_tiv or tt or 1.0
    trs, cls = [], []
    for lbl, cnt, tiv in rows:
        tier = tier_fn(lbl) if tier_fn else None
        cl, rgb = _TIER.get(tier, ("", "76,120,168"))
        lab = f'<span class="tag {cl}">{_e(lbl)}</span>' if cl else _e(lbl)
        share = _n(tiv) / denom
        trs.append([lab, f"{int(cnt):,}", _fmt(tiv, compact), (f"{share * 100:.1f}%", "", _bar(share, rgb))])
        cls.append("dim" if not cnt else "")
    trs.append(["Total", f"{int(tc):,}", _fmt(tt, compact), f"{tt / denom * 100:.1f}%"])
    cls.append("tot")
    return head + _table([first_hdr, "Locs", "TIV", "% TIV"], trs, ["l", "r", "r", "r"], cls)


def _flood_rank_key(x):
    s = str(x[0])
    n = to_num(s)
    if n is not None:
        return (0, n, "")
    return (2 if s.strip().lower() in ("unmapped", "unknown", "n/a", "error", "not looked up") else 1, 0, s.lower())


def _zone_tier(lbl):
    s = str(lbl).strip().upper()
    if s in ("", "UNMAPPED", "UNKNOWN", "N/A", "ERROR", "NOT LOOKED UP"):
        return None
    if s.startswith(("A", "V")):
        return "RED"
    if s.startswith("X"):
        return "GREEN"
    return "AMBER"


# ---------------------------------------------------------------------------
# result tabs
# ---------------------------------------------------------------------------
def _impact_tab(state, persp, ept, rp, compact, mode="pct"):
    mi = state["bundle"].get("mi")
    qd = state["quote_data"]
    cur = qd.get("currencyCode") or "USD"
    q = _ep(qd, persp, ept)
    if q is None:
        st.info("No EP data returned for this perspective.")
        return

    if not mi:
        other = "AEP" if ept == "OEP" else "OEP"
        qo = _ep(qd, persp, other) or [0.0] * len(RP_LIST)
        c1, c2 = st.columns([3, 2])
        with c1:
            _md(_sec("Quote EP curve", f"{persp} · {cur}"))
            _chart(_curves_chart({"OEP": _ep(qd, persp, "OEP") or q, "AEP": _ep(qd, persp, "AEP") or qo},
                                 {"OEP": C_BLUE, "AEP": C_ORANGE}))
        with c2:
            oep, aep = _ep(qd, persp, "OEP"), _ep(qd, persp, "AEP")
            rows = [[f"1 in {RP_LIST[i]:,}", _fmt(oep[i] if oep else None, compact),
                     _fmt(aep[i] if aep else None, compact)] for i in range(len(RP_LIST))]
            _md(_sec("Quote losses", cur))
            _md(_table(["Return period", "OEP", "AEP"], rows, ["l", "r", "r"],
                       ["hl" if RP_LIST[i] == rp else "" for i in range(len(RP_LIST))]))
        st.caption("Marginal Impact was switched off for this run - tick it in Options to compare against the in-force portfolio.")
        return

    p, g = _ep(mi["portfolio"], persp, ept), _ep(mi["grouped"], persp, ept)
    if p is None or g is None:
        st.info("The in-force or grouped analysis has no EP data for this perspective.")
        return
    marg = [gi - pi for gi, pi in zip(g, p)]
    imp = [m / pi if pi else 0.0 for m, pi in zip(marg, p)]

    if mode == "pct":
        _md(_sec("What the quote adds to the in-force loss - % by return period",
                 f"{ept} · {persp} · darker bar = 1 in {rp:,}"))
    else:
        _md(_sec(f"What the quote adds to the in-force loss - {cur} by return period",
                 f"{ept} · {persp} · darker bar = 1 in {rp:,}"))
    _chart(_marginal_bars(marg, imp, mode, rp))

    rows, cls = [], []
    for i, r_ in enumerate(RP_LIST):
        m = marg[i]
        sgn = "pos" if m > 0 else ("neg" if m < 0 else "")
        rows.append([f"1 in {r_:,}", _fmt(p[i], compact), _fmt(q[i], compact), _fmt(g[i], compact),
                     (_fmt(m, compact), sgn + (" b" if mode == "usd" else ""), ""),
                     (_pct(imp[i], 1, True), sgn + (" b" if mode == "pct" else ""), "")])
        cls.append("hl" if r_ == rp else "")
    _md(_sec(f"{ept} loss by return period", f"{persp} · {cur} · highlighted row = 1 in {rp:,}"))
    _md(_table(["Return period", "In-force", "Quote", "Portfolio + Quote", f"Marginal impact ({cur})", "Marginal impact (%)"],
               rows, ["l", "r", "r", "r", "r", "r"], cls))

    sp, sq, sg = _stat(mi["portfolio"], persp), _stat(qd, persp), _stat(mi["grouped"], persp)
    srows = []
    for j, (lab, dec) in enumerate((("Pure premium (AAL)", 0), ("Std dev", 0), ("CV", 2))):
        vals = [sp[j], sq[j], sg[j]]
        d = (sg[j] - sp[j]) if (sg[j] is not None and sp[j] is not None) else None

        def f(v):
            return _fmt(v, compact) if dec == 0 else ("&ndash;" if v is None else f"{v:,.2f}")
        sgn = "pos" if (d or 0) > 0 else ("neg" if (d or 0) < 0 else "")
        srows.append([lab] + [f(v) for v in vals] + [(f(d), sgn, "")])
    _md(_sec("Statistics", f"{persp}"))
    _md(_table(["Measure", "In-force", "Quote", "Portfolio + Quote", "Marginal"], srows,
               ["l", "r", "r", "r", "r"]))

    with st.expander("More charts"):
        c1, c2 = st.columns(2)
        with c1:
            _md(_sec("In-force vs in-force + quote", f"{ept} · {persp} · {cur}"))
            _chart(_curves_chart({"In-force portfolio": p, "Portfolio + Quote": g},
                                 {"In-force portfolio": C_BLUE, "Portfolio + Quote": C_ORANGE}))
        with c2:
            _md(_sec("Quote on its own", f"{ept} · {persp}"))
            _chart(_curves_chart({"Quote (standalone)": q}, {"Quote (standalone)": C_GREEN}))


SUMMARY_RP = 250                 # the return period the Summary tab always shows (with its marginal impact)


def _summary_results(qd, mi, persp, ept, compact, cur, mode) -> None:
    """Top of the Summary tab: Quote AAL, the quote's 1-in-250 loss and the 1-in-250 marginal impact on the in-force."""
    k = RP_LIST.index(SUMMARY_RP)
    q = _ep(qd, persp, ept)
    cards = [("Quote AAL", _fmt(_stat(qd, persp)[0], compact), f"average annual loss · {persp}", C_BLUE),
             (f"Quote 1 in {SUMMARY_RP}", _fmt(q[k] if q else None, compact), f"{ept} loss, quote on its own · {persp}",
              C_ORANGE)]
    p = g = None
    if mi:
        p, g = _ep(mi["portfolio"], persp, ept), _ep(mi["grouped"], persp, ept)
    if p and g:
        m = g[k] - p[k]
        pct = _pct(m / p[k], 1, True) if p[k] else None
        sgn_cls = "pos" if m > 0 else "neg" if m < 0 else ""
        if mode == "pct":
            val, sub_ = (pct or "n/a"), f"{cur} {_fmt(m, compact)} added to the in-force 1-in-{SUMMARY_RP} {ept} loss"
        else:
            val = _fmt(m, compact)
            sub_ = f"{pct} of the in-force 1-in-{SUMMARY_RP} {ept} loss" if pct else "in-force loss is zero at 1 in 250"
        cards.append((f"1 in {SUMMARY_RP} impact", f'<span class="{sgn_cls}">{val}</span>', sub_,
                      C_RED if m > 0 else C_GREEN))
    else:
        cards.append((f"1 in {SUMMARY_RP} impact", "&ndash;", "marginal impact was not calculated for this run", "#8A94A6"))
    _md(_sec("Results", f"{persp} · {ept} · {cur}"))
    _md(_kpis(cards))


def _exposure_tab(bundle, compact):
    locs = bundle.get("locations") or []
    if not locs:
        st.info("Locations were not pulled for this run - tick 'Locations + Map' in Options and run again.")
        return
    tiv = sum(_n(d.get("Location TIV")) for d in locs)
    big = max(locs, key=lambda d: _n(d.get("Location TIV")))
    _md(_kpis([
        ("Total TIV", _fmt(tiv, compact), "all locations", C_BLUE),
        ("Locations", f"{len(locs):,}", "in the EDM submission", C_GREEN),
        ("Average TIV", _fmt(tiv / len(locs), compact), "per location", C_ORANGE),
        ("Largest location", _fmt(big.get("Location TIV"), compact),
         _e(f"{big.get('Street Address') or ''}, {big.get('City') or ''}".strip(", ")), C_RED)]))
    c = st.columns(3)
    with c[0]:
        r, _, _ = breakdown_data(_category_rows(locs, "Geocoding Resolution"), RESOLUTION_ORDER)
        _md(_cat_block("Geocode resolution", r, tiv, compact))
    with c[1]:
        r, _, _ = top_data(_category_rows(locs, "Admin2"))
        _md(_cat_block("Top 5 county by TIV", r, tiv, compact))
    with c[2]:
        r, _, _ = top_data(_category_rows(locs, "CRESTA"))
        _md(_cat_block("Top 5 CRESTA by TIV", r, tiv, compact))
    c = st.columns(4)
    with c[0]:
        r, _, _ = top_data(_category_rows(locs, "Occupancy Name"))
        _md(_cat_block("Top 5 occupancy", r, tiv, compact))
    with c[1]:
        r, _, _ = top_data(_category_rows(locs, "Construction Name"))
        _md(_cat_block("Top 5 construction", r, tiv, compact))
    with c[2]:
        r, _, _ = breakdown_data(_stories_rows(locs), STORIES_ORDER)
        _md(_cat_block("Stories", r, tiv, compact))
    with c[3]:
        r, _, _ = breakdown_data(_category_rows(locs, "Year Built Band"), YEAR_ORDER)
        _md(_cat_block("Year built", r, tiv, compact))


def _hazard_tab(bundle, compact):
    locs = bundle.get("locations") or []
    if not locs:
        st.info("Locations were not pulled for this run - tick 'Locations + Map' in Options and run again.")
        return
    if not any(d.get("soilDescription") not in (None, "") for d in locs):
        st.info("Hazard lookups were switched off (or returned nothing) for this run - tick 'Hazard lookups' in Options.")
        return
    tiv = sum(_n(d.get("Location TIV")) for d in locs)
    _md(_sec("Earthquake hazard", "TIV by hazard level at each location  ·  red = highest hazard"))
    c = st.columns(2)
    with c[0]:
        r, _, _ = breakdown_data(_category_rows(locs, "liquefactionDescription"), HAZ_LEVEL_ORDER, True)
        _md(_cat_block("Liquefaction", r, tiv, compact, lambda x: hazard_tier(x, "haz"), "Level"))
    with c[1]:
        r, _, _ = breakdown_data(_category_rows(locs, "landslideDescription"), HAZ_LEVEL_ORDER, True)
        _md(_cat_block("Landslide", r, tiv, compact, lambda x: hazard_tier(x, "haz"), "Level"))
    c = st.columns(2)
    with c[0]:
        r, _, _ = breakdown_data(_category_rows(locs, "soilDescription"), SOIL_ORDER, True)
        _md(_cat_block("Soil description", r, tiv, compact, lambda x: hazard_tier(x, "soil"), "Soil"))
    with c[1]:
        r, _, _ = breakdown_data(_category_rows(locs, "MMI_Description"), MMI_ORDER, True)
        _md(_cat_block("Shaking intensity (MMI, 100-yr)", r, tiv, compact, None, "Intensity"))

    _md(_sec("Flood hazard", "FEMA zone, flood risk score and depth bands"))
    specs = [("FEMA flood zone", "floodZone", "Zone", _zone_tier),
             ("Flood score - overall", "floodScoreOverall", "Score", None),
             ("Flood score - 1 in 100", "floodScore100yr", "Score", None),
             ("Flood score - 1 in 250", "floodScore250yr", "Score", None),
             ("Flood score - 1 in 500", "floodScore500yr", "Score", None),
             ("Depth band - 1 in 100, undefended", "floodDepthUndef100yr", "Band", None),
             ("Depth band - 1 in 100, defended", "floodDepthDef100yr", "Band", None),
             ("Depth band - 1 in 500, undefended", "floodDepthUndef500yr", "Band", None),
             ("Depth band - 1 in 500, defended", "floodDepthDef500yr", "Band", None)]
    for i in range(0, len(specs), 3):
        cols = st.columns(3)
        for col, (t, h, hd, tf) in zip(cols, specs[i:i + 3]):
            with col:
                _md(_cat_block(t, sorted(_category_rows(locs, h), key=_flood_rank_key), tiv, compact, tf, hd))
    with st.expander("What do the flood fields mean?"):
        _md(_table(["Field", "Explanation"], [[(f"<b>{_e(a)}</b>", "", ""), (_e(b), "", "white-space:normal;")]
                                              for a, b in FLOOD_KEY_ITEMS], ["l", "l"]))


def _top_tab(bundle, compact):
    blocks = bundle.get("toploc_blocks") or []
    if not blocks:
        st.info("Top Locations was switched off for this run.")
        return
    for layer, rows in blocks:
        if not rows:
            st.info("No Top Locations data was returned.")
            continue
        if rows[0][2] is None:
            st.info(str(rows[0][4]))
            continue
        cur = rows[0][14] or ""
        mx = max(_n(r[16]) for r in rows) or 1.0
        trs = []
        for r in rows:
            yr = to_num(r[12])
            year = "Unknown" if yr in (None, 9999.0) else str(int(yr))
            stories = to_num(r[13])
            trs.append([f"#{r[2]}", _e(r[4] or f"Location {r[5]}"), _e(r[6]), _e(r[7]), _e(r[8]), _e(r[10]),
                        _e(r[11]), year, (str(int(stories)) if stories else "&ndash;"),
                        _fmt(r[15], compact), (_fmt(r[16], compact), "", _bar(_n(r[16]) / mx, "245,133,24")),
                        _fmt(r[17], compact), "&ndash;" if to_num(r[18]) is None else f"{_n(r[18]):,.2f}"])
        _md(_sec(f"Top locations by AAL - layer {layer}", f"gross perspective · {cur}"))
        _md(_table(["#", "Location", "Address", "City", "Postal", "Occupancy", "Building class", "Year", "Stories",
                    "TIV", "AAL", "Std dev", "CV"], trs,
                   ["l", "l", "l", "l", "l", "l", "l", "r", "r", "r", "r", "r", "r"]))


def _rds_tab(state, compact):
    layer = state["layer"]
    vals = (state["bundle"].get("rds_cols") or {}).get(f"{layer}_GR", {})
    rows = [(nm, vals.get(eid, 0.0)) for eid, nm in EVENT_MAP.items()]
    if not any(v > 0 for _, v in rows):
        st.info("None of the tracked RDS events produced a gross loss for this quote.")
    mx = max((v for _, v in rows), default=0.0) or 1.0
    trs = [[_e(nm), (_fmt(v, compact) if v else "&ndash;", "", _bar(v / mx) if v else "")] for nm, v in rows]
    c1, c2 = st.columns([2, 3])
    with c1:
        _md(_sec("Realistic disaster scenarios", "gross loss"))
        _md(_table(["Event", "Loss"], trs, ["l", "r"], ["" if v else "dim" for _, v in rows]))
    with c2:
        _md(_sec("Events with a loss"))
        _chart(_events_chart([(n_, v) for n_, v in rows if v > 0]))


def _export_tab(state, pdf_bytes=None, ns=""):
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = state.get("account_key") or "export"
    if (not state.get("xlsx") and not state.get("xlsx_error")) or state.get("xlsx_notes", "") != state.get("uw_notes", ""):
        _attach_workbook(state)                      # saved results re-create the workbook on demand (and pick up new UW notes)
    c1, c2, c3 = st.columns(3)
    with c1:
        if pdf_bytes:
            st.download_button("Report (PDF)", data=pdf_bytes, file_name=f"{base}_REPORT_{stamp}.pdf",
                               mime="application/pdf", width="stretch", key=f"dl_pdf_export{ns}")
    with c2:
        if state.get("xlsx"):
            st.download_button("Results workbook (.xlsx)", data=state["xlsx"],
                               file_name=f"{base}_RESULTS_{stamp}.xlsx", mime=XLSX_MIME, width="stretch",
                               key=f"dl_xlsx_export{ns}")
        else:
            st.warning("The Excel file could not be built. " + str(state.get("xlsx_error", "")))
    with c3:
        locs = state["bundle"].get("locations") or []
        if locs:
            st.download_button("Locations + hazard (.csv)",
                               data=pd.DataFrame(locs).to_csv(index=False).encode("utf-8"),
                               file_name=f"{base}_LOCATIONS_HAZARD_{stamp}.csv", mime="text/csv",
                               width="stretch", key=f"dl_loc_export{ns}")
    with st.expander("Run log"):
        for line in state.get("log", []):
            st.write(line)


def _chip(label, value, good=None) -> str:
    cl = "good" if good is True else "bad" if good is False else ""
    return f'<div class="rms-chip {cl}"><b>{_e(label)}</b><br>{value}</div>'


# ---------------------------------------------------------------------------
# one-line facts about a finished run (used by the account library)
# ---------------------------------------------------------------------------
def summarize(state) -> dict:
    qd = (state or {}).get("quote_data") or {}
    bundle = (state or {}).get("bundle") or {}
    mi = bundle.get("mi")
    locs = bundle.get("locations") or []
    out = {"currency": qd.get("currencyCode") or "USD", "rp": TARGET_RP,
           "locations": len(locs) or None,
           "tiv": sum(_n(d.get("Location TIV")) for d in locs) if locs else None,
           "aal": (_stat(qd, "GR") or (None,))[0]}
    if mi:
        p, g = _ep(mi["portfolio"], "GR", "OEP"), _ep(mi["grouped"], "GR", "OEP")
        k = RP_LIST.index(TARGET_RP)
        if p and g and p[k]:
            out["mi_amt"] = g[k] - p[k]
            out["mi_pct"] = (g[k] - p[k]) / p[k]
    q = _ep(qd, "GR", "OEP")
    if q:
        out["q_rp"] = q[RP_LIST.index(TARGET_RP)]
    return out


# ---------------------------------------------------------------------------
# results screen (fragment: changing a control here does NOT rerun the rest of the app)
# ---------------------------------------------------------------------------
@st.fragment
def render_results(state, edm_name="", saved_note="", ns=""):
    if not state or state.get("stage") != "done":
        return
    bundle, qd = state["bundle"], state["quote_data"]
    mi = bundle.get("mi")

    pills = [f'<span class="rms-pill">Quote {_e(state["quote_id"])}</span>']
    if mi:
        pills += [f'<span class="rms-pill">In-force {_e(mi["portfolio_id"])}</span>',
                  f'<span class="rms-pill">Group {_e(mi["group_id"])}</span>']
    sub = " &nbsp;·&nbsp; ".join(_e(x) for x in (qd.get("peril"), qd.get("currencyCode"), edm_name,
                                                 saved_note or state.get("pulled_at")) if x)
    _md(f'<div class="rms-head"><div><div class="rms-eyebrow">Results &nbsp;·&nbsp; layer {_e(state["layer"])}</div>'
        f'<div class="rms-meta">{sub}</div></div><div>{"".join(pills)}</div></div>')

    persps = [p for p in ("GR", "GU", "RL") if _ep(qd, p, "OEP") is not None and
              (not mi or (_ep(mi["portfolio"], p, "OEP") is not None and _ep(mi["grouped"], p, "OEP") is not None))]
    if not persps:
        persps = ["GR"]
    ctl_row = st.container()
    with st.expander(f"View options  (default: Gross · OEP · 1 in {TARGET_RP})", expanded=False):
        c1, c2, c3, c4 = st.columns([1.4, 1, 1.2, 1.4])
        persp = c1.radio("Perspective", persps, horizontal=True, key=f"res_persp{ns}",
                         format_func=lambda x: PERSP_LABEL.get(x, x))
        ept = c2.radio("EP type", ["OEP", "AEP"], horizontal=True, key=f"res_ept{ns}")
        rp = c3.selectbox("Return period", RP_LIST, index=RP_LIST.index(TARGET_RP), key=f"res_rp{ns}",
                          format_func=lambda x: f"1 in {x:,}")
        units = c4.radio("Numbers", ["Full", "Compact (K/M/B)"], index=1, horizontal=True, key=f"res_units{ns}")
    compact = units != "Full"
    cur = qd.get("currencyCode") or "USD"
    with ctl_row:
        cA, cB = st.columns([3, 2])
        mode = cA.radio("Marginal impact shown as", ["pct", "usd"], horizontal=True, key=f"res_mode{ns}",
                        format_func=lambda x: "% of in-force loss" if x == "pct" else "Currency amount")
        pdf_bytes, pdf_err = None, ""
        if build_report_pdf is None:
            pdf_err = "PDF module not loaded"
        else:
            try:
                pdf_bytes = build_report_pdf(state, persp, ept, rp, mode, compact, edm_name)
            except Exception as exc:                                    # noqa: BLE001
                pdf_err = f"{type(exc).__name__}: {exc}"
        with cB:
            st.markdown('<div style="height:1.6rem"></div>', unsafe_allow_html=True)
            if pdf_bytes:
                st.download_button("Download PDF report", data=pdf_bytes, width="stretch", key=f"dl_pdf_top{ns}",
                                   file_name=f"{state.get('account_key') or 'report'}_REPORT_{datetime.now():%Y%m%d_%H%M%S}.pdf",
                                   mime="application/pdf")
            else:
                st.caption(f"PDF unavailable ({pdf_err})")

    k = RP_LIST.index(rp)
    q = _ep(qd, persp, ept) or [0.0] * len(RP_LIST)
    qpp = _stat(qd, persp)[0]
    big = [("Quote AAL", _fmt(qpp, compact), f"average annual loss of this quote on its own · {persp}", C_BLUE)]
    mini, say = [], ""
    p = g = None
    if mi:
        p, g = _ep(mi["portfolio"], persp, ept), _ep(mi["grouped"], persp, ept)
    if mi and p and g:
        m = g[k] - p[k]
        ppp, gpp = _stat(mi["portfolio"], persp)[0], _stat(mi["grouped"], persp)[0]
        pct = _pct(m / p[k], 1, True) if p[k] else None
        sgn_cls = "pos" if m > 0 else "neg" if m < 0 else ""
        if mode == "pct":
            val = pct if pct else "n/a"
            sub_ = f"{cur} {_fmt(m, compact)} added to the in-force 1-in-{rp:,} {ept} loss"
        else:
            val = _fmt(m, compact)
            sub_ = (f"{pct} of the in-force 1-in-{rp:,} {ept} loss" if pct else "in-force loss is zero at this return period")
        big.append((f"Marginal impact · 1 in {rp:,} {ept}", f'<span class="{sgn_cls}">{val}</span>', sub_,
                    C_RED if m > 0 else C_GREEN))
        mini = [(f"In-force 1 in {rp:,}", _fmt(p[k], compact)), ("With this quote", _fmt(g[k], compact))]
        if ppp is not None and gpp is not None:
            mini.append(("In-force AAL", f"{_fmt(ppp, compact)} → {_fmt(gpp, compact)}"))
        say = (f"Writing this quote adds <b>{cur} {_fmt(qpp, compact)}</b> a year in expected loss (AAL) and "
               f"<b>{cur} {_fmt(m, compact)}</b> to the 1-in-{rp:,} {ept} loss"
               + (f" ({pct} of the in-force)." if pct else "."))
    else:
        big.append((f"Quote · 1 in {rp:,} {ept}", _fmt(q[k], compact), "standalone", C_ORANGE))
    locs = bundle.get("locations") or []
    if locs:
        mini.append(("Locations", f'{len(locs):,} · TIV {_fmt(sum(_n(d.get("Location TIV")) for d in locs), True)}'))
    _md(_kpis(big, "big"))
    if say:
        _md(f'<div class="rms-say">{say}</div>')
    if mini:
        _md('<div class="rms-chips">' + "".join(_chip(a_, b_) for a_, b_ in mini) + "</div>")

    tabs = st.tabs(["01 Summary", "02 EP", "03 Marginal Impact", "04 Detail", "05 Export"])
    with tabs[0]:
        _summary_results(qd, mi, persp, ept, compact, cur, mode)
        _exposure_tab(bundle, compact)
    with tabs[1]:
        _md(_sec("Exceedance probability", f"{persp} · {cur}"))
        oep, aep = _ep(qd, persp, "OEP"), _ep(qd, persp, "AEP")
        curves = {k: v for k, v in (("OEP", oep), ("AEP", aep)) if v is not None}
        if curves:
            _chart(_curves_chart(curves, {"OEP": C_BLUE, "AEP": C_ORANGE}))
            rows = [[f"1 in {RP_LIST[j]:,}", _fmt(oep[j] if oep else None, compact), _fmt(aep[j] if aep else None, compact)] for j in range(len(RP_LIST))]
            cls = ["hl" if RP_LIST[j] == rp else "" for j in range(len(RP_LIST))]
            # AAL is the mean of the annual loss: one number, the same whichever EP type is shown
            aal, sd, _cv = _stat(qd, persp)
            rows.append([("AAL (pure premium)", "b", ""), (_fmt(aal, compact), "b", ""), (_fmt(aal, compact), "b", "")])
            rows.append(["Std dev", _fmt(sd, compact), _fmt(sd, compact)])
            cls += ["", ""]
            _md(_table(["Return period", "OEP", "AEP"], rows, ["l", "r", "r"], cls))
        else:
            st.info("No EP curve returned.")
    with tabs[2]:
        _impact_tab(state, persp, ept, rp, compact, mode)
    with tabs[3]:
        d1, d2, d3 = st.tabs(["EQ hazard", "Top locations", "RDS events"])
        with d1: _hazard_tab(bundle, compact)
        with d2: _top_tab(bundle, compact)
        with d3: _rds_tab(state, compact)
    with tabs[4]:
        _export_tab(state, pdf_bytes, ns)


# ---------------------------------------------------------------------------
# pulling results from RMS (the button, the grouping job and its automatic polling)
PROGRESS_MARKUP = None            # set by the app: its seismic loading bar, markup(pct, label) -> HTML
GROUPING_TYPICAL_S = 300          # a grouping job usually takes a few minutes: the estimate fills over about 5 minutes


def _grouping_bar(g: dict) -> None:
    """Loading bar for the Grouping / Portfolio Impact job. Uses the percentage RMS reports when it gives one; otherwise an
    estimate from the time elapsed, which never reaches 100 % until the results are actually read."""
    import time as _t
    elapsed = max(0.0, _t.time() - float(g.get("started") or _t.time()))
    mins, secs = divmod(int(elapsed), 60)
    took = f"{mins} min {secs:02d} s" if mins else f"{secs} s"
    status = str(g.get("status") or "")
    import math as _m
    if g.get("group_id") or status in ("FINISHED", "READING RESULTS"):
        frac, label = 0.97, f"Portfolio impact - reading the results ({took})"
    elif g.get("progress") is not None:
        frac = float(g["progress"]) / 100.0
        label = f"Portfolio impact - grouping ({status.lower() or 'running'}, {took})"
    else:
        # no figure from RMS: ease toward 95 % over a typical job length - it slows down rather than stopping or finishing early
        frac = 0.03 if status in ("QUEUED", "PENDING", "SUBMITTED") else \
            0.05 + 0.90 * (1.0 - _m.exp(-elapsed / (GROUPING_TYPICAL_S / 2.0)))
        label = f"Portfolio impact - grouping, estimated ({status.lower() or 'running'}, {took})"
    frac = max(float(g.get("bar_last") or 0.0), max(0.0, min(1.0, frac)))       # never moves backwards
    g["bar_last"] = frac
    if PROGRESS_MARKUP is not None:
        st.markdown(PROGRESS_MARKUP(frac * 100, label), unsafe_allow_html=True)
    else:
        st.progress(frac, text=label)

# ---------------------------------------------------------------------------
MOVED_WARN_FT = 150.0


def moved_points(locs: list, loc_df, tol_ft: float = MOVED_WARN_FT) -> list:
    """Locations whose coordinates were sent in the LOC file but that RMS stored more than tol_ft away.
    -> [(LOCNUM, street, sent (lat, lon), RMS (lat, lon), feet apart)]."""
    import math
    if not locs or not isinstance(loc_df, pd.DataFrame) or loc_df.empty or \
            not {"LOCNUM", "LATITUDE", "LONGITUDE"} <= set(loc_df.columns):
        return []
    by_num = {_norm_locnum(d.get("LocID")): d for d in locs}
    out = []
    for _, r in loc_df.iterrows():
        sl, so = to_num(r.get("LATITUDE")), to_num(r.get("LONGITUDE"))
        d = by_num.get(_norm_locnum(r.get("LOCNUM")))
        if sl is None or so is None or d is None:
            continue
        rl, ro = to_num(d.get("Latitude")), to_num(d.get("Longitude"))
        if rl is None or ro is None:
            continue
        p1, p2 = math.radians(sl), math.radians(rl)
        h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(ro - so) / 2) ** 2
        ft = 2 * 6_371_008.8 * math.asin(min(1.0, math.sqrt(h))) * 3.280839895
        if ft > tol_ft:
            out.append((r.get("LOCNUM"), str(r.get("STREETNAME") or d.get("Street Address") or ""), (sl, so), (rl, ro), ft))
    return out


def _sent_point_check(state, loc_df) -> None:
    """After a pull: say if RMS's geocode moved any point that was sent (RMS geocodes every location)."""
    moved = moved_points((state.get("bundle") or {}).get("locations") or [], loc_df)
    if moved:
        st.warning(f"RMS stored {len(moved)} location(s) more than {MOVED_WARN_FT:,.0f} ft from the coordinates that were "
                   "sent, so these results use RMS's points: "
                   + "; ".join(f"loc {n} ({street[:28]}) {ft:,.0f} ft" for n, street, _a, _b, ft in moved[:8])
                   + (" ..." if len(moved) > 8 else ""))


def render_pull_panel(*, host, li_api_key, risk_api_key, grouping_api_key="", grouping_rg_id="", inforce_id="",
                      verify=True, account_key="", loc_df=None, job=None, pstate=None, auto=False,
                      expanded=True, on_done=None, inforce_desc="", quote_hint="", ns="", show_options=True,
                      layer_label=""):
    """Options + 'Pull results' button + grouping poll. Writes st.session_state['res_state' + ns] ('' = the first layer).
    on_done(state) is called once when a pull (or the grouping job it started) has finished.
    show_options=False (the other layers) reuses the options set on the first layer's panel."""
    SK, EK = f"res_state{ns}", f"res_error{ns}"
    ss_ = st.session_state
    st.markdown(f"<style>{_CSS}</style>", unsafe_allow_html=True)
    rd_key = (risk_api_key or "").strip()
    li_key = (li_api_key or "").strip()
    inforce_id = (inforce_id or "").strip()
    has_group_key = bool((grouping_api_key or "").strip())
    creds = Creds(host=host, riskdata_key=rd_key, riskmodeler_key=rd_key, grouping_key=grouping_api_key or "",
                  hazard_key=li_key, grouping_resource_group_id=(grouping_rg_id or ""), verify=verify)
    pstate = pstate or {}
    acct = (account_key or "").strip() or account_from_edm(job["edm_name"])

    if show_options:
        with st.expander("Options", expanded=False):
            o1, o2, o3, o4 = st.columns(4)
            run_mi = o1.checkbox("Marginal impact", value=True, key="res_run_mi")
            run_loc = o2.checkbox("Locations + map", value=True, key="res_run_loc")
            run_haz = o3.checkbox("Hazard lookups", value=True, key="res_run_haz",
                                  help="6 Location Intelligence calls per location.")
            run_top = o4.checkbox("Top locations", value=True, key="res_run_top")
            force = st.checkbox("Re-run grouping even if a result already exists", value=False, key="res_force",
                                help="Normally an existing marginal-impact group for the same quote + in-force pair is "
                                     "reused (same inputs = same result) and a running job is resumed.")
            quote_override = st.text_input("Quote analysis ID override (normally leave blank)", value="",
                                           key=f"res_quote_override{ns}",
                                           help="Leave blank: the quote is found automatically as the latest analysis "
                                                "named '<EDM name>: PORTFOLIO: <account key>'.")
    else:
        run_mi, run_loc = ss_.get("res_run_mi", True), ss_.get("res_run_loc", True)
        run_haz, run_top = ss_.get("res_run_haz", True), ss_.get("res_run_top", True)
        force, quote_override = ss_.get("res_force", False), ss_.get(f"res_quote_override{ns}", "")
    force = bool(force) or bool(ss_.pop(f"res_force_once{ns}", False))          # set by 'Re-run marginal impact'

    _md('<div class="rms-chips">'
        + _chip("Quote analysis" + (f" - {_e(layer_label)}" if layer_label else ""),
                (_e(quote_hint) if quote_hint else f"found automatically<br>{_e(job['edm_name'])}"), None)
        + _chip("In-force portfolio (marginal impact compares against this)",
                (f"{_e(inforce_desc or inforce_id)}" if inforce_id else "not set - open the In-force portfolio page"),
                True if inforce_id else (False if run_mi else None))
        + _chip("Grouping key", "set" if has_group_key else "missing - set GROUPING_API_KEY (Connect Vars tab)",
                True if has_group_key else (False if run_mi else None))
        + (_chip("Location Intelligence key", "set" if li_key else "missing - needed for hazard lookups",
                 True if li_key else False) if (run_loc and run_haz) else "")
        + "</div>")

    state = ss_.get(SK)
    running = bool(state and state.get("stage") == "grouping")
    blocked = bool((run_mi and (not has_group_key or not inforce_id)) or (run_loc and run_haz and not li_key))
    have = bool(state and state.get("stage") == "done")
    clicked = st.button("Refresh results from RMS" if have else "Pull results", type="secondary" if have else "primary",
                        disabled=running or blocked or not rd_key or not acct, key=f"res_go{ns}")
    go = clicked or (auto and not (running or blocked or not rd_key or not acct))

    if go:
        ctx = {
            "edm_name": job["edm_name"], "exposure_id": job["exposure_id"], "account_key": acct,
            "portfolio_name": _portfolio_name(acct), "workflow_text": pstate.get("an_raw", ""),
            "manual_quote_id": quote_override, "inforce_id": inforce_id,
            "run_mi": run_mi, "run_locations": run_loc, "run_hazard": run_haz, "run_toploc": run_top,
            "force_regroup": force, "resume_group": {"job_url": _qp("gj"), "key": _qp("gk")},
            "loc_fallback": _loc_fallback(loc_df, acct),
        }
        box = st.status("Pulling results...", expanded=True)
        pull_log = []

        def _log(msg):
            pull_log.append(msg)
            box.write(msg)
        try:
            new_state = pull_quote_stage(Http(verify), creds, ctx, log=_log)
            new_state.update(log=pull_log, creds=creds, verify=verify, account_key=acct,
                             pulled_at=datetime.now().strftime("%d/%m/%Y %H:%M"))
            ss_.pop(EK, None)
            if new_state["stage"] == "done":
                _attach_workbook(new_state)
                box.update(label="Results ready", state="complete")
            else:
                g = new_state["group"]
                _qp_set(gj=g["job_url"], gk=f"{g['portfolio_id']}_{g['quote_id']}")     # survives a refresh
                box.update(label="Grouping job running - checking automatically...", state="running")
            ss_[SK] = new_state
            if new_state["stage"] == "done" and on_done:
                on_done(new_state)
            if new_state["stage"] in ("grouping", "done"):
                st.rerun()
        except Exception as exc:                                    # noqa: BLE001
            if type(exc).__name__ in ("RerunException", "StopException"):
                raise
            box.update(label="Could not pull results", state="error")
            ss_[EK] = str(exc)
            ss_.pop(SK, None)

    if ss_.get(EK) and not ss_.get(SK):
        err = ss_[EK]
        st.error(err.split("\n")[0])
        if "\n" in err:
            st.caption("What RMS said (copy this if you need help):")
            st.code(err, language=None)

    state = ss_.get(SK)
    if not state:
        return
    if state["stage"] == "done":
        _sent_point_check(state, loc_df)
    if state["stage"] == "grouping":
        if st.button("Stop watching this grouping job", key=f"res_stop{ns}"):
            ss_.pop(SK, None)
            st.rerun()

        @st.fragment(run_every="10s")
        def _poll():
            s = ss_[SK]
            if s["stage"] == "grouping":
                s = advance_grouping(Http(s["verify"]), s["creds"], s, log=s["log"].append)
                if s["stage"] == "done":
                    _attach_workbook(s)
                ss_[SK] = s
            if s["stage"] != "grouping":
                _qp_set(gj="", gk="")
                if s["stage"] == "done" and on_done:
                    on_done(s)
                st.rerun(scope="app")
            g = s["group"]
            _grouping_bar(g)
            if g["status"] == "READING RESULTS":
                st.info(f"RMS has finished the grouping (analysis {g.get('group_id')}) and is making its curves available - "
                        f"trying again every 10 s (try {g.get('read_tries', 0)} of 18).")
            else:
                st.info(f"Grouping job **{g['status']}** - check {g['polls']} (every 10 s). "
                        f"Quote {g['quote_id']} + in-force {g['portfolio_id']}."
                        + (" Picked up an existing job." if g.get("resumed") else "")
                        + " A grouping job usually takes a few minutes; you can leave this page open or come back and press "
                          "Pull results again - the job keeps running in RMS and will be picked up.")
            st.caption(f"job url: {g.get('job_url') or '-'}  |  name: {g.get('group_name')}  |  last reply: "
                       f"{(g.get('last_resp') or '')[:200] or '-'}")
        _poll()
    elif state["stage"] == "failed":
        _qp_set(gj="", gk="")
        st.error(state.get("error", "Failed."))
