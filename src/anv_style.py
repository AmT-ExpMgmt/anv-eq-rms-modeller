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
         --font:"Söhne","Soehne Buch","Segoe UI Variable Text","Segoe UI",-apple-system,"Helvetica Neue",Arial,sans-serif; }
.stApp { color:var(--navy); background:linear-gradient(180deg,#F3F6FA 0,#FFFFFF 300px) no-repeat #fff; }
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
:focus-visible { outline: 2px solid #527699 !important; outline-offset: 2px; }

/* Header, then the screens; the row of screens stays in view while the page scrolls */
.mast { display:flex; align-items:center; gap: 24px; flex-wrap: wrap; padding: 8px 2px 10px; }
.mast .wm { font-size: 1.5rem; font-weight: 300; letter-spacing: -.02em; color: var(--navy); line-height: 1.1; white-space: nowrap; }
.mast .wm b { font-weight: 600; }
.mast .ttl { font-size: .92rem; color: var(--slate); padding-left: 16px; border-left: 1px solid var(--haze); line-height: 1.5; }
.mast .sp { flex: 1; }
.mast .st { display:flex; gap: 8px; flex-wrap: wrap; align-items:center; font-size: .78rem; color: var(--slate); }
.mast .st span { display:inline-flex; align-items:center; gap: 7px; white-space: nowrap; }
.mast .st > span:not(.ver) { background: rgba(255,255,255,.8); border: 1px solid var(--rule); border-radius: 999px; padding: 4px 11px; }
.mast .st b { font-weight: 500; color: var(--navy); }
.lamp { display:inline-block; width: 7px; height: 7px; border-radius: 50%; background: var(--haze); flex: none; }
.lamp.on { background: var(--ok); } .lamp.off { background: var(--warn); } .lamp.bad { background: var(--bad); }
.mast .ver { color: var(--slate); font-variant-numeric: tabular-nums; margin-left: 4px; }
.st-key-nav { position: sticky; top: 0; z-index: 90; width: 100% !important; background: rgba(244,247,251,.95); box-shadow: 0 0 0 100vmax rgba(244,247,251,.95); clip-path: inset(0 -100vmax); backdrop-filter: blur(10px); -webkit-backdrop-filter: blur(10px); }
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
.stApp button[kind="primary"], [data-testid^="stBaseButton-primary"] { background: linear-gradient(180deg, var(--navy2), var(--navy)); border: 1px solid var(--navy); border-radius: 8px; box-shadow: 0 1px 2px rgba(0,24,62,.25), inset 0 1px 0 rgba(255,255,255,.12); }
[data-testid^="stBaseButton-primary"] p, [data-testid^="stBaseButton-primary"] span { color: #fff !important; font-weight: 500; }
[data-testid^="stBaseButton-primary"]:hover:not(:disabled) { box-shadow: 0 8px 20px -8px rgba(0,24,62,.55), inset 0 1px 0 rgba(255,255,255,.16); transform: translateY(-1px); }
[data-testid^="stBaseButton-primary"]:disabled { background: var(--haze); border-color: var(--haze); box-shadow: none; }
[data-testid^="stBaseButton-secondary"], [data-testid="stPopoverButton"] { background: #fff !important; border-radius: 8px !important; border: 1px solid #CBD5E0 !important; box-shadow: var(--lift); }
[data-testid^="stBaseButton-secondary"] p { color: var(--navy); }
[data-testid^="stBaseButton-secondary"]:hover:not(:disabled), [data-testid="stPopoverButton"]:hover { border-color: var(--navy) !important; }
.stApp button { transition: transform .16s var(--ease), box-shadow .2s var(--ease), border-color .15s, background-color .15s; }
[data-testid="stPopoverBody"] { border-radius: 14px !important; border: 1px solid var(--rule); box-shadow: 0 24px 60px -20px rgba(0,24,62,.35), 0 2px 6px rgba(0,24,62,.06) !important; }
[data-testid^="stBaseButton-"]:active:not(:disabled) { transform: scale(.985); }

/* Boxes to type and choose in */
[data-testid="stTextInputRootElement"], [data-testid="stNumberInputContainer"], [data-testid="stTextAreaRootElement"], [data-baseweb="input"], [data-baseweb="textarea"], [data-baseweb="select"] > div, [data-testid="stSelectbox"] [role="group"], [data-testid="stMultiSelect"] [role="group"] { border-radius: 8px !important; border-color: #CBD5E0 !important; background: #fff !important;
    transition: border-color .15s, box-shadow .2s var(--ease); }
[data-baseweb="base-input"], [data-testid="stTextInputRootElement"] input, [data-testid="stNumberInputContainer"] input, [data-testid="stTextAreaRootElement"] textarea { background: #fff !important; }
[data-testid="stTextInputRootElement"]:focus-within, [data-testid="stNumberInputContainer"]:focus-within, [data-testid="stTextAreaRootElement"]:focus-within, [data-baseweb="input"]:focus-within, [data-baseweb="textarea"]:focus-within { border-color: var(--navy) !important; box-shadow: 0 0 0 3px rgba(0,24,62,.10); }
.stApp [data-baseweb="tag"], .stApp [data-tag] { background: var(--mist) !important; border: 1px solid var(--rule); border-radius: 6px !important; }
.stApp [data-baseweb="tag"] span, .stApp [data-baseweb="tag"] svg, .stApp [data-tag], .stApp [data-tag] * { color: var(--navy) !important; fill: var(--navy) !important; }
[data-testid="stFileUploaderDropzone"] { background: #fff; border: 1.5px dashed #B4C2D2; border-radius: 12px; padding: 22px 20px; transition: border-color .15s, background-color .2s; }
[data-testid="stFileUploaderDropzone"]:hover { border-color: var(--navy); background: var(--paper); }

/* A row of choices is one control: pills in a track */
[data-testid="stRadio"] [role="radiogroup"][aria-orientation="horizontal"], [data-testid="stRadio"] [role="radiogroup"]:not([aria-orientation]) { display: inline-flex; flex-wrap: wrap; gap: 3px; background: var(--mist); border-radius: 11px; padding: 3px; width: fit-content; }
[data-testid="stRadio"] [role="radiogroup"] label { margin: 0 !important; padding: 6px 11px !important; border-radius: 8px; min-height: 0; cursor: pointer; transition: background-color .2s var(--ease), box-shadow .2s var(--ease); }
[data-testid="stRadio"] [role="radiogroup"] label div:has(+ [data-testid="stMarkdownContainer"]), [data-testid="stRadio"] label[data-baseweb="radio"] > div:first-child { display: none !important; }
[data-testid="stRadio"] [role="radiogroup"] label > div:last-child { padding-left: 0 !important; margin-left: 0 !important; }
[data-testid="stRadio"] [role="radiogroup"] label p { font-size: .86rem; color: var(--steel); transition: color .15s; }
[data-testid="stRadio"] [role="radiogroup"] label:hover p { color: var(--navy); }
[data-testid="stRadio"] [role="radiogroup"] label:has(input:checked) { background: #fff; box-shadow: 0 1px 3px rgba(0,24,62,.16), 0 0 0 .5px rgba(0,24,62,.06); }
[data-testid="stRadio"] [role="radiogroup"] label:has(input:checked) p { color: var(--navy); font-weight: 600; }
[data-testid="stRadio"] [role="radiogroup"] label:has(input:focus-visible) { outline: 2px solid #527699; outline-offset: 1px; }

/* Surfaces */
div[data-testid="stExpander"] details { border: 1px solid var(--rule); border-radius: var(--r); background: #fff; box-shadow: var(--lift); }
div[data-testid="stExpander"] summary p { font-weight: 500; font-size: .9rem; color: var(--navy); }
[data-testid="stDataFrame"], [data-testid="stTable"] { font-variant-numeric: tabular-nums; border-radius: var(--r); box-shadow: var(--lift); }
[data-testid="stVegaLiteChart"] { background: #fff; border: 1px solid var(--rule); border-radius: 12px; box-shadow: var(--lift); padding: 6px 0 2px; box-sizing: border-box; overflow: hidden; }
[data-testid="stTabs"] [role="tab"] p { font-size: .92rem; }

/* Messages: quiet, with the colour in the text and a dot, not in a slab */
[data-testid="stAlertContainer"] { border-radius: var(--r) !important; padding: 11px 15px !important; border: 1px solid transparent; }
[data-testid="stAlertContainer"] p { font-size: .92rem; }
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentInfo"]) { background: #F1F5FA !important; border-color: #DCE5EF; color: var(--steel) !important; }
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentWarning"]) { background: #FFF9EB !important; border-color: #F3E2B8; color: #6E4A05 !important; }
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentError"]) { background: #FDF3F3 !important; border-color: #F2D3D6; color: #8E2A36 !important; }
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentSuccess"]) { background: #F0F8F4 !important; border-color: #CFE6DA; color: #1F5D42 !important; }

/* Step tracker (import, running analysis) */
.trk { background: #fff; border: 1px solid var(--rule); border-radius: 12px; padding: 4px 20px; margin: 8px 0 14px; box-shadow: var(--lift); }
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
.badge.ok { color: #1F5D42; background: #E6F3EC; } .badge.run { color: var(--steel); background: var(--mist); } .badge.warn { color: #7A4F0C; background: #FBF0DA; } .badge.bad { color: #8E2A36; background: #FBE9EA; }

/* The four steps of a quote: pills in a track, a dot by each (green once it is done) */
.st-key-ws_step { margin: 6px 0 10px; }
.st-key-ws_step [role="radiogroup"], .st-key-lib_flt [role="radiogroup"] { background: var(--mist); border-radius: 11px; padding: 3px; gap: 3px !important; width: fit-content; }
.st-key-ws_step button, .st-key-lib_flt button { background: transparent !important; border: none !important; border-radius: 8px !important; box-shadow: none !important; padding: 7px 16px !important; min-height: 0 !important; height: auto !important; }
.st-key-ws_step button p, .st-key-lib_flt button p { color: var(--steel) !important; font-size: .88rem; }
.st-key-ws_step button:hover p, .st-key-lib_flt button:hover p { color: var(--navy) !important; }
.st-key-ws_step button[aria-checked="true"], .st-key-ws_step [data-testid="stBaseButton-segmented_controlActive"], .st-key-lib_flt button[aria-checked="true"], .st-key-lib_flt [data-testid="stBaseButton-segmented_controlActive"] { background: #fff !important; box-shadow: 0 1px 3px rgba(0,24,62,.16), 0 0 0 .5px rgba(0,24,62,.06) !important; }
.st-key-ws_step button[aria-checked="true"] p, .st-key-ws_step [data-testid="stBaseButton-segmented_controlActive"] p, .st-key-lib_flt button[aria-checked="true"] p, .st-key-lib_flt [data-testid="stBaseButton-segmented_controlActive"] p { color: var(--navy) !important; font-weight: 600; }
.st-key-ws_step button::before { content:""; width:8px; height:8px; border-radius:50%; margin-right:9px; border:1.5px solid #A9B8C9; box-sizing:border-box; flex:none; transition: background-color .3s, border-color .3s; }

/* Start: two ways in */
[class*="st-key-startcard"] { background: #fff; border: 1px solid var(--rule); border-radius: 14px; box-shadow: var(--lift); padding: 24px 26px 26px; transition: transform .22s var(--ease), box-shadow .22s var(--ease); }
[class*="st-key-startcard"]:hover { transform: translateY(-2px); box-shadow: var(--lift2); }
.sc-t { font-size: 1.3rem; font-weight: 400; letter-spacing: -.015em; color: var(--navy); } .sc-d { color: var(--slate); font-size: .94rem; line-height: 1.5; margin: 4px 0 10px; min-height: 3em; }
.empty { text-align:center; padding: 34px 20px; background: #fff; border: 1px solid var(--rule); border-radius: 14px; box-shadow: var(--lift); margin: 10px 0 16px; } .empty b { display:block; font-size: 1.1rem; font-weight: 500; color: var(--navy); } .empty div { color: var(--slate); margin-top: 4px; font-size: .94rem; }

/* Layers: one line of headings, amounts to the right */
.lh { font-size:.78rem; font-weight:500; color: var(--steel); } .lh.r { text-align: right; padding-right: 10px; }
[class*="st-key-q_lim_"] input, [class*="st-key-q_att_"] input, [class*="st-key-q_prem_"] input, [class*="st-key-q_mind_"] input, [class*="st-key-q_maxd_"] input, [class*="st-key-q_xl_"][class*="_lim_"] input, [class*="st-key-q_xl_"][class*="_att_"] input, [class*="st-key-q_xl_"][class*="_prem_"] input, [class*="st-key-q_xl_"][class*="_mind_"] input, [class*="st-key-q_xl_"][class*="_maxd_"] input { text-align: right; font-variant-numeric: tabular-nums; }

/* Results */
.rms-head { display:flex; justify-content:space-between; align-items:center; gap:14px; flex-wrap:wrap; margin: 2px 0 10px; }
.rms-meta { font-size:.9rem; color: var(--slate); }
.rms-pill { display:inline-block; font-size:.76rem; color: var(--steel); background:#fff; border:1px solid var(--rule); border-radius:999px; padding:3px 11px; margin-left:6px; font-variant-numeric: tabular-nums; }
.rms-chips { display:flex; flex-wrap:wrap; gap:10px; margin: 2px 0 14px; }
.rms-chip { background:#fff; border:1px solid var(--rule); border-radius: var(--r); padding: 8px 14px; font-size:.9rem; line-height:1.45; color: var(--navy); box-shadow: var(--lift); font-variant-numeric: tabular-nums; }
.rms-chip b { font-weight:500; font-size:.78rem; color: var(--slate); }
.rms-chip.good b::before, .rms-chip.bad b::before { content:""; display:inline-block; width:7px; height:7px; border-radius:50%; margin-right:7px; vertical-align:1px; background: var(--ok); } .rms-chip.bad b::before { background: var(--bad); }
.rms-kpis { display:grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; margin: 8px 0 12px; }
.rms-kpi { background:#fff; border:1px solid var(--rule); border-radius:12px; padding: 15px 18px 14px; box-shadow: var(--lift); transition: transform .22s var(--ease), box-shadow .22s var(--ease); }
.rms-kpi:hover { transform: translateY(-2px); box-shadow: var(--lift2); }
.rms-kpi .k { display:flex; align-items:center; gap:7px; font-size:.8rem; font-weight:500; color: var(--slate); } .rms-kpi .k i { display:inline-block; width:7px; height:7px; border-radius:50%; flex:none; }
.rms-kpi .v { font-size:1.8rem; font-weight:300; letter-spacing:-.03em; line-height:1.2; margin: 5px 0 2px; color: var(--navy); font-variant-numeric: tabular-nums; overflow-wrap: anywhere; } .rms-kpi .v .pos, .rms-kpi .v .neg { font-weight: 400; }
.rms-kpi .s { font-size:.8rem; color: var(--slate); }
.rms-kpis.big { grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 14px; margin: 10px 0 12px; } .rms-kpis.big .rms-kpi { padding: 20px 24px 18px; border-radius: 14px; } .rms-kpis.big .k { font-size:.86rem; } .rms-kpis.big .v { font-size: 2.7rem; line-height: 1.12; margin: 8px 0 6px; } .rms-kpis.big .s { font-size: .88rem; }
.rms-say { font-size:1.02rem; line-height:1.6; margin: 2px 0 14px; color: var(--navy); } .rms-say b { font-weight: 600; }
.rms-sec { font-size:1.12rem; font-weight:500; letter-spacing:-.01em; margin: 22px 0 8px; color: var(--navy); } .rms-sec span { font-weight:400; font-size:.84rem; color: var(--slate); margin-left:10px; letter-spacing:0; }
.rms-tw { overflow-x:auto; background:#fff; border:1px solid var(--rule); border-radius:12px; margin-bottom:12px; box-shadow: var(--lift); }
table.rms-tbl { border-collapse:collapse; width:100%; font-size:.9rem; margin:0; }
table.rms-tbl th { font-weight:500; font-size:.79rem; color: var(--steel); padding:10px 13px; white-space:nowrap; background: var(--paper); border:none; border-bottom:1px solid var(--rule); }
table.rms-tbl td { padding:8px 13px; border:none; border-bottom:1px solid var(--mist); white-space:nowrap; } table.rms-tbl tr:last-child td { border-bottom:none; }
table.rms-tbl tbody tr { transition: background-color .15s; } table.rms-tbl tbody tr:hover td { background-color: #F8FAFC; }
table.rms-tbl .l { text-align:left; } table.rms-tbl .r { text-align:right; font-variant-numeric: tabular-nums; } table.rms-tbl td.l { white-space:normal; min-width:90px; }
table.rms-tbl tr.tot td { font-weight:600; background: var(--paper); border-top:1px solid var(--rule); } table.rms-tbl tr.hl td { background:#E6EEF8; font-weight:600; } table.rms-tbl tr.dim td { color:#8794A8; }
.b { font-weight:600; } .pos { color: var(--bad); font-weight:600; } .neg { color: var(--ok); font-weight:600; } .mut { color: var(--slate); }
.tag { display:inline-block; padding:2px 9px; border-radius:999px; font-weight:500; font-size:.78rem; line-height:1.4; } .t-red { background:#FBE9EA; color:#8E2A36; } .t-amber { background:#FBF0DA; color:#7A4F0C; } .t-green { background:#E6F3EC; color:#1F5D42; } .t-pink { background:#F4E8F2; color:#7E3F70; }
.rms-note { font-size:.84rem; color: var(--slate); margin: -2px 0 10px; }

/* Seismograph trace: shown while RMS or the geocoder is working, drawn from left to right as the work gets done */
.pp-seismogram { border:1px solid var(--rule); background:#fff; border-radius:14px; padding:14px 18px 12px; margin:10px 0; box-shadow: var(--lift2); }
.pp-wave-title { display:flex; justify-content:space-between; gap:12px; font-size:.88rem; color: var(--slate); } .pp-wave-title strong { font-weight:500; font-variant-numeric: tabular-nums; color: var(--navy); }
.pp-wave-frame { position:relative; height:84px; margin:8px 0 2px; overflow:hidden; border-radius:8px; background: repeating-linear-gradient(to right,transparent 0,transparent 35px,#EEF2F7 36px), repeating-linear-gradient(to bottom,transparent 0,transparent 20px,#F1F4F8 21px), var(--paper); }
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
[data-testid="stProgressBarTrack"] > div { position: relative; overflow:hidden; background: linear-gradient(90deg, var(--navy), #2F6DB5) !important; border-radius: 99px; transition: width .35s var(--ease), transform .35s var(--ease); }
[data-testid="stProgressBarTrack"] > div::after { content:""; position:absolute; inset:0; background: linear-gradient(90deg, transparent, rgba(255,255,255,.5), transparent); animation: sheen 1.5s ease-in-out infinite; }
/* Arriving: figures step in one after another, curves are drawn from left to right, a new tab fades in */
.rms-kpi { animation: rise .42s var(--ease) backwards; } .rms-kpi:nth-child(2) { animation-delay:.05s; } .rms-kpi:nth-child(3) { animation-delay:.1s; } .rms-kpi:nth-child(4) { animation-delay:.15s; } .rms-kpi:nth-child(n+5) { animation-delay:.2s; }
[data-testid="stVegaLiteChart"] canvas, [data-testid="stVegaLiteChart"] svg.marks { animation: draw .85s var(--ease) backwards; }
[data-testid="stPopoverBody"] { animation: fade .16s ease-out backwards; }
[data-testid="stTabs"] [role="tabpanel"] { animation: fade .3s ease-out backwards; }
[data-testid="stAlert"] { animation: fade .25s ease-out backwards; }
/* the row of screens is clear at the top of the page and turns solid once the page moves under it */
@supports (animation-timeline: scroll()) { .st-key-nav { animation: solid linear both; animation-timeline: scroll(nearest); animation-range: 0 120px; } }
@keyframes solid { from { background: rgba(244,247,251,0); box-shadow: 0 0 0 100vmax rgba(244,247,251,0); backdrop-filter: none; } }
@keyframes pulse { 0%{box-shadow:0 0 0 0 rgba(0,24,62,.4);} 70%{box-shadow:0 0 0 8px rgba(0,24,62,0);} 100%{box-shadow:0 0 0 0 rgba(0,24,62,0);} }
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

CSS = BASE + APP + MOTION + ENTER + LAST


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
