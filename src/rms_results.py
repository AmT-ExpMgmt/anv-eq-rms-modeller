"""
rms_results.py  -  RMS results pipeline for the Streamlit LOC/ACC app (no Streamlit dependency)
==============================================================================================
Pure-Python port of the confirmed-working VBA: modResultsPull (EP / stats / RDS / Top Locations / Meta),
modMarginalImpact (Grouping API) and modLocationsHazard (locations + hazard lookups).

Keys:  riskdata_key -> platform/riskdata/v1 + riskmodeler/v2 ; grouping_key -> platform/grouping/v1
       (+ its own x-rms-resource-group-id) ; hazard_key -> li/* (Location Intelligence)

v9 additions: test_connections() (per-key health check), resolve_exposure_id() / account_from_edm() (results-only
mode), and an idempotent grouping step (an existing MarginalImpact group is reused instead of re-submitted).
"""
from __future__ import annotations

import json
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime
from http.cookiejar import DefaultCookiePolicy
from typing import Callable, NamedTuple
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter

RP_LIST = [10000, 5000, 1000, 500, 250, 200, 100, 50, 25, 10, 5, 2]
EXPOSURE_TYPE = 8017
RESP_SNIPPET_LEN = 300
RDS_API_LIMIT = 1000
TOPLOC_LIMIT = 10
LOC_PAGE_LIMIT = 1000
PULL_WORKERS = 10                      # locations looked up side by side (RMS answers 429 if that is too many: the calls wait and retry)
SCAN_PAGES = 50
SCAN_PAGE_SIZE = 100
GROUP_NAME_MAXLEN = 64
GROUP_POLL_MAX_ATTEMPTS = 360          # 1 hour at the UI's 10 s tick (VBA: 240 x 15 s)
DEFAULT_GROUPING_RESOURCE_GROUP_ID = "ff59ac00-c02f-4bb8-b37a-f4a9034c8ff5"   # from modMarginalImpact

EVENT_MAP = {
    "2874165": "North East Windstorm", "2867710": "Carolinas Windstorm",
    "2848918": "Gulf of Mexico Windstorm", "2865409": "Miami-Dade Windstorm",
    "2869298": "Pinellas Windstorm", "15022534": "Los Angeles EQ", "15006191": "San Francisco EQ",
    "15355285": "New Madrid RDS EQ", "15631361": "PNW/BC EQ 100yr", "15631695": "PNW/BC EQ 250yr",
    "15623863": "PNW/BC EQ 500yr", "15669240": "Quebec EQ 100yr", "15675523": "Quebec EQ 250yr",
    "15666680": "Quebec EQ 500yr",
}

LOC_HEADERS = [
    "LocID", "Location Name", "Account Name", "Account Number",
    "Location TIV", "Buildings TIV", "Contents TIV", "BI TIV", "EQSLINS",
    "Construction Name", "Construction Scheme", "Construction Code",
    "Occupancy Name", "Occupancy Scheme", "Occupancy Code",
    "# of Stories", "Year Built", "User Text 1", "User Text 2", "User Defined 1", "User Defined 2",
    "Country", "CRESTA", "Admin1", "Admin2", "Admin3", "City", "Admin4", "Postal Code", "Street Address",
    "Latitude", "Longitude", "Geocoding Resolution", "Perils",
    "Year Built Band", "Stories Band", "Lat,Long",
]
HAZARD_HEADERS = [
    "soilDescription", "liquefactionDescription", "landslideDescription", "mmi100yr", "MMI_Description",
    "floodZone", "floodDepthUndef100yr", "floodDepthDef100yr", "floodDepthUndef500yr", "floodDepthDef500yr",
    "floodScoreOverall", "floodScore100yr", "floodScore250yr", "floodScore500yr", "SubCresta",
]
ALL_LOC_HEADERS = LOC_HEADERS + HAZARD_HEADERS

STATE_NAME_TO_CODE = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA",
    "Colorado": "CO", "Connecticut": "CT", "Delaware": "DE", "Florida": "FL", "Georgia": "GA",
    "Hawaii": "HI", "Idaho": "ID", "Illinois": "IL", "Indiana": "IN", "Iowa": "IA", "Kansas": "KS",
    "Kentucky": "KY", "Louisiana": "LA", "Maine": "ME", "Maryland": "MD", "Massachusetts": "MA",
    "Michigan": "MI", "Minnesota": "MN", "Mississippi": "MS", "Missouri": "MO", "Montana": "MT",
    "Nebraska": "NE", "Nevada": "NV", "New Hampshire": "NH", "New Jersey": "NJ", "New Mexico": "NM",
    "New York": "NY", "North Carolina": "NC", "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK",
    "Oregon": "OR", "Pennsylvania": "PA", "Rhode Island": "RI", "South Carolina": "SC",
    "South Dakota": "SD", "Tennessee": "TN", "Texas": "TX", "Utah": "UT", "Vermont": "VT",
    "Virginia": "VA", "Washington": "WA", "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY",
    "District of Columbia": "DC",
}
STATE_CODE_TO_NAME = {v: k for k, v in STATE_NAME_TO_CODE.items()}
MMI_DESC = {1: "Not Felt", 2: "Weak", 3: "Weak", 4: "Light", 5: "Moderate", 6: "Strong",
            7: "Very Strong", 8: "Severe", 9: "Violent", 10: "Extreme", 11: "Extreme", 12: "Extreme"}

REGION_PERIL_SIM_SET = [
    {"perilCode": "WS", "regionCode": "NA", "modelRegionCode": "NAWS", "eventRateSchemeId": 578,
     "simulationSetId": 131, "simulationPeriods": 100000, "engineVersion": "RL24"},
    {"perilCode": "CS", "regionCode": "NA", "modelRegionCode": "USCS", "eventRateSchemeId": 69,
     "simulationSetId": 84, "simulationPeriods": 100000, "engineVersion": "RL24"},
    {"perilCode": "EQ", "regionCode": "NA", "modelRegionCode": "NAEQ", "eventRateSchemeId": 163,
     "simulationSetId": 87, "simulationPeriods": 100000, "engineVersion": "RL24"},
    {"perilCode": "WT", "regionCode": "NA", "modelRegionCode": "NAWT", "eventRateSchemeId": 27,
     "simulationSetId": 58, "simulationPeriods": 100000, "engineVersion": "RL24"},
    {"perilCode": "FL", "regionCode": "US", "modelRegionCode": "USFL", "eventRateSchemeId": 0,
     "simulationSetId": 36, "simulationPeriods": 51200000, "engineVersion": "HDv1.2"},
    {"perilCode": "WF", "regionCode": "NA", "modelRegionCode": "NAWF", "eventRateSchemeId": 0,
     "simulationSetId": 53, "simulationPeriods": 102400000, "engineVersion": "HDv2.0"},
    {"perilCode": "TR", "regionCode": "ZZ", "modelRegionCode": "ZZTR", "eventRateSchemeId": 0,
     "simulationSetId": 46, "simulationPeriods": 2073776040, "engineVersion": "HDv1.0"},
]

Log = Callable[[str], None]


def _noop(_msg: str) -> None:
    pass


# --------------------------------------------------------------------------
# Credentials + HTTP
# --------------------------------------------------------------------------
def clean_key(k: str) -> str:
    """Tidy a pasted key: invisible characters, surrounding quotes, a leading 'Authorization:' or 'Bearer ', and any
    stray spaces or line breaks inside it (API keys never contain whitespace)."""
    k = re.sub("[\u200b-\u200f\u2060\ufeff\u00a0]", "", k or "")
    k = k.strip().strip("\"'`").strip()
    k = re.sub(r"^authorization\s*:\s*", "", k, flags=re.I)
    k = re.sub(r"^bearer\s+", "", k, flags=re.I)
    return re.sub(r"\s+", "", k)


def key_fingerprint(k: str) -> str:
    """Describes a key without revealing it, so it can be compared with the one the VBA uses."""
    k = clean_key(k)
    return f"{len(k)} characters, starts '{k[:3]}', ends '{k[-3:]}'" if len(k) >= 8 else f"{len(k)} characters"


@dataclass
class Creds:
    host: str
    riskdata_key: str
    riskmodeler_key: str
    grouping_key: str = ""
    hazard_key: str = ""
    grouping_resource_group_id: str = ""
    verify: bool = True
    grouping_auth: str = ""          # the Authorization value RMS accepted for the Grouping API (set on first success)

    def __post_init__(self):
        self.host = self.host.strip()
        self.riskdata_key = clean_key(self.riskdata_key)
        self.riskmodeler_key = clean_key(self.riskmodeler_key)
        self.grouping_key = clean_key(self.grouping_key)
        self.hazard_key = clean_key(self.hazard_key)
        self.grouping_resource_group_id = ((self.grouping_resource_group_id or "").strip()
                                           or DEFAULT_GROUPING_RESOURCE_GROUP_ID)


class Resp(NamedTuple):
    status: int
    text: str
    headers: dict


_ADAPTER = None
_ADAPTER_LOCK = threading.Lock()


def shared_session(verify: bool = True) -> requests.Session:
    """A new session (its own headers, no cookies kept) on ONE shared pool of open connections, so a click does not have to connect to
    RMS from scratch. Keys go in headers, never in the pool."""
    global _ADAPTER
    with _ADAPTER_LOCK:
        if _ADAPTER is None:
            _ADAPTER = HTTPAdapter(pool_connections=16, pool_maxsize=32)
    s = requests.Session()
    s.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
    s.mount("https://", _ADAPTER)
    s.mount("http://", _ADAPTER)
    s.verify = verify
    return s


def retry_wait(attempt: int, headers=None, cap: float = 15.0) -> float:
    """Seconds to wait before trying again: what the server asks for (Retry-After), else 2, 4, 8... with a little jitter so parallel
    requests that were all told 'too many' do not come back together."""
    try:
        asked = float((headers or {}).get("Retry-After") or 0)
    except (TypeError, ValueError):
        asked = 0.0
    return min(cap, max(asked, 2.0 ** (attempt + 1))) + random.uniform(0, 0.75)


class Http:
    """Thin requests wrapper; thread-safe for simple GET/POST."""

    def __init__(self, verify: bool = True):
        self.verify = verify
        self.s = shared_session(verify)
        if not verify:
            try:
                import urllib3
                urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
            except Exception:
                pass

    def _do(self, method, url, key, body=None, headers=None, retries=3, timeout=(30, 120)):
        h = {"Accept": "application/json", "Authorization": key}
        if body is not None:
            h["Content-Type"] = "application/json"
        if headers:
            h.update(headers)
        last, attempt, busy = "", 0, 0
        while attempt < retries:
            try:
                r = self.s.request(method, url, headers=h, timeout=timeout, verify=self.verify,
                                   data=(body.encode("utf-8") if isinstance(body, str) else body))
                if r.status_code == 429 and busy < 5:                    # "too many requests": wait as asked, then carry on
                    time.sleep(retry_wait(busy, r.headers))
                    busy += 1
                    continue
                if r.status_code in (502, 503, 504) and attempt < retries - 1:
                    time.sleep(retry_wait(attempt, r.headers, 10))
                    attempt += 1
                    continue
                return Resp(r.status_code, r.text, dict(r.headers))
            except requests.RequestException as exc:
                last = str(exc)
                if attempt < retries - 1:
                    time.sleep(min(2 ** (attempt + 1), 10))
                attempt += 1
        return Resp(0, f"{method} error: {last}", {})

    def get(self, url, key, headers=None):
        return self._do("GET", url, key, headers=headers)

    def post(self, url, key, body, headers=None):
        return self._do("POST", url, key, body=body, headers=headers)

    def delete(self, url, key, headers=None):
        return self._do("DELETE", url, key, headers=headers)

    def put(self, url, key, body, headers=None):
        return self._do("PUT", url, key, body=body, headers=headers)

    def patch(self, url, key, body, headers=None):
        return self._do("PATCH", url, key, body=body, headers=headers)


# --------------------------------------------------------------------------
# Small helpers (ports of RP_GetJ / MI_GetJ / LH_SafeGet / etc.)
# --------------------------------------------------------------------------
def _s(v) -> str:
    if v is None or isinstance(v, (dict, list)):
        return ""
    if isinstance(v, bool):
        return "True" if v else "False"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def gj(obj, key: str) -> str:
    """String value of key (case-insensitive), '' if absent."""
    if not isinstance(obj, dict):
        return ""
    if key in obj:
        return _s(obj[key])
    kl = key.lower()
    for k, v in obj.items():
        if str(k).lower() == kl:
            return _s(v)
    return ""


def gv(obj, key: str):
    if not isinstance(obj, dict):
        return None
    if key in obj:
        return obj[key]
    kl = key.lower()
    for k, v in obj.items():
        if str(k).lower() == kl:
            return v
    return None


def gobj(obj, key: str) -> dict:
    v = gv(obj, key)
    return v if isinstance(v, dict) else {}


def to_num(v):
    if v is None or v == "" or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).strip())
    except ValueError:
        return None


def _is_numeric_str(s: str) -> bool:
    try:
        float(s)
        return True
    except (TypeError, ValueError):
        return False


def _rp_key(v) -> str:
    try:
        f = float(v)
        return str(int(f)) if f.is_integer() else str(f)
    except (TypeError, ValueError):
        return str(v)


def extract_layer(analysis_name: str) -> str:
    """RP_ExtractLayer: text after 'PORTFOLIO:' up to the first '_'."""
    i = analysis_name.find("PORTFOLIO:")
    t = analysis_name[i + len("PORTFOLIO:"):].strip() if i >= 0 else analysis_name
    j = t.find("_")
    return t[:j] if j >= 0 else t


def strip_prefix(txt: str) -> str:
    parts = txt.split(" - ")
    return parts[1] if len(parts) >= 2 else txt


def url_encode(s: str) -> str:
    return quote(s, safe="-._~")


def limit64(s: str) -> str:
    s = s.replace("\u2026", "").replace("...", "").strip()
    return s[:GROUP_NAME_MAXLEN]


def _as_list(parsed):
    if isinstance(parsed, list):
        return parsed
    if isinstance(parsed, dict):
        for k in ("items", "analyses", "data", "results", "exposures", "portfolios"):
            if isinstance(parsed.get(k), list):
                return parsed[k]
    return []


def _json(text: str):
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return None


def account_from_edm(edm_name: str) -> str:
    """'EDM-ANV_25M_1234_Y26' -> '25M_1234' (the app's naming convention). '' if the name doesn't follow it."""
    m = re.match(r"^EDM-ANV_(.+?)(?:_Y\d{2})?$", (edm_name or "").strip())
    return m.group(1) if m else ""


# --------------------------------------------------------------------------
# Analysis meta / EP / stats
# --------------------------------------------------------------------------
def riskdata_base(c: Creds) -> str:
    return f"https://{c.host}/platform/riskdata/v1"


def fetch_meta(http: Http, c: Creds, analysis_id: str):
    r = http.get(f"{riskdata_base(c)}/analyses/{analysis_id}", c.riskdata_key)
    if r.status != 200:
        return None
    p = _json(r.text)
    if isinstance(p, list):
        return p[0] if p and isinstance(p[0], dict) else None
    return p if isinstance(p, dict) else None


def parse_ep(text: str) -> dict:
    out = {}
    data = _json(text)
    if not isinstance(data, list):
        return out
    pos = {str(rp): i for i, rp in enumerate(RP_LIST)}
    for curve in data:
        ep_type = gj(curve, "epType")
        val = gv(curve, "value")
        rets = gv(val, "returnPeriods") if isinstance(val, dict) else None
        vals = gv(val, "positionValues") if isinstance(val, dict) else None
        if ep_type and isinstance(rets, list) and isinstance(vals, list):
            arr = [None] * len(RP_LIST)
            for j, rp in enumerate(rets):
                k = pos.get(_rp_key(rp))
                if k is not None and j < len(vals):
                    arr[k] = vals[j]
            out[ep_type] = arr
    return out


def parse_stats(text: str):
    p = _json(text)
    s2 = p[0] if isinstance(p, list) and p else (p if isinstance(p, dict) else None)
    if not isinstance(s2, dict):
        return (None, None, None)
    pp, sd, cv = gj(s2, "purePremium"), gj(s2, "totalStdDev"), gj(s2, "cv")
    if not pp:
        pp = gj(s2, "purePremiumAmount")
    if not sd:
        sd = gj(s2, "standardDeviation")
    if not cv:
        cv = gj(s2, "coefficientOfVariation")
    return (to_num(pp), to_num(sd), to_num(cv))


def currency_field(meta, key: str) -> str:
    return gj(gobj(meta, "currency"), key)


def fetch_analysis_data(http: Http, c: Creds, analysis_id: str, perspectives=("GU", "GR", "RL"), meta=None):
    """Meta + EP + stats for one analysis. None if the meta fetch fails."""
    analysis_id = str(analysis_id)
    if meta is None:
        meta = fetch_meta(http, c, analysis_id)
    if not meta:
        return None
    exp_type = gj(meta, "exposureResourceType") or str(EXPOSURE_TYPE)
    exp_id = gj(meta, "exposureResourceId")
    base = f"{riskdata_base(c)}/analyses/{analysis_id}"
    jobs = []
    for p in perspectives:
        jobs.append((p, "ep", f"{base}/ep?exposureResourceType={exp_type}"
                              f"&exposureResourceId={exp_id}&perspectiveCode={p}"))
        jobs.append((p, "stats", f"{base}/stats?perspectiveCode={p}"
                                 f"&exposureResourceId={exp_id}&exposureResourceType={exp_type}"))
    with ThreadPoolExecutor(max_workers=6) as pool:
        resps = list(pool.map(lambda j: http.get(j[2], c.riskdata_key), jobs))
    ep_dict, stats_dict = {}, {}
    for (p, kind, _u), r in zip(jobs, resps):
        if kind == "ep":
            if r.status == 200 and r.text:
                for ep_type, arr in parse_ep(r.text).items():
                    ep_dict[f"{p}_{ep_type}"] = arr
        else:
            stats_dict[p] = parse_stats(r.text) if (r.status == 200 and r.text) else (None, None, None)
    return {
        "analysisId": analysis_id, "appAnalysisId": gj(meta, "appAnalysisId"),
        "portfolioName": gj(meta, "exposureName"), "exposureType": exp_type, "exposureID": exp_id,
        "analysisName": gj(meta, "analysisName"), "peril": gj(meta, "peril"), "perilCode": gj(meta, "perilCode"),
        "subPeril": gj(meta, "subPeril"), "region": gj(meta, "region"), "engineVersion": gj(meta, "engineVersion"),
        "lossAmplification": gj(meta, "lossAmplification"),
        "currencyCode": currency_field(meta, "currencyCode"), "currencyName": currency_field(meta, "currencyName"),
        "currencyVintage": currency_field(meta, "currencyVintage"), "currencyAsOf": currency_field(meta, "asOfDate"),
        "modelProfile": gj(gobj(meta, "modelProfile"), "name"), "outputProfile": gj(gobj(meta, "outputProfile"), "name"),
        "username": gj(meta, "username"), "description": gj(meta, "description"),
        "createDate": gj(meta, "createDate"),
        "epDict": ep_dict, "statsDict": stats_dict,
    }


def meta_row(d: dict) -> list:
    return [d["analysisId"], d["analysisName"], d.get("layer", ""), d["peril"], d["region"],
            d["engineVersion"], d["lossAmplification"], d["currencyCode"], d["currencyName"],
            d["currencyVintage"], d["modelProfile"], d["outputProfile"], d["username"],
            d["portfolioName"], d["description"],
            f"https://api-euw1.rms.com/platform/riskdata/v1/analyses/{d['analysisId']}"]


# --------------------------------------------------------------------------
# EDM + analysis lookups
# --------------------------------------------------------------------------
def resolve_exposure_id(http: Http, c: Creds, target_name: str) -> str:
    """Port of ResolveExposureId: exact filter match on exposureName/databaseName, else page through all
    exposures looking for a case-insensitive exact name match. '' if not found."""
    target = (target_name or "").strip().lower()
    if not target:
        return ""
    base = f"{riskdata_base(c)}/exposures"
    for field in ("exposureName", "databaseName"):
        r = http.get(f"{base}?filter={field}={quote(target_name.strip())}&limit=100", c.riskdata_key)
        if r.status == 200:
            for it in _as_list(_json(r.text)):
                nm = gj(it, "exposureName") or gj(it, "databaseName")
                if nm.strip().lower() == target:
                    return gj(it, "exposureId") or gj(it, "id")
    offset = 0
    while offset <= 20000:
        r = http.get(f"{base}?limit=100&offset={offset}", c.riskdata_key)
        if r.status != 200:
            break
        items = _as_list(_json(r.text))
        if not items:
            break
        for it in items:
            nm = gj(it, "exposureName") or gj(it, "databaseName")
            if nm.strip().lower() == target:
                return gj(it, "exposureId") or gj(it, "id")
        if len(items) < 100:
            break
        offset += 100
    return ""


def find_analysis_by_name(http: Http, c: Creds, name: str):
    """Latest (highest analysisId) analysis whose analysisName matches exactly."""
    filt = 'analysisName="' + name + '"'
    r = http.get(f"{riskdata_base(c)}/analyses?filter={url_encode(filt)}&limit=100", c.riskdata_key)
    if r.status != 200:
        return None
    best = None
    for it in _as_list(_json(r.text)):
        aid = gj(it, "analysisId")
        if aid.isdigit() and gj(it, "analysisName") == name:
            if best is None or int(aid) > int(best["analysisId"]):
                best = {"analysisId": aid, "appAnalysisId": gj(it, "appAnalysisId"), "analysisName": name}
    return best


_APPID_CACHE: dict = {}      # (host, appAnalysisId) -> analysisId   (stable, so later runs skip the scan)

# Pairs known from the Controls reference table (K:P). Short app ID -> (long analysisId, analysisName). These resolve
# instantly, with no RMS search at all (the paged search can miss an analysis; the long ID never does).
KNOWN_ANALYSES = {"65418": ("2667825", "EQShake_SL_AmTrustDIC")}


def resolve_app_ids(http: Http, c: Creds, wanted: set) -> dict:
    """Map short appAnalysisId -> long analysisId by paging /analyses (6 pages at a time, cached)."""
    wanted = {str(w) for w in wanted}
    found = {w: _APPID_CACHE[(c.host, w)] for w in wanted if (c.host, w) in _APPID_CACHE}
    for w in wanted:
        if w not in found and w in KNOWN_ANALYSES:
            found[w] = KNOWN_ANALYSES[w][0]
    if all(w in found for w in wanted):
        return found
    for w in [w for w in wanted if w not in found]:                # fast path: let RMS filter on the app ID
        for flt in (f"appAnalysisId={w}", f'appAnalysisId="{w}"'):
            try:
                r = http.get(f"{riskdata_base(c)}/analyses?filter={url_encode(flt)}&limit=20", c.riskdata_key)
            except Exception:                                      # noqa: BLE001
                break
            if r.status == 200:
                hit = next((it for it in _as_list(_json(r.text)) if gj(it, "appAnalysisId") == w and gj(it, "analysisId")), None)
                if hit:
                    found[w] = gj(hit, "analysisId")
                    break
    if all(w in found for w in wanted):
        for k, v in found.items():
            _APPID_CACHE[(c.host, k)] = v
        return found

    def page(p):
        r = None
        for attempt in range(3):                                   # a busy / throttled page is retried, not treated as the end
            r = http.get(f"{riskdata_base(c)}/analyses?offset={p * SCAN_PAGE_SIZE}&limit={SCAN_PAGE_SIZE}", c.riskdata_key)
            if r.status == 200 or r.status not in (0, 408, 425, 429, 500, 502, 503, 504):
                break
            time.sleep(0.7 * (attempt + 1))
        return r.status, (_as_list(_json(r.text)) if r.status == 200 else [])

    batch, p, done = 6, 0, False
    while p < SCAN_PAGES and not done:
        pages = list(range(p, min(p + batch, SCAN_PAGES)))
        with ThreadPoolExecutor(max_workers=batch) as pool:
            results = list(pool.map(page, pages))
        for status, items in results:
            if status != 200 or not items:
                done = True
                break
            for it in items:
                app = gj(it, "appAnalysisId")
                if app in wanted and app not in found:
                    found[app] = gj(it, "analysisId")
            if all(w in found for w in wanted) or len(items) < SCAN_PAGE_SIZE:
                done = True
                break
        p += batch
    for k, v in found.items():
        if v:
            _APPID_CACHE[(c.host, k)] = v
    return found


def resolve_inforce_analysis(http: Http, c: Creds, value: str, log: Log = _noop, strict: bool = False) -> dict:
    """The in-force portfolio analysis. `value` may be the short app ID (e.g. 65418) or the long analysisId
    (e.g. 2667825) - they are interchangeable. Known pairs resolve with no RMS call at all. A long ID is otherwise used
    straight away (no search). strict=True means "prove it exists" (used when saving / testing); otherwise a long ID
    that RMS will not describe is still used as entered. -> {'analysisId','appAnalysisId','analysisName'}"""
    raw = (value or "").strip()
    v = re.sub(r"[\s,._']", "", raw)                               # tolerate 2,667,825 / 2 667 825
    if not v.isdigit():
        raise RuntimeError("The in-force portfolio analysis ID must be a number - either the app ID (e.g. 65418) or "
                           "the long analysis ID (e.g. 2667825).")
    for app, (lng, nm) in KNOWN_ANALYSES.items():                  # known pair, either direction: no network needed
        if v in (app, lng):
            log(f"In-force portfolio {v} -> analysisId {lng} (known pair)")
            return {"analysisId": lng, "appAnalysisId": app, "analysisName": nm}

    def as_long():
        meta = fetch_meta(http, c, v)
        if meta:
            return {"analysisId": gj(meta, "analysisId") or v, "appAnalysisId": gj(meta, "appAnalysisId"),
                    "analysisName": gj(meta, "analysisName")}
        return None

    def as_app():
        got = resolve_app_ids(http, c, {v})
        return {"analysisId": got[v], "appAnalysisId": v, "analysisName": ""} if got.get(v) else None

    long_like = len(v) >= 7
    for fn in ((as_long, as_app) if long_like else (as_app, as_long)):
        hit = fn()
        if hit:
            log(f"In-force portfolio {v} -> analysisId {hit['analysisId']}")
            return hit
    if long_like and not strict:
        log(f"RMS would not describe analysis {v}; using it as the analysisId exactly as entered.")
        return {"analysisId": v, "appAnalysisId": "", "analysisName": ""}
    if long_like:
        raise RuntimeError(f"RMS has no analysis with ID {v}. Check the number (the long analysis ID looks like 2667825).")
    raise RuntimeError(f"Could not match the short app ID {v} to an analysis (RMS search found nothing). Use the long "
                       "analysis ID instead - e.g. 2667825 for app ID 65418 - it needs no search and always works.")


def ids_from_workflow_text(text: str) -> list:
    out = []

    def add(v):
        s = _s(v)
        if s.isdigit() and s not in out:
            out.append(s)

    def walk(n):
        if isinstance(n, dict):
            for k, v in n.items():
                if str(k).lower() in ("analysisid", "appanalysisid"):
                    add(v)
                else:
                    walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)
        elif isinstance(n, str):
            for m in re.findall(r"/analyses/(\d+)", n):
                add(m)

    p = _json(text or "")
    if p is not None:
        walk(p)
    for m in re.findall(r"/analyses/(\d+)", text or ""):
        add(m)
    return out


def resolve_quote_analysis(http: Http, c: Creds, edm_name: str, portfolio_name: str,
                           workflow_text: str = "", manual_id: str = "", log: Log = _noop) -> dict:
    """The quote (EQ) analysis just run. Order: override id -> exact analysisName '<EDM>: PORTFOLIO: <portfolio>'
    (latest) -> ids mentioned in the analysis workflow response."""
    manual_id = (manual_id or "").strip()
    if manual_id.isdigit():
        meta = fetch_meta(http, c, manual_id)
        if meta:
            log(f"Using quote analysisId {manual_id} (override)")
            return {"analysisId": gj(meta, "analysisId") or manual_id,
                    "appAnalysisId": gj(meta, "appAnalysisId"), "analysisName": gj(meta, "analysisName")}
        scanned = resolve_app_ids(http, c, {manual_id})
        if manual_id in scanned:
            return {"analysisId": scanned[manual_id], "appAnalysisId": manual_id, "analysisName": ""}
        raise RuntimeError(f"Quote analysis ID {manual_id} (Options override) could not be found.")
    name = f"{edm_name}: PORTFOLIO: {portfolio_name}"
    hit = find_analysis_by_name(http, c, name)
    if hit:
        log(f"Quote analysis found by name '{name}' -> analysisId {hit['analysisId']} (app {hit['appAnalysisId'] or '?'})")
        return hit
    cands = ids_from_workflow_text(workflow_text)
    log(f"No analysis named '{name}'. Workflow response mentions ids: {cands or 'none'}")
    for cand in cands:
        scanned = resolve_app_ids(http, c, {cand})
        if cand in scanned:
            return {"analysisId": scanned[cand], "appAnalysisId": cand, "analysisName": ""}
        meta = fetch_meta(http, c, cand)
        if meta and "PORTFOLIO:" in gj(meta, "analysisName"):
            return {"analysisId": gj(meta, "analysisId") or cand,
                    "appAnalysisId": gj(meta, "appAnalysisId"), "analysisName": gj(meta, "analysisName")}
    raise RuntimeError(f"Could not find the quote analysis named '{name}'. If it was run under a different name, "
                       "type its analysis ID into Options -> 'Quote analysis ID override'.")


# --------------------------------------------------------------------------
# RDS (riskmodeler/v2 ELT)
# --------------------------------------------------------------------------
def exposure_id_from_meta(js) -> str:
    v = gj(js, "exposureId")
    if v:
        return v
    v = gj(gobj(js, "exposure"), "id")
    if v:
        return v
    exps = gv(js, "exposures")
    if isinstance(exps, list):
        for it in exps:
            v = gj(it, "id")
            if v:
                return v
    return ""


def pull_rds(http: Http, c: Creds, analysis_id: str, app_id: str, account: str, dbg: list):
    """-> (layer, {eventid: rounded GR loss>0})."""
    rds_id = app_id or analysis_id
    meta_url = f"https://{c.host}/riskmodeler/v2/analyses/{rds_id}"
    r = http.get(meta_url, c.riskmodeler_key)
    meta = _json(r.text) if r.status == 200 else None
    if isinstance(meta, list):
        meta = meta[0] if meta else None
    meta = meta if isinstance(meta, dict) else {}
    name = gj(meta, "analysisName") or gj(meta, "name")
    layer = extract_layer(name) if "PORTFOLIO:" in name.upper() else account
    exp_id = exposure_id_from_meta(meta)
    dbg.append([len(dbg) + 1, analysis_id, name, layer, "META", r.status, meta_url, r.text[:RESP_SNIPPET_LEN], exp_id])
    if not exp_id:
        return layer, {}
    ids_q = "&".join(f"eventIds={k}" for k in EVENT_MAP)
    url = (f"https://{c.host}/riskmodeler/v2/analyses/{rds_id}/elt?limit={RDS_API_LIMIT}"
           f"&exposureId={exp_id}&exposureType={EXPOSURE_TYPE}&perspective=GR&{ids_q}")
    r2 = http.get(url, c.riskmodeler_key)
    dbg.append([len(dbg) + 1, analysis_id, name, layer, "GR", r2.status, url, r2.text[:RESP_SNIPPET_LEN], exp_id])
    payload = _json(r2.text) if r2.status == 200 else None
    if isinstance(payload, dict) and isinstance(payload.get("items"), list):
        payload = payload["items"]
    sums = {}
    if isinstance(payload, list):
        for v in payload:
            if isinstance(v, dict):
                eid = gj(v, "eventid")
                val = to_num(gv(v, "perspvalue")) or 0.0
                if eid:
                    sums[eid] = sums.get(eid, 0.0) + val
    out = {}
    for eid in EVENT_MAP:
        loss = sums.get(eid, 0.0)
        if loss > 0:
            out[eid] = float(round(loss))
    return layer, out


# --------------------------------------------------------------------------
# Locations (EDM) + Top Locations
# --------------------------------------------------------------------------
def fetch_all_locations(http: Http, c: Creds, exposure_id: str, log: Log = _noop) -> list:
    out, offset = [], 0
    while True:
        r = http.get(f"{riskdata_base(c)}/exposures/{exposure_id}/locations?limit={LOC_PAGE_LIMIT}&offset={offset}",
                     c.riskdata_key)
        if r.status != 200:
            log(f"locations fetch failed at offset {offset}: HTTP {r.status} {r.text[:200]}")
            break
        items = _json(r.text)
        if not isinstance(items, list) or not items:
            break
        out.extend(items)
        if len(items) < LOC_PAGE_LIMIT:
            break
        offset += LOC_PAGE_LIMIT
        if offset > 200000:
            break
    return out


def location_tiv_from_detail(http: Http, c: Creds, exposure_id: str, loc_id: str) -> float:
    if not loc_id:
        return 0.0
    r = http.get(f"{riskdata_base(c)}/exposures/{exposure_id}/locations/{loc_id}", c.riskdata_key)
    if r.status != 200:
        return 0.0
    d = _json(r.text)
    if not isinstance(d, dict):
        return 0.0
    bldg = to_num(d.get("maxCvgBldgValuation")) or 0.0
    cont = bi = 0.0
    for cov in d.get("locationCoverages") or []:
        lt = gj(cov, "lossType").lower()
        if lt == "contents":
            cont = to_num(gv(cov, "value")) or 0.0
        elif lt in ("bi", "business interruption"):
            bi = to_num(gv(cov, "value")) or 0.0
    return bldg + cont + bi


def build_location_detail_map(all_locs: list) -> dict:
    res = {}
    for lw in all_locs:
        if not isinstance(lw, dict):
            continue
        loc = gobj(lw, "location")
        if not loc:
            continue
        prop, addr = gobj(loc, "property"), gobj(loc, "address")
        lid = gj(prop, "locationId")
        if not lid or lid in res:
            continue
        tiv = gv(lw, "tiv")
        if to_num(tiv) is None:
            tiv = gv(loc, "tiv")
        tiv = to_num(tiv) or 0.0
        res[lid] = (gj(prop, "locationName"), gj(prop, "locationNumber"), gj(addr, "streetAddress"),
                    gj(addr, "cityName"), gj(addr, "postalCode"), gj(gobj(addr, "country"), "name"),
                    strip_prefix(gj(gobj(prop, "occupancyType"), "name")),
                    strip_prefix(gj(gobj(prop, "buildingClass"), "name")),
                    gv(prop, "yearBuilt"), gv(prop, "stories"), tiv)
    return res


TOPLOC_HEADERS = ["Layer", "Analysis ID", "Rank", "Location ID", "Location Name", "Location Number",
                  "Street Address", "City", "Postal Code", "Country", "Occupancy", "Building Class",
                  "Year Built", "Stories", "Currency", "TIV", "AAL", "Std Dev", "CV"]


def pull_top_locations(http: Http, c: Creds, analysis_id: str, account: str, edm_exposure_id: str,
                       dbg: list, all_locs: list | None = None, log: Log = _noop):
    """-> (layer, rows[19 cols]). A 'no data' placeholder row mirrors the VBA."""
    meta = fetch_meta(http, c, analysis_id)
    if not meta:
        dbg.append([len(dbg) + 1, analysis_id, "", "", "META", 0, f"{riskdata_base(c)}/analyses/{analysis_id}", "", ""])
        return extract_layer(account), []
    name = gj(meta, "analysisName")
    exp_id = gj(meta, "exposureResourceId")
    cur = gj(gobj(meta, "currency"), "currencyCode")
    layer = extract_layer(name) if "PORTFOLIO:" in name.upper() else extract_layer(account)
    dbg.append([len(dbg) + 1, analysis_id, name, layer, "META", 200, f"{riskdata_base(c)}/analyses/{analysis_id}", "", exp_id])
    loc_exp = edm_exposure_id or exp_id
    if not loc_exp:
        return layer, [[layer, analysis_id, None, None, "(no exposure ID resolved - see 'Top Locations Debug')"] + [None] * 14]
    url = (f"{riskdata_base(c)}/analyses/{analysis_id}/location-aal?perspectiveCode=GR"
           f"&sort=aal%20DESC&limit={TOPLOC_LIMIT}&offset=0")
    r = http.get(url, c.riskdata_key)
    dbg.append([len(dbg) + 1, analysis_id, name, layer, "AAL", r.status, url, r.text[:RESP_SNIPPET_LEN], exp_id])
    aal = _json(r.text) if r.status == 200 else None
    if not isinstance(aal, list):
        return layer, [[layer, analysis_id, None, None,
                        "(no Location AAL data returned - see 'Top Locations Debug')"] + [None] * 14]
    if all_locs is None:
        all_locs = fetch_all_locations(http, c, loc_exp, log)
    dmap = build_location_detail_map(all_locs)
    rows = []
    for i, item in enumerate(aal[:TOPLOC_LIMIT], start=1):
        lid = gj(item, "locationId")
        row = [None] * 19
        row[0], row[1], row[2], row[3] = layer, analysis_id, i, lid
        row[4], row[5] = gj(item, "locationName"), gj(item, "locationNumber")
        row[14] = cur
        row[16], row[17], row[18] = gv(item, "aal"), gv(item, "stdDev"), gv(item, "cv")
        det = dmap.get(lid)
        if det:
            if det[0]:
                row[4] = det[0]
            if det[1]:
                row[5] = det[1]
            row[6:14] = list(det[2:10])
            tiv = det[10]
            if tiv == 0:
                tiv = location_tiv_from_detail(http, c, loc_exp, lid)
            row[15] = tiv
        rows.append(row)
    return layer, rows


# --------------------------------------------------------------------------
# Locations + Hazard   (modLocationsHazard)
# --------------------------------------------------------------------------
def safe_get(obj, key: str, child: str | None = None):
    """LH_SafeGet, bug-for-bug: '' -> 0, missing -> None (blank), missing parent -> 0."""
    if not isinstance(obj, dict):
        return 0

    def leaf(d, k):
        if k not in d:
            return None
        v = d[k]
        if v is None:
            return None
        if isinstance(v, str):
            return 0 if v == "" else v
        return v

    if child is None:
        return leaf(obj, key)
    tmp = obj.get(key)
    if not isinstance(tmp, dict):
        return 0
    return leaf(tmp, child)


def _is_blank(v) -> bool:
    if v is None:
        return True
    n = to_num(v)
    if n is not None:
        return n == 0
    return len(str(v).strip()) == 0


def proper_case(txt: str) -> str:
    t = txt.strip()
    if not t:
        return ""
    return " ".join(w[:1].upper() + w[1:] for w in t.lower().split(" ") if w != "")


def get_cresta(addr: dict):
    for k, ch in (("zone1", None), ("zone1Code", None), ("zone", "name"), ("zone", None),
                  ("area", "name"), ("zone1", "name"), ("zone1Name", None), ("cresta", None)):
        v = safe_get(addr, k, ch)
        if not _is_blank(v):
            return v
    return safe_get(addr, "cresta")


def get_admin1(addr: dict):
    for k, ch in (("admin1Name", None), ("admin1", "name"), ("stateName", None), ("state", None)):
        v = safe_get(addr, k, ch)
        if not _is_blank(v):
            return v
    return safe_get(addr, "state")


def resolve_eqsl_flag(detail) -> str:
    obj = None
    if isinstance(detail, dict):
        eq = detail.get("locationEqDetail")
        if isinstance(eq, dict) and isinstance(eq.get("eqslInsurance"), dict):
            obj = eq["eqslInsurance"]
        if obj is None:
            def find(n):
                if isinstance(n, dict):
                    if isinstance(n.get("eqslInsurance"), dict):
                        return n["eqslInsurance"]
                    for v in n.values():
                        r = find(v)
                        if r is not None:
                            return r
                elif isinstance(n, list):
                    for v in n:
                        r = find(v)
                        if r is not None:
                            return r
                return None
            obj = find(detail)
    if not isinstance(obj, dict):
        return ""
    combined = f"{gj(obj, 'code').strip().upper()}|{gj(obj, 'name').strip().upper()}"
    if "YES" in combined:
        return "1"
    if "NO" in combined:
        return "0"
    return ""


def year_band(y) -> str:
    n = to_num(y)
    if n is None or n == 9999:
        return "Unknown"
    if n >= 2020:
        return "2020-2030"
    if n >= 2010:
        return "2010-2020"
    if n >= 2000:
        return "2000-2010"
    if n >= 1990:
        return "1990-2000"
    return "Pre-1990"


def stories_band(s):
    n = to_num(s)
    if n is None:
        return "Unknown"
    if n >= 50:
        return "50+"
    if n >= 21:
        return "21-50"
    if n >= 11:
        return "11-20"
    if n >= 7:
        return "7-10"
    return int(n) if float(n).is_integer() else n


def _cstr(v) -> str:
    return _s(v) if not isinstance(v, str) else v


def _norm_locnum(v) -> str:
    n = to_num(v)
    return str(int(round(n))) if n is not None else str(v).strip()


def build_location_row(lw: dict, detail, account: str, loc_fallback: dict) -> list:
    """One 37-column Locations row."""
    loc = gobj(lw, "location")
    prop, addr = gobj(loc, "property"), gobj(loc, "address")
    o = [None] * 37
    o[0] = safe_get(prop, "locationNumber")
    o[1] = safe_get(prop, "locationName")
    o[2] = account
    o[3] = safe_get(prop, "accountId")
    tiv = safe_get(lw, "tiv")
    if tiv is None or tiv == "" or tiv == 0:
        t2 = safe_get(loc, "tiv")
        tiv = t2 if t2 is not None else tiv
    o[4] = to_num(tiv) or 0.0
    bldg = cont = bi = 0.0
    eqsl = ""
    if isinstance(detail, dict):
        bldg = to_num(detail.get("maxCvgBldgValuation")) or 0.0
        for cov in detail.get("locationCoverages") or []:
            lt = gj(cov, "lossType").lower()
            if lt == "contents":
                cont = to_num(gv(cov, "value")) or cont
            elif lt in ("bi", "business interruption"):
                bi = to_num(gv(cov, "value")) or bi
        eqsl = resolve_eqsl_flag(detail)
    o[5], o[6], o[7], o[8] = bldg, cont, bi, eqsl
    o[9] = strip_prefix(_cstr(safe_get(prop, "buildingClass", "name")))
    o[10] = safe_get(prop, "buildingClassScheme", "name")
    o[11] = safe_get(prop, "buildingClass", "code")
    o[12] = strip_prefix(_cstr(safe_get(prop, "occupancyType", "name")))
    o[13] = safe_get(prop, "occupancyTypeScheme", "name")
    o[14] = safe_get(prop, "occupancyType", "id")
    o[15] = safe_get(prop, "stories")
    o[16] = safe_get(prop, "yearBuilt")
    o[17] = safe_get(prop, "userText1")
    o[18] = safe_get(prop, "userText2")
    o[19] = safe_get(prop, "userId1")
    o[20] = safe_get(prop, "userId2")
    o[21] = safe_get(addr, "country", "name")
    o[22] = get_cresta(addr)
    o[23] = get_admin1(addr)
    if _is_blank(o[23]):
        code = loc_fallback.get(f"{account.strip().upper()}|{_norm_locnum(o[0])}", "")
        if code:
            o[23] = STATE_CODE_TO_NAME.get(code, code)
            if _is_blank(o[21]):
                o[21] = "United States"
    o[24] = safe_get(addr, "admin2Name")
    o[25] = safe_get(addr, "admin3Name")
    o[26] = safe_get(addr, "cityName")
    o[27] = safe_get(addr, "admin4Name")
    o[28] = _cstr(safe_get(addr, "postalCode"))
    o[29] = safe_get(addr, "streetAddress")
    o[30] = safe_get(addr, "latitude")
    o[31] = safe_get(addr, "longitude")
    o[32] = safe_get(addr, "geoResolutionCode", "name")
    perils = prop.get("perils")
    o[33] = ", ".join(str(p) for p in perils) if isinstance(perils, list) else ""
    o[34] = year_band(o[16])
    o[35] = stories_band(o[15])
    o[36] = f"{_cstr(o[30])},{_cstr(o[31])}"
    return o


def _num_json(v) -> float:
    n = to_num(v)
    return n if n is not None else 0.0


def _code(scheme, code) -> str:
    sch = str(scheme or "").strip().upper()
    cd = str(code or "").strip()
    if sch in ("", "0"):
        sch = "ATC"
    if cd == "" or not _is_numeric_str(cd):
        cd = "0"
    else:
        cd = str(int(float(cd))) if float(cd).is_integer() else cd
    return sch + cd


def _result_val(j, key):
    if not isinstance(j, dict):
        return "Error"
    src = j
    if key not in j and "results" in j:
        res = j["results"]
        if isinstance(res, list):
            if res and isinstance(res[0], dict):
                src = res[0]
        elif isinstance(res, dict):
            src = res
    if key in src:
        return "N/A" if src[key] is None else src[key]
    if "code" in j or "message" in j:
        return "Error"
    return "N/A"


def _flood_val(j, key):
    if isinstance(j, dict) and key in j and j[key] is not None and str(j[key]) != "":
        return j[key]
    return "N/A"


def _fema_zone(j) -> str:
    if not isinstance(j, dict):
        return "Error"
    src = j
    if "floodZone" not in j and "results" in j:
        res = j["results"]
        if isinstance(res, list):
            if res and isinstance(res[0], dict):
                src = res[0]
        elif isinstance(res, dict):
            src = res
    if "floodZone" in src:
        z = src["floodZone"]
        return "Unmapped" if z is None or str(z).strip() == "" else str(z).strip()
    return "Error"


def hazard_lookups(http: Http, c: Creds, row: list, memo: dict | None = None) -> dict:
    """LH_AddHazardsForRowRange for ONE row (37-col list). -> {hazard header: value}.
    memo: answers already received in this pull. Buildings at the same point are asked about once."""
    out = {h: None for h in HAZARD_HEADERS}
    # Every location in this app is US. A blank country (RMS did not fill it, e.g. its geocode was skipped because
    # coordinates were sent) still gets its hazard looked up; only a location RMS says is outside the US is skipped.
    country = _cstr(row[21]).strip()
    if country and country.upper() not in ("US", "USA", "UNITED STATES", "UNITED STATES OF AMERICA"):
        return out
    lat, lon = row[30], row[31]
    if lat is None or lon is None or str(lat).strip() == "" or str(lon).strip() == "":
        for h in HAZARD_HEADERS:
            out[h] = "No coordinates"
        return out
    a1raw = _cstr(row[23]).strip()
    code = STATE_NAME_TO_CODE.get(proper_case(a1raw), "")
    if not code and len(a1raw) == 2 and a1raw.upper() in STATE_CODE_TO_NAME:
        code = a1raw.upper()
    base = f"https://{c.host}/li"
    key = c.hazard_key
    addr = {"countryScheme": "ISO2A", "countryCode": "US", "latitude": lat, "longitude": lon,
            "countryRmsCode": "US", "rmsGeoModelResolutionCode": 1}
    if code:
        addr["admin1Code"] = code

    def post(path, body):
        q = json.dumps(body)
        if memo is not None and (path, q) in memo:
            return memo[(path, q)]
        r = http.post(f"{base}/{path}/latest", key, q)
        ans = _json(r.text)
        if memo is not None and r.status == 200:
            memo[(path, q)] = ans
        return ans

    j = post("na_eq_hazard", {"location": {"address": addr}})
    if isinstance(j, dict):
        out["soilDescription"] = j.get("soilDescription", "N/A")
        out["liquefactionDescription"] = j.get("liquefactionDescription", "N/A")
        out["landslideDescription"] = j.get("landslideDescription", "N/A")
    else:
        out["soilDescription"] = out["liquefactionDescription"] = out["landslideDescription"] = "Error"
    j = post("us_mmi", {"location": {"address": addr}})
    if isinstance(j, dict):
        if "mmi100yr" in j:
            mv = j["mmi100yr"]
            out["mmi100yr"] = mv
            n = to_num(mv)
            out["MMI_Description"] = MMI_DESC.get(int(round(n)), "Unknown") if n is not None else "Unknown"
        else:
            out["mmi100yr"] = out["MMI_Description"] = "N/A"
    else:
        out["mmi100yr"] = out["MMI_Description"] = "Error"
    j = post("us_fl_depth", {"location": {"address": addr, "characteristics": {}, "coverageValues": {}},
                             "layerOptions": {"lookup": "floodDepth"}})
    if isinstance(j, dict) and ("status" in j or "depthInlandUndef100yr" in j):
        out["floodDepthUndef100yr"] = _flood_val(j, "depthInlandUndef100yr")
        out["floodDepthDef100yr"] = _flood_val(j, "depthInlandDef100yr")
        out["floodDepthUndef500yr"] = _flood_val(j, "depthInlandUndef500yr")
        out["floodDepthDef500yr"] = _flood_val(j, "depthInlandDef500yr")
    else:
        for h in ("floodDepthUndef100yr", "floodDepthDef100yr", "floodDepthUndef500yr", "floodDepthDef500yr"):
            out[h] = "Error"
    j = post("us_fema_firm", {"location": {"address": addr, "characteristics": {}, "coverageValues": {}}})
    out["floodZone"] = _fema_zone(j)
    chars = {"construction": _code(row[10], row[11]), "occupancy": _code(row[13], row[14]),
             "yearBuilt": _num_json(row[16]), "numOfStories": _num_json(row[15])}
    cov = {"buildingValue": _num_json(row[5]), "contentsValue": _num_json(row[6]),
           "businessInterruptionValue": _num_json(row[7])}
    j = post("us_fl_risk_score", {"location": {"address": addr, "characteristics": chars, "coverageValues": cov}})
    out["floodScoreOverall"] = _result_val(j, "scoreOverall")
    out["floodScore100yr"] = _result_val(j, "score100yr")
    out["floodScore250yr"] = _result_val(j, "score250yr")
    out["floodScore500yr"] = _result_val(j, "score500yr")
    gb = {"countryScheme": "ISO2A", "countryCode": "US", **({"admin1Code": code} if code else {}),
          "cityName": _cstr(row[26]).replace('"', "'"), "postalCode": _cstr(row[28]).replace('"', "'"),
          "streetAddress": _cstr(row[29]).replace('"', "'")}
    j = post("geocode", gb)
    if isinstance(j, dict):
        z = safe_get(j, "zone1Code")
        out["SubCresta"] = "N/A" if _is_blank(z) else _cstr(z)
    else:
        out["SubCresta"] = "Error"
    return out


def pull_locations_and_hazards(http: Http, c: Creds, exposure_id: str, account: str,
                               loc_fallback: dict | None = None, do_hazard: bool = True,
                               all_locs: list | None = None, log: Log = _noop, workers: int = PULL_WORKERS,
                               count: dict | None = None):
    """-> (rows [dict header->value], map_rows). Only the highest accountId is kept (VBA maxAcct)."""
    loc_fallback = loc_fallback or {}
    if all_locs is None:
        all_locs = fetch_all_locations(http, c, exposure_id, log)
    if not all_locs:
        return [], []
    max_acct = -1.0
    for lw in all_locs:
        n = to_num(safe_get(gobj(gobj(lw, "location"), "property"), "accountId"))
        if n is not None and n > max_acct:
            max_acct = n
    keep = [lw for lw in all_locs
            if to_num(safe_get(gobj(gobj(lw, "location"), "property"), "accountId")) == max_acct]
    log(f"{len(all_locs)} location(s) in EDM; {len(keep)} match highest accountId={max_acct:g}")

    def detail_for(lw):
        lid = _s(safe_get(gobj(gobj(lw, "location"), "property"), "locationId"))
        r = http.get(f"{riskdata_base(c)}/exposures/{exposure_id}/locations/{lid}", c.riskdata_key)
        return _json(r.text) if r.status == 200 else None

    memo: dict = {}

    count = {} if count is None else count
    count.update(done=0, total=len(keep))
    lock = threading.Lock()

    def one(lw):                                   # a location's values, then its hazards; locations side by side
        r37 = build_location_row(lw, detail_for(lw), account, loc_fallback)
        haz_ = hazard_lookups(http, c, r37, memo) if do_hazard else dict.fromkeys(HAZARD_HEADERS)
        with lock:
            count["done"] += 1
        return r37, haz_

    with ThreadPoolExecutor(max_workers=workers) as pool:
        done = list(pool.map(one, keep))
    rows37, haz = [d[0] for d in done], [d[1] for d in done]
    rows = []
    for r37, h in zip(rows37, haz):
        d = dict(zip(LOC_HEADERS, r37))
        d.update(h)
        rows.append(d)
    stats, seen = {}, {}
    for d in rows:
        mk = f"{_cstr(d['Latitude'])},{_cstr(d['Longitude'])}"
        if len(mk.strip()) > 1:
            if mk not in stats:
                stats[mk] = [d["Latitude"], d["Longitude"], mk, 0, 0.0]
                seen[mk] = set()
            lk = _cstr(d["LocID"])
            if lk and lk not in seen[mk]:
                seen[mk].add(lk)
                stats[mk][4] += d["Location TIV"] or 0.0
    return rows, list(stats.values())


# --------------------------------------------------------------------------
# Grouping API (Marginal Impact)   - MI_CreateGroupingJob / poll / extract
# --------------------------------------------------------------------------
def grouping_url(c: Creds) -> str:
    return f"https://{c.host}/platform/grouping/v1/jobs"


def _grouping_headers(c: Creds) -> dict:
    return {"x-rms-resource-group-id": c.grouping_resource_group_id}


def normalize_job_url(c: Creds, loc: str) -> str:
    loc = (loc or "").strip()
    if not loc:
        return ""
    if loc.lower().startswith("http"):
        return loc
    if loc.startswith("/"):
        return f"https://{c.host}{loc}"
    return f"https://{c.host}/{loc}"


def group_base_name(layer: str, portfolio_aid: str, quote_aid: str) -> str:
    """'MarginalImpact_<layer>_<in-force id>_<quote id>'. The two IDs are what make the name unique, so a long layer
    name is shortened - never the IDs (otherwise two different quotes could end up sharing one group)."""
    tail = f"_{portfolio_aid}_{quote_aid}"
    head = ("MarginalImpact_" + str(layer or "").replace('"', "").strip())[: max(16, GROUP_NAME_MAXLEN - len(tail))]
    return limit64(head + tail)


def _grouping_body(portfolio_aid, quote_aid, name, descr, cur_code, cur_vintage, cur_asof) -> str:
    body = {
        "resourceType": "analyses",
        "resourceUris": [f"/platform/riskdata/v1/analyses/{portfolio_aid}",
                         f"/platform/riskdata/v1/analyses/{quote_aid}"],
        "settings": {
            "analysisName": name, "description": descr,
            "simulateToPLT": True, "propagateDetailedLosses": False, "numOfSimulations": 50000,
            "currency": {"code": cur_code, "scheme": "RMS", "vintage": cur_vintage, "asOfDate": cur_asof},
            "regionPerilSimulationSet": REGION_PERIL_SIM_SET,
        },
    }
    return json.dumps(body, separators=(",", ":"))


def discover_resource_groups(http: Http, c: Creds) -> list:
    """Resource groups the GROUPING key itself is entitled to (best effort - [] if RMS will not say)."""
    auth = c.grouping_auth or clean_key(c.grouping_key)
    if not auth:
        return []
    try:
        r = http.get(f"https://{c.host}/platform/tenantdata/v1/entitlements/RI-RISKMODELER/resourcegroups", auth)
    except Exception:                                              # noqa: BLE001
        return []
    if r.status != 200:
        return []
    p = _json(r.text)
    items = p if isinstance(p, list) else next((p[k] for k in ("resourceGroups", "items", "data")
                                               if isinstance(p, dict) and isinstance(p.get(k), list)), [])
    out = []
    for it in items:
        if isinstance(it, dict):
            g = str(it.get("resourceGroupId") or it.get("id") or "")
            if g and g not in out:
                out.append(g)
    return out


def grouping_hint(status: int, rg: str = "") -> str:
    if status == 401:
        return ("RMS did not recognise the Grouping API key (HTTP 401). Check that the GROUPING_API_KEY variable holds the "
                "grouping key - the same one the VBA uses - and not the Risk Data key. The key as sent is described above.")
    if status == 403:
        return ("RMS recognised the key but would not let it use resource group %s (HTTP 403). Either this is not the "
                "grouping key, or the resource-group ID is wrong: set GROUPING_RESOURCE_GROUP_ID to the one used with "
                "this key in the VBA (MI_GROUPING_RESOURCE_GROUP_ID)." % (rg or "(none)"))
    if status == 0:
        return "The request never reached RMS (network / timeout) - see the message above."
    if 400 <= status < 500:
        return ("RMS rejected the request (HTTP %d) - the reply above says why. A frequent cause is that one of the two "
                "analyses cannot be grouped (e.g. it is itself still running, or is a different currency/vintage)." % status)
    return "RMS returned a server error - try again in a minute."


def create_grouping_job(http: Http, c: Creds, portfolio_aid: str, quote_aid: str, layer: str,
                        cur_code: str, cur_vintage: str, cur_asof: str):
    """POST platform/grouping/v1/jobs exactly like the VBA. -> (ok, job_url, diagnostics, group_name).
    Handles the two usual causes of a rejected request automatically:
      * the key needs / must not have a 'Bearer ' prefix (both forms are tried on 401/403, and the one that
        works is remembered for polling);
      * the analysisName is already taken by an earlier run (retried once with a unique suffix)."""
    base_name = group_base_name(layer, portfolio_aid, quote_aid)
    descr = f"Marginal impact of Quote {quote_aid} on Portfolio {portfolio_aid} (layer {layer})"
    raw_key = clean_key(c.grouping_key)
    auths = [c.grouping_auth] if c.grouping_auth else ([raw_key, "Bearer " + raw_key] if raw_key else [])
    attempts, name, bj, r = [], base_name, "", None
    for round_no in (1, 2):
        bj = _grouping_body(portfolio_aid, quote_aid, name, descr, cur_code, cur_vintage, cur_asof)
        r = None
        r403 = None
        for auth in auths:
            r = http.post(grouping_url(c), auth, bj, headers=_grouping_headers(c))
            if r.status == 403:
                r403 = r                      # 403 = key recognised but not allowed: a later 401 must not hide it
            tag = "key as entered" if auth == raw_key else "key with 'Bearer ' prefix"
            attempts.append(f"attempt {len(attempts) + 1} [{tag}, analysisName={name}]: HTTP {r.status} {r.text[:400]!r}")
            if r.status not in (401, 403):
                c.grouping_auth = auth
                break
        if r403 is not None and r is not None and r.status == 401:
            r = r403
        if r is None or 200 <= r.status < 300 or r.status in (0, 401, 403) or round_no == 2:
            break
        name = limit64(f"{base_name}_{datetime.now():%H%M%S}")      # likely a duplicate name from a previous run
    if r is not None and r.status in (401, 403) and auths:          # key not accepted for this resource group: try the ones it CAN use
        try:
            alts = [g for g in discover_resource_groups(http, c) if g != c.grouping_resource_group_id][:3]
        except Exception:                                          # noqa: BLE001
            alts = []
        for g in alts:
            hit = None
            for auth in auths:
                r2 = http.post(grouping_url(c), auth, bj, headers={"x-rms-resource-group-id": g})
                attempts.append(f"attempt {len(attempts) + 1} [resource group {g}, offered by RMS for this key]: HTTP {r2.status} {r2.text[:300]!r}")
                if r2.status not in (401, 403):
                    hit = (g, auth, r2)
                    break
            if hit:
                c.grouping_resource_group_id, c.grouping_auth, r = hit
                break
    status = r.status if r is not None else 0
    loc = (r.headers.get("Location") or r.headers.get("location") or "") if r is not None else ""
    diag = "\n".join(attempts) if attempts else "No Grouping API key was supplied."
    diag += (f"\nGrouping key sent: {key_fingerprint(raw_key)}"
             f"\nLocation header: {loc!r}\nResource-group ID sent: {c.grouping_resource_group_id}"
             f"\nRequest body (first 300 chars): {bj[:300]}")
    if not (200 <= status < 300):
        return False, "", diag + "\n\n" + grouping_hint(status, c.grouping_resource_group_id), name
    url = normalize_job_url(c, loc)
    if not url:
        return False, "", diag + "\n\nRMS accepted the job but sent no Location header to poll.", name
    return True, url, diag, name


def poll_grouping_job(http: Http, c: Creds, job_url: str):
    """One poll -> (status_word, raw_text)."""
    r = http.get(job_url, c.grouping_auth or clean_key(c.grouping_key), headers=_grouping_headers(c))
    st = "UNKNOWN"
    if r.status == 200:
        p = _json(r.text)
        if isinstance(p, dict) and "status" in p:
            st = str(p["status"]).upper()
    return st, r.text


def job_progress(resp_text: str):
    """The percentage a job reply reports, if it has one (0-100), else None. Platform jobs usually carry 'progress'."""
    p = _json(resp_text)
    if not isinstance(p, dict):
        return None
    for src in (p, gobj(p, "details")):
        if not isinstance(src, dict):
            continue
        for k in ("progress", "percentComplete", "percentageComplete", "percentage"):
            n = to_num(src.get(k))
            if n is not None:
                return max(0.0, min(100.0, float(n)))
    return None


def extract_grouped_analysis_id(resp_text: str, exclude1: str, exclude2: str) -> str:
    """MI_ExtractGroupedAnalysisId (last non-input numeric trailing segment wins)."""
    best = ""
    p = _json(resp_text)
    res = gobj(p, "details").get("resources") if isinstance(p, dict) else None
    if isinstance(res, list):
        for it in res:
            uri = gj(it, "uri")
            if uri:
                cand = uri.split("/")[-1].strip()
                if cand.isdigit() and cand not in (exclude1, exclude2):
                    best = cand
    return best


# --------------------------------------------------------------------------
# Connection test  (one harmless call per key, so a bad key is named immediately)
# --------------------------------------------------------------------------
def _key_hint(status: int, what: str) -> str:
    if status in (401, 403):
        return f"RMS rejected this key (HTTP {status}). Re-copy the {what} and paste it again (or fix it in Secrets)."
    if status == 0:
        return "Could not reach RMS - check the Host, your network and the 'Verify SSL' setting."
    if status == 404:
        return "HTTP 404 - check the Host (e.g. api-euw1.rms.com)."
    return f"Unexpected HTTP {status}."


def test_connections(http: Http, c: Creds, inforce_id: str = "", li_key: str | None = None) -> list:
    """-> [{'name','ok','detail','hint'}]; ok is True / False / None (None = reached RMS but cannot fully confirm)."""
    out = []

    def add(name, ok, detail, hint=""):
        out.append({"name": name, "ok": ok, "detail": detail, "hint": hint})

    # 1+2. Risk Data key (also used for Risk Modeler endpoints in steps 4-5)
    if not c.riskdata_key:
        add("RMS Risk Data key", False, "not entered", "Add it on the Settings page, or save it as an environment variable (Posit Connect: Vars tab).")
        add("Risk Modeler access", False, "needs the Risk Data key", "")
    else:
        r = http.get(f"{riskdata_base(c)}/analyses?limit=1", c.riskdata_key)
        add("RMS Risk Data key", r.status == 200, f"HTTP {r.status}",
            "" if r.status == 200 else _key_hint(r.status, "RMS Risk Data API key"))
        r2 = http.get(f"https://{c.host}/platform/tenantdata/v1/entitlements/RI-RISKMODELER/resourcegroups", c.riskdata_key)
        rg = ""
        if r2.status == 200:
            p = _json(r2.text)
            items = p if isinstance(p, list) else next((p[k] for k in ("resourceGroups", "items", "data")
                                                       if isinstance(p, dict) and isinstance(p.get(k), list)), [])
            if items and isinstance(items[0], dict):
                rg = str(items[0].get("resourceGroupId") or items[0].get("id") or "")
        if r2.status == 200 and rg:
            add("Risk Modeler access", True, f"resource group {rg[:8]}...")
        elif r2.status == 200:
            add("Risk Modeler access", None, "HTTP 200 but no resource group returned",
                "Import and analysis calls need a resource group - ask RMS support if step 4 fails.")
        else:
            add("Risk Modeler access", False, f"HTTP {r2.status}", _key_hint(r2.status, "RMS Risk Data API key"))

    # 3. Location Intelligence key (one real geocode call)
    li = clean_key(li_key) if li_key is not None else c.hazard_key
    if not li:
        add("Location Intelligence key", False, "not entered", "Add it on the Settings page, or save it as an environment variable (Posit Connect: Vars tab).")
    else:
        body = json.dumps({"countryScheme": "ISO2A", "countryCode": "US", "streetAddress": "1 Market St",
                           "cityName": "San Francisco", "admin1Code": "CA"})
        r = http.post(f"https://{c.host}/li/geocode/latest", li, body)
        if r.status == 200:
            add("Location Intelligence key", True, "HTTP 200 (1 test geocode)")
        elif r.status in (400, 422):
            add("Location Intelligence key", True, f"key accepted (HTTP {r.status} on the test address)")
        else:
            add("Location Intelligence key", False, f"HTTP {r.status}", _key_hint(r.status, "Location Intelligence API key"))

    # 4. Grouping key + resource group
    raw = clean_key(c.grouping_key)
    if not raw:
        add("Grouping API key", False, "not entered", "Set the GROUPING_API_KEY environment variable (Posit Connect: Vars tab), then reload the page - or paste the key on the Settings page.")
    else:
        verdict = None
        for auth, tag in ((raw, "as entered"), ("Bearer " + raw, "with 'Bearer ' prefix")):
            r = http.get(grouping_url(c) + "?limit=1", auth, headers=_grouping_headers(c))
            if r.status in (401, 403):
                if verdict is None or r.status == 403:          # a 403 (key recognised) must not be hidden by the Bearer retry's 401
                    verdict = (False, f"HTTP {r.status} - key sent: {key_fingerprint(raw)}",
                               grouping_hint(r.status, c.grouping_resource_group_id) + f" RMS said: {r.text[:200]!r}")
                continue
            c.grouping_auth = auth
            if 200 <= r.status < 300:
                verdict = (True, f"HTTP {r.status} ({tag})", "")
            else:
                verdict = (None, f"key not rejected (HTTP {r.status}, {tag})",
                           "RMS accepted the key but this harmless check can't prove a job will be created - "
                           "the real test is the first 'Pull results'.")
            break
        if verdict and verdict[0] is False:
            try:
                ids = discover_resource_groups(http, c)
            except Exception:                                      # noqa: BLE001
                ids = []
            if ids:
                verdict = (verdict[0], verdict[1], verdict[2] + " Resource groups RMS lists for this key: " + ", ".join(ids[:4]) +
                           ". The app tries these automatically when a pull is started.")
        add("Grouping API key", *verdict)

    # 5. In-force portfolio analysis
    if not (inforce_id or "").strip():
        add("In-force portfolio analysis", False, "not entered", "Choose it on the In-force portfolio page (e.g. 65418 or 2667825).")
    elif not c.riskdata_key:
        add("In-force portfolio analysis", False, "needs the Risk Data key", "")
    else:
        try:
            hit = resolve_inforce_analysis(http, c, inforce_id, strict=True)
            nm = f" - {hit['analysisName']}" if hit.get("analysisName") else ""
            add("In-force portfolio analysis", True, f"{inforce_id} -> analysis {hit['analysisId']}{nm}")
        except Exception as exc:                                    # noqa: BLE001
            add("In-force portfolio analysis", False, "not found", str(exc))
    return out


# --------------------------------------------------------------------------
# Orchestration (non-Streamlit; the UI just calls these)
# --------------------------------------------------------------------------
def _find_grouping_job(http: Http, c: Creds, name: str):
    from anv_rms import find_grouping_job          # imported late: anv_rms itself imports this module
    return find_grouping_job(http, c, name)


def new_bundle() -> dict:
    return {"analyses": [], "meta_rows": [], "rds_dbg": [], "rds_cols": {}, "toploc_blocks": [], "toploc_dbg": [],
            "locations": [], "map_rows": [], "mi": None, "layer_rows": [], "notes": []}


def _finalize_group(http: Http, c: Creds, state: dict, gid: str) -> str:
    """Fetch the grouped analysis' EP/stats and fill the bundle's 'mi' block.
    -> 'ok', or 'unreadable' (RMS has the group but its curves cannot be read yet - the caller waits and retries)."""
    g = state["group"]
    g["group_id"] = gid
    gdata = fetch_analysis_data(http, c, gid)
    if gdata is None or not gdata["epDict"]:
        g["read_error"] = (f"Grouped analysis {gid} exists but its results could not be read yet "
                           f"({'meta fetch failed' if gdata is None else 'no EP curves returned'}).")
        return "unreadable"
    gdata["layer"] = state["layer"]
    state["bundle"]["mi"] = {"layer": state["layer"], "quote": state["quote_data"],
                             "portfolio": state["portfolio_data"], "grouped": gdata,
                             "quote_id": state["quote_id"], "portfolio_id": g["portfolio_id"], "group_id": gid}
    row = [None] * 16
    row[0], row[1], row[2], row[3] = gid, gdata["analysisName"], state["layer"], gdata["peril"]
    row[4], row[5], row[6] = gdata["region"], gdata["engineVersion"], gdata["lossAmplification"]
    row[7], row[8], row[9] = gdata["currencyCode"], gdata["currencyName"], gdata["currencyVintage"]
    row[13] = gdata["portfolioName"]
    row[15] = f"https://api-euw1.rms.com/platform/riskdata/v1/analyses/{gid}"
    state["bundle"]["meta_rows"].append(row)
    state["stage"] = "done"
    g.pop("read_error", None)
    return "ok"


def _inforce_part(http: Http, c: Creds, ctx: dict, qid: str, log: Log) -> tuple:
    """The in-force portfolio analysis. -> (analysisId, its data, what went wrong)."""
    try:
        pid = resolve_inforce_analysis(http, c, ctx.get("inforce_id") or ctx.get("inforce_long_id")
                                       or ctx.get("inforce_app_id") or "", log)["analysisId"]
        if pid == qid:
            raise RuntimeError("The in-force portfolio and the quote are the SAME analysis - check the in-force "
                               "portfolio choice on the In-force portfolio page.")
        pdata = fetch_analysis_data(http, c, pid)
        if pdata is None:
            raise RuntimeError(f"Could not fetch EP/stats for the in-force portfolio analysis {pid}.")
        return pid, pdata, ""
    except RuntimeError as exc:
        return "", None, str(exc)


def pull_quote_stage(http: Http, c: Creds, ctx: dict, log: Log = _noop) -> dict:
    """Everything that does NOT depend on the grouping job. Returns the state for the grouping stage."""
    bundle = new_bundle()
    q = resolve_quote_analysis(http, c, ctx["edm_name"], ctx["portfolio_name"],
                               ctx.get("workflow_text", ""), ctx.get("manual_quote_id", ""), log)
    qid = q["analysisId"]
    log(f"Quote (EQ) analysisId = {qid}")
    # Everything that does not wait for something else is asked for at the same time. `log` writes to the page, so a
    # part running on another thread keeps its messages (`said`) and they are written out here, in the usual order.
    want_locs, want_top = bool(ctx.get("run_locations")), bool(ctx.get("run_toploc"))
    said: dict = {"locs": [], "top": [], "rows": [], "inforce": []}
    count: dict = {}
    parts: dict = {}
    show = ctx.get("report") or (lambda _parts: None)

    def got(f):
        """The result of one part. Meanwhile this thread, the only one that may touch the page, says how far every part is."""
        while True:
            fin = f.done()
            show({k: ("done" if x.done() else "act", *((count.get("done", 0), count.get("total", 0)) if k == "locs" else ())) for k, x in parts.items()})
            if fin:
                return f.result()
            wait([f], timeout=0.4)
    pool = ThreadPoolExecutor(max_workers=6)
    try:
        f_q = pool.submit(fetch_analysis_data, http, c, qid)
        f_locs = pool.submit(fetch_all_locations, http, c, ctx["exposure_id"], said["locs"].append) if want_locs or want_top else None
        f_top = pool.submit(lambda: pull_top_locations(http, c, qid, ctx["account_key"], ctx["exposure_id"], bundle["toploc_dbg"],
                                                       f_locs.result(), said["top"].append)) if want_top else None
        f_rows = pool.submit(lambda: pull_locations_and_hazards(
            http, c, ctx["exposure_id"], ctx["account_key"], ctx.get("loc_fallback"), ctx.get("run_hazard", True),
            f_locs.result(), said["rows"].append, count=count)) if want_locs else None
        f_in = pool.submit(_inforce_part, http, c, ctx, qid, said["inforce"].append) if ctx.get("run_mi") else None

        def rds_part():
            d = f_q.result()
            return pull_rds(http, c, qid, q.get("appAnalysisId") or (d or {}).get("appAnalysisId") or "", ctx["account_key"], bundle["rds_dbg"]) if d else None
        f_rds = pool.submit(rds_part)
        parts.update({k: f for k, f in (("quote", f_q), ("rds", f_rds), ("locs", f_rows), ("top", f_top), ("inforce", f_in)) if f is not None})

        qdata = got(f_q)
        if qdata is None:
            raise RuntimeError(f"Could not fetch analysis meta for analysisId {qid}.")
        layer = extract_layer(qdata["analysisName"]) if "PORTFOLIO:" in qdata["analysisName"].upper() \
            else ctx["account_key"]
        qdata["layer"] = layer
        bundle["analyses"].append({"data": {k: qdata[k] for k in qdata if k not in ("epDict", "statsDict")} | {
            "epDict": {k: v for k, v in qdata["epDict"].items() if k.startswith(("GU_", "GR_"))},
            "statsDict": {k: v for k, v in qdata["statsDict"].items() if k in ("GU", "GR")}},
            "layer": layer, "grouping_id": None})
        bundle["meta_rows"].append(meta_row(qdata))
        log(f"EP + stats pulled for layer {layer}")

        layer_rds, rds = got(f_rds)
        bundle["rds_cols"][f"{layer_rds}_GR"] = rds
        log(f"RDS: {len(rds)} event(s) with GR loss > 0")

        if f_locs is not None:
            n_loc = len(got(f_locs))
            for m in said["locs"]:
                log(m)
            if want_locs:
                log(f"Looking up {n_loc} location(s)" + (" and their hazards..." if ctx.get("run_hazard", True) else "..."))
        if f_top is not None:
            lyr, rows = got(f_top)
            bundle["toploc_blocks"].append((lyr, rows))
            for m in said["top"]:
                log(m)
            log(f"Top Locations: {len(rows)} row(s)")
        if f_rows is not None:
            rows, mp = got(f_rows)
            bundle["locations"], bundle["map_rows"] = rows, mp
            for m in said["rows"]:
                log(m)
            log(f"Locations: {len(rows)} row(s) (hazard lookups {'on' if ctx.get('run_hazard', True) else 'off'})")
        inforce_got = got(f_in) if f_in is not None else None
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    state = {"stage": "done", "bundle": bundle, "layer": layer, "quote_id": qid, "quote_data": qdata,
             "log": [], "group": None, "portfolio_data": None}

    if ctx.get("run_mi"):
        for m in said["inforce"]:
            log(m)
        try:
            pid, pdata, problem = inforce_got
            if problem:
                raise RuntimeError(problem)
        except RuntimeError as exc:
            # the quote, locations and hazard results are already in `state` - keep them and say what went wrong
            state["mi_error"] = str(exc)
            log(f"Marginal impact skipped: {exc}")
            return state
        pdata["layer"] = layer
        log(f"In-force portfolio analysisId = {pid}")
        state["inforce_meta"] = {"analysisId": pid, "name": pdata.get("analysisName", ""),
                                 "created": (pdata.get("createDate") or "")[:10],
                                 "currency": pdata.get("currencyCode", ""), "vintage": pdata.get("currencyVintage", "")}
        warn = []
        if qdata.get("currencyCode") and pdata.get("currencyCode") and qdata["currencyCode"] != pdata["currencyCode"]:
            warn.append(f"The quote is in {qdata['currencyCode']} but the in-force portfolio is in {pdata['currencyCode']}.")
        if qdata.get("currencyVintage") and pdata.get("currencyVintage") and qdata["currencyVintage"] != pdata["currencyVintage"]:
            warn.append(f"Currency vintage differs (quote {qdata['currencyVintage']}, in-force {pdata['currencyVintage']}).")
        if (qdata.get("perilCode") and pdata.get("perilCode") and qdata["perilCode"] != pdata["perilCode"]):
            warn.append(f"The in-force analysis is {pdata.get('peril') or pdata['perilCode']}, the quote is "
                        f"{qdata.get('peril') or qdata['perilCode']} - marginal impact only makes sense for the same peril.")
        state["mi_warnings"] = warn
        for w_ in warn:
            log("Marginal impact warning: " + w_)
        show({"impact": ("act",)})
        base_name = group_base_name(layer, pid, qid)
        state.update(stage="grouping", portfolio_data=pdata)
        state["group"] = {"job_url": "", "group_name": base_name, "polls": 0, "status": "SUBMITTED",
                          "last_resp": "", "portfolio_id": pid, "quote_id": qid, "group_id": ""}

        # Idempotent: the group's name is built from the two input IDs, so an existing one IS this result.
        if not ctx.get("force_regroup"):
            hit = find_analysis_by_name(http, c, base_name)
            if hit:
                log(f"Marginal-impact group already exists (analysisId {hit['analysisId']}) - reusing it "
                    f"(tick 'Re-run grouping' in Options to force a new one)")
                if _finalize_group(http, c, state, hit["analysisId"]) == "ok":
                    state["group"]["status"] = "REUSED"
                    return state
                log("The existing group's results are not readable yet - waiting for them")
                state["stage"] = "grouping"
                state["group"].update(job_url="", group_id=hit["analysisId"], status="READING RESULTS")
                return state

        if not ctx.get("force_regroup"):                    # a job for this pair may already be running in RMS
            from_rms = None
            try:
                from_rms = _find_grouping_job(http, c, base_name)
            except Exception:                                  # noqa: BLE001
                from_rms = None
            if from_rms and from_rms["status"] in ("QUEUED", "RUNNING", "PENDING", "FINISHED", "SUBMITTED"):
                log(f"RMS already has a grouping job for this quote + in-force pair ({from_rms['status']}) - picking it up")
                state["group"].update(job_url=from_rms["url"], resumed=True)
                return state
        resume = ctx.get("resume_group") or {}
        if not ctx.get("force_regroup") and resume.get("job_url") and resume.get("key") == f"{pid}_{qid}":
            log("A grouping job for this quote + in-force pair is already running - resuming it "
                "(tick 'Re-run grouping' in Options to start a new one)")
            state["group"].update(job_url=resume["job_url"], resumed=True)
            return state

        ok, url, diag, gname = create_grouping_job(http, c, pid, qid, layer, pdata["currencyCode"] or "USD",
                                                   pdata["currencyVintage"] or "RL24",
                                                   pdata["currencyAsOf"] or "2024-04-03")
        if not ok:
            raise RuntimeError("Could not create the Analysis Group (grouping job).\n\n" + diag)
        log(f"Grouping job submitted: {url}")
        state["group"].update(job_url=url, group_name=gname)
    return state


GROUP_READ_MAX_TRIES = 18          # x one poll (10 s in the UI) = 3 minutes for RMS to make the group's curves readable


def _read_group(http: Http, c: Creds, state: dict, gid: str, log: Log) -> dict:
    g = state["group"]
    if _finalize_group(http, c, state, gid) == "ok":
        g["status"] = "FINISHED"
        return state
    g["read_tries"] = g.get("read_tries", 0) + 1
    g["status"] = "READING RESULTS"
    log(f"Grouped analysis {gid}: results not readable yet (try {g['read_tries']}/{GROUP_READ_MAX_TRIES})")
    if g["read_tries"] >= GROUP_READ_MAX_TRIES:
        state["stage"] = "failed"
        state["error"] = g.get("read_error") or f"Grouped analysis {gid} could not be read."
    return state


def advance_grouping(http: Http, c: Creds, state: dict, log: Log = _noop) -> dict:
    """One poll. On FINISHED: resolve the group id, fetch the grouped data, fill the bundle's 'mi' block.
    If RMS has the group but cannot hand the curves over yet, later polls keep trying instead of giving up."""
    g = state["group"]
    g["polls"] += 1
    if g.get("group_id"):                                          # the job is done - waiting for the curves
        return _read_group(http, c, state, g["group_id"], log)
    st, text = poll_grouping_job(http, c, g["job_url"])
    g["status"], g["last_resp"] = st, text
    g.setdefault("started", time.time())
    pct = job_progress(text)
    if pct is not None:
        g["progress"] = pct
    log(f"Grouping status: {st}")
    if st == "FINISHED":
        gid = extract_grouped_analysis_id(text, g["portfolio_id"], g["quote_id"])
        if not gid:
            hit = find_analysis_by_name(http, c, g["group_name"])
            gid = hit["analysisId"] if hit else ""
        if not gid:
            state["stage"] = "failed"
            state["error"] = ("Grouping job FINISHED but the resulting group's analysisId could not be identified "
                              f"(searched analysisName='{g['group_name']}'). Raw: {text[:500]}")
            return state
        g["group_id"] = gid
        return _read_group(http, c, state, gid, log)
    elif st in ("FAILED", "CANCELLED", "CANCELED"):
        state["stage"] = "failed"
        state["error"] = f"Grouping job ended with status '{st}'. Raw: {text[:500]}"
    elif g["polls"] >= GROUP_POLL_MAX_ATTEMPTS:
        state["stage"] = "failed"
        state["error"] = "Grouping job did not reach a terminal status within the polling limit."
    return state
