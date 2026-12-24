"""
anv_geo.py - the geocode review step (no Streamlit): choosing which locations send coordinates to RMS, and moving a point.
All distances a person sees are in FEET (and miles); the maths underneath is metres.

The geocode step builds one "preview row" per location (same order as the LOC file). This module keeps the extra state on
those rows, so it is saved with the quote and survives a restart:

    Latitude / Longitude   the working coordinates (the geocoder's, or the ones placed by hand)
    Orig Latitude / Orig Longitude   what the geocoder returned (so a moved point can be put back)
    Include   True = these coordinates go into the LOC file; False = left blank, RMS geocodes the location itself.
              A new geocode sends only deliberate points (SOV coordinates, pins placed by hand): an address point from the
              geocoder here is left out, so RMS geocodes it exactly as in a run with nothing sent. Quotes saved before
              this change keep the choice they were saved with.
    SOV       True = the coordinates came from the SOV (sent as resolution 1, Coordinate)
    Moved     True = the point was placed by hand

    Geo Data Source / Geo Match Code / Geo Loc Code / Geo Confidence   what the geocoder said about its match (see GEO_INFO)

    ensure_rows(rows)                 add the fields above (idempotent; older saved quotes get them too)
    geo_info(payload)                 the GEO_INFO fields from a geocoder response
    merge_details(info, details, lat, lon)   add the location code and confidence from Risk Modeler's address geocode
    apply_to_loc(loc_df, rows)        write LATITUDE / LONGITUDE / ADDRMATCH / Resolution Type and the GEO_INFO columns into the LOC table
    set_include / set_include_all     send / do not send coordinates
    set_point / reset_point           move a point / put it back
    snapshot / restore                one location's state, for 'Undo' (as many steps back as you like)
    parse_coordinates(text)           "37.78, -122.39", Google "37°47'N 122°23'W", a Google Maps link ...
    nudge_ft(lat, lon, north_ft, east_ft)   small moves
    skip_prev_geocoded(...)           the RMS "skip previously geocoded" flag that protects the points that were sent
"""
from __future__ import annotations

import math
import re

R_EARTH = 6_371_008.8
FT_PER_M = 3.280839895
M_PER_FT = 0.3048
FT_PER_MILE = 5280.0
COORDINATE_CODE = 1                      # RMS resolution code "Coordinate": a coordinate supplied by the user
MOVED_LABEL = "Placed by hand"
FAR_FT = 1500.0                          # a point moved further than this from the geocoded one gets a warning
# the app is US only (CNTRYCODE is US in the LOC file): 50 states, DC, Puerto Rico and the USVI
LAT_RANGE = (17.0, 72.0)
LON_RANGE = (-180.0, -64.0)
# what the geocoder says about its match: (field on the review row, LOC column, name in the API response). The LOC names and order are
# those of an RMS multi-relational export. The confidence is GEOCONFIDENCE: in that file CONFIDENCE is the FLOOD lookup confidence.
# /li/geocode returns the match code and data source; the other two come from Risk Modeler's own address geocode (merge_details).
GEO_INFO = (("Geo Match Code", "GEOMATCHCODE", "geoMatchCode"),
            ("Geo Loc Code", "GEOLOCCODE", "geoLocationCode"),
            ("Geo Data Source", "GEODATASOURCE", "geoDataSourceId"),
            ("Geo Confidence", "GEOCONFIDENCE", "geoResolutionConfidence"),
            # The geographic identifiers RMS fills in when it geocodes. A location sent with coordinates skips that step, so without
            # these it reaches the analysis with no county code, census tract or area ids.
            ("Geo Tract", "LOCNCODE", "locationCode"),
            ("Geo County Code", "COUNTYCODE", "admin2Code"),
            ("Geo Subcresta", "SUBCRESTA", "zone2Code"),
            ("Geo Country Id", "COUNTRYGEOID", "countryGeoId"),
            ("Geo State Id", "ADMIN1EXTGEOID", "admin1GeoId"),
            ("Geo County Id", "ADMIN2EXTGEOID", "admin2GeoId"),
            ("Geo Postcode Id", "POSTCODEEXTGEOID", "postalCodeGeoId"),
            ("Geo City Id", "TOWNEXTGEOID", "cityGeoId"),
            ("Geo Ugid", "UGID", "ugid"),
            ("Geo Product Version", "GEOPRODUCTVERSION", "geoProductVersion"))
GEO_NOTE = "Geo Info Note"               # why a location has no location code / confidence ('' = it has them)
SAME_POINT_FT = 50.0                     # the two geocoders agree when their points are this close
GEO_DATA_SOURCES = {0: "Failed", 4: "Parcel", 8: "Street", 16: "Building", 32: "GLM", 64: "Tabular"}
SNAP_FIELDS = ("Latitude", "Longitude", "Resolution Code", "Resolution Type", "Moved", "Include")


# --------------------------------------------------------------------------------------------------------------------
# numbers
# --------------------------------------------------------------------------------------------------------------------
def _f(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x and abs(x) != float("inf") else None


def haversine_m(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R_EARTH * math.asin(min(1.0, math.sqrt(a)))


def haversine_ft(lat1, lon1, lat2, lon2) -> float:
    return haversine_m(lat1, lon1, lat2, lon2) * FT_PER_M


def nudge_ft(lat: float, lon: float, north_ft: float = 0.0, east_ft: float = 0.0) -> tuple:
    """Move a point by feet north / east."""
    north_m, east_m = north_ft * M_PER_FT, east_ft * M_PER_FT
    dlat = math.degrees(north_m / R_EARTH)
    dlon = math.degrees(east_m / (R_EARTH * max(0.01, math.cos(math.radians(lat)))))
    return round(lat + dlat, 7), round(lon + dlon, 7)


def fmt_dist(ft) -> str:
    """'210 ft', '0.6 mi'."""
    if ft is None:
        return ""
    ft = abs(float(ft))
    return f"{ft:,.0f} ft" if ft < FT_PER_MILE / 2 else f"{ft / FT_PER_MILE:,.1f} mi"


def in_us(lat, lon) -> bool:
    return LAT_RANGE[0] <= lat <= LAT_RANGE[1] and LON_RANGE[0] <= lon <= LON_RANGE[1]


def fmt_coords(lat, lon) -> str:
    return f"{lat:.6f}, {lon:.6f}" if lat is not None and lon is not None else ""


def google_maps_url(lat, lon) -> str:
    """Opens a satellite map centred on the point (the place to look for the real building and copy its coordinates)."""
    return f"https://www.google.com/maps/@?api=1&map_action=map&center={lat:.6f},{lon:.6f}&zoom=19&basemap=satellite"


# --------------------------------------------------------------------------------------------------------------------
# parsing what a person pastes
# --------------------------------------------------------------------------------------------------------------------
_DMS = re.compile(r"""(\d{1,3})\s*[°d\s]\s*(?:(\d{1,2})\s*['′m\s]\s*)?(?:(\d{1,2}(?:\.\d+)?)\s*(?:["″s]|'')?\s*)?([NSEW])""",
                  re.I | re.X)


def _dms_to_deg(deg, minutes, seconds, hemi) -> float:
    v = float(deg) + float(minutes or 0) / 60.0 + float(seconds or 0) / 3600.0
    return -v if hemi.upper() in ("S", "W") else v


def parse_coordinates(text: str) -> tuple:
    """-> ((lat, lon), '') or (None, reason).  Accepts:
         37.789700, -122.399600        (what Google / Bing give when you right-click a point and click the numbers)
         37.7897 -122.3996             37.7897;-122.3996
         37°47'22.9"N 122°23'58.6"W    (degrees / minutes / seconds)
         https://www.google.com/maps/@37.7897,-122.3996,19z   or  ...!3d37.7897!4d-122.3996
         POINT(-122.3996 37.7897)
       A pair given as longitude, latitude (a negative first number between 60 and 180) is turned round - everything here is US."""
    t = (text or "").strip()
    if not t:
        return None, "Nothing to read."
    m = re.search(r"!3d(-?\d+(?:\.\d+)?)!4d(-?\d+(?:\.\d+)?)", t) or re.search(r"@(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)", t) \
        or re.search(r"[?&](?:q|ll|query|center)=(-?\d+(?:\.\d+)?),\s*(-?\d+(?:\.\d+)?)", t)
    if m:
        a, b = float(m.group(1)), float(m.group(2))
    else:
        pt = re.search(r"POINT\s*\(\s*(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*\)", t, re.I)
        dms = _DMS.findall(t)
        if pt:
            a, b = float(pt.group(2)), float(pt.group(1))
        elif len(dms) >= 2:
            vals = {h.upper(): _dms_to_deg(d, mi, s, h) for d, mi, s, h in dms}
            lat = next((vals[h] for h in ("N", "S") if h in vals), None)
            lon = next((vals[h] for h in ("E", "W") if h in vals), None)
            if lat is None or lon is None:
                return None, "A degrees / minutes / seconds pair needs one N or S and one E or W."
            a, b = lat, lon
        else:
            nums = re.findall(r"[-+]?\d+(?:\.\d+)?", t)
            if len(nums) != 2:
                return None, "Enter two numbers: latitude, longitude (for example 37.7897, -122.3996)."
            a, b = float(nums[0]), float(nums[1])
    if a < -60 and 15 <= b <= 75:                    # longitude, latitude -> turn it round
        a, b = b, a
    if not (-90 <= a <= 90 and -180 <= b <= 180):
        return None, f"{a}, {b} is not a valid latitude, longitude."
    return (round(a, 7), round(b, 7)), ""


# --------------------------------------------------------------------------------------------------------------------
# the rows
# --------------------------------------------------------------------------------------------------------------------
def ensure_rows(rows: list) -> list:
    """Add the review fields to every preview row (in place; safe to call again). Returns the same list."""
    for r in rows or []:
        lat, lon = _f(r.get("Latitude")), _f(r.get("Longitude"))
        r["Latitude"], r["Longitude"] = lat, lon
        r.setdefault("Orig Latitude", lat)
        r.setdefault("Orig Longitude", lon)
        r.setdefault("Orig Resolution Code", r.get("Resolution Code"))
        r.setdefault("Orig Resolution Type", r.get("Resolution Type"))
        r.setdefault("Include", True)
        r.setdefault("Moved", False)
        r.setdefault("SOV", False)
        for field, _col, _api in GEO_INFO:
            r.setdefault(field, None)
        r.setdefault(GEO_NOTE, "")
    return rows


def geo_info(payload) -> dict:
    """The GEO_INFO fields of one geocoder response (None where it does not return one)."""
    payload = payload if isinstance(payload, dict) else {}
    return {field: (None if payload.get(api) in (None, "") else payload.get(api)) for field, _col, api in GEO_INFO}


def _find(obj, key):
    """The first non-blank value of `key` anywhere in a JSON response (Risk Modeler nests some address fields)."""
    if isinstance(obj, dict):
        if obj.get(key) not in (None, "") and not isinstance(obj[key], (dict, list)):
            return obj[key]
        obj = list(obj.values())
    if isinstance(obj, list):
        for v in obj:
            hit = _find(v, key)
            if hit is not None:
                return hit
    return None


def missing_details(info: dict) -> bool:
    return info.get("Geo Loc Code") is None or info.get("Geo Confidence") is None


def merge_details(info: dict, details, lat, lon) -> str:
    """Fill the fields /li/geocode left blank from Risk Modeler's geocode of the same address. -> '' or why nothing / not all was filled.
    Used only when both geocoders put the address at the same point: otherwise the values would describe a different match."""
    a, b = _f(_find(details, "latitude")), _f(_find(details, "longitude"))
    if a is None or b is None:
        return "Risk Modeler did not geocode this address"
    d = haversine_ft(a, b, float(lat), float(lon))
    if d > SAME_POINT_FT:
        return f"Risk Modeler puts this address {fmt_dist(d)} away, so its details were not used"
    for field, _col, api in GEO_INFO:
        if info.get(field) is None:
            info[field] = _find(details, api)
    return "Risk Modeler did not return both fields" if missing_details(info) else ""


def data_source_label(v) -> str:
    n = _f(v)
    return "" if n is None else GEO_DATA_SOURCES.get(int(n), str(v))


def has_coords(r) -> bool:
    return _f(r.get("Latitude")) is not None and _f(r.get("Longitude")) is not None


def sends_coords(r) -> bool:
    return bool(r.get("Include", True)) and has_coords(r)


def moved_ft(r):
    a, b = _f(r.get("Orig Latitude")), _f(r.get("Orig Longitude"))
    lat, lon = _f(r.get("Latitude")), _f(r.get("Longitude"))
    if None in (a, b, lat, lon):
        return None
    return haversine_ft(a, b, lat, lon)


def status_of(r) -> str:
    if not has_coords(r):
        return "No match - RMS will geocode"
    if not r.get("Include", True):
        return "Not sent - RMS will geocode"
    if r.get("Moved"):
        d = moved_ft(r)
        return f"{MOVED_LABEL} ({fmt_dist(d)} from the geocoded point)" if d is not None else MOVED_LABEL
    if r.get("SOV"):
        return "From the SOV - sent"
    return "From the geocoder - sent (RMS will not geocode it)"


def counts(rows: list) -> dict:
    rows = rows or []
    return {"total": len(rows),
            "sent": sum(1 for r in rows if sends_coords(r)),
            "excluded": sum(1 for r in rows if has_coords(r) and not r.get("Include", True)),
            "no_match": sum(1 for r in rows if not has_coords(r)),
            "moved": sum(1 for r in rows if sends_coords(r) and r.get("Moved")),
            "rms_geocodes": sum(1 for r in rows if not sends_coords(r))}


def set_include(rows: list, i: int, include: bool) -> None:
    rows[i]["Include"] = bool(include)


def set_include_all(rows: list, include: bool) -> int:
    n = 0
    for r in rows:
        if bool(r.get("Include", True)) != bool(include):
            r["Include"] = bool(include)
            n += 1
    return n


def set_point(rows: list, i: int, lat, lon) -> tuple:
    """Place location i at lat, lon. -> (ok, message). A point outside the US is refused; one far from where the geocoder put it is
    accepted with a warning message (ok stays True). Placing it back where it came from clears 'Moved'."""
    la, lo = _f(lat), _f(lon)
    if la is None or lo is None:
        return False, "That is not a valid latitude and longitude."
    if not in_us(la, lo):
        return False, f"{la:.5f}, {lo:.5f} is outside the United States - every location here is US. Check the order (latitude first)."
    r = rows[i]
    r["Latitude"], r["Longitude"] = round(la, 7), round(lo, 7)
    a, b = _f(r.get("Orig Latitude")), _f(r.get("Orig Longitude"))
    same = a is not None and b is not None and haversine_m(a, b, la, lo) < 0.05
    r["Moved"] = not same
    r["Include"] = True                               # placing a point means you want it sent
    if same:
        r["Resolution Code"], r["Resolution Type"] = r.get("Orig Resolution Code"), r.get("Orig Resolution Type")
        return True, ""
    r["Resolution Code"], r["Resolution Type"] = COORDINATE_CODE, "Coordinate (" + MOVED_LABEL.lower() + ")"
    d = moved_ft(r)
    if d is not None and d > FAR_FT:
        return True, f"That is {fmt_dist(d)} from where the address was geocoded - check it is the right building."
    return True, ""


def reset_point(rows: list, i: int) -> None:
    r = rows[i]
    r["Latitude"], r["Longitude"] = r.get("Orig Latitude"), r.get("Orig Longitude")
    r["Resolution Code"], r["Resolution Type"] = r.get("Orig Resolution Code"), r.get("Orig Resolution Type")
    r["Moved"] = False
    r["Include"] = bool(r.get("SOV"))                 # back to the default: RMS geocodes the address unless the SOV gave a point


def snapshot(r: dict) -> dict:
    """Everything about one location that a move can change - for Undo."""
    return {k: r.get(k) for k in SNAP_FIELDS}


def restore(r: dict, snap: dict) -> None:
    for k, v in snap.items():
        r[k] = v


def apply_table(rows: list, table_rows: list) -> list:
    """Edits made in the review table: [{'Include', 'Latitude', 'Longitude'}] in row order. -> list of problems (the bad edit is undone)."""
    problems = []
    for i, t in enumerate(table_rows):
        if i >= len(rows):
            break
        r = rows[i]
        if "Include" in t and t["Include"] is not None:
            r["Include"] = bool(t["Include"])
        la, lo = _f(t.get("Latitude")), _f(t.get("Longitude"))
        cur_a, cur_b = _f(r.get("Latitude")), _f(r.get("Longitude"))
        if (la is None and lo is None) or (la == cur_a and lo == cur_b):
            continue
        if la is None or lo is None:
            problems.append(f"Row {i + 1}: latitude and longitude must both be filled in.")
            continue
        ok, msg = set_point(rows, i, la, lo)
        if not ok:
            problems.append(f"Row {i + 1}: {msg}")
        elif msg:
            problems.append(f"Row {i + 1}: {msg}")
    return problems


# --------------------------------------------------------------------------------------------------------------------
# the LOC file
# --------------------------------------------------------------------------------------------------------------------
def apply_to_loc(loc_df, rows: list):
    """A copy of the LOC table with LATITUDE / LONGITUDE / ADDRMATCH / Resolution Type and the GEO_INFO columns set from the review
    rows (same order). A location that does not send coordinates has all of them left blank, which is what makes RMS geocode it.
    A point placed by hand (or from the SOV) has ADDRMATCH 1, Coordinate, and still carries the address match's GEO_INFO."""
    import pandas as pd
    out = loc_df.drop(columns="CONFIDENCE", errors="ignore")      # an earlier build used this name, which RMS reads as flood confidence
    if len(out) != len(rows):
        raise ValueError(f"The LOC file has {len(out)} rows but the geocode review has {len(rows)} - build the files again.")
    lats, lons, codes, kinds = [], [], [], []
    info = {col: [] for _field, col, _api in GEO_INFO}
    for r in rows:
        for field, col, _api in GEO_INFO:
            v = r.get(field) if sends_coords(r) else None
            info[col].append(int(v) if isinstance(v, float) and v.is_integer() else v)      # 100, not 100.0
        if sends_coords(r):
            lats.append(round(float(r["Latitude"]), 7))
            lons.append(round(float(r["Longitude"]), 7))
            codes.append(r.get("Resolution Code"))
            kinds.append(r.get("Resolution Type") or None)
        else:
            lats.append(None)
            lons.append(None)
            codes.append(None)
            kinds.append(None)
    # object columns holding numbers and nulls: the CSV then shows 4, not 4.0, and a blank where nothing is sent
    out["LATITUDE"], out["LONGITUDE"] = pd.Series(lats, index=out.index, dtype=object), pd.Series(lons, index=out.index, dtype=object)
    out["ADDRMATCH"], out["Resolution Type"] = pd.Series(codes, index=out.index, dtype=object), pd.Series(kinds, index=out.index, dtype=object)
    for col, vals in info.items():
        out[col] = pd.Series(vals, index=out.index, dtype=object)
    return out


def skip_prev_geocoded(rows: list, setting: bool) -> bool:
    """The RMS geocode option 'skip locations that are already geocoded'.
       - the setting is off                    -> False (RMS geocodes everything)
       - any location sends coordinates        -> True: the points that were sent are kept, RMS geocodes only the blank ones
       - no coordinates sent at all            -> False (RMS geocodes everything)
    The hazard lookup is never skipped, whatever this says."""
    return bool(setting) and counts(rows)["sent"] > 0


DECK_M_PER_PX_Z0 = 78271.51696          # deck.gl: the world is 512 px wide at zoom 0


def zoom_for_span(lat: float, span_m: float, px: float = 640.0) -> float:
    """deck.gl zoom at which span_m metres is about px pixels wide at this latitude (only used by the fallback map)."""
    mpp = max(span_m, 1.0) / px
    return max(1.0, min(20.0, math.log2(DECK_M_PER_PX_Z0 * max(0.05, math.cos(math.radians(lat))) / mpp)))
