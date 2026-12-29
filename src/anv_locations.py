"""
anv_locations.py - getting locations into the quote, and checking them (no Streamlit).

    parse_pasted(text)                       -> (DataFrame of text cells, header_found)
    read_sov(data, filename, sheet, header)  -> (DataFrame, sheet_names, header_row_used)
    suggest_mapping(columns, positional)     -> {target field: source column or ""}
    unresolved_values(df, mapping, field)    -> [(source value, how many rows, suggested option, certain)]
    build_locations(df, mapping, value_maps) -> DataFrame with exactly the editor's columns
    value_check(df)                          -> the same table with the workbook's $/sq ft columns filled in
    load_memory / save_memory                -> remembers a column mapping per SOV layout

The editor columns are anv_ref.LOCATION_INPUT_DEFAULTS; construction / occupancy are the ATC descriptions.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from pathlib import Path

import pandas as pd

from anv_ref import (CONSTRUCTION, OCCUPANCY, LOCATION_INPUT_DEFAULTS, TEXT_FIELDS, STATE_CODE_TO_NAME,
                     STATE_NAME_TO_CODE, MIN_PSF, MIN_PSF_ATC_ORDER, CONSTRUCTION_QUALITY, CONTENTS_DAMAGE, PLAN_IRREGULARITY,
                     SOFT_STORY, VERTICAL_IRREGULARITY, CLADDING_TYPE, SPRINKLER_TYPE, SPRINKLER_LEAKAGE, FRAME_BOLTED, ANCHORING,
                     ENGINEERED_FOUNDATION)

# --------------------------------------------------------------------------------------------------------------------
# the fields a user can map  (key = editor column, label, group, header synonyms)
# --------------------------------------------------------------------------------------------------------------------
FIELDS = [
    ("LATITUDE", "Latitude", "Address", ["latitude", "lat", "y coordinate"]),
    ("LONGITUDE", "Longitude", "Address", ["longitude", "lon", "lng", "long", "x coordinate"]),
    ("LOCNAME", "Location name", "Address", ["locname", "location name", "site name", "property name", "risk name", "insured name"]),
    ("STREETNAME", "Street address", "Address",
     ["street", "streetname", "street address", "address", "address 1", "address line 1", "addr", "location address", "site address",
      "risk address", "property address", "street name", "location street", "premises address"]),
    ("CITY", "City", "Address", ["city", "town", "municipality", "location city"]),
    ("COUNTY", "County", "Address", ["county", "parish", "admin2", "county name"]),
    ("STATE", "State", "Address", ["statecode", "state code", "state", "st", "state province", "province", "location state"]),
    ("ZIPCODE", "ZIP / postal code", "Address",
     ["zip", "zipcode", "zip code", "postal", "postal code", "postalcode", "postcode", "zip postal", "zip5", "location zip"]),
    ("Building Value", "Building value", "Values",
     ["building", "building value", "bldg", "bldg value", "building tiv", "tiv building", "building limit",
      "building replacement cost", "bldg limit", "property value", "building amount", "buildings value", "bldg tiv",
      "building rc", "building values"]),
    ("Contents", "Contents value", "Values",
     ["contents", "content", "contents value", "bpp", "business personal property", "contents limit", "contents tiv",
      "contents amount", "contents values", "stock"]),
    ("BI", "Business interruption", "Values",
     ["bi", "business interruption", "bi value", "time element", "te", "business income", "bi limit", "rental income",
      "bi tiv", "gross earnings", "bi amount"]),
    ("Construction", "Construction", "Risk details",
     ["construction", "const", "construction type", "construction class", "building class", "construction code",
      "cons", "construction description", "const type", "iso construction"]),
    ("Occupancy", "Occupancy", "Risk details",
     ["occupancy", "occ", "occupancy type", "occupancy class", "occupancy code", "use", "occupancy description",
      "building use", "occupancy desc"]),
    ("Number of Stories", "Stories", "Risk details",
     ["stories", "number of stories", "no of stories", "num stories", "floors", "storeys", "number of floors",
      "of stories", "story", "no stories", "num of stories"]),
    ("Year Built (YYYY)", "Year built", "Risk details",
     ["year built", "yr built", "built", "year of construction", "construction year", "yearbuilt", "yob", "year constructed",
      "yr constructed", "original year built"]),
    ("Year Upgraded (YYYY)", "Year upgraded", "Risk details",
     ["year upgraded", "yr upgraded", "year renovated", "year of renovation", "upgrade year", "year updated",
      "retrofit year", "year retrofitted"]),
    ("Floor Area (SQ FT)", "Floor area (sq ft)", "Risk details",
     ["sq ft", "sqft", "square feet", "square footage", "floor area", "area", "sf", "total sq ft", "total area",
      "building area", "gross area"]),
    ("Number of Buildings", "Buildings", "Risk details",
     ["buildings", "number of buildings", "no of buildings", "num buildings", "num bldgs", "of buildings",
      "no buildings", "bldgs", "building count", "number of bldgs"]),
    ("Site Limit", "Site limit", "Terms", ["site limit", "location limit", "limit", "eq limit", "eq site limit", "per location limit"]),
    ("Site Deductible", "Site deductible", "Terms",
     ["site deductible", "location deductible", "deductible", "eq deductible", "ded", "eq ded", "site ded"]),
    ("Combined Limit", "Combined limit", "Terms", ["combined limit", "blanket limit", "combined"]),
    ("Combined Deductible", "Combined deductible", "Terms", ["combined deductible", "combined ded", "blanket deductible"]),
    ("Buildings Deductible", "Building deductible", "Terms", ["building deductible", "bldg deductible", "building ded", "bldg ded", "buildings deductible"]),
    ("Contents Deductible", "Contents deductible", "Terms", ["contents deductible", "contents ded", "bpp deductible"]),
    ("BI deductible", "BI deductible", "Terms", ["bi deductible", "bi ded", "time element deductible", "te deductible"]),
    # the workbook's Secondary Modifiers and Sprinkler Information blocks. Each also answers to its RMS import column name.
    ("Construction Quality", "Construction quality", "Modifiers", ["construction quality", "conqual", "quality of construction"]),
    ("Plan Irregularity", "Plan irregularity", "Modifiers", ["plan irregularity", "shapeconf", "shape configuration", "plan shape"]),
    ("Soft Story", "Soft story", "Modifiers", ["soft story", "soft storey", "storyprof", "weak story"]),
    ("Vertical Irregularity", "Vertical irregularity", "Modifiers", ["vertical irregularity", "overprof", "setbacks overhangs"]),
    ("Cladding Type", "Cladding type", "Modifiers", ["cladding type", "cladding", "exterior cladding"]),
    ("Frame Bolted", "Frame bolted", "Modifiers", ["frame bolted", "framebolt", "bolted", "frame bolted to foundation", "foundation bolted"]),
    ("Anchoring", "Anchoring (tilt-up)", "Modifiers", ["anchoring", "tiltupret", "wall anchoring", "tilt up anchoring", "tilt up retrofit"]),
    ("Engineered Foundation", "Engineered foundation", "Modifiers", ["engineered foundation", "engfound"]),
    ("Contents Damageability Grade", "Contents damageability", "Modifiers",
     ["contents damageability grade", "contents damageability", "eqcv2cvm", "contents vulnerability", "contents grade"]),
    ("EQSL Y/N", "EQSL Y/N", "Modifiers", ["eqsl y n", "eqsl", "eqslins", "sprinkler leakage", "eq sprinkler leakage"]),
    ("Sprinkler Type", "Sprinkler type", "Modifiers", ["sprinkler type", "spnklrtype"]),
    ("EQSL  Susceptibility", "EQSL susceptibility", "Modifiers",
     ["eqsl susceptibility", "eqslsusceptibility", "sprinkler leakage susceptibility"]),
]
FIELD_KEYS = [f[0] for f in FIELDS]
FIELD_LABEL = {f[0]: f[1] for f in FIELDS}
FIELD_GROUP = {f[0]: f[2] for f in FIELDS}
_SYN = {f[0]: f[3] for f in FIELDS}
# column order used when a pasted block has no header row
POSITIONAL_ORDER = ["STREETNAME", "CITY", "STATE", "ZIPCODE", "Building Value", "Contents", "BI", "Construction",
                    "Occupancy", "Year Built (YYYY)", "Number of Stories"]
MODIFIER_FIELDS = {"Construction Quality": CONSTRUCTION_QUALITY, "Plan Irregularity": PLAN_IRREGULARITY, "Soft Story": SOFT_STORY,
                   "Vertical Irregularity": VERTICAL_IRREGULARITY, "Cladding Type": CLADDING_TYPE, "Frame Bolted": FRAME_BOLTED,
                   "Anchoring": ANCHORING, "Engineered Foundation": ENGINEERED_FOUNDATION, "Contents Damageability Grade": CONTENTS_DAMAGE,
                   "Sprinkler Type": SPRINKLER_TYPE, "EQSL  Susceptibility": SPRINKLER_LEAKAGE}
SELECT_FIELDS = {"Construction": CONSTRUCTION, "Occupancy": OCCUPANCY, **MODIFIER_FIELDS, "EQSL Y/N": [(0, "N"), (1, "Y")]}
YEAR_FIELDS = ("Year Built (YYYY)", "Year Upgraded (YYYY)")
VALUE_COLS = ["Current Replacement Cost", "Required Min $/sf", "Min $/sf Flag", "Evaluated Building Value"]


def norm_header(h) -> str:
    s = re.sub(r"[^a-z0-9]+", " ", str(h if h is not None else "").lower()).strip()
    return re.sub(r"\s+", " ", s)


# --------------------------------------------------------------------------------------------------------------------
# column suggestions
# --------------------------------------------------------------------------------------------------------------------
def _score(header_norm: str, synonyms: list) -> int:
    if not header_norm:
        return 0
    best = 0
    for syn in synonyms:
        if header_norm == syn:
            return 100
        hw, sw = set(header_norm.split()), set(syn.split())
        if len(sw) >= 2 and sw <= hw:
            best = max(best, 60 + len(sw))
        elif len(hw) >= 2 and hw <= sw:
            best = max(best, 40)
    return best


def suggest_mapping(columns, positional: bool = False) -> dict:
    """{field key: source column name or ''}.  Greedy: strongest header match first, one source column per field."""
    cols = [c for c in columns]
    if positional:
        out = {k: "" for k in FIELD_KEYS}
        for k, c in zip(POSITIONAL_ORDER, cols):
            out[k] = c
        return out
    pairs = []
    for c in cols:
        hn = norm_header(c)
        for k in FIELD_KEYS:
            s = _score(hn, _SYN[k])
            if s:
                pairs.append((s, -FIELD_KEYS.index(k), k, c))
    pairs.sort(reverse=True)
    out, used = {k: "" for k in FIELD_KEYS}, set()
    for s, _o, k, c in pairs:
        if out[k] or c in used:
            continue
        out[k] = c
        used.add(c)
    return out


def header_score(row) -> int:
    """How header-like a row of cells is (number of cells that look like a known field name)."""
    n = 0
    for v in row:
        hn = norm_header(v)
        if hn and any(_score(hn, _SYN[k]) >= 60 for k in FIELD_KEYS):
            n += 1
    return n


def _has_number(v) -> bool:
    return to_number(v, None) is not None


def looks_like_header(first, second=None) -> bool:
    if header_score(first) >= 2:
        return True
    nonblank = [c for c in first if str(c).strip()]
    if not nonblank or any(_has_number(c) for c in nonblank):
        return False
    return bool(second) and sum(_has_number(c) for c in second) >= 1 and header_score(first) >= 1


# --------------------------------------------------------------------------------------------------------------------
# reading text / files
# --------------------------------------------------------------------------------------------------------------------
def _unique(names) -> list:
    out, seen = [], {}
    for i, n in enumerate(names):
        n = str(n).strip() or f"Column {i + 1}"
        if n in seen:
            seen[n] += 1
            n = f"{n} ({seen[n]})"
        else:
            seen[n] = 1
        out.append(n)
    return out


def _clean_frame(df: pd.DataFrame) -> pd.DataFrame:
    df = df.fillna("").astype(str).apply(lambda s: s.str.strip())
    df = df.loc[~(df == "").all(axis=1)]
    df = df.loc[:, ~(df == "").all(axis=0)]
    return df.reset_index(drop=True)


def parse_pasted(text: str):
    """Text pasted from Excel (tab separated) or CSV -> (DataFrame of strings, header_found)."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    if not text.strip():
        return pd.DataFrame(), False
    first_line = text.split("\n", 1)[0]
    if "\t" in text:
        delim = "\t"
    else:
        try:
            delim = csv.Sniffer().sniff(first_line, delimiters=",;|").delimiter
        except csv.Error:
            delim = ","
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delim, quotechar='"') if any(str(c).strip() for c in r)]
    if not rows:
        return pd.DataFrame(), False
    width = max(len(r) for r in rows)
    rows = [list(r) + [""] * (width - len(r)) for r in rows]
    header = looks_like_header(rows[0], rows[1] if len(rows) > 1 else None)
    if header:
        cols, body = _unique(rows[0]), rows[1:]
    else:
        cols, body = [f"Column {i + 1}" for i in range(width)], rows
    return _clean_frame(pd.DataFrame(body, columns=cols)), header


def sheet_names(data: bytes, filename: str) -> list:
    if filename.lower().endswith((".xlsx", ".xlsm")):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        try:
            return list(wb.sheetnames)
        finally:
            wb.close()
    return []


def read_sov(data: bytes, filename: str, sheet=None, header_row=None):
    """An uploaded SOV (xlsx / xlsm / csv) -> (DataFrame of strings, sheet names, header row used (1-based))."""
    name = filename.lower()
    if name.endswith((".xlsx", ".xlsm")):
        sheets = sheet_names(data, filename)
        raw = pd.read_excel(io.BytesIO(data), sheet_name=sheet or sheets[0], header=None, dtype=str,
                            engine="openpyxl", keep_default_na=False)
    elif name.endswith((".csv", ".txt", ".tsv")):
        text = data.decode("utf-8-sig", errors="replace")
        df, _h = parse_pasted(text)
        return df, [], 1
    elif name.endswith(".xls"):
        raise ValueError("Old .xls files cannot be read here - save the SOV as .xlsx (or .csv) and upload that.")
    else:
        raise ValueError("Upload an .xlsx or .csv file.")
    raw = raw.fillna("").astype(str).apply(lambda s: s.str.strip())
    if header_row is None:                                    # best header-looking row in the first 40
        best, header_row = 0, 1
        for i in range(min(40, len(raw))):
            sc = header_score(raw.iloc[i].tolist())
            if sc > best:
                best, header_row = sc, i + 1
    hi = max(0, int(header_row) - 1)
    cols = _unique(raw.iloc[hi].tolist()) if len(raw) > hi else []
    body = raw.iloc[hi + 1:].reset_index(drop=True)
    body.columns = cols[:len(body.columns)] if cols else body.columns
    return _clean_frame(body), sheets, int(header_row)


# --------------------------------------------------------------------------------------------------------------------
# cleaning values
# --------------------------------------------------------------------------------------------------------------------
_MULT = {"k": 1e3, "m": 1e6, "mm": 1e6, "b": 1e9}
_BLANKS = {"", "-", "--", "n/a", "na", "n.a.", "none", "null", "tbd", "unknown", "nan", "unk"}


def to_number(v, default=0.0):
    """'$1,234,567'  '(1,234)'  '2.5M'  '750k'  '12%'  ->  float.  default for blank / not a number."""
    if v is None:
        return default
    if isinstance(v, (int, float)):
        return default if v != v else float(v)
    s = str(v).strip().lower().replace("$", "").replace("usd", "").replace(",", "").replace(" ", "")
    if s in _BLANKS:
        return default
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    pct = s.endswith("%")
    s = s.rstrip("%")
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?|-?\.\d+)(mm|k|m|b)?", s)
    if not m:
        return default
    x = float(m.group(1)) * _MULT.get(m.group(2) or "", 1.0)
    if pct:
        x /= 100.0
    return -x if neg else x


def clean_zip(v) -> str:
    s = str(v if v is not None else "").strip()
    if not s:
        return ""
    m = re.fullmatch(r"(\d{1,5})(?:\.0+)?", s)
    if m:
        return m.group(1).zfill(5)                           # 2108 -> 02108 (Excel drops the leading zero)
    m = re.fullmatch(r"(\d{4})-?(\d{4})", s)
    if m:
        return f"{m.group(1).zfill(5)}-{m.group(2)}"
    return s


def clean_state(v) -> str:
    s = str(v if v is not None else "").strip()
    if not s:
        return ""
    up = s.upper().strip(". ")
    if up in STATE_CODE_TO_NAME:
        return up
    for name, code in STATE_NAME_TO_CODE.items():
        if name.upper() == up:
            return code
    return s


def clean_year(v) -> int:
    s = str(v if v is not None else "").strip()
    if not s:
        return 0
    m = re.search(r"(1[6-9]\d{2}|20\d{2}|2100)", s)          # 1998, 1998-01-01, 01/01/1998, 1998.0
    if m:
        y = int(m.group(1))
        return y if 1753 <= y <= 2100 else 0
    return 0


# --------------------------------------------------------------------------------------------------------------------
# construction / occupancy:  source text -> an ATC option
# --------------------------------------------------------------------------------------------------------------------
_CONS_RULES = [
    ("unreinforced masonry", 3), ("urm", 3), ("joisted masonry", 3), ("masonry non", 7), ("reinforced masonry", 7),
    ("tilt", 16), ("precast", 14), ("long span", 15), ("light metal", 2), ("metal building", 2), ("pre engineered", 2),
    ("non combustible", 2), ("noncombustible", 2), ("braced steel", 9), ("moment steel", 10), ("steel", 10),
    ("modified fire", 5), ("fire resistive", 5), ("reinforced concrete", 5), ("concrete", 5), ("masonry", 3),
    ("brick", 3), ("block", 3), ("wood", 1), ("timber", 1), ("frame", 1), ("joisted", 3),
]
_OCC_RULES = [
    ("single family", 1), ("one family", 1), ("dwelling", 1), ("house", 1), ("homeowner", 41),
    ("condo", 43), ("multi family", 2), ("multifamily", 2), ("apartment", 2), ("residential", 1),
    ("senior", 4), ("assisted", 4), ("nursing", 4), ("dorm", 4), ("hotel", 51), ("motel", 52), ("lodging", 3),
    ("hospital", 49), ("medical", 9), ("health", 9), ("clinic", 9), ("university", 54), ("college", 54),
    ("school", 25), ("education", 25), ("restaurant", 47), ("casino", 48), ("service station", 44),
    ("gas station", 44), ("fire station", 24), ("police", 24), ("emergency", 24), ("church", 22), ("religio", 22),
    ("non profit", 22), ("nonprofit", 22), ("parking", 11), ("garage", 11), ("warehouse", 6), ("wholesale", 6),
    ("storage", 6), ("distribution", 6), ("retail", 5), ("store", 5), ("shop", 5), ("mall", 5), ("data center", 17),
    ("technology", 17), ("tech", 17), ("heavy", 12), ("light manufactur", 13), ("assembly", 13), ("manufactur", 13),
    ("industrial", 38), ("factory", 13), ("food", 14), ("chemical", 15), ("metal", 16), ("construction", 18),
    ("petroleum", 19), ("agricult", 20), ("farm", 20), ("mining", 21), ("entertainment", 10), ("recreation", 10),
    ("theater", 10), ("theatre", 10), ("gym", 10), ("fitness", 10), ("utility", 30), ("telecom", 34),
    ("office", 8), ("bank", 8), ("professional", 8), ("government", 23), ("municipal", 23), ("service", 23),
    ("mixed use", 37), ("commercial", 37), ("rental", 53),
]


def _atc_code(txt: str, pairs) -> int | None:
    codes = {c for c, _ in pairs}
    m = re.fullmatch(r"(?:atc)?\s*(\d{1,3})", txt)
    if m and int(m.group(1)) in codes:
        return int(m.group(1))
    return None


def resolve_atc(value, kind: str):
    """-> (option description, certain).  certain=False means 'a keyword guess - please check'."""
    pairs = CONSTRUCTION if kind == "Construction" else OCCUPANCY
    desc = dict(pairs)
    unknown = desc[0]
    raw = str(value if value is not None else "").strip()
    if raw.lower() in _BLANKS:
        return unknown, True
    for _c, d in pairs:                                       # the exact ATC text, e.g. "ATC 7 - RM Shear Wall"
        if raw.lower() == d.lower():
            return d, True
    low = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", raw.lower())).strip()
    code = _atc_code(low, pairs)
    if code is not None:
        return desc[code], True
    for _c, d in pairs:                                       # "RM Shear Wall" / "Wood Frame" = the part after "ATC n - "
        tail = d.split(" - ", 1)[-1].lower()
        if low == re.sub(r"[^a-z0-9]+", " ", tail).strip():
            return d, True
    for key, c in (_CONS_RULES if kind == "Construction" else _OCC_RULES):
        if key in low:
            return desc[c], False
    return unknown, False


def resolve_modifier(value, field: str):
    """-> (option, certain) for a secondary modifier or EQSL Y/N. The workbook's own text is certain; so is a yes / no or the text without
    its note in brackets. A bare RMS code is accepted but shown for checking (Soft Story 1 is 'No'). Anything else is left Unknown."""
    pairs = SELECT_FIELDS[field]
    default = LOCATION_INPUT_DEFAULTS[field]
    raw = re.sub(r"\s+", " ", str(value if value is not None else "")).strip().lower()
    if raw in _BLANKS or raw in ("unknown", "unk"):
        return default, True
    if field == "EQSL Y/N":
        return ("Y", True) if raw in ("y", "yes", "true", "1", "1.0") else ("N", raw in ("n", "no", "false", "0", "0.0"))
    for _c, d in pairs:
        if raw == d.lower() or raw == d.lower().split(" (")[0]:
            return d, True
    if raw in ("y", "yes", "true", "n", "no", "false"):
        yes = raw in ("y", "yes", "true")
        hit = {"Frame Bolted": (1, 2), "Anchoring": (1, 2), "Engineered Foundation": (1, 2), "Soft Story": (2, 1),
               "Vertical Irregularity": (2, 1), "Plan Irregularity": (2, 1)}.get(field)
        if hit:
            return dict(pairs)[hit[0] if yes else hit[1]], True
    m = re.fullmatch(r"(\d)(?:\.0+)?", raw)
    if m and int(m.group(1)) in dict(pairs):
        return dict(pairs)[int(m.group(1))], False
    return default, False


def resolve_option(value, field: str):
    return resolve_atc(value, field) if field in ("Construction", "Occupancy") else resolve_modifier(value, field)


def unresolved_values(df: pd.DataFrame, mapping: dict, field: str) -> list:
    """The distinct source values of a mapped Construction / Occupancy column that are NOT an exact ATC match:
    [(source value, rows, suggested ATC description, certain)], most frequent first."""
    col = mapping.get(field)
    if not col or col not in df.columns:
        return []
    out = []
    for val, n in df[col].astype(str).str.strip().value_counts().items():
        opt, certain = resolve_option(val, field)
        if not certain:
            out.append((val, int(n), opt, certain))
    return out


# --------------------------------------------------------------------------------------------------------------------
# building the editor frame
# --------------------------------------------------------------------------------------------------------------------
def build_locations(df: pd.DataFrame, mapping: dict, value_maps: dict | None = None) -> pd.DataFrame:
    """Source rows + {field: source column} (+ {field: {source value: ATC description}}) -> editor frame."""
    value_maps = value_maps or {}
    rows = []
    for _i, r in df.iterrows():
        rec = dict(LOCATION_INPUT_DEFAULTS)
        for field in FIELD_KEYS:
            col = mapping.get(field)
            if not col or col not in df.columns:
                continue
            raw = str(r[col]).strip()
            if field in SELECT_FIELDS:
                vm = value_maps.get(field, {})
                rec[field] = vm[raw] if raw in vm else resolve_option(raw, field)[0]
            elif field == "ZIPCODE":
                rec[field] = clean_zip(raw)
            elif field == "STATE":
                rec[field] = clean_state(raw)
            elif field in TEXT_FIELDS:
                rec[field] = raw
            elif field in YEAR_FIELDS:
                rec[field] = clean_year(raw)
            elif field == "Number of Buildings":
                rec[field] = int(to_number(raw, 1) or 1)
            elif field == "Number of Stories":
                rec[field] = int(to_number(raw, 0))
            else:
                rec[field] = to_number(raw, 0.0)
        if not str(rec["STREETNAME"]).strip() and not any(
                (rec[k] or 0) for k in ("Building Value", "Contents", "BI") if not isinstance(rec[k], str)):
            continue                                          # an empty row / a totals line with nothing on it
        rows.append(rec)
    out = pd.DataFrame(rows, columns=list(LOCATION_INPUT_DEFAULTS))
    return value_check(out) if len(out) else pd.DataFrame(columns=list(LOCATION_INPUT_DEFAULTS))


# --------------------------------------------------------------------------------------------------------------------
# value check: the workbook's "Required Min $/sf" flag (Data!AS:AV)
#   Current Replacement Cost = Building Value / Floor Area
#   Required Min $/sf        = Valuation Matrix lookup on STATE + ATC construction class
#   Min $/sf Flag            = "OK" if the replacement cost is at least the minimum, else "Review"
#   Evaluated Building Value = Required Min $/sf x Floor Area  (only when flagged "Review")
# --------------------------------------------------------------------------------------------------------------------
def atc_code_of(construction) -> int | None:
    m = re.match(r"\s*ATC\s*(\d+)\b", str(construction or ""), flags=re.I)
    return int(m.group(1)) if m else None


def required_min_psf(state, construction) -> float | None:
    """The Valuation Matrix minimum $/sq ft for this state + construction class, or None when there is no entry."""
    code = clean_state(state)
    atc = atc_code_of(construction)
    row = MIN_PSF.get(code.upper()) if code else None
    if row is None or atc is None or atc not in MIN_PSF_ATC_ORDER:
        return None
    return float(row[MIN_PSF_ATC_ORDER.index(atc)])


def value_check(df: pd.DataFrame) -> pd.DataFrame:
    """Returns a copy with the four value-check columns filled in (blank / 0 where it cannot be worked out)."""
    out = df.copy()
    if out.empty:
        return out
    cur, req, flag, ev = [], [], [], []
    for _i, r in out.iterrows():
        sf = to_number(r.get("Floor Area (SQ FT)"), 0.0) or 0.0
        bv = to_number(r.get("Building Value"), 0.0) or 0.0
        need = required_min_psf(r.get("STATE"), r.get("Construction"))
        have = (bv / sf) if sf > 0 else None
        cur.append(round(have, 2) if have is not None else 0)
        req.append(need if need is not None else 0)
        if have is None or need is None:
            flag.append("")
            ev.append(0)
        elif have >= need:
            flag.append("OK")
            ev.append(0)
        else:
            flag.append("Review")
            ev.append(round(need * sf, 2))
    out["Current Replacement Cost"], out["Required Min $/sf"] = cur, req
    out["Min $/sf Flag"], out["Evaluated Building Value"] = flag, ev
    return out


def value_flags(df: pd.DataFrame) -> pd.DataFrame:
    """The locations flagged 'Review', with how far each is below the minimum - for the check panel."""
    chk = value_check(df)
    if chk.empty:
        return pd.DataFrame()
    bad = chk[chk["Min $/sf Flag"] == "Review"]
    rows = []
    for _i, r in bad.iterrows():
        bv = to_number(r["Building Value"], 0.0)
        rows.append({"Street": r["STREETNAME"], "City": r["CITY"], "State": r["STATE"], "Construction": r["Construction"],
                     "Sq ft": to_number(r["Floor Area (SQ FT)"], 0.0), "Building value": bv,
                     "Current $/sf": r["Current Replacement Cost"], "Required min $/sf": r["Required Min $/sf"],
                     "Evaluated value": r["Evaluated Building Value"],
                     "Shortfall": round(r["Evaluated Building Value"] - bv, 2)})
    return pd.DataFrame(rows)


REPORT_COLS = ["Street", "City", "State", "Construction", "Sq ft", "Building value", "Current $/sf", "Required min $/sf",
               "Flag", "Evaluated value", "Shortfall", "Note"]


def check_signature(df: pd.DataFrame) -> str:
    """A fingerprint of what the replacement value check looks at, so the screen knows when the check is out of date."""
    if df is None or len(df) == 0:
        return "empty"
    cols = [c for c in ("STREETNAME", "CITY", "STATE", "Construction", "Floor Area (SQ FT)", "Building Value") if c in df.columns]
    return hashlib.md5(df[cols].astype(str).to_csv(index=False).encode("utf-8")).hexdigest()


def value_check_report(df: pd.DataFrame):
    """The Excel's replacement value check, one row per location with a street:
        Current $/sf  = Building Value / Floor Area            (Data!AS)
        Required min  = Valuation Matrix[state + ATC class]    (Data!AT)
        Flag          = OK if current >= required, else Review (Data!AU)
        Evaluated     = Required min x Floor Area, if Review   (Data!AV)
    -> (report DataFrame with REPORT_COLS, summary dict).  A row that cannot be checked says why in Note."""
    chk = value_check(df) if df is not None and len(df) else pd.DataFrame()
    rows = []
    for _i, r in chk.iterrows():
        if not str(r.get("STREETNAME", "")).strip():
            continue
        sf = to_number(r.get("Floor Area (SQ FT)"), 0.0) or 0.0
        bv = to_number(r.get("Building Value"), 0.0) or 0.0
        flag = str(r.get("Min $/sf Flag") or "")
        need = required_min_psf(r.get("STATE"), r.get("Construction"))
        if flag == "Review":
            note = "Building value is below the minimum $/sq ft"
        elif flag == "OK":
            note = ""
        elif sf <= 0:
            note = "No floor area - cannot be checked"
        elif not clean_state(r.get("STATE")):
            note = "No state - cannot be checked"
        elif atc_code_of(r.get("Construction")) in (None, 0):
            note = "Construction unknown - no minimum applies"
        elif need is None:
            note = "No minimum on file for this state and construction"
        else:
            note = ""
        ev = float(r.get("Evaluated Building Value") or 0)
        rows.append({"Street": r.get("STREETNAME"), "City": r.get("CITY"), "State": r.get("STATE"),
                     "Construction": r.get("Construction"), "Sq ft": sf, "Building value": bv,
                     "Current $/sf": float(r.get("Current Replacement Cost") or 0), "Required min $/sf": float(r.get("Required Min $/sf") or 0),
                     "Flag": flag or "-", "Evaluated value": ev, "Shortfall": round(ev - bv, 2) if flag == "Review" else 0.0,
                     "Note": note})
    rep = pd.DataFrame(rows, columns=REPORT_COLS)
    order = {"Review": 0, "-": 1, "OK": 2}
    if len(rep):
        rep = rep.assign(_o=rep["Flag"].map(order)).sort_values("_o", kind="stable").drop(columns="_o").reset_index(drop=True)
    summ = {"locations": int(len(rep)), "ok": int((rep["Flag"] == "OK").sum()), "review": int((rep["Flag"] == "Review").sum()),
            "not_checked": int((rep["Flag"] == "-").sum()), "building_total": float(rep["Building value"].sum()) if len(rep) else 0.0,
            "shortfall": float(rep["Shortfall"].sum()) if len(rep) else 0.0}
    return rep, summ


def frame_summary(df: pd.DataFrame) -> dict:
    """Quick facts for the 'what did I just load' line."""
    if df is None or df.empty:
        return {"rows": 0, "tiv": 0.0, "no_street": 0, "no_zip": 0, "no_state": 0, "no_value": 0, "review": 0}
    street = df["STREETNAME"].astype(str).str.strip()
    vals = df[["Building Value", "Contents", "BI"]].apply(pd.to_numeric, errors="coerce").fillna(0)
    tot = vals.sum(axis=1)
    has = street != ""
    review = int(((df.get("Min $/sf Flag", pd.Series([""] * len(df), index=df.index)).astype(str) == "Review") & has).sum())
    return {"rows": int(has.sum()), "tiv": float(tot[has].sum()),
            "no_street": int((~has & (tot > 0)).sum()),
            "no_zip": int((has & (df["ZIPCODE"].astype(str).str.strip() == "")).sum()),
            "no_state": int((has & (df["STATE"].astype(str).str.strip() == "")).sum()),
            "no_value": int((has & (tot <= 0)).sum()), "review": review}


def is_blank_frame(df: pd.DataFrame) -> bool:
    """True for the single empty starter row a new quote begins with."""
    if df is None or df.empty:
        return True
    if len(df) > 1:
        return False
    r = df.iloc[0]
    return not str(r.get("STREETNAME", "")).strip() and not any(
        float(pd.to_numeric(r.get(k, 0), errors="coerce") or 0) for k in ("Building Value", "Contents", "BI"))


# --------------------------------------------------------------------------------------------------------------------
# remembered mappings (so the same SOV layout next month is one click)
# --------------------------------------------------------------------------------------------------------------------
def layout_signature(columns) -> str:
    return hashlib.md5("|".join(sorted(norm_header(c) for c in columns)).encode()).hexdigest()[:16]


def load_memory(path) -> dict:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:                                          # noqa: BLE001
        return {}


def remembered_mapping(mem: dict, columns) -> dict:
    """The saved mapping of a layout. A layout saved before the modifiers could be mapped gets suggestions for them; everything the
    person chose then, including 'not in my file', is kept."""
    columns = list(columns)
    out = {k: "" for k in FIELD_KEYS}
    out.update({k: v for k, v in (mem.get("mapping") or {}).items() if k in out and v in columns})
    if not mem.get("fields"):
        used = {v for v in out.values() if v}
        for k, c in suggest_mapping(columns).items():
            if FIELD_GROUP[k] == "Modifiers" and c and c not in used:
                out[k] = c
    return out


def save_memory(path, signature: str, mapping: dict, value_maps: dict | None = None) -> bool:
    try:
        p = Path(path)
        mem = load_memory(p)
        mem[signature] = {"mapping": {k: v for k, v in mapping.items() if v}, "fields": list(FIELD_KEYS),
                          "value_maps": value_maps or {}}
        if len(mem) > 60:                                      # keep the newest 60 layouts
            for k in list(mem)[: len(mem) - 60]:
                mem.pop(k, None)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(mem, indent=1), encoding="utf-8")
        tmp.replace(p)
        return True
    except Exception:                                          # noqa: BLE001
        return False


# --------------------------------------------------------------------------------------------------------------------
# the other direction: locations read back from an EDM -> editor frame (best effort)
# --------------------------------------------------------------------------------------------------------------------
def _atc_from_rms(name, code, kind: str) -> str:
    pairs = CONSTRUCTION if kind == "Construction" else OCCUPANCY
    desc = dict(pairs)
    nm = str(name or "").strip().lower()
    if nm:
        for _c, d in pairs:
            tail = d.split(" - ", 1)[-1].lower()
            if nm == tail or nm == d.lower():
                return d
    m = re.search(r"(\d+)", str(code or ""))
    if m and int(m.group(1)) in desc:
        return desc[int(m.group(1))]
    return desc[0]


def frame_from_rms_rows(rows: list) -> pd.DataFrame:
    """rows = rms_results.pull_locations_and_hazards(...)[0] (dicts keyed by LOC_HEADERS) -> editor frame.
    Only what RMS hands back on the location is restored: address, values, construction, occupancy, stories, year built.
    Terms (limits / deductibles), floor area and secondary modifiers are not read back."""
    out = []
    for d in rows or []:
        rec = dict(LOCATION_INPUT_DEFAULTS)
        rec["STREETNAME"] = str(d.get("Street Address") or "").strip()
        rec["CITY"] = str(d.get("City") or "").strip()
        rec["COUNTY"] = str(d.get("Admin2") or "").strip()
        rec["STATE"] = clean_state(d.get("Admin1") or "")
        rec["ZIPCODE"] = clean_zip(d.get("Postal Code") or "")
        rec["Building Value"] = to_number(d.get("Buildings TIV"), 0.0)
        rec["Contents"] = to_number(d.get("Contents TIV"), 0.0)
        rec["BI"] = to_number(d.get("BI TIV"), 0.0)
        rec["Construction"] = _atc_from_rms(d.get("Construction Name"), d.get("Construction Code"), "Construction")
        rec["Occupancy"] = _atc_from_rms(d.get("Occupancy Name"), d.get("Occupancy Code"), "Occupancy")
        rec["Number of Stories"] = int(to_number(d.get("# of Stories"), 0))
        rec["Year Built (YYYY)"] = clean_year(d.get("Year Built"))
        rec["EQSL Y/N"] = "Y" if str(d.get("EQSLINS") or "") == "1" else "N"
        out.append(rec)
    return pd.DataFrame(out, columns=list(LOCATION_INPUT_DEFAULTS)) if out else \
        pd.DataFrame(columns=list(LOCATION_INPUT_DEFAULTS))


def diff_locations(old: pd.DataFrame, new: pd.DataFrame) -> dict:
    """What changes if `new` replaces `old`.  Rows are matched on street + city + ZIP (case-insensitive).
    -> {'added': df, 'removed': df, 'changed': df (with old / new TIV), 'same': int}"""
    def key(r):
        return "|".join(re.sub(r"[^a-z0-9]+", "", str(r.get(c, "")).lower()) for c in ("STREETNAME", "CITY", "ZIPCODE"))

    def tiv(r):
        return sum(float(pd.to_numeric(r.get(c, 0), errors="coerce") or 0) for c in ("Building Value", "Contents", "BI"))

    o, n = {}, {}
    for _i, r in (old if old is not None else pd.DataFrame()).iterrows():
        o.setdefault(key(r), r)
    for _i, r in (new if new is not None else pd.DataFrame()).iterrows():
        n.setdefault(key(r), r)
    added = [dict(Street=r["STREETNAME"], City=r["CITY"], ZIP=r["ZIPCODE"], TIV=tiv(r)) for k, r in n.items() if k not in o]
    removed = [dict(Street=r["STREETNAME"], City=r["CITY"], ZIP=r["ZIPCODE"], TIV=tiv(r)) for k, r in o.items() if k not in n]
    changed, same = [], 0
    for k, r in n.items():
        if k in o:
            a, b = tiv(o[k]), tiv(r)
            cons = o[k].get("Construction") != r.get("Construction") or o[k].get("Occupancy") != r.get("Occupancy")
            if abs(a - b) > 0.5 or cons:
                changed.append(dict(Street=r["STREETNAME"], City=r["CITY"], ZIP=r["ZIPCODE"], **{"TIV before": a, "TIV after": b},
                                    **{"Construction / occupancy changed": "yes" if cons else ""}))
            else:
                same += 1
    return {"added": pd.DataFrame(added), "removed": pd.DataFrame(removed), "changed": pd.DataFrame(changed), "same": same}
