"""
anv_style.py - the look of the PacificPoint DIC Quote Desk (no Streamlit): one stylesheet and the seismograph shown while work is running.

It is the same design as RMS Controller (rmsc/ui/style.py there): one navy for brand, text and actions, slate for secondary text, white cards on
a pale surface, and colour only for status. Colours and shapes are the variables at the top; movement is in MOTION and is switched off for anyone
whose computer asks for less of it. It is plain CSS on Streamlit's own elements, so a rule that a newer Streamlit no longer matches does nothing.
"""
from __future__ import annotations

import html
import math
import random

SCREENS = ("library", "start", "edms", "inforce", "settings", "quote", "geocode", "run", "results")

BASE = """
/* One navy for brand, text and actions; slate for secondary text; pale blue-grey surfaces. Colour otherwise only means status. */
:root { --navy:#00183E; --navy2:#0B2C5F; --steel:#384B68; --slate:#5C6B83; --haze:#BAC8D6; --rule:#E3E9EF; --mist:#EEF2F7; --paper:#F6F8FB;
         --ok:#2E7D5B; --warn:#B7791F; --bad:#B23A48; --r:10px; --ease:cubic-bezier(.2,.7,.2,1);
         --lift:0 1px 2px rgba(0,24,62,.05); --lift2:0 1px 2px rgba(0,24,62,.05), 0 10px 28px -14px rgba(0,24,62,.28);
         --card:#fff; --on:#fff; --line:#CBD5E0; --hover:#F8FAFC; --pick:#E6EEF8; --dim:#8794A8; --ring:#527699; --btn:#00183E; --btn2:#0B2C5F; --btnoff:#BAC8D6; --bar2:#2F6DB5; --glow:0,24,62;
         --page:linear-gradient(180deg,#F3F6FA 0,#FFFFFF 300px) no-repeat #fff; --nav:rgba(244,247,251,.95); --nav0:rgba(244,247,251,0); --chip:rgba(255,255,255,.8); --dash:#B4C2D2; --pip:#A9B8C9; --grid1:#EEF2F7; --grid2:#F1F4F8;
         --i-bg:#F1F5FA; --i-ln:#DCE5EF; --w-bg:#FFF9EB; --w-ln:#F3E2B8; --w-tx:#6E4A05; --e-bg:#FDF3F3; --e-ln:#F2D3D6; --e-tx:#8E2A36; --s-bg:#F0F8F4; --s-ln:#CFE6DA; --s-tx:#1F5D42;
         --g-bg:#E6F3EC; --a-bg:#FBF0DA; --a-tx:#7A4F0C; --r-bg:#FBE9EA; --p-bg:#F4E8F2; --p-tx:#7E3F70;
         --font:"Söhne","Soehne Buch","Segoe UI Variable Text","Segoe UI",-apple-system,"Helvetica Neue",Arial,sans-serif; }
.stApp { color:var(--navy); background:var(--page); }
.stApp p, .stApp label, .stApp input, .stApp textarea, .stApp button, .stApp li, .stApp td, .stApp th, .stApp h1, .stApp h2, .stApp h3, .stApp h4,
.mast, .pg-title, .pg-sub, .h-sec, .rms-kpi, .rms-head, .rms-sec, .rms-say, .rms-chip, .rms-tbl, .rms-note, .badge, .trk, .pp-seismogram, .legend, .empty, .sc-t, .sc-d, .lh, [data-testid="stPopoverBody"], [data-testid="stFileUploaderDropzone"] { font-family: var(--font); }
#MainMenu, footer, [data-testid="stDecoration"], [data-testid="stToolbar"] { display:none !important; }
[data-testid="stStatusWidget"] { visibility:hidden; }
header[data-testid="stHeader"] { background: transparent; height: 0; }
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="stExpandSidebarButton"] { display:none !important; }
.block-container { max-width: 1320px; padding: .9rem 2.4rem 5rem; }
h1, h2, h3, h4 { font-weight: 400; letter-spacing: -.01em; color: var(--navy); }
[data-testid="stWidgetLabel"] p { font-size: .82rem; font-weight: 500; color: var(--steel); }
[data-testid="stCaptionContainer"] { opacity: 1 !important; }
[data-testid="stCaptionContainer"] p, .stApp small { color: var(--slate) !important; }
:focus-visible { outline: 2px solid var(--ring) !important; outline-offset: 2px; }

/* Header, then the screens; the row of screens stays in view while the page scrolls */
.mast { display:flex; align-items:center; gap: 24px; flex-wrap: wrap; padding: 8px 2px 10px; }
.mast .wm { font-size: 1.5rem; font-weight: 300; letter-spacing: -.02em; color: var(--navy); line-height: 1.1; white-space: nowrap; }
.mast .wm b { font-weight: 600; }
.mast .ttl { font-size: .92rem; color: var(--slate); padding-left: 16px; border-left: 1px solid var(--haze); line-height: 1.5; }
.mast .sp { flex: 1; }
.mast .st { display:flex; gap: 8px; flex-wrap: wrap; align-items:center; font-size: .78rem; color: var(--slate); }
.mast .st span { display:inline-flex; align-items:center; gap: 7px; white-space: nowrap; }
.mast .st > span:not(.ver) { background: var(--chip); border: 1px solid var(--rule); border-radius: 999px; padding: 4px 11px; }
.mast .st b { font-weight: 500; color: var(--navy); }
.lamp { display:inline-block; width: 7px; height: 7px; border-radius: 50%; background: var(--haze); flex: none; }
.lamp.on { background: var(--ok); } .lamp.off { background: var(--warn); } .lamp.bad { background: var(--bad); }
.mast .ver { color: var(--slate); font-variant-numeric: tabular-nums; margin-left: 4px; }
.st-key-nav { position: sticky; top: 0; z-index: 90; width: 100% !important; background: var(--nav); box-shadow: 0 0 0 100vmax var(--nav); clip-path: inset(0 -100vmax); backdrop-filter: blur(10px); -webkit-backdrop-filter: blur(10px); }
.st-key-nav [data-testid="stButtonGroup"] { border-bottom: 1px solid var(--rule); width: 100%; }
.st-key-nav [role="radiogroup"] { gap: 0 !important; flex-wrap: wrap; }
.st-key-nav button { position: relative; background: transparent !important; border: none !important; border-radius: 0 !important; box-shadow: none !important; padding: 11px 12px 12px !important; min-height: 0 !important; height: auto !important; max-height: none !important; margin-bottom: -1px; }
.st-key-nav button::after { content:""; position:absolute; left:12px; right:12px; bottom:0; height:2px; border-radius:2px; background: var(--navy); transform: scaleX(0); transform-origin: left; transition: transform .28s var(--ease); }
.st-key-nav button p { color: var(--slate) !important; font-size: .92rem; font-weight: 400; transition: color .15s; }
.st-key-nav button:hover p { color: var(--navy) !important; }
.st-key-nav button:hover::after { transform: scaleX(.35); }
.st-key-nav button[aria-checked="true"]::after, .st-key-nav [data-testid="stBaseButton-segmented_controlActive"]::after { transform: scaleX(1); }
.st-key-nav button[aria-checked="true"] p, .st-key-nav [data-testid="stBaseButton-segmented_controlActive"] p { color: var(--navy) !important; font-weight: 600; }

/* Titles */
.pg-title { font-size: 2.1rem; font-weight: 300; letter-spacing: -.028em; line-height: 1.15; color: var(--navy); margin: 14px 0 4px; }
.pg-sub { font-size: .98rem; color: var(--slate); margin-bottom: 10px; max-width: 95ch; line-height: 1.5; }
.h-sec { font-size: 1.22rem; font-weight: 500; letter-spacing: -.012em; color: var(--navy); margin: 22px 0 6px; }

/* Buttons */
.stApp button[kind="primary"], [data-testid^="stBaseButton-primary"] { background: linear-gradient(180deg, var(--btn2), var(--btn)); border: 1px solid var(--btn); border-radius: 8px; box-shadow: 0 1px 2px rgba(0,24,62,.25), inset 0 1px 0 rgba(255,255,255,.12); }
[data-testid^="stBaseButton-primary"] p, [data-testid^="stBaseButton-primary"] span { color: #fff !important; font-weight: 500; }
[data-testid^="stBaseButton-primary"]:hover:not(:disabled) { box-shadow: 0 8px 20px -8px rgba(0,24,62,.55), inset 0 1px 0 rgba(255,255,255,.16); transform: translateY(-1px); }
[data-testid^="stBaseButton-primary"]:disabled { background: var(--btnoff); border-color: var(--btnoff); box-shadow: none; }
[data-testid^="stBaseButton-secondary"], [data-testid="stPopoverButton"] { background: var(--card) !important; border-radius: 8px !important; border: 1px solid var(--line) !important; box-shadow: var(--lift); }
[data-testid^="stBaseButton-secondary"] p { color: var(--navy); }
[data-testid^="stBaseButton-secondary"]:hover:not(:disabled), [data-testid="stPopoverButton"]:hover { border-color: var(--navy) !important; }
.stApp button { transition: transform .16s var(--ease), box-shadow .2s var(--ease), border-color .15s, background-color .15s; }
[data-testid="stPopoverBody"] { border-radius: 14px !important; border: 1px solid var(--rule); box-shadow: 0 24px 60px -20px rgba(0,24,62,.35), 0 2px 6px rgba(0,24,62,.06) !important; }
[data-testid^="stBaseButton-"]:active:not(:disabled) { transform: scale(.985); }

/* Boxes to type and choose in */
[data-testid="stTextInputRootElement"], [data-testid="stNumberInputContainer"], [data-testid="stTextAreaRootElement"], [data-baseweb="input"], [data-baseweb="textarea"], [data-baseweb="select"] > div, [data-testid="stSelectbox"] [role="group"], [data-testid="stMultiSelect"] [role="group"] { border-radius: 8px !important; border-color: var(--line) !important; background: var(--card) !important;
    transition: border-color .15s, box-shadow .2s var(--ease); }
[data-baseweb="base-input"], [data-testid="stTextInputRootElement"] input, [data-testid="stNumberInputContainer"] input, [data-testid="stTextAreaRootElement"] textarea { background: var(--card) !important; }
[data-testid="stTextInputRootElement"]:focus-within, [data-testid="stNumberInputContainer"]:focus-within, [data-testid="stTextAreaRootElement"]:focus-within, [data-baseweb="input"]:focus-within, [data-baseweb="textarea"]:focus-within { border-color: var(--navy) !important; box-shadow: 0 0 0 3px rgba(0,24,62,.10); }
.stApp [data-baseweb="tag"], .stApp [data-tag] { background: var(--mist) !important; border: 1px solid var(--rule); border-radius: 6px !important; }
.stApp [data-baseweb="tag"] span, .stApp [data-baseweb="tag"] svg, .stApp [data-tag], .stApp [data-tag] * { color: var(--navy) !important; fill: var(--navy) !important; }
[data-testid="stFileUploaderDropzone"] { background: var(--card); border: 1.5px dashed var(--dash); border-radius: 12px; padding: 22px 20px; transition: border-color .15s, background-color .2s; }
[data-testid="stFileUploaderDropzone"]:hover { border-color: var(--navy); background: var(--paper); }

/* A row of choices is one control: pills in a track */
[data-testid="stRadio"] [role="radiogroup"][aria-orientation="horizontal"], [data-testid="stRadio"] [role="radiogroup"]:not([aria-orientation]) { display: inline-flex; flex-wrap: wrap; gap: 3px; background: var(--mist); border-radius: 11px; padding: 3px; width: fit-content; }
[data-testid="stRadio"] [role="radiogroup"] label { margin: 0 !important; padding: 6px 11px !important; border-radius: 8px; min-height: 0; cursor: pointer; transition: background-color .2s var(--ease), box-shadow .2s var(--ease); }
[data-testid="stRadio"] [role="radiogroup"] label div:has(+ [data-testid="stMarkdownContainer"]), [data-testid="stRadio"] label[data-baseweb="radio"] > div:first-child { display: none !important; }
[data-testid="stRadio"] [role="radiogroup"] label > div:last-child { padding-left: 0 !important; margin-left: 0 !important; }
[data-testid="stRadio"] [role="radiogroup"] label p { font-size: .86rem; color: var(--steel); transition: color .15s; }
[data-testid="stRadio"] [role="radiogroup"] label:hover p { color: var(--navy); }
[data-testid="stRadio"] [role="radiogroup"] label:has(input:checked) { background: var(--on); box-shadow: 0 1px 3px rgba(0,24,62,.16), 0 0 0 .5px rgba(0,24,62,.06); }
[data-testid="stRadio"] [role="radiogroup"] label:has(input:checked) p { color: var(--navy); font-weight: 600; }
[data-testid="stRadio"] [role="radiogroup"] label:has(input:focus-visible) { outline: 2px solid var(--ring); outline-offset: 1px; }

/* Surfaces */
div[data-testid="stExpander"] details { border: 1px solid var(--rule); border-radius: var(--r); background: var(--card); box-shadow: var(--lift); }
div[data-testid="stExpander"] summary p { font-weight: 500; font-size: .9rem; color: var(--navy); }
[data-testid="stDataFrame"], [data-testid="stTable"] { font-variant-numeric: tabular-nums; border-radius: var(--r); box-shadow: var(--lift); }
[data-testid="stVegaLiteChart"] { background: var(--card); border: 1px solid var(--rule); border-radius: 12px; box-shadow: var(--lift); padding: 6px 0 2px; box-sizing: border-box; overflow: hidden; }
[data-testid="stTabs"] [role="tab"] p { font-size: .92rem; }

/* Messages: quiet, with the colour in the text and a dot, not in a slab */
[data-testid="stAlertContainer"] { border-radius: var(--r) !important; padding: 11px 15px !important; border: 1px solid transparent; }
[data-testid="stAlertContainer"] p { font-size: .92rem; }
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentInfo"]) { background: var(--i-bg) !important; border-color: var(--i-ln); color: var(--steel) !important; }
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentWarning"]) { background: var(--w-bg) !important; border-color: var(--w-ln); color: var(--w-tx) !important; }
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentError"]) { background: var(--e-bg) !important; border-color: var(--e-ln); color: var(--e-tx) !important; }
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentSuccess"]) { background: var(--s-bg) !important; border-color: var(--s-ln); color: var(--s-tx) !important; }

/* Step tracker (import, running analysis) */
.trk { background: var(--card); border: 1px solid var(--rule); border-radius: 12px; padding: 4px 20px; margin: 8px 0 14px; box-shadow: var(--lift); }
.trk-row { display:flex; align-items:center; gap:14px; padding: 12px 0; border-bottom: 1px solid var(--mist); }
.trk-row:last-child { border-bottom: none; }
.trk-row .dot { width: 12px; height: 12px; border-radius: 50%; border: 2px solid var(--haze); flex: none; transition: background-color .3s, border-color .3s; }
.trk-row .lbl { font-weight: 500; min-width: 230px; color: var(--navy); } .trk-row .det { font-size: .85rem; color: var(--slate); }
.trk-row.done .dot { background: var(--ok); border-color: var(--ok); } .trk-row.fail .dot { background: var(--bad); border-color: var(--bad); }
.trk-row.act .dot { border-color: var(--navy); animation: pulse 1.6s infinite; } .trk-row.pend .lbl { color: var(--slate); font-weight: 400; }
.legend { font-size:.82rem; color: var(--slate); margin: 4px 0 10px; }
.legend span { display:inline-block; width:10px; height:10px; border-radius:50%; margin: 0 5px 0 14px; vertical-align:-1px; }
"""

APP = """
/* Badges beside a title */
.badge { display:inline-flex; align-items:center; gap:6px; font-size:.78rem; font-weight:500; padding: 3px 11px; border-radius: 999px; background: var(--mist); color: var(--steel); vertical-align: middle; margin-left: 12px; letter-spacing: 0; }
.badge.ok { color: var(--s-tx); background: var(--g-bg); } .badge.run { color: var(--steel); background: var(--mist); } .badge.warn { color: var(--a-tx); background: var(--a-bg); } .badge.bad { color: var(--e-tx); background: var(--r-bg); }

/* The four steps of a quote: pills in a track, a dot by each (green once it is done) */
.st-key-ws_step { margin: 6px 0 10px; }
.st-key-ws_step [role="radiogroup"], .st-key-lib_flt [role="radiogroup"] { background: var(--mist); border-radius: 11px; padding: 3px; gap: 3px !important; width: fit-content; }
.st-key-ws_step button, .st-key-lib_flt button { background: transparent !important; border: none !important; border-radius: 8px !important; box-shadow: none !important; padding: 7px 16px !important; min-height: 0 !important; height: auto !important; }
.st-key-ws_step button p, .st-key-lib_flt button p { color: var(--steel) !important; font-size: .88rem; }
.st-key-ws_step button:hover p, .st-key-lib_flt button:hover p { color: var(--navy) !important; }
.st-key-ws_step button[aria-checked="true"], .st-key-ws_step [data-testid="stBaseButton-segmented_controlActive"], .st-key-lib_flt button[aria-checked="true"], .st-key-lib_flt [data-testid="stBaseButton-segmented_controlActive"] { background: var(--on) !important; box-shadow: 0 1px 3px rgba(0,24,62,.16), 0 0 0 .5px rgba(0,24,62,.06) !important; }
.st-key-ws_step button[aria-checked="true"] p, .st-key-ws_step [data-testid="stBaseButton-segmented_controlActive"] p, .st-key-lib_flt button[aria-checked="true"] p, .st-key-lib_flt [data-testid="stBaseButton-segmented_controlActive"] p { color: var(--navy) !important; font-weight: 600; }
.st-key-ws_step button::before { content:""; width:8px; height:8px; border-radius:50%; margin-right:9px; border:1.5px solid var(--pip); box-sizing:border-box; flex:none; transition: background-color .3s, border-color .3s; }

/* Start: two ways in */
[class*="st-key-startcard"] { background: var(--card); border: 1px solid var(--rule); border-radius: 14px; box-shadow: var(--lift); padding: 24px 26px 26px; transition: transform .22s var(--ease), box-shadow .22s var(--ease); }
[class*="st-key-startcard"]:hover { transform: translateY(-2px); box-shadow: var(--lift2); }
.sc-t { font-size: 1.3rem; font-weight: 400; letter-spacing: -.015em; color: var(--navy); } .sc-d { color: var(--slate); font-size: .94rem; line-height: 1.5; margin: 4px 0 10px; min-height: 3em; }
.empty { text-align:center; padding: 34px 20px; background: var(--card); border: 1px solid var(--rule); border-radius: 14px; box-shadow: var(--lift); margin: 10px 0 16px; } .empty b { display:block; font-size: 1.1rem; font-weight: 500; color: var(--navy); } .empty div { color: var(--slate); margin-top: 4px; font-size: .94rem; }

/* Layers: one line of headings, amounts to the right */
.lh { font-size:.78rem; font-weight:500; color: var(--steel); } .lh.r { text-align: right; padding-right: 10px; }
[class*="st-key-q_lim_"] input, [class*="st-key-q_att_"] input, [class*="st-key-q_prem_"] input, [class*="st-key-q_mind_"] input, [class*="st-key-q_maxd_"] input, [class*="st-key-q_xl_"][class*="_lim_"] input, [class*="st-key-q_xl_"][class*="_att_"] input, [class*="st-key-q_xl_"][class*="_prem_"] input, [class*="st-key-q_xl_"][class*="_mind_"] input, [class*="st-key-q_xl_"][class*="_maxd_"] input { text-align: right; font-variant-numeric: tabular-nums; }

/* Results */
.rms-head { display:flex; justify-content:space-between; align-items:center; gap:14px; flex-wrap:wrap; margin: 2px 0 10px; }
.rms-meta { font-size:.9rem; color: var(--slate); }
.rms-pill { display:inline-block; font-size:.76rem; color: var(--steel); background: var(--card); border:1px solid var(--rule); border-radius:999px; padding:3px 11px; margin-left:6px; font-variant-numeric: tabular-nums; }
.rms-chips { display:flex; flex-wrap:wrap; gap:10px; margin: 2px 0 14px; }
.rms-chip { background: var(--card); border:1px solid var(--rule); border-radius: var(--r); padding: 8px 14px; font-size:.9rem; line-height:1.45; color: var(--navy); box-shadow: var(--lift); font-variant-numeric: tabular-nums; }
.rms-chip b { font-weight:500; font-size:.78rem; color: var(--slate); }
.rms-chip.good b::before, .rms-chip.bad b::before { content:""; display:inline-block; width:7px; height:7px; border-radius:50%; margin-right:7px; vertical-align:1px; background: var(--ok); } .rms-chip.bad b::before { background: var(--bad); }
.rms-kpis { display:grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; margin: 8px 0 12px; }
.rms-kpi { background: var(--card); border:1px solid var(--rule); border-radius:12px; padding: 15px 18px 14px; box-shadow: var(--lift); transition: transform .22s var(--ease), box-shadow .22s var(--ease); }
.rms-kpi:hover { transform: translateY(-2px); box-shadow: var(--lift2); }
.rms-kpi .k { display:flex; align-items:center; gap:7px; font-size:.8rem; font-weight:500; color: var(--slate); } .rms-kpi .k i { display:inline-block; width:7px; height:7px; border-radius:50%; flex:none; }
.rms-kpi .v { font-size:1.8rem; font-weight:300; letter-spacing:-.03em; line-height:1.2; margin: 5px 0 2px; color: var(--navy); font-variant-numeric: tabular-nums; overflow-wrap: anywhere; } .rms-kpi .v .pos, .rms-kpi .v .neg { font-weight: 400; }
.rms-kpi .s { font-size:.8rem; color: var(--slate); }
.rms-kpis.big { grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 14px; margin: 10px 0 12px; } .rms-kpis.big .rms-kpi { padding: 20px 24px 18px; border-radius: 14px; } .rms-kpis.big .k { font-size:.86rem; } .rms-kpis.big .v { font-size: 2.7rem; line-height: 1.12; margin: 8px 0 6px; } .rms-kpis.big .s { font-size: .88rem; }
.rms-say { font-size:1.02rem; line-height:1.6; margin: 2px 0 14px; color: var(--navy); } .rms-say b { font-weight: 600; }
.rms-sec { font-size:1.12rem; font-weight:500; letter-spacing:-.01em; margin: 22px 0 8px; color: var(--navy); } .rms-sec span { font-weight:400; font-size:.84rem; color: var(--slate); margin-left:10px; letter-spacing:0; }
.rms-tw { overflow-x:auto; background: var(--card); border:1px solid var(--rule); border-radius:12px; margin-bottom:12px; box-shadow: var(--lift); }
table.rms-tbl { border-collapse:collapse; width:100%; font-size:.9rem; margin:0; }
table.rms-tbl th { font-weight:500; font-size:.79rem; color: var(--steel); padding:10px 13px; white-space:nowrap; background: var(--paper); border:none; border-bottom:1px solid var(--rule); }
table.rms-tbl td { padding:8px 13px; border:none; border-bottom:1px solid var(--mist); white-space:nowrap; } table.rms-tbl tr:last-child td { border-bottom:none; }
table.rms-tbl tbody tr { transition: background-color .15s; } table.rms-tbl tbody tr:hover td { background-color: var(--hover); }
table.rms-tbl .l { text-align:left; } table.rms-tbl .r { text-align:right; font-variant-numeric: tabular-nums; } table.rms-tbl td.l { white-space:normal; min-width:90px; }
table.rms-tbl tr.tot td { font-weight:600; background: var(--paper); border-top:1px solid var(--rule); } table.rms-tbl tr.hl td { background:var(--pick); font-weight:600; } table.rms-tbl tr.dim td { color:var(--dim); }
.b { font-weight:600; } .pos { color: var(--bad); font-weight:600; } .neg { color: var(--ok); font-weight:600; } .mut { color: var(--slate); }
.tag { display:inline-block; padding:2px 9px; border-radius:999px; font-weight:500; font-size:.78rem; line-height:1.4; } .t-red { background:var(--r-bg); color:var(--e-tx); } .t-amber { background:var(--a-bg); color:var(--a-tx); } .t-green { background:var(--g-bg); color:var(--s-tx); } .t-pink { background:var(--p-bg); color:var(--p-tx); }
.rms-note { font-size:.84rem; color: var(--slate); margin: -2px 0 10px; }

/* Pulling results: one bar for the whole job, a line for each part */
.pull { background: var(--card); border:1px solid var(--rule); border-radius:14px; box-shadow: var(--lift2); padding: 20px 24px 14px; margin: 10px 0 12px; font-family: var(--font); }
.pull-top { display:flex; justify-content:space-between; align-items:baseline; gap:16px; color: var(--navy); font-size:1.08rem; font-weight:500; letter-spacing:-.01em; }
.pull-top strong { font-size:1.7rem; font-weight:300; letter-spacing:-.03em; font-variant-numeric: tabular-nums; white-space:nowrap; }
.pull-bar { height:10px; border-radius:99px; background: var(--mist); overflow:hidden; margin: 10px 0 6px; }
.pull-bar > div { position:relative; height:100%; min-width:10px; border-radius:99px; overflow:hidden; background: linear-gradient(90deg, var(--btn), var(--bar2)); transition: width .7s var(--ease); }
.pull-bar > div::after { content:""; position:absolute; inset:0; background: linear-gradient(90deg, transparent, rgba(255,255,255,.45), transparent); animation: sheen 1.7s ease-in-out infinite; }
.pull.bad .pull-bar > div { background: var(--bad); } .pull.bad .pull-bar > div::after { display:none; }
.pull-took { font-size:.8rem; color: var(--slate); font-variant-numeric: tabular-nums; }
.pull-rows { display:grid; grid-template-columns: repeat(auto-fit, minmax(330px, 1fr)); gap: 0 34px; margin-top: 10px; border-top:1px solid var(--mist); padding-top: 6px; }
.pull-row { display:flex; align-items:center; gap:11px; padding: 7px 0; font-size:.9rem; min-width:0; } .pull-row b { font-weight:500; color: var(--navy); white-space:nowrap; } .pull-row span { color: var(--slate); font-size:.84rem; font-variant-numeric: tabular-nums; }
.pull-row i { width:16px; height:16px; border-radius:50%; border:2px solid var(--haze); box-sizing:border-box; flex:none; position:relative; transition: background-color .3s, border-color .3s; }
.pull-row.pend b { color: var(--slate); font-weight:400; }
.pull-row.act i { border-color: var(--mist); border-top-color: var(--bar2); border-right-color: var(--bar2); animation: spin .9s linear infinite; }
.pull-row.done i { background: var(--ok); border-color: var(--ok); } .pull-row.done i::after { content:""; position:absolute; left:3.5px; top:.5px; width:3px; height:6.5px; border:solid var(--card); border-width:0 2px 2px 0; transform: rotate(45deg); }
.pull-row.fail i { background: var(--bad); border-color: var(--bad); } .pull-row.fail span { color: var(--bad); }

/* Seismograph trace: shown while RMS or the geocoder is working, drawn from left to right as the work gets done */
.pp-seismogram { border:1px solid var(--rule); background: var(--card); border-radius:14px; padding:14px 18px 12px; margin:10px 0; box-shadow: var(--lift2); }
.pp-wave-title { display:flex; justify-content:space-between; gap:12px; font-size:.88rem; color: var(--slate); } .pp-wave-title strong { font-weight:500; font-variant-numeric: tabular-nums; color: var(--navy); }
.pp-wave-frame { position:relative; height:84px; margin:8px 0 2px; overflow:hidden; border-radius:8px; background: repeating-linear-gradient(to right,transparent 0,transparent 35px,var(--grid1) 36px), repeating-linear-gradient(to bottom,transparent 0,transparent 20px,var(--grid2) 21px), var(--paper); }
.pp-trace { position:absolute; inset:0; transition: clip-path .45s linear; } .pp-trace svg { display:block; width:100%; height:100%; }
.pp-wave-ink { fill:none; stroke: var(--navy); stroke-width:1.25; stroke-linejoin:round; stroke-linecap:round; vector-effect:non-scaling-stroke; }
.pp-live .pp-trace { transition:none; animation: pp-sweep 7s linear infinite; }
@keyframes pp-sweep { 0%{clip-path:inset(0 100% 0 0);opacity:1} 86%{clip-path:inset(0 0 0 0);opacity:1} 95%{clip-path:inset(0 0 0 0);opacity:0} 100%{clip-path:inset(0 100% 0 0);opacity:0} }
"""

MOTION = """
/* The app is working: a thin line across the top, and a moving sheen on progress bars */
.stApp::before { content:""; position: fixed; top:0; left:0; right:0; height:3px; z-index: 1000; pointer-events:none; opacity:0; background: linear-gradient(90deg, transparent 0, var(--navy2) 35%, #6EA3DA 50%, var(--navy2) 65%, transparent 100%) 0 0/45% 100% no-repeat; transition: opacity .25s; }
.stApp[data-test-script-state="running"]::before { opacity:1; transition-delay:.35s; animation: sweep 1.25s linear infinite; }
[data-testid="stProgressBarTrack"] { background-color: var(--mist) !important; border-radius: 99px; overflow: hidden; }
[data-testid="stProgressBarTrack"] > div { position: relative; overflow:hidden; background: linear-gradient(90deg, var(--btn), var(--bar2)) !important; border-radius: 99px; transition: width .35s var(--ease), transform .35s var(--ease); }
[data-testid="stProgressBarTrack"] > div::after { content:""; position:absolute; inset:0; background: linear-gradient(90deg, transparent, rgba(255,255,255,.5), transparent); animation: sheen 1.5s ease-in-out infinite; }
/* Arriving: figures step in one after another, curves are drawn from left to right, a new tab fades in */
.rms-kpi { animation: rise .42s var(--ease) backwards; } .rms-kpi:nth-child(2) { animation-delay:.05s; } .rms-kpi:nth-child(3) { animation-delay:.1s; } .rms-kpi:nth-child(4) { animation-delay:.15s; } .rms-kpi:nth-child(n+5) { animation-delay:.2s; }
[data-testid="stVegaLiteChart"] canvas, [data-testid="stVegaLiteChart"] svg.marks { animation: draw .85s var(--ease) backwards; }
[data-testid="stPopoverBody"] { animation: fade .16s ease-out backwards; }
[data-testid="stTabs"] [role="tabpanel"] { animation: fade .3s ease-out backwards; }
[data-testid="stAlert"] { animation: fade .25s ease-out backwards; }
/* the row of screens is clear at the top of the page and turns solid once the page moves under it */
@supports (animation-timeline: scroll()) { .st-key-nav { animation: solid linear both; animation-timeline: scroll(nearest); animation-range: 0 120px; } }
@keyframes solid { from { background: var(--nav0); box-shadow: 0 0 0 100vmax var(--nav0); backdrop-filter: none; } }
@keyframes pulse { 0%{box-shadow:0 0 0 0 rgba(var(--glow),.4);} 70%{box-shadow:0 0 0 8px rgba(var(--glow),0);} 100%{box-shadow:0 0 0 0 rgba(var(--glow),0);} }
@keyframes spin { to{transform:rotate(360deg);} }
@keyframes sweep { from{background-position:-90% 0;} to{background-position:190% 0;} }
@keyframes sheen { from{transform:translateX(-100%);} to{transform:translateX(100%);} }
@keyframes rise { from{opacity:0; transform:translateY(10px);} }
@keyframes fade { from{opacity:0;} }
@keyframes draw { from{clip-path:inset(0 100% 0 0);} to{clip-path:inset(0 0 0 0);} }
"""

# a change of page: each has its own copy of the movement, because a browser replays one only when its name changes - so a click inside a page never does
ENTER = "\n".join(f'.st-key-scr_{s} {{ animation: enter_{s} .38s var(--ease) backwards; }}\n@keyframes enter_{s} {{ from {{ opacity:0; transform:translateY(8px); }} }}'
                  for s in SCREENS)

LAST = """@media (prefers-reduced-motion: reduce) { .stApp *, .stApp *::before, .stApp *::after, .stApp::before { animation: none !important; transition: none !important; } .trk-row.act .dot { background: var(--navy); }
    .stApp[data-test-script-state="running"]::before { background: var(--navy2); } }
@media (max-width: 760px) { .block-container { padding-left: 1rem; padding-right: 1rem; } .mast { flex-direction: column; align-items: flex-start; gap: 8px; } .pg-title { font-size: 1.8rem; } .rms-kpis.big .v { font-size: 2.1rem; } .badge { margin-left: 8px; } .mast .ttl { padding-left: 0; border-left: none; } .mast .ver { display: none; } .trk-row .lbl { min-width: 0; } .st-key-nav { position: static; } }
@media print { .stApp::before, .st-key-nav, .mast .st { display: none !important; } }
"""

# Dark mode. The switch in the header sets data-pp="dark" on the page (SWITCH below), so it is instant, belongs to one browser, and never re-runs
# the app or interrupts work. Colours are the same variables; the rules after them reach the parts Streamlit colours by itself. Tables and charts are
# drawn as pictures (canvas) with the light theme: they are turned over, and `screen` lets the card show through where they were white.
_DARK_VARS = """:root[data-pp="dark"] { color-scheme:dark; --navy:#E8EEF7; --navy2:#6EA3DA; --steel:#BAC7D9; --slate:#94A5BD; --haze:#43556F; --rule:#24344B; --mist:#1B2A40; --paper:#17243A;
         --ok:#4DB88A; --warn:#E0A63F; --bad:#F08A96; --lift:0 1px 2px rgba(0,0,0,.3); --lift2:0 1px 2px rgba(0,0,0,.35), 0 14px 32px -14px rgba(0,0,0,.7);
         --card:#121E31; --on:#2E4467; --line:#33455F; --hover:#18263C; --pick:#21395A; --dim:#7F90A8; --ring:#7FB0E6; --btn:#2A66B0; --btn2:#3674C2; --btnoff:#2A3A52; --bar2:#6EA3DA; --glow:110,163,218;
         --page:linear-gradient(180deg,#101C30 0,#0A1322 320px) no-repeat #0A1322; --nav:rgba(13,23,40,.94); --nav0:rgba(13,23,40,0); --chip:rgba(27,42,64,.75); --dash:#43556F; --pip:#5F738F; --grid1:#1D2C43; --grid2:#1A283E;
         --i-bg:#14233A; --i-ln:#263B58; --w-bg:#2A2213; --w-ln:#4D3E1B; --w-tx:#F0D08A; --e-bg:#2E181E; --e-ln:#572B35; --e-tx:#F7B3BB; --s-bg:#11291F; --s-ln:#214B39; --s-tx:#9ADDBE;
         --g-bg:#143326; --a-bg:#3A2D12; --a-tx:#F0C978; --r-bg:#3D1C24; --p-bg:#36203A; --p-tx:#E3B3DC; }
"""
_DARK = """
{ background:#0A1322; }
.stApp input, .stApp textarea { color:var(--navy) !important; -webkit-text-fill-color:var(--navy); caret-color:var(--navy); }
.stApp input::placeholder, .stApp textarea::placeholder { color:var(--dim) !important; -webkit-text-fill-color:var(--dim); }
.stApp input:disabled, .stApp textarea:disabled { -webkit-text-fill-color:var(--slate); }
.mast .wm b { color:#fff; }
[data-testid="stTabs"] [role="tab"], [data-testid="stSelectbox"] [data-baseweb="select"] *, [data-testid="stMultiSelect"] [data-baseweb="select"] *, [data-testid="stSelectbox"] [role="group"] * { color:var(--navy) !important; }
[data-testid="stTabs"] [role="tab"]:not([aria-selected="true"]) { color:var(--slate) !important; }
[data-testid="stTabs"] [data-baseweb="tab-highlight"] { background:var(--navy2) !important; }
[data-testid="stTabs"] [data-baseweb="tab-border"] { background:var(--rule) !important; }
[data-baseweb="popover"] > div, [data-baseweb="popover"] [data-baseweb="menu"], [data-testid="stSelectboxVirtualDropdown"], [data-testid="stMultiSelectVirtualDropdown"], [data-testid="stPopoverBody"], [data-baseweb="calendar"], [data-baseweb="calendar"] * { background:var(--paper) !important; color:var(--navy) !important; }
[data-baseweb="popover"] li, [data-baseweb="popover"] li * { background:transparent !important; color:var(--navy) !important; }
[data-baseweb="popover"] li:hover, [data-baseweb="popover"] li[aria-selected="true"] { background:var(--pick) !important; }
[data-testid="stTooltipContent"], [data-testid="stTooltipContent"] * { background:var(--mist) !important; color:var(--navy) !important; }
[data-testid="stToast"], [role="dialog"] { background:var(--paper) !important; color:var(--navy) !important; border:1px solid var(--line); }
[data-testid="stToast"] * { color:var(--navy) !important; }
[data-testid="stExpander"] summary, [data-testid="stExpander"] details { background:var(--card) !important; color:var(--navy) !important; border-color:var(--rule) !important; }
[data-testid="stExpander"] summary:hover { background:var(--hover) !important; }
[data-testid="stFileUploaderDropzoneInstructions"], [data-testid="stFileUploaderDropzoneInstructions"] *, [data-testid="stFileUploaderFile"], [data-testid="stFileUploaderFile"] * { color:var(--slate) !important; }
.stApp code, .stApp pre, .stApp pre * { background-color:var(--mist) !important; color:var(--navy) !important; }
[data-testid="stElementToolbarButtonContainer"] { background:var(--mist) !important; color:var(--navy) !important; }
[data-testid="stElementToolbarButtonContainer"] * { color:var(--navy) !important; }
[data-testid="stNumberInputContainer"] button { background:var(--mist) !important; color:var(--navy) !important; }
.stApp hr { border-color:var(--rule) !important; }
.stApp a:not([data-testid]) { color:var(--navy2) !important; }
[data-testid="stLinkButton"] a { background:var(--card) !important; border-color:var(--line) !important; color:var(--navy) !important; }
[data-testid="stLinkButton"] a * { color:var(--navy) !important; }
[data-testid="stLinkButton"] a:hover { border-color:var(--navy) !important; }
[data-testid="stCheckbox"] p { color:var(--navy); }
[data-testid="stCheckbox"] label:has(input:not(:checked)) > span:first-child { background:var(--card) !important; border-color:var(--dash) !important; }
[data-testid="stCheckbox"] label:has(input:checked) > span:first-child { background-color:var(--btn2) !important; border-color:var(--btn2) !important; }
[data-testid="stCheckbox"] label:has(input:not(:checked)) > div:first-child:has(> div:empty) { background:var(--dash) !important; }
[data-testid="stCheckbox"] label:has(input:checked) > div:first-child:has(> div:empty) { background:var(--btn2) !important; }
[data-baseweb="select"] input:focus-visible { outline:none !important; }
.stApp [data-baseweb="select"]:has(input:disabled) { opacity:.5; }
[data-testid="stPopoverBody"] { --mist:#0E192B; }
[data-testid="stTextInputRootElement"] button, [data-testid="stTextInputRootElement"] button * { color:var(--slate) !important; background:transparent !important; }
[data-testid="stTooltipIcon"] svg { stroke:var(--slate) !important; }
.stApp .stMarkdownColoredText { filter:brightness(1.5); }
#vg-tooltip-element { background:var(--mist) !important; color:var(--navy) !important; border-color:var(--line) !important; }
#vg-tooltip-element * { color:var(--navy) !important; }
.gdg-style, [id="portal"] > div { --gdg-bg-cell:#17243A; --gdg-text-dark:#E8EEF7; --gdg-text-medium:#94A5BD; --gdg-text-light:#7F90A8; --gdg-accent-color:#6EA3DA; --gdg-accent-light:#21395A; color:var(--navy); }
.glide-select [class$="-control"], .glide-select [class$="-menu"], [id="portal"] [class*="click-outside-ignore"] { background:var(--paper) !important; border-color:var(--ring) !important; }
.glide-select [class$="-menu"] { box-shadow:0 0 0 1px var(--line), 0 12px 28px rgba(0,0,0,.5) !important; }
.glide-select [class$="-singleValue"], .glide-select [class$="-singleValue"] *, .glide-select [class$="-option"] { color:var(--navy) !important; }
.glide-select [class$="-option"]:hover, .glide-select [class$="-option"][aria-selected="true"] { background:var(--pick) !important; }
[id="portal"] input, [id="portal"] textarea { color:var(--navy) !important; -webkit-text-fill-color:var(--navy); }
[data-testid="stDataFrame"] canvas, [data-testid="stVegaLiteChart"] canvas, [data-testid="stVegaLiteChart"] svg.marks { filter:invert(1) hue-rotate(180deg); mix-blend-mode:screen; }
[data-testid="stDataFrame"] { background:var(--card); isolation:isolate; }
.rms-kpi .k i, .legend span { filter:brightness(1.35); }
"""


def _scoped(rules: str) -> str:
    """Each rule, for dark mode only. (A selector that is empty is the page itself.)"""
    out = []
    for line in filter(None, map(str.strip, rules.splitlines())):
        sel, body = line.split("{", 1)
        out.append(", ".join(f':root[data-pp="dark"] {x.strip()}'.strip() for x in sel.split(",")) + " {" + body)
    return "\n".join(out)


# never on paper: a printed page is always light
DARK = "@media screen {\n" + _DARK_VARS + _scoped(_DARK) + "\n}\n"

SWITCH_CSS = """
/* Dark mode switch; shown once the script behind it is there */
.pp-theme { display:none; position:relative; width:48px; height:26px; padding:0; margin-left:4px; border-radius:999px; border:1px solid var(--line); background:var(--mist); cursor:pointer; flex:none; }
:root[data-pp] .pp-theme { display:inline-block; }
.pp-theme:hover { border-color:var(--ring); }
.pp-theme::before, .pp-theme::after { content:""; position:absolute; top:5px; width:14px; height:14px; background:var(--slate); -webkit-mask:var(--ic) center/contain no-repeat; mask:var(--ic) center/contain no-repeat; z-index:1; transition:background-color .25s; }
.pp-theme::before { left:5px; background:var(--warn); --ic:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' stroke='%23000' stroke-width='2.2' stroke-linecap='round'%3E%3Ccircle cx='12' cy='12' r='4.6'/%3E%3Cpath d='M12 2v2.4M12 19.6V22M2 12h2.4M19.6 12H22M4.9 4.9l1.7 1.7M17.4 17.4l1.7 1.7M4.9 19.1l1.7-1.7M17.4 6.6l1.7-1.7'/%3E%3C/svg%3E"); }
.pp-theme::after { right:5px; --ic:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath d='M20.5 14.6A9 9 0 0 1 9.4 3.5a9 9 0 1 0 11.1 11.1z'/%3E%3C/svg%3E"); }
.pp-theme i { position:absolute; top:2px; left:2px; width:20px; height:20px; border-radius:50%; background:var(--card); box-shadow:0 1px 3px rgba(0,0,0,.28); transition:transform .28s var(--ease); }
:root[data-pp="dark"] .pp-theme i { transform:translateX(22px); background:#0A1322; }
:root[data-pp="dark"] .pp-theme::before { background:var(--dim); }
:root[data-pp="dark"] .pp-theme::after { background:#CFE0F5; }
.st-key-pp_switch { position:absolute !important; width:0 !important; height:0 !important; overflow:hidden; }
::view-transition-old(root), ::view-transition-new(root) { animation-duration:.28s; }
"""

SWITCH_HTML = '<button type="button" class="pp-theme" role="switch" aria-label="Dark mode" title="Dark mode"><i></i></button>'

# Runs in a small hidden frame of the same site. The choice is kept in the browser. If a browser forbids any of this, the page simply stays light.
SWITCH = """<script>
(function(){try{
  var W=window.parent,D=W.document,R=D.documentElement,K='pacificpoint_theme';
  function sync(){D.querySelectorAll('.pp-theme').forEach(function(b){b.setAttribute('aria-checked',R.getAttribute('data-pp')==='dark')})}
  function set(v){R.setAttribute('data-pp',v);sync()}
  var old='light';try{old=W.localStorage.getItem(K)}catch(e){}
  set(old==='dark'?'dark':'light');
  if(W.__ppTheme){D.removeEventListener('click',W.__ppTheme.click);D.removeEventListener('focusin',W.__ppTheme.sync)}
  function click(e){
    if(!e.target.closest||!e.target.closest('.pp-theme'))return;
    var v=R.getAttribute('data-pp')==='dark'?'light':'dark';
    try{W.localStorage.setItem(K,v)}catch(x){}
    if(D.startViewTransition&&!W.matchMedia('(prefers-reduced-motion: reduce)').matches)D.startViewTransition(function(){set(v)});else set(v);
  }
  W.__ppTheme={click:click,sync:sync};
  D.addEventListener('click',click);D.addEventListener('focusin',sync);
}catch(e){}})();
</script>"""

CSS = BASE + APP + MOTION + ENTER + SWITCH_CSS + DARK + LAST


def _build_seismogram(n=900, w=720.0, mid=40.0, amp=35.0, seed=11):
    """Synthetic broadband seismogram: dead-flat pre-event line, small P onset, rising P coda, a short violent
    S-wave burst, then a long decaying coda; plus a small foreshock tremor. Deterministic (seeded)."""
    rnd = random.Random(seed)
    ys, low, mic = [], 0.0, 0.0
    ph = [rnd.uniform(0, 6.283) for _ in range(4)]
    def smooth(a, b, x):
        t = min(1.0, max(0.0, (x - a) / (b - a)));  return t * t * (3 - 2 * t)
    for i in range(n):
        t = i / (n - 1)
        # envelope ---------------------------------------------------------------------------------------------
        env = 0.0
        env += 0.015 * smooth(0.02, 0.10, t)                                  # barely-there microseism
        env += 0.20 * smooth(0.115, 0.123, t) * math.exp(-(t - 0.123) * 7.0)  # P arrival: sharp, small
        env += 0.085 * smooth(0.125, 0.45, t) * (1 - smooth(0.45, 0.56, t))   # P coda, slowly building
        env += 0.17 * math.exp(-((t - 0.285) / 0.022) ** 2)                   # small foreshock burst
        s = smooth(0.575, 0.60, t)                                            # S arrival: abrupt
        env += s * (0.22 + 0.78 * math.exp(-((t - 0.665) / 0.050) ** 2)) * (1 - 0.0)  # main shaking
        env += s * 0.30 * math.exp(-(t - 0.60) * 3.4)                         # long decaying coda
        env = min(env, 1.0)
        # carriers: P is high-frequency, S is lower-frequency and larger ---------------------------------------
        k = smooth(0.50, 0.62, t)
        f1 = 2 * math.pi / (4.4 + 2.8 * k); f2 = 2 * math.pi / (2.9 + 1.3 * k); f3 = 2 * math.pi / (7.0 + 4.5 * k)
        wob = 1 + 0.25 * math.sin(i * 0.031 + ph[3])
        carrier = (0.62 * math.sin(i * f1 + ph[0]) + 0.40 * math.sin(i * f2 * wob + ph[1])
                   + 0.30 * math.sin(i * f3 + ph[2]))
        low = 0.72 * low + rnd.gauss(0, 0.55)                                   # coloured noise = irregular peaks
        mic = 0.90 * mic + rnd.gauss(0, 0.10)
        v = env * (carrier + (0.55 - 0.30 * k) * low) + (0.012 * mic if t < 0.115 else 0.0)
        if t < 0.115: v = 0.0 if t < 0.06 else 0.004 * mic                      # dead flat before the onset
        ys.append(v)
    peak = max(abs(y) for y in ys) or 1.0
    ys = [mid - amp * 0.96 * y / peak for y in ys]
    pts = [f"{i * w / (n - 1):.1f} {y:.1f}" for i, y in enumerate(ys)]
    return "M" + " L".join(pts), ys


WAVE_PATH = _build_seismogram()[0]                 # drawn once, when the module is loaded


def wave_markup(pct=None, label="Processing") -> str:
    """A seismograph trace that is drawn left to right. With a measured pct the trace is revealed exactly that far; with
    no pct it sweeps continuously (and says 'Working', never an invented percentage). Nothing is drawn ahead of the pen."""
    known = pct is not None
    p = max(0.0, min(100.0, float(pct or 0)))
    value = f"{p:.0f}%" if known else "Working"
    reveal = f' style="clip-path:inset(0 {100 - p:.1f}% 0 0)"' if known else ""
    return (f'<div class="pp-seismogram{"" if known else " pp-live"}" role="status" aria-label="{html.escape(str(label))}: {value}">'
            f'<div class="pp-wave-title"><span>{html.escape(str(label))}</span><strong>{value}</strong></div>'
            f'<div class="pp-wave-frame"><div class="pp-trace"{reveal}><svg viewBox="0 0 720 80" preserveAspectRatio="none" '
            f'aria-hidden="true"><path class="pp-wave-ink" d="{WAVE_PATH}"/></svg></div></div></div>')
