"""
anv_layers.py - more than one layer on a quote (no Streamlit).

The locations are entered once. The FIRST layer is imported into RMS as usual (ACC + LOC files, geocode, hazard). Every OTHER
layer is made INSIDE RMS - first COPY, then RUN:

    copy each ACCOUNT of the first layer's portfolio (a real, independent copy: locations and policy come with it)
      -> create a new portfolio for the layer (or adopt one an earlier attempt made)
      -> attach the copied account(s) to it
      -> set the layer's terms on the copied policy
      -> read it back and compare
      -> geocode + hazard on the new portfolio (locations already done are skipped)
      -> analysis

Why accounts and not the portfolio? RMS's portfolio copy links the new portfolio to the ORIGINAL accounts, so renaming "its"
accounts would rename the originals (the Excel works around it by detaching them first). Copying the accounts and attaching the
copies cannot touch an original account: the only things ever changed on an original are nothing at all.

Every step is idempotent: accounts / a portfolio that an earlier attempt already made are adopted, never made twice, so
'Retry layer' is safe. One call to advance_layer() does one small step (or one poll); the page calls it every few seconds.

    account_base / layer_defs / check_layers / blank_extra_layer     the layers of a draft quote and their account keys
    new_layer_run / advance_layer / abort_layer                      the per-layer RMS workflow
"""
from __future__ import annotations

import json
import re
import time
from urllib.parse import quote

from rms_results import Creds, Http, _json, _as_list, riskdata_base, gj
import anv_rms as A

MAX_LAYERS = 6
OK_STATUS = ("FINISHED", "SUCCEEDED", "COMPLETED", "SUCCESS")
BAD_STATUS = ("FAILED", "ERROR", "CANCELLED", "CANCELED")
TERMINAL_STAGES = ("done", "failed", "aborted")
COPY_JOB_TIMEOUT = 15 * 60
STEPS = [("snapshot", "Reading the EDM"), ("accounts", "Copying the account(s)"), ("portfolio", "Creating the portfolio"),
         ("attach", "Attaching the copies"), ("terms", "Setting the layer's terms"), ("verify", "Checking the result")]
STEP_KEYS = [k for k, _ in STEPS]
STEP_LABEL = dict(STEPS)
DEFAULT_BRANCH = (1, "Direct")
DEFAULT_PRODUCER = ("1", "Direct")
DEFAULT_CEDANT = ("1", "AmTrust")


# --------------------------------------------------------------------------------------------------------------------
# the layers of a draft quote
# --------------------------------------------------------------------------------------------------------------------
def account_base(key: str, layer: str) -> str:
    """'25M_1234' with layer '25M' -> '1234'. A key that does not start with the layer name is used as it is."""
    key, layer = (key or "").strip(), (layer or "").strip()
    pre = f"{layer}_"
    return key[len(pre):] if layer and key.lower().startswith(pre.lower()) else key


def portfolio_label(key: str) -> str:
    """The portfolio name / number RMS is given for an account key (letters, digits and - _ . space; 20 characters). It is also
    what the analysis is named after: '<EDM>: PORTFOLIO: <label>'."""
    return "".join(ch for ch in (key or "").strip() if ch.isalnum() or ch in "-_. ")[:20]


def layer_defs(draft: dict) -> list:
    """One dict per layer, first = the master layer: {idx, name, key, premium, limit, attachment, min_ded, max_ded, share, master}.
    The master's account key is the quote's Account Key; the others are '<layer>_<account name>' as in the Excel."""
    a = draft.get("account") or {}
    base = account_base(a.get("Account Key", ""), a.get("Layer Name", ""))
    out = [{"idx": 0, "master": True, "name": (a.get("Layer Name") or "").strip(), "key": (a.get("Account Key") or "").strip(),
            "premium": a.get("Premium", 0), "limit": a.get("Policy Limit", 0), "attachment": a.get("Attachment", 0),
            "min_ded": a.get("Min Ded", 0), "max_ded": a.get("Max Ded", 0), "share": float(a.get("Share %", 100.0) or 0)}]
    for i, x in enumerate(draft.get("extra_layers") or [], start=1):
        nm = str(x.get("Layer Name") or "").strip()
        out.append({"idx": i, "master": False, "name": nm, "key": f"{nm}_{base}" if nm else "",
                    "premium": x.get("Premium", 0), "limit": x.get("Policy Limit", 0), "attachment": x.get("Attachment", 0),
                    "min_ded": x.get("Min Ded", 0), "max_ded": x.get("Max Ded", 0), "share": float(x.get("Share %", 100.0) or 0)})
    return out


def check_layers(defs: list) -> list:
    """Problems that would break the run (empty list = fine)."""
    out = []
    if len(defs) > MAX_LAYERS:
        out.append(f"At most {MAX_LAYERS} layers are supported.")
    names = [d["name"].lower() for d in defs]
    keys = [d["key"].lower() for d in defs]
    for d in defs[1:]:
        if not d["name"]:
            out.append(f"Layer {d['idx'] + 1} has no name.")
    if len(defs) > 1 and not defs[0]["name"]:
        out.append("The first layer needs a layer name when there is more than one layer.")
    if len(set(n for n in names if n)) != len([n for n in names if n]):
        out.append("Two layers have the same name.")
    if len(set(k for k in keys if k)) != len([k for k in keys if k]):
        out.append("Two layers would get the same account key.")
    labels = [portfolio_label(d["key"]).lower() for d in defs if d["key"]]
    if len(set(labels)) != len(labels):
        out.append("Two layers would get the same portfolio name (only the first 20 characters of the account key are used).")
    for d in defs:
        if len(d["key"]) > 40:
            out.append(f"Account key '{d['key']}' is longer than 40 characters.")
        if d["limit"] in (None, "", 0) and len(defs) > 1:
            out.append(f"Layer {d['name'] or d['idx'] + 1} has no policy limit.")
    return out


def blank_extra_layer(prev: dict | None = None) -> dict:
    """A new layer starts as a copy of the previous one's terms (name left for the user)."""
    p = dict(prev or {})
    return {"Layer Name": "", "Premium": 0, "Policy Limit": p.get("Policy Limit", 0), "Attachment": p.get("Attachment", 0),
            "Min Ded": p.get("Min Ded", 0), "Max Ded": p.get("Max Ded", 0), "Share %": p.get("Share %", 100.0)}


def swap_name(old: str, old_layer: str, new_layer: str, fallback: str) -> str:
    """'25M_TEST' -> '50M_TEST' (when it starts with the first layer's name); any other name is kept as it is; blank -> fallback."""
    old = (old or "").strip()
    if not old:
        return fallback
    pre = f"{(old_layer or '').strip()}_"
    if old_layer and old.lower().startswith(pre.lower()):
        return f"{new_layer}_{old[len(pre):]}"
    return old


# --------------------------------------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------------------------------------
class LayerFail(Exception):
    """A step cannot continue; the message is shown to the user and kept in the run log."""


class Wait(Exception):
    """The step is not finished yet - call advance_layer() again later (not an error)."""


def _lc(s) -> str:
    return (s or "").strip().lower()


def _idkey(v):
    try:
        return (0, int(float(v)))
    except (TypeError, ValueError):
        return (1, str(v))


def _call(http: Http, method: str, url: str, key: str, body=None, headers=None) -> dict:
    """One HTTP call -> {ok, http, text, headers, method, url, body}. Never raises."""
    r = http._do(method, url, key, body=body, headers=headers)
    return {"ok": 200 <= r.status < 300, "http": r.status, "text": r.text or "", "headers": r.headers or {},
            "method": method, "url": url, "body": body or ""}


def _short(url: str) -> str:
    return re.sub(r"^https?://[^/]+", "", url or "")


def _explain(what: str, res: dict, with_body: bool = True) -> str:
    """'what: POST /platform/copy/v1/jobs -> HTTP 400: <reply>  (sent: <body>)' - the line the user sees when RMS says no."""
    s = f"{what}: {res['method']} {_short(res['url'])} -> HTTP {res['http']}: {(res['text'] or '').strip()[:500] or '(empty reply)'}"
    if with_body and res.get("body"):
        s += f"   [sent: {str(res['body'])[:400]}]"
    return s


def _location(headers: dict, host: str) -> str:
    loc = (headers or {}).get("Location") or (headers or {}).get("location") or (headers or {}).get("Content-Location") or ""
    loc = loc.strip()
    if loc.startswith("/"):
        loc = f"https://{host}{loc}"
    return loc


def _status_of(text: str) -> str:
    p = _json(text)
    if isinstance(p, dict):
        return str(p.get("status") or p.get("jobStatus") or "").upper()
    return ""


def _rg(c: Creds, http: Http, ctx: dict) -> str:
    if "rg" not in ctx or ctx["rg"] is None:
        ctx["rg"] = A.resource_group_id(http, c) or ""
    return ctx["rg"]


def _rg_headers(rg: str):
    return {"x-rms-resource-group-id": rg} if rg else None


# --------------------------------------------------------------------------------------------------------------------
# reading the EDM
# --------------------------------------------------------------------------------------------------------------------
def list_all_accounts(http: Http, c: Creds, eid: str) -> list:
    """Every account in the EDM: [{id, number, name}]."""
    out, offset = [], 0
    while offset <= 50000:
        r = http.get(f"{riskdata_base(c)}/exposures/{eid}/accounts?limit=1000&offset={offset}", c.riskdata_key)
        if r.status != 200:
            raise LayerFail(f"Could not list the accounts in the EDM: GET /exposures/{eid}/accounts -> HTTP {r.status}: {r.text[:300]}")
        page = [it for it in _as_list(_json(r.text)) if isinstance(it, dict)]
        for it in page:
            aid = gj(it, "accountId") or gj(it, "id")
            if aid:
                out.append({"id": str(aid), "number": gj(it, "accountNumber"), "name": gj(it, "accountName")})
        if len(page) < 1000:
            break
        offset += 1000
    return out


def portfolio_accounts(http: Http, c: Creds, eid: str, pid: str, edm: str = "") -> list:
    """The accounts in a portfolio: [{id, number, name, locations}]. Platform list first; if RMS will not give it, the Excel's Risk
    Modeler call (account ids), each id then read from the EDM."""
    try:
        return [{"id": str(a["account_id"]), "number": a["number"], "name": a["name"], "locations": a["locations"]}
                for a in A.list_accounts(http, c, eid, pid)]
    except RuntimeError as exc:
        first_err = str(exc)
    if not edm:
        raise LayerFail(first_err)
    r = http.get(f"https://{c.host}/riskmodeler/v1/portfolios/{pid}/accounts?datasource={quote(edm)}", c.riskmodeler_key)
    p = _json(r.text) if r.status == 200 else None
    items = (p.get("searchItems") if isinstance(p, dict) else p) or []
    if r.status != 200:
        raise LayerFail(f"{first_err}  |  also GET /riskmodeler/v1/portfolios/{pid}/accounts -> HTTP {r.status}: {r.text[:300]}")
    out = []
    for it in items:
        aid = str(it.get("accountId") or "") if isinstance(it, dict) else ""
        if not aid:
            continue
        g = http.get(f"{riskdata_base(c)}/exposures/{eid}/accounts/{aid}", c.riskdata_key)
        a = _json(g.text) if g.status == 200 else {}
        a = a if isinstance(a, dict) else {}
        out.append({"id": aid, "number": gj(a, "accountNumber"), "name": gj(a, "accountName"), "locations": 0})
    return out


def portfolios_of(http: Http, c: Creds, eid: str) -> list:
    try:
        return A.list_portfolios(http, c, eid)
    except RuntimeError as exc:
        raise LayerFail(str(exc))


def policies_of_account(http: Http, c: Creds, edm: str, aid: str) -> list:
    """The policies on an account: [{id, raw}] (legacy search, as the Excel does)."""
    r = http.get(f"https://{c.host}/riskmodeler/v1/policies?datasource={quote(edm)}&q={quote('accountId=' + str(aid))}", c.riskmodeler_key)
    p = _json(r.text) if r.status == 200 else None
    pols = (p.get("policies") if isinstance(p, dict) else p) or []
    return [{"id": str(x["id"]), "raw": x} for x in pols if isinstance(x, dict) and x.get("id") not in (None, "")]


def get_policy(http: Http, c: Creds, edm: str, pid: str):
    r = http.get(f"https://{c.host}/riskmodeler/v1/policies/{pid}?datasource={quote(edm)}", c.riskmodeler_key)
    p = _json(r.text) if r.status == 200 else None
    return (p if isinstance(p, dict) else None), r


# --------------------------------------------------------------------------------------------------------------------
# copying an account  (platform Copy API first, the Excel's Risk Modeler call as the fallback)
# --------------------------------------------------------------------------------------------------------------------
def copy_account_platform(http: Http, c: Creds, eid: str, aid: str, name: str, number: str, rg: str) -> dict:
    url = f"https://{c.host}/platform/copy/v1/jobs"
    body = json.dumps({"resourceUri": f"/platform/riskdata/v1/exposures/{eid}/accounts/{aid}", "resourceType": "ACCOUNT",
                       "settings": {"name": name, "number": number}})
    res = _call(http, "POST", url, c.riskdata_key, body, _rg_headers(rg))
    loc = _location(res["headers"], c.host)
    jid = loc.rstrip("/").split("/")[-1] if loc else ""
    if not jid:
        p = _json(res["text"])
        if isinstance(p, dict):
            jid = str(p.get("jobId") or p.get("id") or "")
    res["job_url"] = (loc if "/copy/" in loc else (f"https://{c.host}/platform/copy/v1/jobs/{jid}" if jid else ""))
    return res


def copy_account_legacy(http: Http, c: Creds, edm: str, aid: str, name: str, number: str) -> dict:
    url = f"https://{c.host}/riskmodeler/v2/accounts/{aid}/copy?datasource={quote(edm)}"
    body = json.dumps({"newNumber": number[:40], "newName": name, "linked": False})
    res = _call(http, "POST", url, c.riskmodeler_key, body)
    res["job_url"] = _location(res["headers"], c.host)
    return res


def copied_account_id(text: str, exclude=()) -> str:
    """The id of the account a finished copy job made. Legacy jobs say 'Copied Exposure Id' (summary or jobs[].output); platform jobs
    carry it in the task output - found by key name, never one of the originals."""
    p = _json(text)
    if not isinstance(p, dict):
        return ""
    cands = [p.get("summary")] + [(j or {}).get("output") for j in (p.get("jobs") or []) if isinstance(j, dict)]
    for d in cands:
        if isinstance(d, dict) and str(d.get("Copied Exposure Id") or "").strip():
            return str(d["Copied Exposure Id"]).strip()
    found = []

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if re.search(r"(new|cop(y|ied)).*(account|exposure).*id", str(k), re.I) and isinstance(v, (int, str)) and str(v).strip().isdigit():
                    found.append(str(v).strip())
                else:
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(p)
    found = [f for f in found if f not in {str(x) for x in exclude}]
    return found[0] if len(set(found)) == 1 else ""


def update_account_identity(http: Http, c: Creds, eid: str, aid: str, number: str, name: str, uw: str = "") -> tuple:
    """GET the account, set its number / name (/ underwriter), backfill the branch / producer / cedant RMS insists on, PUT it."""
    url = f"{riskdata_base(c)}/exposures/{eid}/accounts/{aid}"
    g = _call(http, "GET", url, c.riskdata_key)
    acct = _json(g["text"]) if g["ok"] else None
    if not isinstance(acct, dict):
        return False, _explain(f"Could not read account {aid}", g, False)
    acct["accountNumber"], acct["accountName"] = number, name
    if uw:
        u = acct.get("underwriter") if isinstance(acct.get("underwriter"), dict) else {}
        u["underwriterName"] = uw
        acct["underwriter"] = u
    for key, idk, nmk, dflt in (("branch", "branchId", "branchName", DEFAULT_BRANCH), ("producer", "producerId", "producerName", DEFAULT_PRODUCER),
                                ("cedant", "cedantId", "cedantName", DEFAULT_CEDANT)):
        d = acct.get(key) if isinstance(acct.get(key), dict) else {}
        if d.get(idk) in (None, "", 0, "0"):
            d[idk] = dflt[0]
        if not str(d.get(nmk) or "").strip():
            d[nmk] = dflt[1]
        acct[key] = d
    r = _call(http, "PUT", url, c.riskdata_key, json.dumps(acct))
    return r["ok"], ("" if r["ok"] else _explain(f"RMS did not accept the update of account {aid}", r))


def set_policy_terms(http: Http, c: Creds, edm: str, pid: str, ld: dict, inception: str, expiry: str) -> tuple:
    """Give one policy this layer's terms (the Excel's PC_UpdatePolicyTerms)."""
    pol, g = get_policy(http, c, edm, pid)
    if pol is None:
        return False, f"Could not read policy {pid}: GET /riskmodeler/v1/policies/{pid} -> HTTP {g.status}: {g.text[:300]}"
    pol["number"] = ld["key"][:40]
    pol["inceptionDate"] = f"{inception}T00:00:00.000Z"
    pol["expirationDate"] = f"{expiry}T00:00:00.000Z"
    pol["partOf"] = float(ld["limit"] or 0)
    pol["attachmentPoint"] = float(ld["attachment"] or 0)
    pol["minDeductible"] = float(ld["min_ded"] or 0)
    pol["maxDeductible"] = float(ld["max_ded"] or 0)
    pol["blanketDeductible"] = 0
    pol["blanketLimit"] = round(float(ld["share"] or 0) / 100.0, 10)
    pol["blanketPremium"] = float(ld["premium"] or 0)
    r = _call(http, "PUT", f"https://{c.host}/riskmodeler/v1/policies/{pid}?datasource={quote(edm)}", c.riskmodeler_key, json.dumps(pol))
    return r["ok"], ("" if r["ok"] else _explain(f"RMS did not accept the terms for policy {pid}", r))


def terms_match(pol: dict, ld: dict) -> bool:
    def close(a, b):
        try:
            return abs(float(a) - float(b)) <= 1e-6 * max(1.0, abs(float(b)))
        except (TypeError, ValueError):
            return False
    return (close(pol.get("partOf"), ld["limit"] or 0) and close(pol.get("attachmentPoint"), ld["attachment"] or 0)
            and close(pol.get("blanketLimit"), round(float(ld["share"] or 0) / 100.0, 10)))


# --------------------------------------------------------------------------------------------------------------------
# the steps
# --------------------------------------------------------------------------------------------------------------------
def _step_snapshot(http, c, lr, ctx):
    eid, ld = ctx["exposure_id"], ctx["layer"]
    base = portfolio_accounts(http, c, eid, ctx["master_portfolio_id"], ctx["edm_name"])
    if not base:
        raise LayerFail("The first layer's portfolio has no account in RMS, so there is nothing to copy.")
    every = list_all_accounts(http, c, eid)
    ids = lr["ids"]
    ids["base_accounts"] = [a["id"] for a in base]
    ids["before_accounts"] = [a["id"] for a in every]
    plan, multi = [], len(base) > 1
    for i, a in enumerate(sorted(base, key=lambda x: _idkey(x["id"])), start=1):
        number = (f"{ld['key']}_{i}" if multi else ld["key"])[:40]
        plan.append({"base_id": a["id"], "old_name": a["name"], "old_number": a["number"], "new_number": number,
                     "new_name": swap_name(a["name"], ctx.get("base_layer", ""), ld["name"], number)})
    lr["plan"] = plan
    ids["accounts"] = {}
    return f"{len(base)} account(s) to copy; {len(every)} account(s) in the EDM"


def _claimed(lr):
    return {s.get("new_id") for s in lr["ids"].get("accounts", {}).values() if s.get("new_id")}


def _find_new_account(http, c, lr, ctx, pa):
    """After a copy job: the account that was not there before (preferring the number we asked for)."""
    before, base = set(lr["ids"]["before_accounts"]), set(lr["ids"]["base_accounts"])
    cands = [a for a in list_all_accounts(http, c, ctx["exposure_id"]) if a["id"] not in before and a["id"] not in base
             and a["id"] not in _claimed(lr)]
    exact = [a for a in cands if _lc(a["number"]) == _lc(pa["new_number"])]
    if len(exact) == 1:
        return exact[0]
    return cands[0] if len(cands) == 1 else None


def _submit_copy(http, c, lr, ctx, pa, s):
    """Try the routes in turn; remember which one worked. Raises LayerFail with every reply if none did."""
    rg = _rg(c, http, ctx)
    tried = s.setdefault("routes_tried", [])
    errs = s.setdefault("errors", [])
    for route in ("platform", "legacy"):
        if route in tried:
            continue
        tried.append(route)
        name = pa["new_name"] or pa["new_number"]
        res = (copy_account_platform(http, c, ctx["exposure_id"], pa["base_id"], name, pa["new_number"], rg) if route == "platform"
               else copy_account_legacy(http, c, ctx["edm_name"], pa["base_id"], name, pa["new_number"]))
        if res["ok"] and res.get("job_url"):
            s.update(route=route, job_url=res["job_url"], submitted=time.time(), bad_polls=0)
            lr["log"].append(f"Account {pa['old_number'] or pa['base_id']}: copy submitted ({route} copy)")
            return
        errs.append(_explain(f"{route} copy", res))
    raise LayerFail("RMS would not copy account " + (pa["old_number"] or pa["base_id"]) + ". " + "  |  ".join(errs))


def _step_accounts(http, c, lr, ctx):
    eid = ctx["exposure_id"]
    base = set(lr["ids"]["base_accounts"])
    state = lr["ids"].setdefault("accounts", {})
    for pa in lr["plan"]:
        s = state.setdefault(pa["base_id"], {})
        if s.get("new_id"):
            continue
        if not s.get("job_url"):
            # an earlier attempt may already have made it
            hit = next((a for a in list_all_accounts(http, c, eid) if _lc(a["number"]) == _lc(pa["new_number"])
                        and a["id"] not in base and a["id"] not in _claimed(lr)), None)
            if hit:
                s["new_id"], s["adopted"] = hit["id"], True
                lr["log"].append(f"Account {pa['new_number']} already exists (id {hit['id']}) - using it, not copying again")
                raise Wait("found an account from an earlier attempt")
            _submit_copy(http, c, lr, ctx, pa, s)
            raise Wait("copy submitted")
        r = http.get(s["job_url"], c.riskdata_key)
        status = _status_of(r.text) if r.status == 200 else "UNKNOWN"
        if status == "UNKNOWN":
            s["bad_polls"] = s.get("bad_polls", 0) + 1
            if s["bad_polls"] >= 8:
                raise LayerFail(f"The copy job for account {pa['old_number'] or pa['base_id']} cannot be read: GET {_short(s['job_url'])} "
                                f"-> HTTP {r.status}: {r.text[:300]}")
            raise Wait("copy job status unknown")
        s["bad_polls"], s["status"] = 0, status
        if status in OK_STATUS:
            nid = copied_account_id(r.text, exclude=base | set(lr["ids"]["before_accounts"]))
            if not nid or nid in base:
                found = _find_new_account(http, c, lr, ctx, pa)
                nid = found["id"] if found else ""
            if not nid:
                raise LayerFail(f"The copy job for account {pa['old_number'] or pa['base_id']} finished but I could not tell which account "
                                f"it made. Job reply: {r.text[:400]}")
            if nid in base:
                raise LayerFail("SAFETY STOP: the 'copy' is one of the original accounts. Nothing was changed.")
            s["new_id"] = nid
            lr["log"].append(f"Account {pa['old_number'] or pa['base_id']} copied -> id {nid}")
            raise Wait("copied")
        if status in BAD_STATUS:
            s["errors"] = list(s.get("errors", [])) + [f"{s.get('route')} copy job ended as {status}: {r.text[:300]}"]
            if len(s.get("routes_tried", [])) < 2:
                s.pop("job_url", None)
                lr["log"].append(f"The {s.get('route')} copy job ended as {status} - trying the other copy route")
                raise Wait("trying the other route")
            raise LayerFail(f"The copy of account {pa['old_number'] or pa['base_id']} failed. " + "  |  ".join(s["errors"]))
        if time.time() - float(s.get("submitted") or time.time()) > COPY_JOB_TIMEOUT:
            raise LayerFail(f"The copy of account {pa['old_number'] or pa['base_id']} is still {status} after "
                            f"{COPY_JOB_TIMEOUT // 60} minutes. Check the job in RMS, then retry the layer.")
        raise Wait(f"copying ({status.title() or 'queued'})")
    # every account has its copy: make sure each one carries the new name and number (and is not an original)
    now = {a["id"]: a for a in list_all_accounts(http, c, eid)}
    renamed = 0
    for pa in lr["plan"]:
        nid = state[pa["base_id"]]["new_id"]
        cur = now.get(nid)
        if cur is None:
            raise LayerFail(f"The copied account {nid} cannot be found in the EDM.")
        if cur["number"] != pa["new_number"] or cur["name"] != pa["new_name"]:
            ok, msg = update_account_identity(http, c, eid, nid, pa["new_number"], pa["new_name"])
            if not ok:
                raise LayerFail(msg)
            renamed += 1
    n_ad = sum(1 for s in state.values() if s.get("adopted"))
    return f"{len(state) - n_ad} copied" + (f", {n_ad} found from an earlier attempt" if n_ad else "") + (f", {renamed} renamed" if renamed else "")


def _step_portfolio(http, c, lr, ctx):
    eid, ids, ld = ctx["exposure_id"], lr["ids"], ctx["layer"]
    pf = portfolios_of(http, c, eid)
    by_id = {p["portfolio_id"]: p for p in pf}
    if ids.get("portfolio_id") and ids["portfolio_id"] in by_id:
        return f"portfolio {ids['portfolio_id']}"
    label = portfolio_label(ld["key"])
    for p in pf:                                                       # one an earlier attempt made?
        if p["portfolio_id"] != str(ctx["master_portfolio_id"]) and (_lc(p["number"]) == _lc(label) or _lc(p["name"]) == _lc(label)):
            ids["portfolio_id"] = p["portfolio_id"]
            return f"found the portfolio '{p['name']}' (id {p['portfolio_id']}) - using it, not creating another"
    url = f"{riskdata_base(c)}/exposures/{eid}/portfolios"
    res = _call(http, "POST", url, c.riskdata_key, json.dumps({"portfolioName": label, "portfolioNumber": label, "description": ""}))
    if not res["ok"]:
        raise LayerFail(_explain("RMS would not create the portfolio", res))
    pid = ""
    p = _json(res["text"])
    if isinstance(p, dict):
        pid = str(p.get("portfolioId") or p.get("id") or "")
    if not pid:
        loc = _location(res["headers"], c.host)
        pid = loc.rstrip("/").split("/")[-1] if loc else ""
    if not pid or not pid.isdigit():
        made = [x for x in portfolios_of(http, c, eid) if _lc(x["number"]) == _lc(label)]
        pid = made[0]["portfolio_id"] if len(made) == 1 else ""
    if not pid:
        raise LayerFail("The portfolio was created but its id could not be found. Check the EDM, then retry the layer.")
    ids["portfolio_id"] = pid
    return f"created portfolio '{label}' (id {pid})"


def _step_attach(http, c, lr, ctx):
    eid, edm, ids = ctx["exposure_id"], ctx["edm_name"], lr["ids"]
    pid, base = ids["portfolio_id"], set(ids["base_accounts"])
    if str(pid) == str(ctx["master_portfolio_id"]):
        raise LayerFail("SAFETY STOP: the layer's portfolio is the first layer's portfolio. Nothing was changed.")
    new_ids = [ids["accounts"][pa["base_id"]]["new_id"] for pa in lr["plan"]]
    cur = {a["id"] for a in portfolio_accounts(http, c, eid, pid, edm)}
    foreign = cur - base - set(new_ids)
    if foreign:
        raise LayerFail("The layer's portfolio holds account(s) that are neither the originals nor the new copies (ids "
                        + ", ".join(sorted(foreign)) + "). They were left alone and nothing was changed.")
    add = [i for i in new_ids if i not in cur]
    remove = sorted((i for i in cur if i in base), key=_idkey)           # originals linked to THIS portfolio by an earlier portfolio copy
    if not add and not remove:
        return "already correct"
    url = f"https://{c.host}/riskmodeler/v2/portfolios/{pid}/accounts?datasource={quote(edm)}"
    res = _call(http, "PUT", url, c.riskmodeler_key, json.dumps({"accountsToAdd": [int(a) for a in add], "accountsToRemove": [int(a) for a in remove]}))
    if not res["ok"]:
        raise LayerFail(_explain("RMS would not attach the copied account(s) to the portfolio", res))
    return f"{len(add)} attached" + (f", {len(remove)} original(s) unlinked from this portfolio (not deleted)" if remove else "")


def _step_terms(http, c, lr, ctx):
    eid, edm, ld = ctx["exposure_id"], ctx["edm_name"], ctx["layer"]
    changed = total = 0
    for pa in lr["plan"]:
        nid = lr["ids"]["accounts"][pa["base_id"]]["new_id"]
        pols = policies_of_account(http, c, edm, nid)
        if not pols:
            raise LayerFail(f"The copied account {nid} has no policy to put the layer terms on (GET /riskmodeler/v1/policies?q=accountId={nid} "
                            "returned none). The copy may not have included the policy.")
        for p in pols:
            total += 1
            ok, msg = set_policy_terms(http, c, edm, p["id"], ld, ctx["inception"], ctx["expiry"])
            if not ok:
                raise LayerFail(msg)
            changed += 1
        if ctx.get("uw"):                                             # underwriter initials: nice to have, never a reason to stop
            ok, msg = update_account_identity(http, c, eid, nid, pa["new_number"], pa["new_name"], ctx["uw"])
            if not ok:
                lr["log"].append("Warning (not fatal): " + msg[:300])
    return f"{total} polic{'y' if total == 1 else 'ies'} set to limit {ld['limit']:,.0f} xs {ld['attachment']:,.0f}"


def _step_verify(http, c, lr, ctx):
    """Read it back. A mismatch is reported (and shown) but does not stop the run - the analysis is still worth having."""
    eid, edm, ld, ids = ctx["exposure_id"], ctx["edm_name"], ctx["layer"], lr["ids"]
    checks = []

    def add(label, ok, detail=""):
        checks.append({"label": label, "ok": bool(ok), "detail": detail})
    members = {a["id"]: a for a in portfolio_accounts(http, c, eid, ids["portfolio_id"], edm)}
    new_ids = [ids["accounts"][pa["base_id"]]["new_id"] for pa in lr["plan"]]
    add("The layer's portfolio holds exactly the copied account(s)", set(members) == set(new_ids), f"holds {len(members)}")
    add("No original account is in the layer's portfolio", not (set(members) & set(ids["base_accounts"])))
    for pa in lr["plan"]:
        nid = ids["accounts"][pa["base_id"]]["new_id"]
        a = members.get(nid)
        add(f"Account {pa['new_number']}: name and number", bool(a) and a["number"] == pa["new_number"] and a["name"] == pa["new_name"],
            f"{a['name']} / {a['number']}" if a else "not in the portfolio")
        pols = policies_of_account(http, c, edm, nid)
        ok_terms = bool(pols)
        for p in pols:
            full, _r = get_policy(http, c, edm, p["id"])
            ok_terms = ok_terms and bool(full) and terms_match(full, ld)
        add(f"Account {pa['new_number']}: layer terms", ok_terms, "")
    base_now = {a["id"]: a for a in portfolio_accounts(http, c, eid, ctx["master_portfolio_id"], ctx["edm_name"])}
    for pa in lr["plan"]:
        a = base_now.get(pa["base_id"])
        add(f"Original account {pa['old_number'] or pa['old_name']} still in the first layer's portfolio, unchanged",
            bool(a) and a["number"] == pa["old_number"] and a["name"] == pa["old_name"])
    lr["verify"] = {"ok": all(x["ok"] for x in checks), "checks": checks}
    bad = [x["label"] for x in checks if not x["ok"]]
    if bad:
        lr["log"].append("Warning: the read-back differs from the plan: " + "; ".join(bad))
        return f"{len(checks) - len(bad)} of {len(checks)} checks passed - see the warning"
    return f"{len(checks)} checks passed"


_STEP_FNS = {"snapshot": _step_snapshot, "accounts": _step_accounts, "portfolio": _step_portfolio, "attach": _step_attach,
             "terms": _step_terms, "verify": _step_verify}


# --------------------------------------------------------------------------------------------------------------------
# the per-layer state machine
# --------------------------------------------------------------------------------------------------------------------
def new_layer_run(ld: dict) -> dict:
    return {"idx": ld["idx"], "layer": ld["name"], "account_key": ld["key"], "stage": "waiting", "step": "snapshot", "plan": [],
            "ids": {}, "pipe": None, "status": "", "verify": None, "error": "",
            "log": ["Waiting for the first layer's geocode and hazard"]}


def _fail(lr: dict, msg: str) -> dict:
    lr["stage"], lr["error"] = "failed", msg
    lr["log"].append("FAILED: " + msg)
    return lr


def advance_layer(http: Http, c: Creds, lr: dict, master: dict, ctx: dict, start_pipe, advance_pipe) -> dict:
    """One small step for one extra layer.
    master = the first layer's pipeline state; ctx = {exposure_id, edm_name, master_portfolio_id, base_layer, layer (def), uw,
    inception, expiry (yyyy-mm-dd), rg};
    start_pipe(portfolio_id) -> (pipeline state | None, error text)   starts geocode + hazard on the layer's portfolio
    advance_pipe(pipeline state) -> pipeline state                    one status check (it submits the analysis itself)."""
    st = lr["stage"]
    if st in TERMINAL_STAGES:
        return lr
    try:
        if st == "waiting":
            ms = (master or {}).get("stage")
            if ms in ("failed", "aborted"):
                return _fail(lr, "the first layer did not finish geocode + hazard, so there is nothing to copy")
            if ms not in ("held", "analysis", "done"):
                return lr
            lr["stage"], lr["step"] = "copy", "snapshot"
            lr["log"].append("The first layer's geocode + hazard are done - copying it now")
            return lr
        if st == "copy":
            step = lr["step"]
            try:
                detail = _STEP_FNS[step](http, c, lr, ctx)
            except Wait as w:
                lr["status"] = str(w)
                return lr
            lr["log"].append(f"{STEP_LABEL[step]}: {detail}")
            i = STEP_KEYS.index(step)
            if i + 1 < len(STEP_KEYS):
                lr["step"] = STEP_KEYS[i + 1]
                return lr
            pipe, err = start_pipe(lr["ids"]["portfolio_id"])
            if pipe is None:
                return _fail(lr, "the layer was copied but geocode + hazard could not be started on it. " + str(err)[:400])
            lr["pipe"], lr["stage"], lr["status"] = pipe, "pipe", "geocode + hazard submitted"
            lr["log"].append("Layer copied - geocode + hazard submitted on its portfolio (locations already done are skipped)")
            return lr
        if st == "pipe":
            pipe = advance_pipe(lr["pipe"])
            lr["pipe"] = pipe
            lr["status"] = str(pipe.get("stage"))
            if pipe.get("stage") == "done":
                lr["stage"] = "done"
                lr["log"].append("Analysis finished")
            elif pipe.get("stage") == "failed":
                return _fail(lr, "geocode + hazard / analysis failed: " + (pipe.get("log") or ["?"])[-1])
            return lr
    except LayerFail as exc:
        return _fail(lr, str(exc))
    except Exception as exc:                                          # noqa: BLE001
        return _fail(lr, f"{type(exc).__name__}: {exc}")
    return lr


def pipe_cancel_args(pipe: dict) -> tuple:
    """(status url, job id, kind) of the job a layer's pipeline is waiting on."""
    if not pipe:
        return "", "", ""
    stg = pipe.get("stage")
    if stg == "analysis":
        return pipe.get("an_status_url", ""), pipe.get("an_job_id", ""), "analysis"
    if stg == "hazard":
        return pipe.get("haz_status_url", ""), pipe.get("haz_job_id", ""), "geohaz"
    return pipe.get("geo_status_url", ""), pipe.get("geo_job_id", ""), "geohaz"


def abort_layer(http: Http, c: Creds, lr: dict, cancel) -> dict:
    """Stop this layer: ask RMS to cancel the job it is waiting on and mark it aborted. cancel(url, job_id, kind) -> (ok, msg)."""
    if lr["stage"] in TERMINAL_STAGES:
        return lr
    msg = "nothing running in RMS"
    if lr["stage"] == "copy" and lr.get("step") == "accounts":
        for s in lr["ids"].get("accounts", {}).values():
            if s.get("job_url") and not s.get("new_id"):
                _ok, msg = cancel(s["job_url"], "", "copy")
    elif lr["stage"] == "pipe":
        url, jid, kind = pipe_cancel_args(lr.get("pipe"))
        if url or jid:
            _ok, msg = cancel(url, jid, kind)
        if isinstance(lr.get("pipe"), dict):
            lr["pipe"]["stage"] = "aborted"
    lr["stage"] = "aborted"
    lr["log"].append(f"Aborted by the user ({msg})")
    return lr
