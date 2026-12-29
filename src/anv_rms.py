"""
anv_rms.py - looking around RMS (no Streamlit): previous EDMs, their portfolios / accounts / analyses, the in-force
portfolio candidates, emptying an EDM, replacing an account, and cancelling jobs.

Every call goes through rms_results.Http / Creds, so keys, retries and SSL behave exactly as everywhere else.
Field names are read defensively (RMS answers differ a little between tenants), and every function returns plain
dicts that the screens can show in a table.

    is_anv_edm(name)               True for the ANV quote EDMs (EDM-ANV_...)
    list_exposures(...)            all EDMs (paged in parallel)                        GET  platform/riskdata/v1/exposures
    list_portfolios(...)           portfolios of an EDM                                 GET  .../exposures/{id}/portfolios
    list_accounts(...)             accounts of a portfolio: locations, TIV, created     GET  .../portfolios/{pid}/accounts
    list_analyses_for_edm(...)     every analysis run on an EDM                         GET  platform/riskdata/v1/analyses
    find_bound(...)                the monthly in-force books, EDM-ANV_PacificPoint_Bound_YYYY_MM, and their analyses
    search_analyses(...)           recent analyses, for an in-force book with another name   GET  platform/riskdata/v1/analyses
    delete_portfolios(...)         empty an EDM (every portfolio and its accounts)      DELETE .../portfolios/{id}?deleteType=
    delete_account(...)            remove an account (and its locations) - async job    DELETE .../exposures/{id}/accounts/{aid}
    wait_account_gone(...)         wait until RMS has finished that delete
    cancel_job(...)                ask RMS to cancel a running job (Abort button)
    find_grouping_job(...)         look a grouping job up by name (resume after a page refresh)
"""
from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from urllib.parse import quote

from rms_results import (Creds, Http, gj, gv, gobj, to_num, _as_list, _json, riskdata_base, grouping_url,
                         _grouping_headers, clean_key)

EDM_PAGE = 100
MAX_EDMS = 6000
BOUND_PREFIX = "EDM-ANV_PacificPoint_Bound"                       # + _YYYY_MM: the in-force book of that month
_BOUND_RX = re.compile(r"ANV[_\- ]PacificPoint[_\- ]Bound[_\- ](20\d{2})[_\- ]?(0[1-9]|1[0-2]|[1-9])(?!\d)", re.I)
_ANV_RX = re.compile(r"(^|[^A-Z])ANV([^A-Z]|$)")


def is_anv_edm(name: str) -> bool:
    """The ANV quote EDMs: the name contains ANV as a word on its own (EDM-ANV_25M_1234_Y26, ANV_Test, ...)."""
    return bool(_ANV_RX.search(str(name or "").upper()))


def _first(it, *keys) -> str:
    for k in keys:
        v = gj(it, k)
        if v:
            return v
    return ""


def _short_date(s: str) -> str:
    """'2026-11-03T14:22:10.000Z' -> '2026-11-03'. Anything else is returned unchanged."""
    m = re.match(r"(\d{4}-\d{2}-\d{2})", s or "")
    return m.group(1) if m else (s or "")


def _num_key(s) -> int:
    try:
        return int(float(s))
    except (TypeError, ValueError):
        return 0


# --------------------------------------------------------------------------------------------------------------------
# EDMs
# --------------------------------------------------------------------------------------------------------------------
def edm_row(it: dict) -> dict:
    return {
        "exposure_id": _first(it, "exposureId", "id"),
        "name": _first(it, "exposureName", "databaseName", "name"),
        "created": _short_date(_first(it, "createDate", "createdDate", "createdAt", "createTime", "stampDate")),
        "owner": _first(it, "ownerName", "username", "createdBy", "owner"),
        "server": _first(it, "serverName", "dataServerName"),
    }


def list_exposures(http: Http, c: Creds, max_items: int = MAX_EDMS, log=None) -> list:
    """Every EDM RMS will list (newest first).  Pages of 100 are fetched six at a time."""
    base = f"{riskdata_base(c)}/exposures"

    def page(p):
        r = None
        for attempt in range(3):
            r = http.get(f"{base}?limit={EDM_PAGE}&offset={p * EDM_PAGE}", c.riskdata_key)
            if r.status == 200 or r.status in (400, 401, 403, 404):
                break
            time.sleep(0.7 * (attempt + 1))
        return r.status, (_as_list(_json(r.text)) if r.status == 200 else []), r.text

    out, p, done, first_err = [], 0, False, ""
    while not done and len(out) < max_items:
        pages = list(range(p, p + 6))
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(page, pages))
        for status, items, text in results:
            if status != 200:
                if p == 0 and not out and not first_err:
                    first_err = f"HTTP {status}: {text[:200]}"
                done = True
                break
            out.extend(items)
            if len(items) < EDM_PAGE:
                done = True
                break
        p += 6
    if first_err and not out:
        raise RuntimeError("RMS would not list the EDMs - " + first_err)
    rows = [edm_row(it) for it in out if isinstance(it, dict)]
    rows = [r for r in rows if r["exposure_id"] and r["name"]]
    rows.sort(key=lambda r: _num_key(r["exposure_id"]), reverse=True)
    if log:
        log(f"{len(rows)} EDM(s) listed")
    return rows


# --------------------------------------------------------------------------------------------------------------------
# portfolios and accounts
# --------------------------------------------------------------------------------------------------------------------
def list_portfolios(http: Http, c: Creds, exposure_id: str) -> list:
    r = http.get(f"{riskdata_base(c)}/exposures/{exposure_id}/portfolios?limit=1000", c.riskdata_key)
    if r.status != 200:
        raise RuntimeError(f"Could not list the portfolios (HTTP {r.status}): {r.text[:200]}")
    rows = []
    for it in _as_list(_json(r.text)):
        rows.append({"portfolio_id": _first(it, "portfolioId", "id"),
                     "name": _first(it, "portfolioName", "name"),
                     "number": _first(it, "portfolioNumber", "number"),
                     "created": _short_date(_first(it, "createDate", "stampDate")),
                     "accounts": _first(it, "accountsCount", "numAccounts", "accountCount")})
    rows.sort(key=lambda r: _num_key(r["portfolio_id"]), reverse=True)
    return rows


def list_accounts(http: Http, c: Creds, exposure_id: str, portfolio_id: str) -> list:
    """Accounts of a portfolio (oldest first): id, number, name, locations, TIV, created."""
    r = http.get(f"{riskdata_base(c)}/exposures/{exposure_id}/portfolios/{portfolio_id}/accounts?limit=1000",
                 c.riskdata_key)
    items = _as_list(_json(r.text)) if r.status == 200 else []
    if r.status != 200:
        r2 = http.get(f"https://{c.host}/riskmodeler/v1/portfolios/{portfolio_id}/accounts?limit=1000", c.riskmodeler_key)
        p2 = _json(r2.text) if r2.status == 200 else None
        items = (p2.get("searchItems") if isinstance(p2, dict) else p2) or []
        if r2.status != 200:
            raise RuntimeError(f"Could not list the accounts (HTTP {r.status}): {r.text[:200]}")
    rows = []
    for it in items:
        rows.append({"account_id": _first(it, "accountId", "id"),
                     "number": _first(it, "accountNumber"),
                     "name": _first(it, "accountName"),
                     "locations": int(to_num(_first(it, "locationsCount", "numLocations")) or 0),
                     "tiv": to_num(_first(it, "totalTIV", "totalTiv")) or 0.0,
                     "created": _short_date(_first(it, "createDate", "stampDate"))})
    rows.sort(key=lambda r: _num_key(r["account_id"]))
    return rows


# --------------------------------------------------------------------------------------------------------------------
# analyses
# --------------------------------------------------------------------------------------------------------------------
def _kind(name: str) -> str:
    """'Marginal impact group' (made by this app) / 'In-force portfolio' (EDM-ANV_PacificPoint_Bound_YYYY_MM) /
    'Quote analysis' (any other EDM-ANV_... PORTFOLIO: ...) / 'Portfolio analysis'
    (any other 'PORTFOLIO:' analysis) / 'Other'."""
    up = (name or "").upper()
    if (name or "").startswith("MarginalImpact_"):
        return "Marginal impact group"
    if bound_month(name):
        return "In-force portfolio"
    if "PORTFOLIO:" in up:
        return "Quote analysis" if (name or "").startswith("EDM-ANV_") else "Portfolio analysis"
    return "Other"


def analysis_row(it: dict) -> dict:
    name = _first(it, "analysisName")
    return {"analysis_id": _first(it, "analysisId"),
            "app_id": _first(it, "appAnalysisId"),
            "name": name,
            "peril": _first(it, "peril", "perilCode"),
            "region": _first(it, "region", "regionCode"),
            "created": _short_date(_first(it, "createDate")),
            "currency": _first(it, "currencyCode"),
            "user": _first(it, "username"),
            "edm": _first(it, "exposureName"),
            "kind": _kind(name)}


def _analyses_get(http, c, filt: str, limit: int, offset: int, sort: bool = True):
    q = f"limit={limit}&offset={offset}"
    if filt:
        q += "&filter=" + quote(filt, safe="")
    if sort:
        q += "&sort=" + quote("createDate DESC", safe="")
    return http.get(f"{riskdata_base(c)}/analyses?{q}", c.riskdata_key)


def list_analyses_for_edm(http: Http, c: Creds, edm_name: str) -> list:
    """Every analysis run on the EDM, newest first."""
    filt = f'exposureName="{edm_name}"'
    r = _analyses_get(http, c, filt, 1000, 0)
    if r.status != 200:
        r = _analyses_get(http, c, filt, 1000, 0, sort=False)
    if r.status != 200:
        raise RuntimeError(f"Could not list the analyses (HTTP {r.status}): {r.text[:200]}")
    rows = [analysis_row(it) for it in _as_list(_json(r.text)) if isinstance(it, dict)]
    rows = [x for x in rows if x["analysis_id"] and (not x["edm"] or x["edm"].lower() == edm_name.lower())]
    rows.sort(key=lambda x: _num_key(x["analysis_id"]), reverse=True)
    return rows


def read_edm(http: Http, c: Creds, exposure_id: str, edm_name: str, max_portfolios: int = 12) -> dict:
    """What is inside an EDM: {'portfolios', 'accounts' {portfolio_id: [...]}, 'analyses', 'errors'}. Read side by side; one part that
    cannot be read is reported in 'errors' and the rest is still returned."""
    d = {"portfolios": [], "accounts": {}, "analyses": [], "errors": []}
    with ThreadPoolExecutor(max_workers=6) as pool:
        f_an = pool.submit(list_analyses_for_edm, http, c, edm_name)
        try:
            d["portfolios"] = list_portfolios(http, c, exposure_id)
            jobs = [(p, pool.submit(list_accounts, http, c, exposure_id, p["portfolio_id"])) for p in d["portfolios"][:max_portfolios]]
            for p, f in jobs:
                try:
                    d["accounts"][p["portfolio_id"]] = f.result()
                except Exception as exc:                                          # noqa: BLE001
                    d["errors"].append(f"Accounts of portfolio {p['name']}: {exc}")
        except Exception as exc:                                                  # noqa: BLE001
            d["errors"].append(str(exc))
        try:
            d["analyses"] = f_an.result()
        except Exception as exc:                                                  # noqa: BLE001
            d["errors"].append(str(exc))
    return d


def bound_month(name: str) -> str:
    """'EDM-ANV_PacificPoint_Bound_2026_11: PORTFOLIO: x' -> '2026-11-30' (that month's last day). '' for any other name."""
    m = _BOUND_RX.search(str(name or ""))
    if not m:
        return ""
    y, mo = int(m.group(1)), int(m.group(2))
    return (date(y + mo // 12, mo % 12 + 1, 1) - timedelta(days=1)).isoformat()


def _like(get, field: str, name_of) -> list | None:
    """Rows whose `field` starts with BOUND_PREFIX, asked for with a LIKE filter. None if RMS did not give a clear answer (refused, nothing,
    or rows that do not match, i.e. the filter was ignored): the caller then reads the plain list."""
    for wild in ("%", "*"):
        r = get(f'{field} LIKE "{BOUND_PREFIX}{wild}"')
        rows = [it for it in _as_list(_json(r.text)) if isinstance(it, dict)] if r.status == 200 else []
        if rows and all(name_of(it).lower().startswith(BOUND_PREFIX.lower()) for it in rows):
            return rows
    return None


def find_bound(http: Http, c: Creds) -> dict:
    """The monthly in-force books. -> {'2026-11-30': {'edm': name, 'analyses': [analysis_row, ...]}}; the first analysis is the one to use:
    the newest earthquake analysis of the book. A month whose EDM has no such analysis has an empty list.
    A book is recognised by the name of its EDM, or by the name of the analysis itself."""
    def edms():
        got = _like(lambda f: http.get(f"{riskdata_base(c)}/exposures?limit={EDM_PAGE}&filter=" + quote(f, safe=""), c.riskdata_key),
                    "exposureName", lambda it: edm_row(it)["name"])
        rows = [edm_row(it) for it in got] if got and len(got) < EDM_PAGE else list_exposures(http, c)
        return [r["name"] for r in rows if bound_month(r["name"])]

    def named():
        got = _like(lambda f: _analyses_get(http, c, f, 1000, 0, sort=False), "analysisName", lambda it: analysis_row(it)["name"])
        return [analysis_row(it) for it in got] if got else \
            [x for x in search_analyses(http, c, days=120, peril="") if bound_month(x["name"])]

    out: dict = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        f_named = pool.submit(named)
        names = sorted(set(edms()))
        lists = list(pool.map(lambda n: list_analyses_for_edm(http, c, n), names))
        try:
            extra = f_named.result()
        except Exception:                                              # noqa: BLE001
            if not names:
                raise
            extra = []                                                 # the EDMs answered: they are the main route
    for n, rows in zip(names, lists):
        d = out.setdefault(bound_month(n), {"edm": n, "analyses": []})
        d["analyses"] += rows
    for x in extra:
        d = out.setdefault(bound_month(x["edm"]) or bound_month(x["name"]), {"edm": x["edm"], "analyses": []})
        if x["analysis_id"] not in {y["analysis_id"] for y in d["analyses"]}:
            d["analyses"].append(x)
    for d in out.values():
        d["analyses"] = sorted((x for x in d["analyses"] if x["analysis_id"] and x["kind"] != "Marginal impact group" and _is_eq(x)
                                and "ACCOUNT:" not in x["name"].upper()), key=lambda x: _num_key(x["analysis_id"]), reverse=True)
    return out


def _is_eq(x: dict) -> bool:
    hay = (x["peril"] + " " + x["name"]).lower()
    return not x["peril"] or "eq" in hay or "earthquake" in hay


def search_analyses(http: Http, c: Creds, text: str = "", days: int = 60, peril: str = "EQ",      # "EQ" or "" (any)
                    hide_quotes: bool = True, max_pages: int = 3) -> list:
    """Recent analyses for picking the monthly in-force portfolio.  Server side: created in the last `days` days.
    Client side: name contains `text`, peril, and (optionally) hiding this app's quote analyses and marginal-impact
    groups. Other 'PORTFOLIO:' analyses are kept - the monthly in-force run may well carry that default name."""
    since = (date.today() - timedelta(days=max(1, int(days)))).isoformat()
    items, offset, err = [], 0, ""
    for _ in range(max_pages):
        r = _analyses_get(http, c, f"createDate>={since}", 1000, offset)
        if r.status != 200:
            r = _analyses_get(http, c, f'createDate>="{since}"', 1000, offset)
        if r.status != 200:
            r = _analyses_get(http, c, f"createDate>={since}", 1000, offset, sort=False)
        if r.status != 200:
            err = f"HTTP {r.status}: {r.text[:200]}"
            break
        page = _as_list(_json(r.text))
        items.extend(page)
        if len(page) < 1000:
            break
        offset += 1000
    if err and not items:
        raise RuntimeError("Could not search the analyses - " + err)
    rows = [analysis_row(it) for it in items if isinstance(it, dict)]
    t = (text or "").strip().lower()
    out = []
    for x in rows:
        if not x["analysis_id"]:
            continue
        if t and t not in x["name"].lower() and t not in x["edm"].lower() and t != x["analysis_id"] and t != x["app_id"]:
            continue
        if peril and not _is_eq(x):
            continue
        if hide_quotes and x["kind"] in ("Marginal impact group", "Quote analysis"):
            continue
        out.append(x)
    out.sort(key=lambda x: _num_key(x["analysis_id"]), reverse=True)
    return out


# --------------------------------------------------------------------------------------------------------------------
# deleting: the whole EDM's portfolios, or one account
# --------------------------------------------------------------------------------------------------------------------
def resource_group_id(http: Http, c: Creds) -> str:
    r = http.get(f"https://{c.host}/platform/tenantdata/v1/entitlements/RI-RISKMODELER/resourcegroups", c.riskdata_key)
    if r.status != 200:
        return ""
    items = _as_list(_json(r.text))
    if not items:
        p = _json(r.text)
        if isinstance(p, dict):
            items = next((p[k] for k in ("resourceGroups", "data") if isinstance(p.get(k), list)), [])
    if items and isinstance(items[0], dict):
        return str(items[0].get("resourceGroupId") or items[0].get("id") or "")
    return ""


def delete_portfolios(http: Http, c: Creds, exposure_id: str, portfolio_ids: list, rg_id: str = "",
                      delete_type: str = "PORTFOLIO_ALL_ACCOUNTS", log=None) -> list:
    """DELETE every portfolio in the list (and, with the default type, every account in it). Same call as the Excel's
    'Delete Portfolios' button. -> [(portfolio_id, ok, message)]. RMS answers 202 and finishes the delete as a job."""
    rg = rg_id or resource_group_id(http, c)
    out = []
    for pid in portfolio_ids:
        url = (f"{riskdata_base(c)}/exposures/{exposure_id}/portfolios/{pid}?deleteType={delete_type}")
        r = http.delete(url, c.riskdata_key, headers=({"x-rms-resource-group-id": rg} if rg else None))
        ok = 200 <= r.status < 300
        out.append((str(pid), ok, f"HTTP {r.status}" if ok else f"HTTP {r.status}: {r.text[:200]}"))
        if log:
            log(f"Portfolio {pid}: {'delete requested' if ok else 'FAILED - ' + out[-1][2]}")
    return out


def wait_portfolios_gone(http: Http, c: Creds, exposure_id: str, portfolio_ids: list, timeout: int = 300, tick=None) -> bool:
    """Poll until none of the portfolios is listed any more."""
    want = {str(p) for p in portfolio_ids}
    t0 = time.time()
    while True:
        try:
            left = {p["portfolio_id"] for p in list_portfolios(http, c, exposure_id)} & want
        except RuntimeError:
            left = want
        if not left:
            return True
        if time.time() - t0 > timeout:
            return False
        if tick:
            tick(int(time.time() - t0), len(left))
        time.sleep(5)


def delete_account(http: Http, c: Creds, exposure_id: str, account_id: str, rg_id: str = ""):
    """DELETE the account (RMS deletes its locations too).  -> (ok, job_url, message).  202 = a DELETE_ACCOUNT job."""
    rg = rg_id or resource_group_id(http, c)
    url = f"{riskdata_base(c)}/exposures/{exposure_id}/accounts/{account_id}"
    r = http.delete(url, c.riskdata_key, headers=({"x-rms-resource-group-id": rg} if rg else None))
    loc = r.headers.get("Location") or r.headers.get("location") or ""
    if 200 <= r.status < 300:
        return True, loc, f"HTTP {r.status}"
    return False, "", f"HTTP {r.status}: {r.text[:300]}"


def wait_account_gone(http: Http, c: Creds, exposure_id: str, portfolio_id: str, account_id: str,
                      timeout: int = 240, tick=None) -> bool:
    """Poll the portfolio's accounts until `account_id` has disappeared."""
    t0 = time.time()
    while True:
        try:
            ids = {a["account_id"] for a in list_accounts(http, c, exposure_id, portfolio_id)}
        except RuntimeError:
            ids = {account_id}
        if account_id not in ids:
            return True
        if time.time() - t0 > timeout:
            return False
        if tick:
            tick(int(time.time() - t0))
        time.sleep(5)


# --------------------------------------------------------------------------------------------------------------------
# cancelling a running job (the Abort button)
# --------------------------------------------------------------------------------------------------------------------
def cancel_job(http: Http, c: Creds, status_url: str = "", job_id: str = "", kind: str = "") -> tuple:
    """Ask RMS to cancel a job. -> (ok, message).
    Platform jobs (/platform/<api>/v1/jobs/<id>) are cancelled with PATCH {"status": "CANCELED"} (developer.rms.com: Update job; RMS
    only cancels a job that is still QUEUED - a running one cannot be stopped from here). Risk Modeler workflows
    (/riskmodeler/v1/workflows/<id>) with DELETE. The URL the app has been polling is used when known; otherwise the usual
    candidates for `kind` ('geohaz', 'analysis', 'import', 'copy') are tried."""
    key = c.riskdata_key
    urls = [status_url] if status_url else []
    if job_id and not urls:
        h = c.host
        urls = {"geohaz": [f"https://{h}/platform/geohaz/v1/jobs/{job_id}", f"https://{h}/riskmodeler/v1/workflows/{job_id}"],
                "analysis": [f"https://{h}/riskmodeler/v1/workflows/{job_id}"],
                "import": [f"https://{h}/platform/import/v1/jobs/{job_id}"],
                "copy": [f"https://{h}/platform/copy/v1/jobs/{job_id}"]}.get(kind, [f"https://{h}/riskmodeler/v1/workflows/{job_id}"])
    if not urls:
        return False, "no job to cancel"
    last = ""
    for u in urls:
        u0 = u.split("?")[0]
        if "/riskmodeler/" in u0 and "/workflows/" in u0:
            attempts = [("DELETE", None)]
        else:
            attempts = [("PATCH", '{"status":"CANCELED"}'), ("PATCH", '{"status":"CANCEL_REQUESTED"}')]
        for method, body in attempts:
            r = http.delete(u0, key) if method == "DELETE" else http.patch(u0, key, body)
            if 200 <= r.status < 300:
                return True, f"cancel requested (HTTP {r.status})"
            last = f"HTTP {r.status}: {r.text[:160]}"
    return False, last + " (RMS only cancels jobs that are still queued)"


# --------------------------------------------------------------------------------------------------------------------
# grouping jobs (marginal impact)
# --------------------------------------------------------------------------------------------------------------------
def find_grouping_job(http: Http, c: Creds, name: str) -> dict | None:
    """The newest grouping job RMS holds under this name (None if there is none / RMS will not say).
    -> {'job_id','status','url'}.  Lets a pull pick a running job up again after the page was closed."""
    auth = c.grouping_auth or clean_key(c.grouping_key)
    if not auth or not name:
        return None
    filt = f'name="{name}"'
    try:
        r = http.get(f"{grouping_url(c)}?filter={quote(filt, safe='')}&limit=20", auth, headers=_grouping_headers(c))
    except Exception:                                                  # noqa: BLE001
        return None
    if r.status != 200:
        return None
    best = None
    for it in _as_list(_json(r.text)):
        if gj(it, "name") != name:
            continue
        jid = gj(it, "jobId")
        if jid and (best is None or _num_key(jid) > _num_key(best["job_id"])):
            best = {"job_id": jid, "status": gj(it, "status").upper(), "url": f"{grouping_url(c)}/{jid}"}
    return best


# --------------------------------------------------------------------------------------------------------------------
# small helpers for the screens
# --------------------------------------------------------------------------------------------------------------------
def month_end(d: date | None = None) -> date:
    """The last day of the previous month (what a monthly in-force portfolio is normally 'as at')."""
    d = d or date.today()
    return d.replace(day=1) - timedelta(days=1)


def inforce_age_days(as_at_iso: str, today: date | None = None) -> int | None:
    try:
        return ((today or date.today()) - date.fromisoformat(as_at_iso)).days
    except Exception:                                                  # noqa: BLE001
        return None


def account_label(a: dict) -> str:
    bits = [a.get("number") or a.get("name") or f"account {a.get('account_id')}"]
    bits.append(f"{a.get('locations', 0):,} locations")
    if a.get("tiv"):
        bits.append(f"TIV {a['tiv']:,.0f}")
    if a.get("created"):
        bits.append(a["created"])
    return "  -  ".join(str(b) for b in bits)
