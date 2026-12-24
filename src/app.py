#!/usr/bin/env python
"""
PacificPoint DIC Quote Desk  -  RMS LOC/ACC builder, import, analysis and results in one workspace.   Build v21.9 · 24 Dec 2026

  Accounts | New quote | RMS EDMs | In-force portfolio | Settings

  New quote:   start a new quote, or choose an EDM that is already in RMS
               Quote (policy, one or more layers, underwriter notes, locations typed / pasted / mapped from an SOV)
               -> Geocode -> RMS run (import, geocode + hazard as one job, analysis; other layers copied inside RMS)
               -> Results (one tab per layer)
  RMS EDMs:    the ANV EDMs in RMS; pull results, run the analysis again, replace the locations of a bound account,
               load a new quote into the EDM, or empty it
  In-force:    the monthly in-force portfolio that Marginal Impact compares every quote against
  Settings:    RMS host, the three API keys, analysis settings, connection test

SINGLE-FILE BUILD: the helper modules (anv_ref, rms_preflight, rms_results, anv_rms, anv_layers, rms_workbook, rms_pdf, anv_store, anv_locations, anv_geo, anv_geomap, rms_results_ui, anv_ui) are embedded below as compressed text and registered as normal Python
modules at start-up, so ONLY this one file needs uploading.

Keys can live in Streamlit Secrets / environment variables (LI_API_KEY, RISKDATA_API_KEY, GROUPING_API_KEY,
INFORCE_ANALYSIS_ID, RMS_HOST); no input box is shown for a key that is already saved. Every save is verified and copied
to the shared folder (and to mirrors on this server). The quote library is stored in STORE_DIR (default: a folder in the
home directory); every account run is also saved to a timestamped folder under
/mnt/from-posit/content/anv-eq-rms-modeller/ (local fallback if that mount is unavailable). Results can be emailed as the
signed-in user (Microsoft SSO) with an account summary and attachments.
"""
import base64
from contextlib import contextmanager
import hashlib
import hmac as hmac_module
import json
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit, quote

import pandas as pd
import pydeck as pdk
import requests
import streamlit as st
from requests.adapters import HTTPAdapter

import base64 as _b64
import hashlib as _hl
import sys as _sys
import traceback as _tb
import types as _types
import zlib as _zlib

BUILD_ID = "v21.9-geo-ids"
BUILD_LABEL = "v21.9 · 24 Dec 2026"

_BUNDLED_MODULES = [
]

_LOAD_ERRORS = {}


def _load_one(_name, _blob):
    _src = _zlib.decompress(_b64.b64decode(_blob)).decode("utf-8")
    _tag = _hl.md5(_src.encode("utf-8")).hexdigest()
    _mod = _sys.modules.get(_name)
    if _mod is not None and getattr(_mod, "__bundle_loaded__", None) == _tag:
        return                                # fully loaded by an earlier rerun
    _sys.modules.pop(_name, None)             # drop any half-loaded leftover from a failed attempt
    _mod = _types.ModuleType(_name)
    _mod.__file__ = f"<bundled {_name}.py>"
    _sys.modules[_name] = _mod                # register BEFORE exec (dataclasses / cross-imports)
    try:
        exec(compile(_src, _mod.__file__, "exec"), _mod.__dict__)
    except BaseException:
        _sys.modules.pop(_name, None)         # never leave a broken module registered
        raise
    _mod.__bundle_loaded__ = _tag             # set ONLY after a clean load


for _name, _blob in _BUNDLED_MODULES:
    try:
        _load_one(_name, _blob)
    except Exception as _exc:                 # noqa: BLE001
        _LOAD_ERRORS[_name] = f"{type(_exc).__name__}: {_exc}"

TIMEOUT = 60
MAX_RETRIES = 4
from anv_ref import (LARGE_NUMBER_MAX, US_STATES, STATE_CODE_TO_NAME, STATE_NAME_TO_CODE, CONSTRUCTION, OCCUPANCY,
                     CONSTRUCTION_QUALITY, CONTENTS_DAMAGE, PLAN_IRREGULARITY, SOFT_STORY, VERTICAL_IRREGULARITY,
                     CLADDING_TYPE, SPRINKLER_TYPE, SPRINKLER_LEAKAGE, FRAME_BOLTED, ANCHORING, ENGINEERED_FOUNDATION,
                     RESOLUTION_LABELS, COARSE_RESOLUTION_FROM, RESOLUTION_COLOR, RESOLUTION_COLOR_ERROR,
                     resolution_marker_color, desc_to_code, options_list, TEXT_FIELDS, LOCATION_INPUT_DEFAULTS,
                     LARGE_NUMBER_FIELDS)


# ==========================================================================
# RMS EDM Creation + MRI Import pipeline
# Ported from modRMSImport.bas + modAWSSigV4.bas (confirmed-working VBA).
# ==========================================================================

TIMEOUT_CONNECT = 30
TIMEOUT_READ = 120
EDM_MAX_RETRIES = 3

# Confirmed defaults, ported from modRMSConfig.bas
RMS_DELIMITER = "COMMA"
RMS_DELIM_CHAR = ","
RMS_HAS_HEADERS = True
RMS_PAGE_LIMIT = 100
RMS_EDM_WAIT_SECONDS = 10
RMS_EDM_WAIT_ATTEMPTS = 60
RMS_DEFAULT_REGION = "eu-west-1"


# ==========================================================================
# AWS SigV4 signing - pure Python port of modAWSSigV4.bas's BuildS3PutHeaders
# ==========================================================================

def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def hmac_sha256(key: bytes, msg: bytes) -> bytes:
    return hmac_module.new(key, msg, hashlib.sha256).digest()


def aws_uri_encode(s: str, encode_slash: bool = True) -> str:
    """Matches AwsUriEncode in modAWSSigV4.bas."""
    safe = "" if encode_slash else "/"
    return quote(s, safe=safe + "-_.~")


def amz_date_utc_now() -> str:
    """Matches AmzDateUtcNow: YYYYMMDDTHHMMSSZ in UTC."""
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def build_s3_put_headers(upload_url: str, region: str, access_key: str,
                          secret_key: str, session_token: str, file_bytes: bytes) -> dict:
    """Pure-Python port of BuildS3PutHeaders: same canonical request / string-to-sign / signing-key chain /
    Authorization header as the confirmed-working VBA macro, for a presigned S3 PUT with
    host + x-amz-content-sha256 + x-amz-date + x-amz-security-token as the signed headers."""
    parsed = urlsplit(upload_url)
    host = parsed.netloc
    path = parsed.path or "/"

    amz_date = amz_date_utc_now()
    payload_hash = sha256_hex(file_bytes)

    canonical_uri = path  # already URL-path-safe from a presigned URL; not re-encoded, matching VBA

    canonical_headers = (
        f"host:{host}\n"
        f"x-amz-content-sha256:{payload_hash}\n"
        f"x-amz-date:{amz_date}\n"
        f"x-amz-security-token:{session_token}\n"
    )
    signed_headers = "host;x-amz-content-sha256;x-amz-date;x-amz-security-token"

    canonical_request = (
        f"PUT\n{canonical_uri}\n\n{canonical_headers}\n{signed_headers}\n{payload_hash}"
    )

    date_stamp = amz_date[:8]
    credential_scope = f"{date_stamp}/{region}/s3/aws4_request"
    hashed_canonical_request = sha256_hex(canonical_request.encode("utf-8"))

    string_to_sign = (
        f"AWS4-HMAC-SHA256\n{amz_date}\n{credential_scope}\n{hashed_canonical_request}"
    )

    k_date = hmac_sha256(("AWS4" + secret_key).encode("utf-8"), date_stamp.encode("utf-8"))
    k_region = hmac_sha256(k_date, region.encode("utf-8"))
    k_service = hmac_sha256(k_region, b"s3")
    k_signing = hmac_sha256(k_service, b"aws4_request")

    signature = hmac_sha256(k_signing, string_to_sign.encode("utf-8")).hex()

    auth_header = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )

    return {
        "x-amz-date": amz_date,
        "x-amz-content-sha256": payload_hash,
        "x-amz-security-token": session_token,
        "Authorization": auth_header,
    }


# ==========================================================================
# Verify Import + Geocode/Hazard/Analysis pipeline
# Ported from modRMSImport.bas + modLocationsHazard.bas (confirmed-working VBA).
# ==========================================================================

VERIFY_MAX_RETRIES = 3
PAGE_LIMIT = 1000


def safe_get(obj, key):
    if not isinstance(obj, dict):
        return None
    return obj.get(key)


def find_max_account_id(all_locations):
    max_acct = None
    for lw in all_locations:
        location = (lw or {}).get("location") or {}
        prop = location.get("property") or {}
        acct_id = safe_get(prop, "accountId")
        try:
            acct_id_f = float(acct_id)
        except (TypeError, ValueError):
            continue
        if max_acct is None or acct_id_f > max_acct:
            max_acct = acct_id_f
    return max_acct


class ImportVerifier:
    def __init__(self, host: str, api_key: str, verify: bool = True):
        self.host = host.strip()
        self.session = requests.Session()
        adapter = HTTPAdapter(pool_connections=8, pool_maxsize=8)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)
        clean_key = (api_key or "").strip()
        if clean_key.lower().startswith("bearer "):
            clean_key = clean_key[7:].strip()
        self.session.headers.update({"Accept": "application/json", "Authorization": clean_key})
        self.session.verify = verify

    def _get(self, url, retries=VERIFY_MAX_RETRIES):
        last_exc = None
        for attempt in range(retries):
            try:
                r = self.session.get(url, timeout=(TIMEOUT_CONNECT, TIMEOUT_READ))
                return r.status_code, r.text
            except requests.RequestException as exc:
                last_exc = str(exc)
                if attempt < retries - 1:
                    time.sleep(min(2 ** (attempt + 1), 10))
                    continue
                return 0, f"GET error: {last_exc}"
        return 0, f"GET error: {last_exc}"

    @staticmethod
    def _safe_json(text):
        try:
            return json.loads(text)
        except (ValueError, TypeError):
            return None

    def fetch_all_locations(self, exposure_id: str) -> tuple[list, str]:
        base = f"https://{self.host}/platform/riskdata/v1/exposures/{exposure_id}/locations"
        all_locations = []
        offset = 0
        while True:
            status, text = self._get(f"{base}?limit={PAGE_LIMIT}&offset={offset}")
            if status != 200:
                if offset == 0:
                    return [], f"HTTP {status}: {text[:300]}"
                break
            parsed = self._safe_json(text)
            items = parsed if isinstance(parsed, list) else []
            if not items:
                break
            all_locations.extend(items)
            if len(items) < PAGE_LIMIT:
                break
            offset += PAGE_LIMIT
            if offset > 500000:
                break
        return all_locations, ""

    def count_locations_for_latest_submission(self, exposure_id: str) -> tuple[int, str]:
        all_locations, error = self.fetch_all_locations(exposure_id)
        if error:
            return 0, error
        if not all_locations:
            return 0, ""

        max_acct = find_max_account_id(all_locations)
        if max_acct is None:
            return len(all_locations), ""

        count = 0
        for lw in all_locations:
            location = (lw or {}).get("location") or {}
            prop = location.get("property") or {}
            acct_id = safe_get(prop, "accountId")
            try:
                if float(acct_id) == max_acct:
                    count += 1
            except (TypeError, ValueError):
                continue
        return count, ""


def verify_location_count(verifier: ImportVerifier, exposure_id: str, portfolio_id: str,
                           expected_count: int) -> dict:
    actual_count, error = verifier.count_locations_for_latest_submission(exposure_id)
    if error:
        return {
            "expected": expected_count, "actual": None, "match": False, "error": error,
            "message": f"Could not verify location count: {error}",
        }
    match = actual_count == expected_count
    if match:
        message = f"All {expected_count} location(s) confirmed present in RMS."
    elif actual_count < expected_count:
        missing = expected_count - actual_count
        message = (f"Only {actual_count} of {expected_count} location(s) found in RMS "
                    f"({missing} missing) - check the import job's error/warning log for "
                    f"rejected or duplicate rows.")
    else:
        extra = actual_count - expected_count
        message = (f"RMS reports {actual_count} location(s), {extra} MORE than the "
                    f"{expected_count} submitted - this account may already have contained "
                    f"locations from a prior import.")
    return {
        "expected": expected_count, "actual": actual_count, "match": match,
        "error": "", "message": message,
    }


ANALYSIS_MAX_RETRIES = 3

TERMINAL_STATUSES = {"FINISHED", "SUCCEEDED", "COMPLETED", "FAILED", "CANCELLED", "ERROR"}
SUCCESS_STATUSES = {"FINISHED", "SUCCEEDED", "COMPLETED"}

# Live confirmed defaults, pulled directly from the source workbook's Controls!K1:M9 settings block.
CONFIRMED_DEFAULTS = {
    "model_profile_id": 1256,
    "event_rate_scheme_id": 163,
    "vintage": "RL24",
    "output_profile_id": 11,
    "currency": "USD",
    "geohaz_engine_version": "25.0",
    "geohaz_engine_type": "RL",
    "hazard_layer_name": "earthquake",
}

# The in-force portfolio analysis Marginal Impact compares against (Controls!A2). Changes about once a month -
# overwrite it in the sidebar box (or save INFORCE_ANALYSIS_ID in Secrets).
DEFAULT_INFORCE_ANALYSIS_ID = "65418"
DEFAULT_INFORCE_LONG_ID = "2667825"          # the long analysisId behind app ID 65418 (the two are interchangeable)
DEFAULT_INFORCE_NAME = "EQShake_SL_AmTrustDIC"


class RmsAnalysisApi:
    def __init__(self, host: str, api_key: str, verify: bool = True):
        self.host = host.strip()
        self.session = requests.Session()
        adapter = HTTPAdapter(pool_connections=8, pool_maxsize=8)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)
        clean_key = (api_key or "").strip()
        if clean_key.lower().startswith("bearer "):
            clean_key = clean_key[7:].strip()
        self.api_key = clean_key
        self.session.headers.update({"Accept": "application/json", "Authorization": clean_key})
        self.session.verify = verify
        self._resource_group_id = None
        self._resource_group_id_fetched = False
        self._geocode_unknown = []

    def _get(self, url, retries=ANALYSIS_MAX_RETRIES):
        last_exc = None
        for attempt in range(retries):
            try:
                r = self.session.get(url, timeout=(TIMEOUT_CONNECT, TIMEOUT_READ))
                return r.status_code, r.text
            except requests.RequestException as exc:
                last_exc = str(exc)
                if attempt < retries - 1:
                    time.sleep(min(2 ** (attempt + 1), 10))
                    continue
                return 0, f"GET error: {last_exc}"
        return 0, f"GET error: {last_exc}"

    def _post(self, url, body_json: str, extra_headers: dict | None = None, retries=ANALYSIS_MAX_RETRIES):
        headers = {"Content-Type": "application/json", "Accept": "application/json",
                   "Authorization": self.api_key}
        if extra_headers:
            headers.update(extra_headers)
        last_exc = None
        for attempt in range(retries):
            try:
                r = self.session.post(url, data=body_json.encode("utf-8"), headers=headers,
                                       timeout=(TIMEOUT_CONNECT, TIMEOUT_READ))
                return r.status_code, r.text, dict(r.headers)
            except requests.RequestException as exc:
                last_exc = str(exc)
                if attempt < retries - 1:
                    time.sleep(min(2 ** (attempt + 1), 10))
                    continue
                return 0, f"POST error: {last_exc}", {}
        return 0, f"POST error: {last_exc}", {}

    @staticmethod
    def _safe_json(text):
        try:
            return json.loads(text)
        except (ValueError, TypeError):
            return None

    def get_resource_group_id(self) -> str:
        if self._resource_group_id_fetched:
            return self._resource_group_id or ""
        self._resource_group_id_fetched = True
        self._resource_group_id = ""
        url = f"https://{self.host}/platform/tenantdata/v1/entitlements/RI-RISKMODELER/resourcegroups"
        status, text = self._get(url)
        if status == 200:
            parsed = self._safe_json(text)
            items = []
            if isinstance(parsed, list):
                items = parsed
            elif isinstance(parsed, dict):
                for k in ("resourceGroups", "items", "data"):
                    if isinstance(parsed.get(k), list):
                        items = parsed[k]
                        break
            if items and isinstance(items[0], dict):
                first = items[0]
                rgid = first.get("resourceGroupId") or first.get("id") or first.get("resourcegroupId") or ""
                self._resource_group_id = str(rgid)
        return self._resource_group_id or ""

    @staticmethod
    def _extract_job_id(status, text, headers):
        if not (200 <= status < 300):
            return ""
        job_id = ""
        parsed = RmsAnalysisApi._safe_json(text)
        if isinstance(parsed, dict):
            job_id = str(parsed.get("id") or parsed.get("jobId") or parsed.get("workflowId") or "")
        if not job_id:
            location = headers.get("Location") or headers.get("location") or ""
            if location:
                job_id = location.rstrip("/").split("/")[-1]
        return job_id

    def geocode_address(self, street, city, county, state_code, postal) -> tuple:
        """Risk Modeler's geocode of one address (it stores nothing). Unlike /li/geocode it is documented to return geoLocationCode and
        geoResolutionConfidence. -> (payload | None, error text)."""
        body = {"country": {"countryScheme": "ISO2A", "countryRmsCode": "US"},
                "streetAddress": street, "cityName": city, "admin2Name": county, "admin1Code": state_code, "postalCode": postal}
        body = {k: v for k, v in body.items() if v}
        text, status = "", 0
        for _ in range(8):
            for path in self._geocode_unknown:                       # fields RMS has already said it does not know
                node, *rest = path.split(".")
                if not rest:
                    body.pop(node, None)
                elif isinstance(body.get(node), dict):
                    body[node].pop(rest[-1], None)
            status, text, _hdr = self._post(f"https://{self.host}/riskmodeler/v1/locations/geocode", json.dumps(body), retries=1)
            payload = self._safe_json(text)
            if 200 <= status < 300 and isinstance(payload, (dict, list)):
                return payload, ""
            bad = re.search(r"recognize the field ([A-Za-z0-9_.]*[A-Za-z0-9_])", text)
            if status != 400 or not bad or bad.group(1) in self._geocode_unknown:
                break
            self._geocode_unknown.append(bad.group(1))               # leave it out and ask again
        left_out = f" (fields left out: {', '.join(self._geocode_unknown)})" if self._geocode_unknown else ""
        return None, f"Risk Modeler geocode: HTTP {status} - {text[:200]}{left_out}"

    def submit_geocode_job(self, edm_name: str, portfolio_id: str, engine_type: str,
                            engine_version: str, skip_prev_geocoded: bool) -> tuple[str, str]:
        url = f"https://{self.host}/riskmodeler/v1/portfolios/{portfolio_id}/geohaz?datasource={edm_name}"
        body = json.dumps([{
            "name": "geocode", "type": "geocode",
            "engineType": engine_type, "version": engine_version,
            "layerOptions": {
                "skipPrevGeocoded": skip_prev_geocoded,
                "aggregateTriggerEnabled": False, "geoLicenseType": "0",
            },
        }])
        resource_group_id = self.get_resource_group_id()
        extra_headers = {"x-rms-resource-group-id": resource_group_id} if resource_group_id else None
        status, text, headers = self._post(url, body, extra_headers=extra_headers)
        return self._extract_job_id(status, text, headers), text

    def submit_hazard_job(self, edm_name: str, portfolio_id: str, hazard_layer_name: str,
                           engine_type: str, engine_version: str) -> tuple[str, str]:
        url = f"https://{self.host}/riskmodeler/v1/portfolios/{portfolio_id}/geohaz?datasource={edm_name}"
        body = json.dumps([{
            "name": hazard_layer_name, "type": "hazard",
            "engineType": engine_type, "version": engine_version,
            "layerOptions": {"skipPrevHazard": False, "overrideUserDef": False},     # hazard is always re-run
        }])
        resource_group_id = self.get_resource_group_id()
        extra_headers = {"x-rms-resource-group-id": resource_group_id} if resource_group_id else None
        status, text, headers = self._post(url, body, extra_headers=extra_headers)
        return self._extract_job_id(status, text, headers), text

    def submit_geohaz_job(self, edm_name: str, portfolio_id: str, hazard_layer_name: str, engine_type: str,
                          engine_version: str, skip_prev_geocoded: bool, skip_prev_hazard: bool = False) -> tuple[str, str, bool]:
        """Only the GEOCODE step may be skipped (skip_prev_geocoded, when coordinates are sent); the HAZARD step is never skipped -
        skipPrevHazard is forced to False below whatever is passed in.
        Geocode AND hazard in ONE RMS job: the two layers go in the same request and RMS runs them in order, so there is
        one job to wait for instead of two. -> (job_id, raw response, combined). If RMS refuses the combined job, the geocode
        job alone is submitted (combined=False) and the hazard job follows it, as before."""
        url = f"https://{self.host}/riskmodeler/v1/portfolios/{portfolio_id}/geohaz?datasource={edm_name}"
        body = json.dumps([
            {"name": "geocode", "type": "geocode", "engineType": engine_type, "version": engine_version,
             "layerOptions": {"skipPrevGeocoded": skip_prev_geocoded, "aggregateTriggerEnabled": False, "geoLicenseType": "0"}},
            {"name": hazard_layer_name, "type": "hazard", "engineType": engine_type, "version": engine_version,
             "layerOptions": {"skipPrevHazard": False, "overrideUserDef": False}}])
        resource_group_id = self.get_resource_group_id()
        extra_headers = {"x-rms-resource-group-id": resource_group_id} if resource_group_id else None
        status, text, headers = self._post(url, body, extra_headers=extra_headers)
        jid = self._extract_job_id(status, text, headers)
        if jid:
            return jid, text, True
        jid2, raw2 = self.submit_geocode_job(edm_name, portfolio_id, engine_type, engine_version, skip_prev_geocoded)
        return jid2, raw2 or text, False

    def submit_analysis_job(self, edm_name: str, portfolio_id: str, model_profile_id: int,
                             event_rate_scheme_id: int, output_profile_id: int,
                             vintage: str, currency: str = "USD",
                             as_of_date: str = "2024-04-03") -> tuple[str, str]:
        url = f"https://{self.host}/riskmodeler/v2/portfolios/{portfolio_id}/process"
        body = json.dumps({
            "currency": {"code": currency, "scheme": "RMS", "asOfDate": as_of_date, "vintage": vintage},
            "globalAnalysisSettings": {
                "franchiseDeductible": False, "treatConstructionOccupancyAsUnknown": True,
            },
            "edm": edm_name, "exposureType": "PORTFOLIO",
            "modelProfileId": model_profile_id, "eventRateSchemeId": event_rate_scheme_id,
            "id": portfolio_id, "outputProfileId": output_profile_id,
        })
        resource_group_id = self.get_resource_group_id()
        extra_headers = {"x-rms-resource-group-id": resource_group_id} if resource_group_id else None
        status, text, headers = self._post(url, body, extra_headers=extra_headers)
        return self._extract_job_id(status, text, headers), text

    def _check_status_once(self, job_id: str, candidates: list, cached_status_url: str = ""):
        status_url = cached_status_url
        if not status_url:
            for candidate in candidates:
                status, text = self._get(candidate)
                if status == 200:
                    status_url = candidate
                    break
            if not status_url:
                return "UNKNOWN", "", ""
        status, text = self._get(status_url)
        parsed = self._safe_json(text)
        st_value = ""
        if isinstance(parsed, dict):
            st_value = str(parsed.get("status") or parsed.get("jobStatus") or "").upper()
        return (st_value or "UNKNOWN"), status_url, text

    def check_geocode_status(self, job_id: str, cached_status_url: str = ""):
        candidates = [
            f"https://{self.host}/platform/geohaz/v1/jobs/{job_id}",
            f"https://{self.host}/riskmodeler/v1/workflows/{job_id}",
            f"https://{self.host}/platform/v1/workflows/{job_id}",
        ]
        return self._check_status_once(job_id, candidates, cached_status_url)

    def check_hazard_status(self, job_id: str, cached_status_url: str = ""):
        return self.check_geocode_status(job_id, cached_status_url)

    def check_analysis_status(self, job_id: str, cached_status_url: str = ""):
        candidates = [
            f"https://{self.host}/riskmodeler/v1/workflows/{job_id}",
            f"https://{self.host}/platform/v1/workflows/{job_id}",
            f"https://{self.host}/riskmodeler/v2/workflows/{job_id}",
        ]
        return self._check_status_once(job_id, candidates, cached_status_url)


def is_terminal(status: str) -> bool:
    return status in TERMINAL_STATUSES


def is_success(status: str) -> bool:
    return status in SUCCESS_STATUSES


class RmsImportApi:
    """Wraps every confirmed endpoint used by GetOrCreateEDM -> ... -> SubmitImportJob -> CheckJobStatusOnce."""

    def __init__(self, host: str, api_key: str, verify: bool = True):
        self.host = host.strip()
        self.session = requests.Session()
        adapter = HTTPAdapter(pool_connections=8, pool_maxsize=8)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)
        clean_key = (api_key or "").strip()
        if clean_key.lower().startswith("bearer "):
            clean_key = clean_key[7:].strip()
        self.api_key = clean_key
        self.session.headers.update({"Accept": "application/json", "Authorization": clean_key})
        self.session.verify = verify
        self._resource_group_id = None
        self._resource_group_id_fetched = False

    # ---- low-level helpers ----

    def _get(self, url, retries=EDM_MAX_RETRIES):
        last_exc = None
        for attempt in range(retries):
            try:
                r = self.session.get(url, timeout=(TIMEOUT_CONNECT, TIMEOUT_READ))
                return r.status_code, r.text, dict(r.headers)
            except requests.RequestException as exc:
                last_exc = str(exc)
                if attempt < retries - 1:
                    time.sleep(min(2 ** (attempt + 1), 10))
                    continue
                return 0, f"GET error: {last_exc}", {}
        return 0, f"GET error: {last_exc}", {}

    def _post(self, url, body_json: str, extra_headers: dict | None = None, retries=EDM_MAX_RETRIES):
        headers = {"Content-Type": "application/json", "Accept": "application/json",
                   "Authorization": self.api_key}
        if extra_headers:
            headers.update(extra_headers)
        last_exc = None
        for attempt in range(retries):
            try:
                r = self.session.post(url, data=body_json.encode("utf-8"), headers=headers,
                                       timeout=(TIMEOUT_CONNECT, TIMEOUT_READ))
                return r.status_code, r.text, dict(r.headers)
            except requests.RequestException as exc:
                last_exc = str(exc)
                if attempt < retries - 1:
                    time.sleep(min(2 ** (attempt + 1), 10))
                    continue
                return 0, f"POST error: {last_exc}", {}
        return 0, f"POST error: {last_exc}", {}

    @staticmethod
    def _safe_json(text: str):
        try:
            return json.loads(text)
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _as_list(parsed, *keys):
        if isinstance(parsed, list):
            return parsed
        if isinstance(parsed, dict):
            for k in keys:
                v = parsed.get(k)
                if isinstance(v, list):
                    return v
        return []

    @staticmethod
    def _match_name(item, *keys):
        if not isinstance(item, dict):
            return ""
        for k in keys:
            v = item.get(k)
            if v not in (None, ""):
                return str(v)
        return ""

    @staticmethod
    def _extract_id(item, primary_key):
        if not isinstance(item, dict):
            return ""
        v = item.get(primary_key)
        if v not in (None, ""):
            return str(v)
        v = item.get("id")
        if v not in (None, ""):
            return str(v)
        return ""

    # ---- EDM ----

    def resolve_exposure_id(self, target_name: str) -> str:
        """Ported from ResolveExposureId: exact filter match on exposureName/databaseName first, else
        paginate through all exposures looking for a case-insensitive exact name match."""
        base = f"https://{self.host}/platform/riskdata/v1/exposures"
        for filter_field in ("exposureName", "databaseName"):
            filt = f"{filter_field}={quote(target_name)}"
            status, text, _ = self._get(f"{base}?filter={filt}&limit={RMS_PAGE_LIMIT}")
            if status == 200:
                parsed = self._safe_json(text)
                for item in self._as_list(parsed, "exposures", "items", "data"):
                    nm = self._match_name(item, "exposureName", "databaseName")
                    if nm.strip().lower() == target_name.strip().lower():
                        return self._extract_id(item, "exposureId")

        offset = 0
        while True:
            status, text, _ = self._get(f"{base}?limit={RMS_PAGE_LIMIT}&offset={offset}")
            if status != 200:
                break
            parsed = self._safe_json(text)
            items = self._as_list(parsed, "exposures", "items", "data")
            if not items:
                break
            for item in items:
                nm = self._match_name(item, "exposureName", "databaseName")
                if nm.strip().lower() == target_name.strip().lower():
                    return self._extract_id(item, "exposureId")
            if len(items) < RMS_PAGE_LIMIT or offset > 20000:
                break
            offset += RMS_PAGE_LIMIT
        return ""

    def create_edm(self, target_name: str, wait_callback=None) -> tuple[bool, str]:
        """Ported from CreateEDM. Returns (success, diagnostic_message)."""
        url = (f"https://{self.host}/riskmodeler/v1/datasources"
               f"?datasourcename={quote(target_name)}&operation=CREATE")
        status, text, _ = self._post(url, "")
        if status == 409:
            return True, ""
        if not (200 <= status < 300):
            return False, (f"EDM CREATE request was rejected by RMS.\nURL: {url}\n"
                            f"HTTP status: {status}\nResponse: {text}")

        for attempt in range(1, RMS_EDM_WAIT_ATTEMPTS + 1):
            if wait_callback:
                wait_callback(attempt, RMS_EDM_WAIT_ATTEMPTS, target_name)
            time.sleep(RMS_EDM_WAIT_SECONDS)
            if self.resolve_exposure_id(target_name):
                return True, ""
        if self.resolve_exposure_id(target_name):
            return True, ""
        return False, (f"RMS accepted the EDM create request (HTTP {status}), but the EDM never "
                        f"became findable afterward. Waited {RMS_EDM_WAIT_ATTEMPTS} x "
                        f"{RMS_EDM_WAIT_SECONDS}s for '{target_name}'.\nCreate response: {text}")

    def get_or_create_edm(self, target_name: str, wait_callback=None) -> tuple[str, str]:
        """Returns (exposure_id, diagnostic_message). exposure_id is '' on failure."""
        eid = self.resolve_exposure_id(target_name)
        if eid:
            return eid, ""
        ok, diag = self.create_edm(target_name, wait_callback=wait_callback)
        if not ok:
            return "", diag
        eid = self.resolve_exposure_id(target_name)
        if not eid:
            return "", (diag or "CreateEDM reported success, but the immediate follow-up lookup "
                                 f"still returned nothing for '{target_name}'.")
        return eid, ""

    # ---- Portfolio ----

    def list_portfolios(self, exposure_id: str) -> list:
        url = f"https://{self.host}/platform/riskdata/v1/exposures/{exposure_id}/portfolios"
        status, text, _ = self._get(url)
        if status == 200:
            return self._as_list(self._safe_json(text), "portfolios", "items", "data")
        return []

    @staticmethod
    def sanitize_name(name: str) -> str:
        """Strip, then keep a reasonable identifier charset."""
        return "".join(ch for ch in name.strip() if ch.isalnum() or ch in "-_. ")

    def create_portfolio(self, exposure_id: str, target_name: str, portfolio_number: str) -> str:
        url = f"https://{self.host}/platform/riskdata/v1/exposures/{exposure_id}/portfolios"
        safe_number = portfolio_number[:20]
        body = json.dumps({"portfolioName": target_name, "portfolioNumber": safe_number})
        status, text, _ = self._post(url, body)
        if not (200 <= status < 300):
            return ""
        parsed = self._safe_json(text)
        pid = self._extract_id(parsed, "portfolioId") if isinstance(parsed, dict) else ""
        if not pid:
            for _ in range(6):
                time.sleep(3)
                for item in self.list_portfolios(exposure_id):
                    nm = self._match_name(item, "portfolioName", "name")
                    if nm.strip() == target_name.strip():
                        pid = self._extract_id(item, "portfolioId")
                        break
                if pid:
                    break
        if pid:
            time.sleep(3)
        return pid

    def ensure_portfolio_by_identifier(self, exposure_id: str, account_number: str) -> str:
        safe_acct = self.sanitize_name(account_number)[:20]
        for item in self.list_portfolios(exposure_id):
            nm = self._match_name(item, "portfolioName", "name")
            num = self._match_name(item, "portfolioNumber", "number")
            if num.strip().lower() == safe_acct.strip().lower() or nm.strip().lower() == safe_acct.strip().lower():
                return self._extract_id(item, "portfolioId")
        return self.create_portfolio(exposure_id, safe_acct, safe_acct)

    # ---- Import folder + S3 upload ----

    def create_import_folder(self) -> tuple[bool, str, dict, dict]:
        """Returns (success, folder_id, acc_upload_detail, loc_upload_detail)."""
        url = f"https://{self.host}/platform/import/v1/folders"
        body = json.dumps({
            "folderType": "MRI",
            "properties": {
                "fileExtension": "csv", "delimiter": RMS_DELIMITER,
                "delimiterCharacter": RMS_DELIM_CHAR, "hasColumnHeaders": RMS_HAS_HEADERS,
                "containsHeader": RMS_HAS_HEADERS, "hasHeader": RMS_HAS_HEADERS,
            },
        })
        status, text, _ = self._post(url, body)
        if status not in (200, 201):
            body = json.dumps({"folderType": "MRI", "properties": {"fileExtension": "csv"}})
            status, text, _ = self._post(url, body)
            if status not in (200, 201):
                return False, "", {}, {}
        parsed = self._safe_json(text)
        if not isinstance(parsed, dict):
            return False, "", {}, {}
        folder_id = str(parsed.get("folderId", ""))
        upload_details = parsed.get("uploadDetails")
        if not isinstance(upload_details, dict):
            return False, "", {}, {}
        acc_upload = upload_details.get("accountsFile")
        loc_upload = upload_details.get("locationsFile")
        if not isinstance(acc_upload, dict) or not isinstance(loc_upload, dict):
            return False, "", {}, {}
        return True, folder_id, acc_upload, loc_upload

    def upload_file_to_s3(self, file_detail: dict, file_bytes: bytes) -> tuple[bool, str]:
        """Returns (success, error_message)."""
        try:
            presign = file_detail.get("presignParams")
            if not isinstance(presign, dict):
                return False, "presignParams missing from upload detail"
            access_key = base64.b64decode(presign["accessKeyId"]).decode("utf-8")
            secret_key = base64.b64decode(presign["secretAccessKey"]).decode("utf-8")
            session_token = base64.b64decode(presign["sessionToken"]).decode("utf-8")
            region = RMS_DEFAULT_REGION
            if presign.get("region"):
                region = base64.b64decode(presign["region"]).decode("utf-8") or RMS_DEFAULT_REGION

            upload_url = file_detail["uploadUrl"]
            headers = build_s3_put_headers(upload_url, region, access_key, secret_key,
                                            session_token, file_bytes)
            r = requests.put(upload_url, data=file_bytes, headers=headers,
                              timeout=(30, 600))
            if 200 <= r.status_code < 300:
                return True, ""
            return False, f"S3 PUT failed: HTTP {r.status_code} - {r.text[:300]}"
        except Exception as exc:
            return False, f"S3 upload exception: {exc}"

    # ---- Import job submission + polling ----

    def get_resource_group_id(self) -> str:
        if self._resource_group_id_fetched:
            return self._resource_group_id or ""
        self._resource_group_id_fetched = True
        self._resource_group_id = ""
        url = f"https://{self.host}/platform/tenantdata/v1/entitlements/RI-RISKMODELER/resourcegroups"
        status, text, _ = self._get(url)
        if status == 200:
            parsed = self._safe_json(text)
            items = self._as_list(parsed, "resourceGroups", "items", "data")
            if items and isinstance(items[0], dict):
                first = items[0]
                rgid = first.get("resourceGroupId") or first.get("id") or first.get("resourcegroupId") or ""
                self._resource_group_id = str(rgid)
        return self._resource_group_id or ""

    def submit_import_job(self, folder_id: str, exposure_id: str, portfolio_id: str,
                           currency: str = "USD") -> tuple[str, str]:
        """Returns (job_id, raw_response_text). job_id is '' on failure."""
        url = f"https://{self.host}/platform/import/v1/jobs"
        resource_uri = f"/platform/riskdata/v1/exposures/{exposure_id}"
        if portfolio_id:
            resource_uri += f"/portfolios/{portfolio_id}"
        body = json.dumps({
            "importType": "MRI", "resourceUri": resource_uri,
            "settings": {
                "folderId": folder_id, "delimiter": RMS_DELIMITER,
                "delimiterCharacter": RMS_DELIM_CHAR, "hasColumnHeaders": RMS_HAS_HEADERS,
                "containsHeader": RMS_HAS_HEADERS, "hasHeader": RMS_HAS_HEADERS, "currency": currency,
            },
        })
        resource_group_id = self.get_resource_group_id()
        extra_headers = {"x-rms-resource-group-id": resource_group_id} if resource_group_id else None

        raw_text = ""
        for attempt in range(4):
            status, text, headers = self._post(url, body, extra_headers=extra_headers)
            raw_text = text
            if 200 <= status < 300:
                job_id = ""
                parsed = self._safe_json(text)
                if isinstance(parsed, dict):
                    job_id = str(parsed.get("id") or parsed.get("jobId") or parsed.get("workflowId") or "")
                if not job_id:
                    location = headers.get("Location") or headers.get("location") or ""
                    if location:
                        job_id = location.rstrip("/").split("/")[-1]
                return job_id, raw_text

            resp_code = ""
            parsed = self._safe_json(text)
            if isinstance(parsed, dict):
                resp_code = str(parsed.get("code", ""))
            is_resource_id_error = ("resource id is not specified" in text.lower()) or resp_code == "INT-999"
            if is_resource_id_error and attempt < 3:
                time.sleep(5)
                continue
            return "", raw_text
        return "", raw_text

    def check_job_status_once(self, job_id: str, cached_status_url: str = "") -> tuple[str, str, str]:
        """Returns (status_string, status_url_used, raw_response_text). 'UNKNOWN' if no candidate answers 200."""
        status_url = cached_status_url
        if not status_url:
            candidates = [
                f"https://{self.host}/platform/import/v1/jobs/{job_id}",
                f"https://{self.host}/platform/v1/workflows/{job_id}",
                f"https://{self.host}/riskmodeler/v1/workflows/{job_id}",
            ]
            for candidate in candidates:
                status, text, _ = self._get(candidate)
                if status == 200:
                    status_url = candidate
                    break
            if not status_url:
                return "UNKNOWN", "", ""

        status, text, _ = self._get(status_url)
        parsed = self._safe_json(text)
        st_value = ""
        if isinstance(parsed, dict):
            for _k in ("status", "jobStatus", "state", "workflowStatus"):
                if parsed.get(_k):
                    st_value = str(parsed.get(_k)).strip().upper()
                    break
            if not st_value and isinstance(parsed.get("job"), dict):
                st_value = str(parsed["job"].get("status") or "").strip().upper()
        return (st_value or "UNKNOWN"), status_url, text


class GeocodeApi:
    def __init__(self, host, api_key, verify=True):
        self.base_url = f"https://{host}/li"
        self.session = requests.Session()
        adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)
        clean_key = (api_key or "").strip()
        if clean_key.lower().startswith("bearer "):
            clean_key = clean_key[7:].strip()
        self.session.headers.update({
            "Accept": "application/json", "Content-Type": "application/json",
            "Authorization": clean_key,
        })
        self.session.verify = verify

    def geocode(self, street, city, county, state_input, postal, version="latest"):
        """Resolves state_input (2-letter code or full name) into BOTH admin1Code and admin1Name, exactly as
        Geocode_DataTab.bas does, then sends a flat body. Returns (payload|None, http_status, error_detail|None)."""
        state_input = (state_input or "").strip()
        admin1_code, admin1_name = "", ""
        if state_input:
            upper = state_input.upper()
            if upper in STATE_CODE_TO_NAME:
                admin1_code, admin1_name = upper, STATE_CODE_TO_NAME[upper]
            elif upper in STATE_NAME_TO_CODE:
                admin1_code, admin1_name = STATE_NAME_TO_CODE[upper], state_input
            elif len(state_input) == 2:
                admin1_code = upper
            else:
                admin1_name = state_input

        body = {"countryScheme": "ISO2A", "countryCode": "US"}
        if street:
            body["streetAddress"] = street
        if city:
            body["cityName"] = city
        if county:
            body["admin2Name"] = county
        if admin1_code:
            body["admin1Code"] = admin1_code
        if admin1_name:
            body["admin1Name"] = admin1_name
        if postal:
            body["postalCode"] = str(postal)

        url = f"{self.base_url}/geocode/{version}"
        last_exc = None
        for attempt in range(MAX_RETRIES):
            try:
                response = self.session.post(url, json=body, timeout=TIMEOUT)
                if response.status_code == 200:
                    try:
                        return response.json(), 200, None
                    except ValueError:
                        return None, response.status_code, "Invalid JSON response"
                if response.status_code in (429, 500, 502, 503, 504) and attempt < MAX_RETRIES - 1:
                    time.sleep(min(2 ** (attempt + 1), 15))
                    continue
                try:
                    detail = response.json()
                except ValueError:
                    detail = response.text[:300]
                return None, response.status_code, detail
            except requests.RequestException as exc:
                last_exc = str(exc)
                if attempt < MAX_RETRIES - 1:
                    time.sleep(min(2 ** (attempt + 1), 15))
                    continue
                return None, 0, last_exc
        return None, 0, last_exc


ACC_HEADERS = [
    "ACCNTNUM","ACCNTNAME","ACCNTSTAT","UWRITRNAME","BRANCHNAME","PRODID","CEDANTID",
    "CEDANTNAME","POLICYNUM","LOBNAME","INCEPTDATE","EXPIREDATE","UNDCOVAMT","UNDCOVCUR",
    "PARTOF","PARTOFCUR","POLICYTYPE","POLICYSTAT","POLICYSTRUCTURE","MINDEDAMT","MINDEDCUR",
    "MAXDEDAMT","MAXDEDCUR","BLANDEDAMT","BLANDEDCUR","BLANLIMAMT","BLANLIMCUR",
    "BLANPREAMT","BLANPRECUR",
]

LOC_HEADERS = [
    "ACCNTNUM","LOCNUM","LOCNAME","STREETNAME","CITY","COUNTY","CRESTA","STATE","STATECODE","POSTALCODE",
    "LATITUDE","LONGITUDE","ADDRMATCH","Resolution Type",
    "GEOMATCHCODE","GEOLOCCODE","GEODATASOURCE","GEOCONFIDENCE","LOCNCODE","COUNTYCODE","SUBCRESTA","COUNTRYGEOID",
    "ADMIN1EXTGEOID","ADMIN2EXTGEOID","POSTCODEEXTGEOID","TOWNEXTGEOID","UGID","GEOPRODUCTVERSION","CNTRYSCHEME","CNTRYCODE",
    "NUMBLDGS","BLDGSCHEME","BLDGCLASS","OCCSCHEME","OCCTYPE","YEARBUILT","NUMSTORIES",
    "INCEPTDATE","EXPIREDATE","EQCV1DED","EQCV1DCUR","EQCV1VAL","EQCV1VCUR","EQCV2DED",
    "EQCV2DCUR","EQCV2VAL","EQCV2VCUR","EQCV2CVM","EQCV3DED","EQCV3DCUR","EQCV3VAL",
    "EQCV3VCUR","EQSITELIM","EQSITELCUR","EQSITEDED","EQSITEDCUR","EQCOMBINEDLIM",
    "EQCOMBINEDLCUR","EQCOMBINEDDED","EQCOMBINEDDCUR","YEARUPGRAD","FLOORAREA","CONQUAL",
    "SHAPECONF","STORYPROF","OVERPROF","CLADDING","EQSLINS","SPNKLRTYPE",
    "EQSLSUSCEPTIBILITY","FRAMEBOLT","TILTUPRET","ENGFOUND","User Defined 1",
]


def safe_num(v, default=0):
    try:
        if v in (None, ""):
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def safe_year(v):
    """Input is a 4-digit year (YYYY); RMS wants a date, so 2012 -> "1/1/2012". Blank/invalid -> "1/1/9999"."""
    n = safe_num(v, 0)
    year = int(n) if n > 1752 else 0
    return f"1/1/{year}" if year else "1/1/9999"


DEFAULT_LOB = "ANV_PacificPoint"          # every quote is this line of business, so it is not asked for


def build_acc_row(account):
    """Builds one ACC row dict, ported field-by-field from the live ACC sheet formulas (ACC!A2:AC2).
    BLANDEDCUR is intentionally left blank - the source ACC!Y2 formula contains a broken #REF!."""
    row = {h: "" for h in ACC_HEADERS}
    account_key = str(account.get("Account Key", "")).strip()

    row["ACCNTNUM"] = account_key
    row["ACCNTNAME"] = account_key
    row["ACCNTSTAT"] = "QUOTE" if account_key else ""
    row["UWRITRNAME"] = account.get("Underwriter Initials", "")
    row["POLICYNUM"] = account.get("Layer Name", "")
    row["LOBNAME"] = account.get("Line of Business") or DEFAULT_LOB
    row["INCEPTDATE"] = account.get("Inception Date")
    row["EXPIREDATE"] = account.get("Expiry Date")
    row["UNDCOVAMT"] = safe_num(account.get("Attachment"))
    row["UNDCOVCUR"] = "USD" if row["UNDCOVAMT"] not in (0, "") else ""
    row["PARTOF"] = safe_num(account.get("Policy Limit"))
    row["PARTOFCUR"] = "USD" if row["PARTOF"] not in (0, "") else ""
    row["POLICYTYPE"] = 1 if account_key else ""
    row["MINDEDAMT"] = safe_num(account.get("Min Ded"))
    row["MINDEDCUR"] = "USD" if row["MINDEDAMT"] not in (0, "") else ""
    row["MAXDEDAMT"] = safe_num(account.get("Max Ded"))
    row["MAXDEDCUR"] = "USD" if row["MAXDEDAMT"] not in (0, "") else ""
    row["BLANLIMAMT"] = safe_num(account.get("Share"))
    row["BLANLIMCUR"] = "USD" if row["BLANLIMAMT"] not in (0, "") else ""
    row["BLANPREAMT"] = safe_num(account.get("Premium"))
    row["BLANPRECUR"] = "USD" if row["BLANPREAMT"] not in (0, "") else ""
    return row


def build_loc_row(account, loc, loc_number, geocode_fields):
    """Builds one LOC row dict. `loc` is the user's typed input; `geocode_fields` is computed in the SAME pass."""
    row = {h: "" for h in LOC_HEADERS}
    account_key = str(account.get("Account Key", "")).strip()
    if not account_key:
        return row

    row["ACCNTNUM"] = account_key
    row["LOCNUM"] = loc_number
    row["LOCNAME"] = loc.get("LOCNAME", "")
    row["STREETNAME"] = loc.get("STREETNAME", "")
    row["CITY"] = loc.get("CITY", "")
    row["COUNTY"] = geocode_fields.get("County Helper", "") or ""
    row["CRESTA"] = geocode_fields.get("Cresta Zone Helper", "") or ""
    _state = str(loc.get("STATE", "") or "").strip()
    _code = STATE_NAME_TO_CODE.get(_state.upper(), _state.upper())
    row["STATECODE"] = _code if _code in STATE_CODE_TO_NAME else str(geocode_fields.get("State Helper", "") or "").strip().upper()
    # STATE = the full state name (WASHINGTON), as the manual import carries it - not only the two-letter STATECODE.
    row["STATE"] = STATE_CODE_TO_NAME.get(row["STATECODE"], "").upper()
    row["POSTALCODE"] = loc.get("ZIPCODE", "")

    row["LATITUDE"] = geocode_fields.get("Latitude")
    row["LONGITUDE"] = geocode_fields.get("Longitude")
    row["ADDRMATCH"] = geocode_fields.get("Resolution Code")
    row["Resolution Type"] = geocode_fields.get("Resolution Type", "")

    row["CNTRYSCHEME"] = "ISO2A"
    row["CNTRYCODE"] = "US"
    num_bldgs = safe_num(loc.get("Number of Buildings"), 0)
    row["NUMBLDGS"] = int(num_bldgs) if num_bldgs else 1
    row["BLDGSCHEME"] = "ATC"
    row["BLDGCLASS"] = desc_to_code(CONSTRUCTION, loc.get("Construction", ""))
    row["OCCSCHEME"] = "ATC"
    row["OCCTYPE"] = desc_to_code(OCCUPANCY, loc.get("Occupancy", ""))
    row["YEARBUILT"] = safe_year(loc.get("Year Built (YYYY)"))
    row["NUMSTORIES"] = safe_num(loc.get("Number of Stories"), "")

    row["INCEPTDATE"] = account.get("Inception Date")
    row["EXPIREDATE"] = account.get("Expiry Date")

    row["EQCV1DED"] = safe_num(loc.get("Buildings Deductible"))     # = workbook LOC!X (Data!V)
    row["EQCV1DCUR"] = "USD" if row["EQCV1DED"] else ""
    row["EQCV1VAL"] = safe_num(loc.get("Building Value"))
    row["EQCV1VCUR"] = "USD" if row["EQCV1VAL"] else ""

    row["EQCV2DED"] = safe_num(loc.get("Contents Deductible"))
    row["EQCV2DCUR"] = "USD" if row["EQCV2DED"] else ""
    row["EQCV2VAL"] = safe_num(loc.get("Contents"))
    row["EQCV2VCUR"] = "USD" if row["EQCV2VAL"] else ""
    row["EQCV2CVM"] = desc_to_code(CONTENTS_DAMAGE, loc.get("Contents Damageability Grade", ""))

    row["EQCV3DED"] = safe_num(loc.get("BI deductible"))
    row["EQCV3DCUR"] = "USD" if row["EQCV3DED"] else ""
    row["EQCV3VAL"] = safe_num(loc.get("BI"))
    row["EQCV3VCUR"] = "USD" if row["EQCV3VAL"] else ""

    row["EQSITELIM"] = safe_num(loc.get("Site Limit"))
    row["EQSITELCUR"] = "USD" if row["EQSITELIM"] else ""
    row["EQSITEDED"] = safe_num(loc.get("Site Deductible"))
    row["EQSITEDCUR"] = "USD" if row["EQSITEDED"] else ""

    row["EQCOMBINEDLIM"] = safe_num(loc.get("Combined Limit"))
    row["EQCOMBINEDLCUR"] = "USD" if row["EQCOMBINEDLIM"] else ""
    row["EQCOMBINEDDED"] = safe_num(loc.get("Combined Deductible"))
    row["EQCOMBINEDDCUR"] = "USD" if row["EQCOMBINEDDED"] else ""

    row["YEARUPGRAD"] = safe_year(loc.get("Year Upgraded (YYYY)"))
    row["FLOORAREA"] = safe_num(loc.get("Floor Area (SQ FT)"), "")
    row["CONQUAL"] = desc_to_code(CONSTRUCTION_QUALITY, loc.get("Construction Quality", ""))
    row["SHAPECONF"] = desc_to_code(PLAN_IRREGULARITY, loc.get("Plan Irregularity", ""))
    row["STORYPROF"] = desc_to_code(SOFT_STORY, loc.get("Soft Story", ""))
    row["OVERPROF"] = desc_to_code(VERTICAL_IRREGULARITY, loc.get("Vertical Irregularity", ""))
    row["CLADDING"] = desc_to_code(CLADDING_TYPE, loc.get("Cladding Type", ""))

    eqsl = str(loc.get("EQSL Y/N", "")).strip().upper()
    row["EQSLINS"] = 1 if eqsl == "Y" else (0 if eqsl == "N" else "")

    row["SPNKLRTYPE"] = desc_to_code(SPRINKLER_TYPE, loc.get("Sprinkler Type", ""))
    row["EQSLSUSCEPTIBILITY"] = desc_to_code(SPRINKLER_LEAKAGE, loc.get("EQSL  Susceptibility", ""))
    row["FRAMEBOLT"] = desc_to_code(FRAME_BOLTED, loc.get("Frame Bolted", ""))
    row["TILTUPRET"] = desc_to_code(ANCHORING, loc.get("Anchoring", ""))
    row["ENGFOUND"] = desc_to_code(ENGINEERED_FOUNDATION, loc.get("Engineered Foundation", ""))
    row["User Defined 1"] = geocode_fields.get("Cresta Zone Helper", "") or ""

    return row


def geocode_and_build(api, account, locations_df, details_api=None):
    """Single-pass pipeline: geocodes every location with a STREETNAME and builds the matching LOC row.
    details_api (RmsAnalysisApi) supplies the location code and confidence /li/geocode does not return. It never stops the build: the
    error is kept as the note on each location left without them, and after 3 failures in a row it is not called again."""
    details_fails, details_error = 0, "" if details_api is not None else "no Risk Data key is set"
    preview_rows = []
    loc_rows = []
    ok_count = 0
    total_count = 0

    for _, loc in locations_df.iterrows():
        street = str(loc.get("STREETNAME", "")).strip()
        if not street:
            continue
        total_count += 1
        loc_dict = loc.to_dict()

        payload, status, error = api.geocode(
            street, loc_dict.get("CITY", ""), loc_dict.get("COUNTY", ""),
            loc_dict.get("STATE", ""), loc_dict.get("ZIPCODE", ""),
        )

        geocode_fields = {
            "Latitude": None, "Longitude": None, "Resolution Code": None,
            "Resolution Type": "", "State Helper": "", "County Helper": "", "Cresta Zone Helper": "",
        }
        geo_info, geo_note = _geo.geo_info(None), ""

        lat = lon = None
        if status == 200 and isinstance(payload, dict):
            lat = payload.get("latitude")
            lon = payload.get("longitude")

        if status == 200 and lat is not None and lon is not None:
            res_code = payload.get("rmsGeoModelResolutionCode")
            geo_info = _geo.geo_info(payload)
            geocode_fields["Latitude"] = lat
            geocode_fields["Longitude"] = lon
            geocode_fields["Resolution Code"] = res_code
            geocode_fields["Resolution Type"] = RESOLUTION_LABELS.get(res_code, "Unrecognized code")
            geocode_fields["County Helper"] = payload.get("admin2Name", "")
            geocode_fields["Cresta Zone Helper"] = payload.get("zone1Code", "")
            state_from_api = str(payload.get("admin1Code", "")).strip().upper()
            geocode_fields["State Helper"] = state_from_api or str(loc_dict.get("STATE", "")).strip().upper()
            ok_count += 1
            if _geo.missing_details(geo_info):
                geo_note = details_error
                if not details_error:
                    details, geo_note = details_api.geocode_address(
                        street, str(loc_dict.get("CITY", "") or ""), str(loc_dict.get("COUNTY", "") or ""),
                        geocode_fields["State Helper"], str(loc_dict.get("ZIPCODE", "") or ""))
                    details_fails = details_fails + 1 if geo_note else 0
                    if details_fails >= 3:
                        details_error = geo_note
                    geo_note = geo_note or _geo.merge_details(geo_info, details, lat, lon)
        elif status == 200:
            geocode_fields["Resolution Type"] = "ERROR: HTTP 200 but no coordinates in response"
        else:
            geocode_fields["Resolution Type"] = f"ERROR: HTTP {status} - {error}"

        # Preserve supplied SOV coordinates instead of silently overwriting them with an address centroid. They are a
        # point, so they go to RMS as resolution 1 (Coordinate) - never with the address match's code, which could say
        # "postcode" for an exact point (or be blank when the address did not geocode).
        sov = False
        try:
            _src_lat = float(str(loc_dict.get("LATITUDE", "")).strip())
            _src_lon = float(str(loc_dict.get("LONGITUDE", "")).strip())
            if -90 <= _src_lat <= 90 and -180 <= _src_lon <= 180 and (_src_lat != 0 or _src_lon != 0):
                geocode_fields["Latitude"], geocode_fields["Longitude"] = _src_lat, _src_lon
                geocode_fields["Resolution Code"] = 1
                geocode_fields["Resolution Type"] = "Coordinate (from the SOV)"
                sov = True
        except (ValueError, TypeError):
            pass

        preview_rows.append({
            "STREETNAME": street, "CITY": loc_dict.get("CITY", ""),
            "STATE (typed)": loc_dict.get("STATE", ""), "ZIPCODE": loc_dict.get("ZIPCODE", ""),
            "Latitude": geocode_fields["Latitude"], "Longitude": geocode_fields["Longitude"],
            "Resolution Code": geocode_fields["Resolution Code"],
            "Resolution Type": geocode_fields["Resolution Type"],
            "State (resolved)": geocode_fields["State Helper"],
            "County (resolved)": geocode_fields["County Helper"],
            "CRESTA": geocode_fields["Cresta Zone Helper"],
            # Only deliberate points (SOV coordinates, or a pin placed by hand later) are sent to RMS. A point that came from
            # the address geocode here is left out, so RMS geocodes the address itself - the same as a run with nothing sent.
            "SOV": sov, "Include": sov,
            # what the geocoder said about its match; anv_geo.apply_to_loc puts it in the LOC file with the coordinates
            **geo_info, _geo.GEO_NOTE: geo_note,
        })

        loc_rows.append(build_loc_row(account, loc_dict, len(loc_rows) + 1, geocode_fields))

    acc_df = pd.DataFrame([build_acc_row(account)])
    loc_df = pd.DataFrame(loc_rows)
    return acc_df, loc_df, preview_rows, ok_count, total_count


def geocode_quality(preview_rows):
    """-> (failed, coarse): lists of {'row','street','why'}. 'failed' = no coordinates at all (these would go into
    the LOC file blank); 'coarse' = geocoded only to postcode / city / county level or worse."""
    failed, coarse = [], []
    for i, r in enumerate(preview_rows or [], start=1):
        if r.get("Include") is False:
            continue                                   # left out on purpose: RMS geocodes it, nothing to warn about
        lat = r.get("Latitude")
        why = str(r.get("Resolution Type") or "")
        item = {"row": i, "street": str(r.get("STREETNAME") or ""), "why": why}
        if lat is None or (isinstance(lat, float) and pd.isna(lat)):
            failed.append(item)
            continue
        try:
            code = int(r.get("Resolution Code"))
        except (TypeError, ValueError):
            continue
        if code >= COARSE_RESOLUTION_FROM:
            coarse.append(item)
    return failed, coarse



# ==========================================================================
# Non-blocking pipeline state machine (replaces blocking time.sleep polling)
#
# RMS only exposes GET-based job status endpoints, so some polling is unavoidable. advance_pipeline_once()
# performs exactly ONE non-blocking status check + stage transition and is called repeatedly by a
# st.fragment(run_every=...) block, so the rest of the page stays fully interactive meanwhile.
# ==========================================================================

def _start_analysis(api, state, model_profile_id, event_rate_scheme_id, output_profile_id, vintage):
    """Submit the analysis - or, when the quote has other layers still being copied, hold it (state 'held') so nothing runs on the
    first layer's portfolio while it is being copied: copy first, then run."""
    if state.get("hold_analysis"):
        state["stage"] = "held"
        state["log"].append("Geocode + hazard done - the analyses start once the other layers have been copied")
        return
    an_job_id, an_raw = api.submit_analysis_job(
        state["edm_name"], state["portfolio_id"], model_profile_id, event_rate_scheme_id, output_profile_id, vintage)
    if an_job_id:
        state["an_job_id"] = an_job_id
        state["stage"] = "analysis"
        state["log"].append(f"Analysis job submitted - jobId={an_job_id}")
    else:
        state["stage"] = "failed"
        state["log"].append(f"Analysis job submission failed: {an_raw[:300]}")


def advance_pipeline_once(api, state, model_profile_id, event_rate_scheme_id, output_profile_id,
                           vintage, geohaz_engine_type, geohaz_engine_version, hazard_layer_name):
    """One status check for the current stage; advances to the next stage (submitting its job) or marks
    the pipeline failed. Mutates and returns `state` (a plain dict - see new_pipeline_state)."""
    stage = state["stage"]

    if stage == "geohaz":
        status, status_url, _ = api.check_geocode_status(
            state["geo_job_id"], cached_status_url=state.get("geo_status_url", ""))
        state["geo_status"] = status
        state["geo_status_url"] = status_url
        state["log"].append(f"Geocode + hazard status: {status}")
        if is_terminal(status):
            if is_success(status):
                state["log"].append("Geocode + hazard succeeded")
                _start_analysis(api, state, model_profile_id, event_rate_scheme_id, output_profile_id, vintage)
            else:
                state["stage"] = "failed"
                state["log"].append(f"Geocode + hazard failed with status: {status}")

    elif stage == "geocode":
        status, status_url, _ = api.check_geocode_status(
            state["geo_job_id"], cached_status_url=state.get("geo_status_url", ""))
        state["geo_status"] = status
        state["geo_status_url"] = status_url
        state["log"].append(f"Geocode status: {status}")
        if is_terminal(status):
            if is_success(status):
                state["log"].append("Geocode phase succeeded")
                haz_job_id, haz_raw = api.submit_hazard_job(
                    state["edm_name"], state["portfolio_id"], hazard_layer_name,
                    geohaz_engine_type, geohaz_engine_version)
                if haz_job_id:
                    state["haz_job_id"] = haz_job_id
                    state["stage"] = "hazard"
                    state["log"].append(f"Hazard job submitted - jobId={haz_job_id}")
                else:
                    state["stage"] = "failed"
                    state["log"].append(f"Hazard job submission failed: {haz_raw[:300]}")
            else:
                state["stage"] = "failed"
                state["log"].append(f"Geocode phase failed with status: {status}")

    elif stage == "hazard":
        status, status_url, _ = api.check_hazard_status(
            state["haz_job_id"], cached_status_url=state.get("haz_status_url", ""))
        state["haz_status"] = status
        state["haz_status_url"] = status_url
        state["log"].append(f"Hazard status: {status}")
        if is_terminal(status):
            if is_success(status):
                state["log"].append("Hazard phase succeeded")
                _start_analysis(api, state, model_profile_id, event_rate_scheme_id, output_profile_id, vintage)
            else:
                state["stage"] = "failed"
                state["log"].append(f"Hazard phase failed with status: {status}")

    elif stage == "analysis":
        # keep the raw workflow response - Step 6 can mine it for the analysis id.
        status, status_url, raw = api.check_analysis_status(
            state["an_job_id"], cached_status_url=state.get("an_status_url", ""))
        state["an_raw"] = raw
        state["an_status"] = status
        state["an_status_url"] = status_url
        state["log"].append(f"Analysis status: {status}")
        if is_terminal(status):
            state["stage"] = "done" if is_success(status) else "failed"
            icon = ""
            state["log"].append(f"Analysis phase ended with status: {status}")

    return state


def new_pipeline_state(edm_name, portfolio_id, host, api_key, verify_ssl, geo_job_id, combined=False, hold_analysis=False):
    return {
        "stage": "geohaz" if combined else "geocode", "combined": bool(combined), "hold_analysis": bool(hold_analysis),
        "edm_name": edm_name, "portfolio_id": portfolio_id,
        "host": host, "api_key": api_key, "verify_ssl": verify_ssl,
        "geo_job_id": geo_job_id, "geo_status": "", "geo_status_url": "",
        "haz_job_id": "", "haz_status": "", "haz_status_url": "",
        "an_job_id": "", "an_status": "", "an_status_url": "", "an_raw": "",
        "log": [f"Geocode + hazard job submitted - jobId={geo_job_id}" if combined else f"Geocode job submitted - jobId={geo_job_id}"],
    }

# --------------------------------------------------------------------------
# Saved keys (Streamlit Secrets / environment variables) + connection test
# --------------------------------------------------------------------------
def _env_value(name):
    """(value, where). Streamlit Secrets first, then the environment variable of that name (Posit Connect: Vars tab).
    The variable name is matched ignoring upper / lower case."""
    try:
        v = st.secrets.get(name, None)
    except Exception:                                    # noqa: BLE001  (no secrets file at all)
        v = None
    if v not in (None, ""):
        return str(v), "secrets"
    v = os.environ.get(name)
    if v not in (None, ""):
        return str(v), "env"
    for k, val in os.environ.items():
        if k.upper() == name.upper() and val:
            return val, "env"
    return "", ""


def _secret(name, default=""):
    """Value from Streamlit Secrets, else an environment variable (Posit Connect 'Vars'), else `default`."""
    v, _w = _env_value(name)
    v = v.strip()
    return v if v else default


def _ckey(v):
    """Tidy a pasted key: invisible characters, surrounding quotes, a leading 'Authorization:' / 'Bearer ', and any
    stray spaces or line breaks inside it (an API key never contains whitespace)."""
    v = re.sub("[\u200b-\u200f\u2060\ufeff\u00a0]", "", v or "")
    v = v.strip().strip("\"'`").strip()
    v = re.sub(r"^authorization\s*:\s*", "", v, flags=re.I)
    v = re.sub(r"^bearer\s+", "", v, flags=re.I)
    return re.sub(r"\s+", "", v)


def _fp(k):
    """Describes a key without revealing it (length and the first / last three characters)."""
    return f"{len(k)} characters, starts '{k[:3]}', ends '{k[-3:]}'" if len(k) >= 8 else f"{len(k)} characters"


def _key_box(label, secret_name, help_text):
    """API-key control for the Settings page. A key saved as the environment variable `secret_name` (Posit Connect: Vars
    tab) is USED, and no input box is drawn for it - so a browser cannot autofill a saved login into it and quietly
    replace it. A box is shown only when there is no saved key, or when you tick 'Use a different key'. A key typed here
    is kept in ss['key_ovr'] for the session. Returns (key in use, from_saved)."""
    raw, where = _env_value(secret_name)
    saved = _ckey(raw)
    ovr = ss.setdefault("key_ovr", {})
    if saved:
        st.markdown(f"**{label}**  \n:green[●] using `{secret_name}` ({_fp(saved)})")
        if raw.strip() != saved:
            st.caption("Tidied: quotes, spaces or a 'Bearer' prefix were removed from the saved value.")
        if st.checkbox("Use a different key for this session", key=f"ovr_{secret_name}", value=bool(ovr.get(secret_name))):
            typed = _ckey(st.text_input(label + " (this session only)", type="password", key=f"typed_{secret_name}",
                                        autocomplete="off", value=ovr.get(secret_name, "")))
            ovr[secret_name] = typed
            if typed:
                return typed, False
        else:
            ovr.pop(secret_name, None)
        return saved, True
    typed = _ckey(st.text_input(label, type="password", help=help_text, key=f"typed_{secret_name}", autocomplete="off",
                                value=ovr.get(secret_name, ""),
                                placeholder=f"paste the key, or set {secret_name} as an environment variable"))
    ovr[secret_name] = typed
    if not typed:
        tok = secret_name.split("_")[0][:5]
        near = sorted(k for k in os.environ if len(tok) >= 5 and tok in k.upper() and k.upper() != secret_name.upper())
        st.caption(f":red[●] No environment variable called `{secret_name}` was found."
                   + (f" Similar names present: {', '.join('`' + k + '`' for k in near[:4])}." if near else "")
                   + " After adding it under the Vars tab, reload this page.")
    return typed, False


def _render_connection_test(host, li_key, risk_key, group_key, rg_id, inforce_id, verify):
    """One harmless call per key, so a rejected key / ID is named immediately."""
    if st.button("Test connections", key="conn_btn", width="stretch",
                 help="Makes one small call with each key (the Location Intelligence check is one test geocode) "
                      "and reports which one RMS rejects."):
        if _test_connections is None:
            st.session_state["conn_test"] = [{"name": "App", "ok": False, "detail": "RMS module did not load",
                                              "hint": "See the message on the Results step."}]
        else:
            creds = _Creds(host=host, riskdata_key=risk_key, riskmodeler_key=risk_key, grouping_key=group_key,
                           hazard_key=li_key, grouping_resource_group_id=rg_id, verify=verify)
            with _seismic_spinner("Testing each key..."):
                try:
                    st.session_state["conn_test"] = _test_connections(_Http(verify), creds, inforce_id, li_key=li_key)
                except Exception as exc:                                    # noqa: BLE001
                    st.session_state["conn_test"] = [{"name": "Connection test", "ok": False,
                                                      "detail": type(exc).__name__, "hint": str(exc)[:200]}]
    res = st.session_state.get("conn_test")
    if res:
        bad = sum(1 for r in res if r["ok"] is False)
        unsure = sum(1 for r in res if r["ok"] is None)
        if not bad and not unsure:
            st.success("All connections look good.")
        elif bad:
            st.error(f"{bad} problem(s) found.")
        else:
            st.warning("Reached RMS; one check could not be fully confirmed.")
        for r in res:
            tag = ":green[OK]" if r["ok"] is True else (":red[Failed]" if r["ok"] is False else ":orange[Unclear]")
            st.markdown(f"{tag} **{r['name']}** - {r['detail']}")
            if r.get("hint"):
                st.caption(r["hint"])


# ==========================================================================
# ANV EQ QUOTE DESK - screens
# ==========================================================================
import html as _h
import io
import uuid
import anv_rms as _A
import anv_locations as _L
import anv_geo as _geo
import anv_geomap as _geomap
from anv_layers import (layer_defs as _layer_defs, check_layers as _check_layers, blank_extra_layer as _blank_extra_layer,
                        new_layer_run as _new_layer_run, advance_layer as _advance_layer, abort_layer as _abort_layer,
                        pipe_cancel_args as _pipe_cancel_args, STEP_LABEL as _LAYER_STEP_LABEL, MAX_LAYERS as _MAX_LAYERS)
try:
    from anv_ui import location_import_panel, render_edm_browser
except Exception:                         # noqa: BLE001  (a problem here must never take down the rest of the app)
    location_import_panel = render_edm_browser = None
try:
    from rms_pdf import layer_numbers as _layer_numbers, build_multi_report_pdf as _build_multi_pdf
except Exception:                         # noqa: BLE001
    _layer_numbers = _build_multi_pdf = None

try:
    from rms_preflight import preflight as _preflight, summarize as _pf_summarize, issues_markdown as _pf_markdown
except Exception:                         # noqa: BLE001
    _preflight = _pf_summarize = _pf_markdown = None
try:
    from rms_results_ui import (render_results, render_pull_panel, summarize as _summarize_state, _CSS as _RES_CSS,
                                _kpis, _fmt as _kfmt)
    _step6_error = ""
except Exception as _exc:                 # noqa: BLE001  (results must never take down the rest of the app)
    render_results = render_pull_panel = _summarize_state = _kpis = _kfmt = None
    _RES_CSS = ""
    _step6_error = ("; ".join(f"{k}: {v}" for k, v in _LOAD_ERRORS.items())
                    or f"{type(_exc).__name__}: {_exc}\n\n" + "".join(_tb.format_exc().splitlines(True)[-6:]))
try:
    from rms_results import (Creds as _Creds, Http as _Http, test_connections as _test_connections,
                             resolve_exposure_id as _resolve_exposure_id, account_from_edm as _account_from_edm,
                             resolve_inforce_analysis as _resolve_inforce,
                             pull_locations_and_hazards as _pull_locs)
except Exception:                         # noqa: BLE001
    _Creds = _Http = _test_connections = _resolve_exposure_id = _account_from_edm = _resolve_inforce = _pull_locs = None
try:
    import anv_store as _anv_store
except Exception:                         # noqa: BLE001
    _anv_store = None

ss = st.session_state

# --------------------------------------------------------------------------
# Page + look
# --------------------------------------------------------------------------
NAVY, TEAL, GOLD = "#00183E", "#384B68", "#B7791F"   # GOLD is the amber "check this" status colour


def _page_icon():
    try:
        from PIL import Image, ImageDraw
        im = Image.new("RGB", (64, 64), NAVY)
        d = ImageDraw.Draw(im)
        d.rectangle([6, 54, 58, 58], fill="#BAC8D6")
        d.text((16, 22), "PP", fill="white")
        return im
    except Exception:                     # noqa: BLE001
        return None


import math as _wmath
import random as _wrandom



def _build_seismogram(n=900, w=720.0, mid=40.0, amp=35.0, seed=11):
    """Synthetic broadband seismogram: dead-flat pre-event line, small P onset, rising P coda, a short violent
    S-wave burst, then a long decaying coda; plus a small foreshock tremor. Deterministic (seeded)."""
    rnd = _wrandom.Random(seed)
    ys, low, mic = [], 0.0, 0.0
    ph = [rnd.uniform(0, 6.283) for _ in range(4)]
    def smooth(a, b, x):
        t = min(1.0, max(0.0, (x - a) / (b - a)));  return t * t * (3 - 2 * t)
    for i in range(n):
        t = i / (n - 1)
        # envelope ---------------------------------------------------------------------------------------------
        env = 0.0
        env += 0.015 * smooth(0.02, 0.10, t)                                  # barely-there microseism
        env += 0.20 * smooth(0.115, 0.123, t) * _wmath.exp(-(t - 0.123) * 7.0)  # P arrival: sharp, small
        env += 0.085 * smooth(0.125, 0.45, t) * (1 - smooth(0.45, 0.56, t))   # P coda, slowly building
        env += 0.17 * _wmath.exp(-((t - 0.285) / 0.022) ** 2)                   # small foreshock burst
        s = smooth(0.575, 0.60, t)                                            # S arrival: abrupt
        env += s * (0.22 + 0.78 * _wmath.exp(-((t - 0.665) / 0.050) ** 2)) * (1 - 0.0)  # main shaking
        env += s * 0.30 * _wmath.exp(-(t - 0.60) * 3.4)                         # long decaying coda
        env = min(env, 1.0)
        # carriers: P is high-frequency, S is lower-frequency and larger ---------------------------------------
        k = smooth(0.50, 0.62, t)
        f1 = 2 * _wmath.pi / (4.4 + 2.8 * k); f2 = 2 * _wmath.pi / (2.9 + 1.3 * k); f3 = 2 * _wmath.pi / (7.0 + 4.5 * k)
        wob = 1 + 0.25 * _wmath.sin(i * 0.031 + ph[3])
        carrier = (0.62 * _wmath.sin(i * f1 + ph[0]) + 0.40 * _wmath.sin(i * f2 * wob + ph[1])
                   + 0.30 * _wmath.sin(i * f3 + ph[2]))
        low = 0.72 * low + rnd.gauss(0, 0.55)                                   # coloured noise = irregular peaks
        mic = 0.90 * mic + rnd.gauss(0, 0.10)
        v = env * (carrier + (0.55 - 0.30 * k) * low) + (0.012 * mic if t < 0.115 else 0.0)
        if t < 0.115: v = 0.0 if t < 0.06 else 0.004 * mic                      # dead flat before the onset
        ys.append(v)
    peak = max(abs(y) for y in ys) or 1.0
    ys = [mid - amp * 0.96 * y / peak for y in ys]
    pts = [f"{i * w / (n - 1):.1f} {y:.1f}" for i, y in enumerate(ys)]
    return "M" + " L".join(pts), ys



_WAVE_PATH, _ = _build_seismogram()


def _seismic_markup(pct=None, label="Processing"):
    """A seismograph trace that is drawn left to right. With a measured pct the trace is revealed exactly that far; with
    no pct it sweeps continuously (and says 'Working', never an invented percentage). Nothing is drawn ahead of the pen."""
    from html import escape
    known = pct is not None
    p = int(round(max(0.0, min(100.0, float(pct or 0)))))
    value = f"{p}%" if known else "Working"
    cls = f"pp-seismogram pp-r{p}" if known else "pp-seismogram pp-live"
    return (f'<div class="{cls}" role="status" aria-label="{escape(str(label))}: {value}">'
            f'<div class="pp-wave-title"><span>{escape(str(label))}</span><strong>{value}</strong></div>'
            f'<div class="pp-wave-frame"><div class="pp-trace"><svg viewBox="0 0 720 80" preserveAspectRatio="none" '
            f'aria-hidden="true"><path class="pp-wave-ink" d="{_WAVE_PATH}"/></svg></div></div></div>')


@contextmanager
def _seismic_spinner(message):
    slot = st.empty()
    slot.markdown(_seismic_markup(label="Processing"), unsafe_allow_html=True)
    try:
        with st.spinner(message):
            yield
    finally:
        slot.empty()


st.set_page_config(page_title="PacificPoint | DIC Quote Desk", page_icon=_page_icon(), layout="wide",
                   initial_sidebar_state="collapsed")

APP_CSS = """
/* PacificPoint / ANV style: one navy for brand, text and actions; slate for secondary text; pale blue-grey surfaces.
   Colour otherwise only means status (green ok, amber check, red problem). */
.stApp { --navy:#00183E; --steel:#384B68; --slate:#5C6B83; --sky:#527699; --haze:#BAC8D6; --rule:#E3E9EF; --mist:#EEF2F7; --paper:#F6F8FB;
         --ok:#2E7D5B; --warn:#B7791F; --bad:#B23A48; background:#FFFFFF; color: var(--navy); }
.stApp, .stApp p, .stApp label, .stApp input, .stApp textarea, .stApp button, .stApp li, .stApp td, .stApp th,
.stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp div[data-baseweb] {
    font-family: "Söhne", "Soehne Buch", "Segoe UI Variable Text", "Segoe UI", -apple-system, "Helvetica Neue", Arial, sans-serif; }
#MainMenu, footer, [data-testid="stDecoration"], [data-testid="stToolbar"], [data-testid="stStatusWidget"] { display:none !important; }
header[data-testid="stHeader"] { background: transparent; height: 0; }
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="stExpandSidebarButton"] { display:none !important; }
.block-container { max-width: 1360px; padding-top: 1rem; padding-bottom: 5rem; }
h1, h2, h3, h4 { letter-spacing: -.015em; font-weight: 400; color: var(--navy); }
[data-testid="stForm"] { border: none; padding: 0; }
[data-testid="stWidgetLabel"] p { font-size: .84rem; font-weight: 500; color: var(--steel); }
[data-testid="stCaptionContainer"], .stApp small { color: var(--slate); }
:focus-visible { outline: 2px solid var(--sky) !important; outline-offset: 2px; }

/* Buttons: navy for the main action, white with a hairline for the rest; small corners as on anvpacificpoint.com */
[data-testid^="stBaseButton-primary"] { background: var(--navy); border: 1px solid var(--navy); border-radius: 4px; }
[data-testid^="stBaseButton-primary"] p, [data-testid^="stBaseButton-primary"] span { color: #fff !important; font-weight: 500; }
[data-testid^="stBaseButton-primary"]:hover { background: var(--steel); border-color: var(--steel); }
[data-testid^="stBaseButton-primary"]:disabled { background: var(--haze); border-color: var(--haze); }
[data-testid^="stBaseButton-secondary"] { background: #fff; border-radius: 4px; border: 1px solid var(--haze); }
[data-testid^="stBaseButton-secondary"] p { color: var(--navy); font-weight: 450; }
[data-testid^="stBaseButton-secondary"]:hover { border-color: var(--navy); }
[data-baseweb="input"], [data-baseweb="select"] > div, [data-baseweb="textarea"], [data-baseweb="base-input"] { border-radius: 4px !important; }
div[data-testid="stExpander"] { border: 1px solid var(--rule); border-radius: 8px; background: #fff; }
div[data-testid="stExpander"] details { border: none; }
div[data-testid="stExpander"] summary p { font-weight: 500; font-size: .92rem; color: var(--navy); }
div[data-testid="stVerticalBlockBorderWrapper"] { border-radius: 8px; border-color: var(--rule) !important; }
.stApp [data-baseweb="tag"], .stApp [data-tag] { background: var(--mist) !important; border: 1px solid var(--rule); border-radius: 4px !important; }
.stApp [data-baseweb="tag"] span, .stApp [data-baseweb="tag"] svg, .stApp [data-tag], .stApp [data-tag] * { color: var(--navy) !important; fill: var(--navy) !important; }

/* Messages: white with a coloured edge instead of a solid yellow / blue block */
[data-testid="stAlert"] > div, [data-testid="stAlertContainer"] { background: var(--paper) !important; border: 1px solid var(--rule);
    border-left: 3px solid var(--sky); border-radius: 4px; }
[data-testid="stAlert"]:has([data-testid="stAlertContentWarning"]) > div,
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentWarning"]) { border-left-color: var(--warn); }
[data-testid="stAlert"]:has([data-testid="stAlertContentError"]) > div,
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentError"]) { border-left-color: var(--bad); }
[data-testid="stAlert"]:has([data-testid="stAlertContentSuccess"]) > div,
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentSuccess"]) { border-left-color: var(--ok); }
[data-testid="stAlert"] p, [data-testid="stAlert"] [data-testid="stMarkdownContainer"] { color: var(--navy) !important; font-size: .9rem; }

/* Header: the wordmark as on the site, the desk name beside it, context and build on the right */
.topbar { display:flex; align-items:baseline; gap:14px; padding: 8px 0 14px; margin-bottom: 4px; border-bottom: 1px solid var(--rule); }
.topbar .wm { font-size: 1.65rem; font-weight: 400; letter-spacing: -.02em; color: var(--navy); line-height: 1.1; }
.topbar .wm span { color: var(--navy); }
.topbar .ttl { font-size: .95rem; font-weight: 400; color: var(--slate); }
.topbar .sp { flex: 1; }
.topbar .ctx { font-size: .82rem; color: var(--slate); }
.topbar .ver { font-size: .76rem; color: var(--haze); font-variant-numeric: tabular-nums; }

/* Main navigation: plain text tabs, the open page in navy with a navy rule under it */
[class*="st-key-nav_"] button { background: transparent !important; border: none !important; border-radius: 0 !important; box-shadow: none !important;
    min-height: 0 !important; padding: 12px 2px 0 !important; justify-content: flex-start !important; }
[class*="st-key-nav_"] button p { color: var(--slate) !important; font-size: .95rem; font-weight: 400; padding-bottom: 10px;
    border-bottom: 2px solid transparent; }
[class*="st-key-nav_"] button:hover p { color: var(--navy) !important; }
[class*="st-key-nav_"] button[kind="primary"] p, [class*="st-key-nav_"] [data-testid^="stBaseButton-primary"] p {
    color: var(--navy) !important; font-weight: 500; border-bottom-color: var(--navy); }

/* Quote steps: a quiet stepper on a pale track; the current step is a white chip */
.st-key-ws_step [data-testid="stButtonGroup"] > div, .st-key-ws_step [role="radiogroup"], .st-key-lib_flt [data-testid="stButtonGroup"] > div, .st-key-lib_flt [role="radiogroup"] { background: var(--mist); border-radius: 6px; padding: 3px; gap: 2px !important; }
.st-key-ws_step button, .st-key-lib_flt button { background: transparent !important; border: none !important; border-radius: 4px !important; box-shadow: none !important;
    padding: 6px 16px !important; min-height: 0 !important; }
.st-key-ws_step button p, .st-key-lib_flt button p { color: var(--slate) !important; font-size: .9rem; }
.st-key-ws_step button[aria-checked="true"], .st-key-ws_step [data-testid="stBaseButton-segmented_controlActive"],
.st-key-lib_flt button[aria-checked="true"], .st-key-lib_flt [data-testid="stBaseButton-segmented_controlActive"] {
    background: #fff !important; box-shadow: 0 1px 2px rgba(0,24,62,.12) !important; }
.st-key-ws_step button[aria-checked="true"] p, .st-key-ws_step [data-testid="stBaseButton-segmented_controlActive"] p,
.st-key-lib_flt button[aria-checked="true"] p, .st-key-lib_flt [data-testid="stBaseButton-segmented_controlActive"] p { color: var(--navy) !important; font-weight: 500; }

/* Page furniture */
.pg-title { font-size: 2.3rem; font-weight: 300; letter-spacing: -.025em; line-height: 1.15; color: var(--navy); margin: 22px 0 6px; }
.pg-sub { font-size: .98rem; color: var(--slate); margin-bottom: 18px; max-width: 90ch; line-height: 1.55; }
.h-sec { font-size: 1.15rem; font-weight: 400; color: var(--navy); margin: 26px 0 10px; padding-bottom: 8px; border-bottom: 1px solid var(--rule); }
.badge { display:inline-block; font-size:.78rem; font-weight:500; padding: 3px 10px; border-radius: 999px; background: var(--mist);
         color: var(--steel); vertical-align: middle; margin-left: 12px; letter-spacing: 0; }
.badge.ok { color: var(--ok); background: rgba(46,125,91,.10); } .badge.run { color: var(--steel); background: var(--mist); }
.badge.warn { color: #8A5A12; background: rgba(183,121,31,.12); } .badge.bad { color: var(--bad); background: rgba(178,58,72,.10); }
.empty { border: 1px dashed var(--haze); border-radius: 8px; padding: 34px 20px; text-align:center; margin: 10px 0 16px; background: var(--paper); }
.empty b { font-size: 1.05rem; font-weight: 500; } .empty div { color: var(--slate); margin-top: 4px; font-size: .9rem; }

/* Step tracker (RMS run) */
.trk { background: #fff; border: 1px solid var(--rule); border-radius: 8px; padding: 4px 20px; margin: 8px 0 14px; }
.trk-row { display:flex; align-items:center; gap:14px; padding: 12px 0; border-bottom: 1px solid var(--mist); }
.trk-row:last-child { border-bottom: none; }
.trk-row .dot { width: 12px; height: 12px; border-radius: 50%; border: 2px solid var(--haze); flex: none; }
.trk-row .lbl { font-weight: 500; min-width: 190px; color: var(--navy); }
.trk-row .det { font-size: .86rem; color: var(--slate); }
.trk-row.done .dot { background: var(--ok); border-color: var(--ok); }
.trk-row.fail .dot { background: var(--bad); border-color: var(--bad); }
.trk-row.warn .dot { background: var(--warn); border-color: var(--warn); }
.trk-row.act .dot { border-color: var(--navy); animation: pulse 1.6s infinite; }
.trk-row.pend .lbl { color: var(--haze); }
@keyframes pulse { 0%{box-shadow:0 0 0 0 rgba(0,24,62,.4);} 70%{box-shadow:0 0 0 8px rgba(0,24,62,0);} 100%{box-shadow:0 0 0 0 rgba(0,24,62,0);} }
.legend { font-size:.82rem; color: var(--slate); margin: 4px 0 10px; }
.legend span { display:inline-block; width:10px; height:10px; border-radius:50%; margin: 0 5px 0 14px; vertical-align:-1px; }
[data-testid="stProgressBar"] { padding-top: 6px; padding-bottom: 6px; }
[data-testid="stProgressBarTrack"] { height: 4px !important; background-color: var(--mist) !important; border-radius: 3px; overflow: hidden; }
[data-testid="stProgressBarTrack"] > div { height: 4px !important; background-color: var(--navy) !important; border-radius: 3px; }
[data-testid="stProgress"] p { font-size: .86rem; color: var(--slate); }
[data-testid="stSpinner"] { border-left: 2px solid var(--sky); padding-left: 12px; }

/* In-force line under the navigation */
.ifstrip { font-size: .84rem; color: var(--slate); margin: 10px 0 12px; padding: 8px 14px; background: var(--paper); border: 1px solid var(--rule); border-radius: 4px; }
.ifstrip b { color: var(--navy); font-weight: 500; }
[class*="st-key-q_lim_"] input, [class*="st-key-q_att_"] input, [class*="st-key-q_prem_"] input, [class*="st-key-q_mind_"] input,
[class*="st-key-q_maxd_"] input, [class*="st-key-q_xl_"][class*="_lim_"] input, [class*="st-key-q_xl_"][class*="_att_"] input,
[class*="st-key-q_xl_"][class*="_prem_"] input, [class*="st-key-q_xl_"][class*="_mind_"] input,
[class*="st-key-q_xl_"][class*="_maxd_"] input { text-align: right; font-variant-numeric: tabular-nums; }
@media (prefers-reduced-motion: reduce) { .trk-row.act .dot { animation: none; background: var(--navy); } }
@media (max-width: 760px) { .topbar { flex-wrap: wrap; } .pg-title { font-size: 1.9rem; } .trk-row .lbl { min-width: 0; } }
"""

DESIGN_CSS = """
/* Seismograph progress trace (drawn left to right as work completes) */
.pp-seismogram{border:1px solid #E3E9EF;background:#F6F8FB;border-radius:8px;padding:12px 16px 10px;margin:10px 0}
.pp-wave-title{display:flex;justify-content:space-between;gap:12px;font-size:13px;color:#5C6B83;font-weight:400}
.pp-wave-title strong{font-size:15px;font-weight:500;font-variant-numeric:tabular-nums;color:#00183E}
.pp-wave-frame{position:relative;height:84px;margin:6px 0 2px;overflow:hidden;border-top:1px solid #E3E9EF;border-bottom:1px solid #E3E9EF;
 background:repeating-linear-gradient(to right,transparent 0,transparent 35px,#EEF2F7 36px),repeating-linear-gradient(to bottom,transparent 0,transparent 20px,#F1F4F8 21px)}
.pp-trace{position:absolute;inset:0;clip-path:var(--pp-clip,inset(0 100% 0 0));transition:clip-path .45s linear}
.pp-trace svg{display:block;width:100%;height:100%}
.pp-wave-ink{fill:none;stroke:#00183E;stroke-width:1.25;stroke-linejoin:round;stroke-linecap:round;vector-effect:non-scaling-stroke}
.pp-live .pp-trace{transition:none;animation:pp-sweep 7s linear infinite}
@keyframes pp-sweep{0%{clip-path:inset(0 100% 0 0);opacity:1}86%{clip-path:inset(0 0 0 0);opacity:1}95%{clip-path:inset(0 0 0 0);opacity:0}100%{clip-path:inset(0 100% 0 0);opacity:0}}
.pp-r0{--pp-clip:inset(0 100% 0 0)}.pp-r1{--pp-clip:inset(0 99% 0 0)}.pp-r2{--pp-clip:inset(0 98% 0 0)}.pp-r3{--pp-clip:inset(0 97% 0 0)}.pp-r4{--pp-clip:inset(0 96% 0 0)}.pp-r5{--pp-clip:inset(0 95% 0 0)}.pp-r6{--pp-clip:inset(0 94% 0 0)}.pp-r7{--pp-clip:inset(0 93% 0 0)}.pp-r8{--pp-clip:inset(0 92% 0 0)}.pp-r9{--pp-clip:inset(0 91% 0 0)}.pp-r10{--pp-clip:inset(0 90% 0 0)}.pp-r11{--pp-clip:inset(0 89% 0 0)}.pp-r12{--pp-clip:inset(0 88% 0 0)}.pp-r13{--pp-clip:inset(0 87% 0 0)}.pp-r14{--pp-clip:inset(0 86% 0 0)}.pp-r15{--pp-clip:inset(0 85% 0 0)}.pp-r16{--pp-clip:inset(0 84% 0 0)}.pp-r17{--pp-clip:inset(0 83% 0 0)}.pp-r18{--pp-clip:inset(0 82% 0 0)}.pp-r19{--pp-clip:inset(0 81% 0 0)}.pp-r20{--pp-clip:inset(0 80% 0 0)}.pp-r21{--pp-clip:inset(0 79% 0 0)}.pp-r22{--pp-clip:inset(0 78% 0 0)}.pp-r23{--pp-clip:inset(0 77% 0 0)}.pp-r24{--pp-clip:inset(0 76% 0 0)}.pp-r25{--pp-clip:inset(0 75% 0 0)}.pp-r26{--pp-clip:inset(0 74% 0 0)}.pp-r27{--pp-clip:inset(0 73% 0 0)}.pp-r28{--pp-clip:inset(0 72% 0 0)}.pp-r29{--pp-clip:inset(0 71% 0 0)}.pp-r30{--pp-clip:inset(0 70% 0 0)}.pp-r31{--pp-clip:inset(0 69% 0 0)}.pp-r32{--pp-clip:inset(0 68% 0 0)}.pp-r33{--pp-clip:inset(0 67% 0 0)}.pp-r34{--pp-clip:inset(0 66% 0 0)}.pp-r35{--pp-clip:inset(0 65% 0 0)}.pp-r36{--pp-clip:inset(0 64% 0 0)}.pp-r37{--pp-clip:inset(0 63% 0 0)}.pp-r38{--pp-clip:inset(0 62% 0 0)}.pp-r39{--pp-clip:inset(0 61% 0 0)}.pp-r40{--pp-clip:inset(0 60% 0 0)}.pp-r41{--pp-clip:inset(0 59% 0 0)}.pp-r42{--pp-clip:inset(0 58% 0 0)}.pp-r43{--pp-clip:inset(0 57% 0 0)}.pp-r44{--pp-clip:inset(0 56% 0 0)}.pp-r45{--pp-clip:inset(0 55% 0 0)}.pp-r46{--pp-clip:inset(0 54% 0 0)}.pp-r47{--pp-clip:inset(0 53% 0 0)}.pp-r48{--pp-clip:inset(0 52% 0 0)}.pp-r49{--pp-clip:inset(0 51% 0 0)}.pp-r50{--pp-clip:inset(0 50% 0 0)}.pp-r51{--pp-clip:inset(0 49% 0 0)}.pp-r52{--pp-clip:inset(0 48% 0 0)}.pp-r53{--pp-clip:inset(0 47% 0 0)}.pp-r54{--pp-clip:inset(0 46% 0 0)}.pp-r55{--pp-clip:inset(0 45% 0 0)}.pp-r56{--pp-clip:inset(0 44% 0 0)}.pp-r57{--pp-clip:inset(0 43% 0 0)}.pp-r58{--pp-clip:inset(0 42% 0 0)}.pp-r59{--pp-clip:inset(0 41% 0 0)}.pp-r60{--pp-clip:inset(0 40% 0 0)}.pp-r61{--pp-clip:inset(0 39% 0 0)}.pp-r62{--pp-clip:inset(0 38% 0 0)}.pp-r63{--pp-clip:inset(0 37% 0 0)}.pp-r64{--pp-clip:inset(0 36% 0 0)}.pp-r65{--pp-clip:inset(0 35% 0 0)}.pp-r66{--pp-clip:inset(0 34% 0 0)}.pp-r67{--pp-clip:inset(0 33% 0 0)}.pp-r68{--pp-clip:inset(0 32% 0 0)}.pp-r69{--pp-clip:inset(0 31% 0 0)}.pp-r70{--pp-clip:inset(0 30% 0 0)}.pp-r71{--pp-clip:inset(0 29% 0 0)}.pp-r72{--pp-clip:inset(0 28% 0 0)}.pp-r73{--pp-clip:inset(0 27% 0 0)}.pp-r74{--pp-clip:inset(0 26% 0 0)}.pp-r75{--pp-clip:inset(0 25% 0 0)}.pp-r76{--pp-clip:inset(0 24% 0 0)}.pp-r77{--pp-clip:inset(0 23% 0 0)}.pp-r78{--pp-clip:inset(0 22% 0 0)}.pp-r79{--pp-clip:inset(0 21% 0 0)}.pp-r80{--pp-clip:inset(0 20% 0 0)}.pp-r81{--pp-clip:inset(0 19% 0 0)}.pp-r82{--pp-clip:inset(0 18% 0 0)}.pp-r83{--pp-clip:inset(0 17% 0 0)}.pp-r84{--pp-clip:inset(0 16% 0 0)}.pp-r85{--pp-clip:inset(0 15% 0 0)}.pp-r86{--pp-clip:inset(0 14% 0 0)}.pp-r87{--pp-clip:inset(0 13% 0 0)}.pp-r88{--pp-clip:inset(0 12% 0 0)}.pp-r89{--pp-clip:inset(0 11% 0 0)}.pp-r90{--pp-clip:inset(0 10% 0 0)}.pp-r91{--pp-clip:inset(0 9% 0 0)}.pp-r92{--pp-clip:inset(0 8% 0 0)}.pp-r93{--pp-clip:inset(0 7% 0 0)}.pp-r94{--pp-clip:inset(0 6% 0 0)}.pp-r95{--pp-clip:inset(0 5% 0 0)}.pp-r96{--pp-clip:inset(0 4% 0 0)}.pp-r97{--pp-clip:inset(0 3% 0 0)}.pp-r98{--pp-clip:inset(0 2% 0 0)}.pp-r99{--pp-clip:inset(0 1% 0 0)}.pp-r100{--pp-clip:inset(0 0% 0 0)}
@media(prefers-reduced-motion:reduce){.pp-live .pp-trace{animation:none;clip-path:inset(0 0 0 0)}.pp-trace{transition:none}}
"""
st.markdown(f"<style>{APP_CSS}{_RES_CSS}{DESIGN_CSS}</style>", unsafe_allow_html=True)

# --------------------------------------------------------------------------
# Library
# --------------------------------------------------------------------------
if _anv_store is None:
    st.error("The quote library module failed to load, so nothing can be saved.")
    st.stop()


@st.cache_resource(show_spinner=False)
def _get_store(folder: str):
    return _anv_store.Store(folder or None)


STORE = _get_store(_secret("STORE_DIR"))


@st.cache_resource(show_spinner=False)
def _get_archive(share_dir: str, local_dir: str):
    """Timestamped run folders: the Posit output share when it is writable, else a local folder."""
    return _anv_store.Archive(share_dir or None, local_dir)


ARCHIVE = _get_archive(_secret("ARCHIVE_DIR"), str(STORE.path.parent / "runs"))



# --------------------------------------------------------------------------
# Library durability. Every save is verified and copied to the shared folder AND to mirrors on this server; on every
# start / library view / open, the database is rebuilt from whichever copy survived. Best-effort, never raises.
# --------------------------------------------------------------------------
def _sync_library(force: bool = False, only: str | None = None) -> dict:
    """Bring the database and every copy level, newest winning. Throttled to once every 30 s unless forced."""
    now = time.time()
    if not force and not only and now - ss.get("_sync_at", 0) < 30:
        return ss.get("sync_report") or {}
    try:
        if not only and not ARCHIVE.legacy_done() and now - ss.get("_legacy_try", 0) > 600:
            ss["_legacy_try"] = now                                   # older per-run folders: merged once, then marked
            try:
                ss["legacy_report"] = STORE.import_legacy(ARCHIVE)
                ARCHIVE.mark_legacy_done()
            except Exception as exc:                                  # noqa: BLE001
                ss["legacy_report"] = {"error": f"{type(exc).__name__}: {exc}"}
        rep = STORE.sync(ARCHIVE, only=only)
    except Exception as exc:                                          # noqa: BLE001
        rep = {"errors": [f"{type(exc).__name__}: {exc}"], "state": {}, "share": ARCHIVE.on_share, "unreadable": []}
    ss.setdefault("vault_state", {}).update(rep.get("state") or {})
    if not only:
        ss["_sync_at"] = now
        ss["sync_report"] = rep
    return rep


def _storage_banner(with_backup: bool = False) -> None:
    """Plain-English warnings when results are not as safe as they should be."""
    if not ARCHIVE.on_share:
        n = len(ARCHIVE.local_roots)
        st.warning(f"The shared folder is not usable, so results are being kept on this server only ({n} cop"
                   f"{'y' if n == 1 else 'ies'} in separate folders). That is fine day to day, but they can be lost if the "
                   "server's storage is cleared. Open **Storage health** on the Accounts page for the exact reason, and "
                   "download a backup file to be safe.")
        if with_backup:
            try:
                st.download_button("Download a backup of everything now", data=STORE.export_all(), key="bk_dl_banner",
                                   file_name=f"ANV_quote_library_{datetime.now():%Y%m%d_%H%M}.json",
                                   mime="application/json")
            except Exception:                                         # noqa: BLE001
                pass
    elif ARCHIVE.share_suspect:
        st.warning(f"The shared folder `{ARCHIVE.share_root}` did not exist and had to be created, and it does not sit on "
                   "a mounted drive. If the share is not mounted, saved results are only on this server.")
    if not STORE.durable:
        st.warning(f"The library database is in a {STORE.kind_note}. Results are also copied to other folders, but set "
                   "STORE_DIR to a permanent folder.")


def _save_badge() -> str:
    si = ss.get("save_info")
    if not si:
        return ""
    if not si.get("ok"):
        return '<span class="badge bad">Not saved</span>'
    if si.get("shared"):
        return f'<span class="badge ok">Saved {si["t"]} &middot; shared folder</span>'
    return f'<span class="badge warn">Saved {si["t"]} &middot; this server only</span>'


# --------------------------------------------------------------------------
# In-force portfolio registry: one entry per month ("as at" date), so the monthly in-force analysis is picked from a
# list instead of retyped. Saved in the shared run folder (so everyone sees it) and mirrored on this server.
# The short app ID (e.g. 65418) and the long analysis ID (e.g. 2667825) are interchangeable; once both are known
# the LONG one is what the pipeline uses, so no search is ever needed.
# --------------------------------------------------------------------------
INFORCE_FILE = "inforce_registry.json"


def _inforce_paths(write: bool = False) -> list:
    if write:
        try:
            ARCHIVE.refresh()                                   # the share can come and go
        except Exception:                                       # noqa: BLE001
            pass
    out = []
    roots = [ARCHIVE.root] + list(getattr(ARCHIVE, "local_roots", [])) + [STORE.path.parent]
    for r in roots:
        p = Path(r) / INFORCE_FILE
        if p not in out:
            out.append(p)
    return out


def _inforce_load() -> dict:
    """Newest copy wins (every copy is written together)."""
    best = {"months": {}, "updated": ""}
    for p in _inforce_paths():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:                                       # noqa: BLE001
            continue
        if not isinstance(d, dict) or not isinstance(d.get("months"), dict):
            continue
        if str(d.get("updated", "")) >= best["updated"]:
            best = {"months": d["months"], "updated": str(d.get("updated", ""))}
    best["months"] = {k: m for k, m in best["months"].items()
                      if isinstance(m, dict) and str(m.get("id", "")).isdigit() and m.get("as_at") == k}
    return best


def _inforce_save(reg: dict) -> int:
    """Write the registry everywhere it can go. Returns how many copies were written."""
    reg["updated"] = datetime.now().isoformat(timespec="seconds")
    blob = json.dumps({"months": reg["months"], "updated": reg["updated"]}, indent=2)
    wrote = 0
    for p in _inforce_paths(write=True):
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(p.name + ".tmp")
            tmp.write_text(blob, encoding="utf-8")
            os.replace(tmp, p)
            wrote += 1
        except Exception:                                       # noqa: BLE001
            continue
    return wrote


def _inforce_default_meta(default_id: str) -> dict:
    """The standing default. 65418 and 2667825 are the same analysis, so either one gives both."""
    d = re.sub(r"\D", "", str(default_id or "")) or DEFAULT_INFORCE_ANALYSIS_ID
    if d in (DEFAULT_INFORCE_ANALYSIS_ID, DEFAULT_INFORCE_LONG_ID):
        return {"as_at": "", "id": d, "app_id": DEFAULT_INFORCE_ANALYSIS_ID, "analysis_id": DEFAULT_INFORCE_LONG_ID,
                "name": DEFAULT_INFORCE_NAME, "default": True}
    long_ = len(d) >= 7
    return {"as_at": "", "id": d, "app_id": "" if long_ else d, "analysis_id": d if long_ else "", "name": "",
            "default": True}


def _inforce_effective_id(meta: dict) -> str:
    """The ID the pipeline uses: the long analysis ID whenever it is known (no search), else the short one."""
    return str(meta.get("analysis_id") or meta.get("id") or "")


def _inforce_ids(meta: dict) -> set:
    return {str(meta.get(k)) for k in ("id", "app_id", "analysis_id") if meta and meta.get(k)}


def _fmt_asat(iso: str) -> str:
    try:
        return date.fromisoformat(iso).strftime("%d/%m/%Y")
    except Exception:                                           # noqa: BLE001
        return iso or ""


def _inforce_label(meta: dict) -> str:
    ident = meta.get("analysis_id") or meta.get("app_id") or meta.get("id") or ""
    if meta.get("default"):
        return f"Default  -  {ident}"
    return f"As at {_fmt_asat(meta.get('as_at', ''))}  -  {ident}"


def _inforce_describe(meta: dict) -> str:
    bits = [f"as at {_fmt_asat(meta['as_at'])}" if meta.get("as_at") else "default"]
    if meta.get("app_id"):
        bits.append(f"app ID {meta['app_id']}")
    if meta.get("analysis_id"):
        bits.append(f"analysis {meta['analysis_id']}")
    if not meta.get("app_id") and not meta.get("analysis_id") and meta.get("id"):
        bits.append(f"ID {meta['id']}")
    if meta.get("name"):
        bits.append(meta["name"])
    return "  |  ".join(bits)


def _inforce_state():
    """Which entry is selected. Runs BEFORE the picker widget is drawn, so every part of the page agrees."""
    reg = ss["inforce_reg"]
    def_meta = _inforce_default_meta(_secret("INFORCE_ANALYSIS_ID") or DEFAULT_INFORCE_ANALYSIS_ID)
    opts = [m["as_at"] for m in sorted(reg["months"].values(), key=lambda m: m["as_at"], reverse=True)] + ["default"]
    if "inforce_pick_req" in ss:                              # set by 'Check and save' / 'Remove'
        ss["inforce_pick"] = ss.pop("inforce_pick_req")
    if ss.get("inforce_pick") not in opts:                    # first visit, or the widget was not drawn last run
        ss["inforce_pick"] = ss.get("inforce_sel") if ss.get("inforce_sel") in opts else opts[0]
    ss["inforce_sel"] = ss["inforce_pick"]
    meta = def_meta if ss["inforce_pick"] == "default" else reg["months"][ss["inforce_pick"]]
    return reg, def_meta, opts, meta


def _inforce_check(host: str, risk_key: str, verify: bool, raw_id: str):
    """Look the ID up in RMS (as an app ID or a long analysis ID). -> (hit dict | None, error text)."""
    if _resolve_inforce is None or _Creds is None:
        return None, "The RMS module did not load, so the ID could not be checked."
    try:
        creds = _Creds(host=host, riskdata_key=risk_key, riskmodeler_key=risk_key, verify=verify)
        return _resolve_inforce(_Http(verify), creds, raw_id, strict=True), ""
    except Exception as exc:                                    # noqa: BLE001
        return None, str(exc)


def _inforce_add(reg: dict, host: str, risk_key: str, verify: bool, as_at: date, raw_id: str, skip_check: bool):
    """Validate and store one month. -> (level, message, saved_key | None)."""
    raw_id = re.sub(r"[\s,._']", "", (raw_id or ""))
    if not raw_id.isdigit():
        return "error", "Enter the analysis ID as a number - the long analysis ID (e.g. 2667825) or the app ID (e.g. 65418).", None
    long_ = len(raw_id) >= 7
    entry = {"as_at": as_at.isoformat(), "id": raw_id, "app_id": "" if long_ else raw_id,
             "analysis_id": raw_id if long_ else "", "name": "", "checked": False,
             "saved": datetime.now().isoformat(timespec="seconds")}
    note = ""
    if skip_check:
        note = "Saved without checking."
    elif not risk_key:
        note = "Saved, but not checked: the Risk Data key is not set, so the ID could not be verified against RMS."
    else:
        hit, err = _inforce_check(host, risk_key, verify, raw_id)
        if not hit:
            return "error", ((err.split(chr(10))[0].rstrip(". ")) or "RMS could not find that analysis") + \
                ". Nothing was saved. Tick 'Save without checking' to keep it anyway.", None
        entry.update(analysis_id=str(hit.get("analysisId") or entry["analysis_id"]),
                     app_id=str(hit.get("appAnalysisId") or entry["app_id"]),
                     name=str(hit.get("analysisName") or ""), checked=True)
    clash = [m for k, m in reg["months"].items()
             if k != entry["as_at"] and _inforce_ids(m) & _inforce_ids(entry)]
    if _inforce_ids(_inforce_default_meta(_secret("INFORCE_ANALYSIS_ID") or DEFAULT_INFORCE_ANALYSIS_ID)) \
            & _inforce_ids(entry):
        clash.append({"as_at": "", "default": True})
    existed = entry["as_at"] in reg["months"]
    reg["months"][entry["as_at"]] = entry
    wrote = _inforce_save(reg)
    msg = f"{'Updated' if existed else 'Added'}: {_inforce_describe(entry)}. "
    if note:
        msg += note + " "
    if wrote == 0:
        msg += "Warning: could not write the list to disk, so it will be lost when the app restarts. "
    level = "success"
    if clash:
        level = "warning"
        msg += ("Note: this is the same analysis as " +
                ", ".join("the default" if m.get("default") else _fmt_asat(m["as_at"]) for m in clash) +
                " - if this month has a new in-force portfolio, enter its new ID.")
    return level, msg, entry["as_at"]


def _inforce_learn(state) -> None:
    """After a successful pull we know the long ID RMS used - remember it so the next run never has to search."""
    try:
        pid = str(((state or {}).get("group") or {}).get("portfolio_id") or "")
        meta = INFORCE
        if not pid.isdigit() or meta.get("default") or meta.get("analysis_id") == pid:
            return
        reg = ss["inforce_reg"]
        if meta.get("as_at") in reg["months"]:
            reg["months"][meta["as_at"]]["analysis_id"] = pid
            _inforce_save(reg)
    except Exception:                                           # noqa: BLE001
        pass

SECTION_STEPS = ["1 · Quote", "2 · Geocode", "3 · RMS run", "4 · Results"]
S_QUOTE, S_GEO, S_RUN, S_RES = SECTION_STEPS
WS_KEYS = ["acc_df", "loc_df", "preview_rows", "geo_failed", "geo_coarse", "rms_import_job", "verify_result",
           "verify_override", "pipeline_state", "res_state", "res_error", "preflight_issues", "auto_pull",
           "launch_error", "allow_ungeocoded", "import_log", "run_stamp", "arch_hash", "save_info", "persist_token",
           "open_notice", "_persist_retry_at", "em_eml", "em_open", "em_result", "update_ctx", "update_rms_df",
           "files_sig", "import_notice", "layer_runs", "auto_pull_layers", "abort_msg", "run_busy", "target_edm",
           "multi_pdf", "edm_probe", "_rg_id", "_cleanup_count", "val_check"] + [
    "geo_sel", "geo_ev", "geo_msg", "geo_undo", "geo_sid", "geo_done", "geo_focus", "geo_focus_req", "geo_from_map"]
GEO_STATE_KEYS = ["geo_sel", "geo_ev", "geo_msg", "geo_undo", "geo_sid", "geo_done", "geo_focus", "geo_focus_req", "geo_from_map"]


def _qp_id(value: str = "") -> None:
    try:
        if value:
            st.query_params["id"] = value
        elif "id" in st.query_params:
            del st.query_params["id"]
    except Exception:                     # noqa: BLE001
        pass


def _blank_draft() -> dict:
    return {
        "account": {"Account Key": "", "Layer Name": "", "Underwriter Initials": "", "Line of Business": DEFAULT_LOB,
                    "Inception Date": date.today().isoformat(),
                    "Expiry Date": (date.today() + timedelta(days=365)).isoformat(),
                    "Share %": 100.0, "Premium": 0, "Policy Limit": 0, "Attachment": 0, "Min Ded": 0, "Max Ded": 0},
        "extra_layers": [],
        "eqsl_mode": "Exclude all",                 # EQSL is off unless chosen (or the locations loaded say Y)
        "uw_notes": "",
        "locations": [LOCATION_INPUT_DEFAULTS.copy()],
    }


def _loc_frame(records) -> pd.DataFrame:
    """Saved location rows -> a DataFrame with exactly the editor's columns and sensible types."""
    df = pd.DataFrame(records or [])
    for col, default in LOCATION_INPUT_DEFAULTS.items():
        if col not in df.columns:
            df[col] = default
    df = df[list(LOCATION_INPUT_DEFAULTS)]
    for col, default in LOCATION_INPUT_DEFAULTS.items():
        if isinstance(default, str):
            df[col] = df[col].fillna(default).astype(str).replace({"nan": default, "None": default})
        else:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(default)
    if df.empty:
        df = pd.DataFrame([LOCATION_INPUT_DEFAULTS.copy()])
    return df.reset_index(drop=True)


def _rms_account(a: dict) -> dict:
    inc = date.fromisoformat(a["Inception Date"])
    exp = date.fromisoformat(a["Expiry Date"])
    return {
        "Account Key": a["Account Key"], "Layer Name": a["Layer Name"],
        "Inception Date": inc.strftime("%m/%d/%Y"), "Expiry Date": exp.strftime("%m/%d/%Y"),
        "Underwriter Initials": a["Underwriter Initials"], "Line of Business": a["Line of Business"],
        "Premium": a["Premium"], "Policy Limit": a["Policy Limit"], "Attachment": a["Attachment"],
        "Min Ded": a["Min Ded"], "Max Ded": a["Max Ded"], "Share": float(a["Share %"]) / 100.0, "EQSL Y/N": "N",
    }


def _edm_default(account_key: str) -> str:
    return f"EDM-ANV_{account_key.strip()}_Y{datetime.now().strftime('%y')}" if account_key.strip() else ""


def _draft_tiv(draft) -> float:
    t = 0.0
    for r in draft.get("locations", []):
        if str(r.get("STREETNAME", "")).strip():
            t += safe_num(r.get("Building Value")) + safe_num(r.get("Contents")) + safe_num(r.get("BI"))
    return t


def _derive_status() -> str:
    rs, ps, job = ss.get("res_state"), ss.get("pipeline_state"), ss.get("rms_import_job")
    if rs and rs.get("stage") == "done":
        return "Complete"
    if (ps and ps.get("stage") == "done") or (job and job.get("recovered")):
        return "Analysed"
    if job:
        return "In RMS"
    if "acc_df" in ss:
        return "Geocoded"
    return "Draft"


def _note_save(ok: bool, *, shared=None, local=None, error: str = "", results: bool = False) -> None:
    ss["save_info"] = {"t": datetime.now().strftime("%H:%M:%S"), "ok": ok, "shared": shared, "local": local,
                       "error": error, "results": results}


def _save(include_results: bool | None = None, status: str | None = None) -> str | None:
    """Write the current workspace to the library AND every other copy, then read it back to confirm. Never raises
    into the page and never stores API keys. include_results=None writes the results whenever they are not saved yet."""
    try:
        return _save_inner(include_results, status)
    except Exception as exc:                                         # noqa: BLE001
        if type(exc).__name__ in ("RerunException", "StopException"):
            raise
        _note_save(False, error=f"{type(exc).__name__}: {exc}")
        try:
            st.toast("Could not save this account - see the red badge. Your work is still on screen.")
        except Exception:                                            # noqa: BLE001
            pass
        return ss.get("acct_id")


def _save_inner(include_results, status) -> str | None:
    draft = ss.get("draft")
    if not draft:
        return None
    acct = draft["account"]
    key = str(acct.get("Account Key", "")).strip()
    has_loc = any(str(r.get("STREETNAME", "")).strip() for r in draft.get("locations", []))
    if not key and not has_loc and not ss.get("acct_id"):
        return None
    job, ps, rs = ss.get("rms_import_job"), ss.get("pipeline_state"), ss.get("res_state")
    summary = {"uw": acct.get("Underwriter Initials", ""), "locations": sum(
        1 for r in draft.get("locations", []) if str(r.get("STREETNAME", "")).strip()) or None,
        "tiv": _draft_tiv(draft) or None,
        "premium": sum(float(d["premium"] or 0) for d in _layer_defs(draft)) or None}
    done_state = rs if (rs and _anv_store.results_usable(rs)) else None
    if done_state is not None:                                       # the other layers' results travel inside the first one's
        extras = {k.split("__", 1)[1]: ss[k] for k in list(ss.keys())
                  if str(k).startswith("res_state__") and _anv_store.results_usable(ss[k])}
        if extras:
            done_state = dict(done_state)
            done_state["layer_results"] = extras
    if done_state and _summarize_state:
        try:
            summary.update({k: v for k, v in _summarize_state(done_state).items() if v is not None})
        except Exception:                 # noqa: BLE001
            pass
    want_results = bool(done_state) and (include_results is True or (include_results is None and not rs.get("_persisted")))
    eff_status = status or _derive_status()
    if eff_status == "Complete" and not done_state:
        eff_status = "Analysed"                                      # never claim Complete without storable results
    files = None
    if "acc_df" in ss and "loc_df" in ss:
        files = {"acc_csv": ss["acc_df"].to_csv(index=False), "loc_csv": ss["loc_df"].to_csv(index=False),
                 "preview_rows": ss.get("preview_rows", [])}
    stamp = ss.get("run_stamp")
    if files is not None and key and not stamp:
        stamp = ss["run_stamp"] = ARCHIVE.new_stamp()          # a new account run starts here
    run = None
    if job or ps or stamp:
        run = _anv_store.strip_secrets({"job": job, "pipeline": ps, "verify": ss.get("verify_result"),
                                        "verify_override": ss.get("verify_override", False), "archive": stamp,
                                        "layers": ss.get("layer_runs")})
    results = _anv_store.strip_secrets(done_state) if want_results else None
    # nothing changed since the last confirmed save -> nothing to write
    token = hashlib.md5(_anv_store.pack([draft, files, run, eff_status, summary])).hexdigest()
    if (not want_results and ss.get("acct_id") and ss.get("persist_token") == (ss["acct_id"], token)
            and (ss.get("save_info") or {}).get("ok")):
        return ss["acct_id"]
    acct_id = STORE.upsert(
        ss.get("acct_id") or "", account_key=key,
        layer=", ".join(d["name"] for d in _layer_defs(draft) if d["name"]),
        edm_name=(job or {}).get("edm_name", ""), status=eff_status, summary=summary,
        inputs=draft, files=files, run=run, results=results)
    ss["acct_id"] = acct_id
    _qp_id(acct_id)
    readback_ok = True
    if want_results:
        if STORE.check_results(acct_id) == "ok":                     # read the results back - do not assume
            rs["_persisted"] = True
        else:
            readback_ok = False
    push = STORE.push(ARCHIVE, acct_id)                              # verified copies: shared folder + this server
    safe_elsewhere = bool(push["shared"] or push["local"])
    ss.setdefault("vault_state", {})[acct_id] = "shared" if push["shared"] else ("local" if push["local"] else "none")
    _archive_run(acct_id, stamp, files, run, results, eff_status, draft)
    msgs = []
    if not readback_ok:
        msgs.append("the results were written but could not be read back from the library")
    if not safe_elsewhere:
        msgs.append(push.get("error") or "no second copy could be written")
    elif push["shared"] is False and push.get("error"):
        msgs.append(push["error"])                                   # shared folder failed; the server copy is safe
    ok = readback_ok and safe_elsewhere
    _note_save(ok, shared=push["shared"], local=push["local"], error="; ".join(msgs),
               results=bool(want_results and rs.get("_persisted")))
    if ok:
        ss["persist_token"] = (acct_id, token)
    else:
        ss.pop("persist_token", None)
        try:
            st.toast("Could not confirm the save - see the red badge.")
        except Exception:                                            # noqa: BLE001
            pass
    return acct_id


def _archive_run(acct_id, stamp, files, run, results, status, draft) -> None:
    """Mirror the saved account into its timestamped run folder. Skipped if nothing changed; never raises."""
    if not (acct_id and stamp and files is not None):
        return
    try:
        sig = hashlib.md5(_anv_store.pack([files, run, results, status, draft])).hexdigest()
        if ss.get("arch_hash") == (stamp, sig):
            return
        if not ARCHIVE.on_share:
            ARCHIVE.refresh()                                   # pick the share up again if it has come back
        if STORE.archive_run(ARCHIVE, acct_id, stamp) is not None:
            ss["arch_hash"] = (stamp, sig)
    except Exception:                                           # noqa: BLE001  (saving to the library still worked)
        pass


def _reset_workspace() -> None:
    for k in WS_KEYS:
        ss.pop(k, None)
    ss["nonce"] = ss.get("nonce", 0) + 1
    for k in [k for k in list(ss.keys()) if str(k).startswith(("res_state__", "res_error", "res_persp", "res_ept", "res_rp", "res_mode",
                                                                 "res_units", "res_quote_override", "res_force"))]:
        ss.pop(k, None)


def _new_quote() -> None:
    _reset_workspace()
    ss["acct_id"] = None
    ss["draft"] = _blank_draft()
    ss["view"] = "workspace"
    ss["ws_step_req"] = S_QUOTE
    _qp_id("")


def _open_account(acct_id: str) -> bool:
    _sync_library(only=acct_id)                          # pull a newer / missing copy from any location first
    rec = STORE.get(acct_id)
    if rec and (rec.get("_damaged") or (rec.get("status") == "Complete"
                                        and not _anv_store.results_usable(rec.get("results")))):
        if STORE.repair(ARCHIVE, acct_id):               # damaged / empty entry -> a verified copy from another folder
            rec = STORE.get(acct_id)
    if not rec:
        return False
    _reset_workspace()
    ss["acct_id"] = acct_id
    ss["draft"] = rec.get("inputs") or _blank_draft()
    ss["draft"].setdefault("locations", [LOCATION_INPUT_DEFAULTS.copy()])
    ss["draft"].setdefault("extra_layers", [])
    ss["draft"].setdefault("uw_notes", "")
    files = rec.get("files") or {}
    if files.get("acc_csv") and files.get("loc_csv"):
        rd = dict(dtype=str, keep_default_na=False)
        ss["acc_df"] = pd.read_csv(io.StringIO(files["acc_csv"]), **rd)
        ss["loc_df"] = pd.read_csv(io.StringIO(files["loc_csv"]), **rd)
        ss["preview_rows"] = _geo.ensure_rows(files.get("preview_rows", []))
        failed, coarse = geocode_quality(ss["preview_rows"])
        ss["geo_failed"], ss["geo_coarse"] = failed, coarse
    run = rec.get("run") or {}
    if run.get("archive"):
        ss["run_stamp"] = run["archive"]
    if run.get("job"):
        ss["rms_import_job"] = run["job"]
    if run.get("pipeline"):
        ss["pipeline_state"] = run["pipeline"]
    if run.get("layers"):
        ss["layer_runs"] = run["layers"]
    if run.get("verify"):
        ss["verify_result"] = run["verify"]
    ss["verify_override"] = bool(run.get("verify_override"))
    res = rec.get("results")
    notes = []
    if rec.get("_damaged"):
        notes.append("Part of this saved account could not be read (" + ", ".join(rec["_damaged"]) + ").")
    if res and _anv_store.results_usable(res):
        res["from_library"] = rec.get("updated", "")
        res["_persisted"] = True                          # it came out of the library, so it is already saved
        for k_, v_ in (res.pop("layer_results", None) or {}).items():
            if _anv_store.results_usable(v_):
                v_["from_library"] = rec.get("updated", "")
                v_["_persisted"] = True
                ss[f"res_state__{k_}"] = v_
        ss["res_state"] = res
    else:
        if res:
            notes.append("The saved results are incomplete.")
        elif rec.get("status") == "Complete":
            notes.append("This account is marked Complete but its saved results are missing.")
        job = ss.get("rms_import_job") or {}
        if job.get("exposure_id") and (rec.get("status") in ("Complete", "Analysed") or res):
            ss["auto_pull_layers"] = set(range(len(_layer_defs(ss["draft"]))))   # it exists in RMS: rebuild the results from it
            notes.append("They are rebuilt from RMS automatically (this needs the Risk Data key).")
    if notes:
        ss["open_notice"] = " ".join(notes)
    ss["view"] = "workspace"
    ss["ws_step_req"] = (S_RES if ("res_state" in ss or ss.get("auto_pull_layers")) else S_RUN if "rms_import_job" in ss
                         else S_GEO if "acc_df" in ss else S_QUOTE)
    _qp_id(acct_id)
    return True


def _goto(step: str) -> None:
    ss["ws_step_req"] = step
    st.rerun()


def _uk(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).strftime("%d/%m/%Y %H:%M")
    except Exception:                     # noqa: BLE001
        return iso or ""


def _cmp(v, cur: str = "") -> str:
    n = None
    try:
        n = float(v)
    except (TypeError, ValueError):
        pass
    if n is None:
        return "-"
    a = abs(n)
    s = f"{n / 1e9:,.2f}B" if a >= 1e9 else f"{n / 1e6:,.2f}M" if a >= 1e6 else f"{n / 1e3:,.0f}K" if a >= 1e4 else f"{n:,.0f}"
    return f"{cur} {s}".strip()


def _badge(status: str) -> str:
    cls = {"Complete": "ok", "Analysed": "ok", "In RMS": "run", "Geocoded": "warn", "Draft": ""}.get(status, "")
    return f'<span class="badge {cls}">{status}</span>'


def _sec(title: str) -> None:
    st.markdown(f'<div class="h-sec">{title}</div>', unsafe_allow_html=True)


# --------------------------------------------------------------------------
# First load: deep link ?id=... opens that account
# --------------------------------------------------------------------------
if "booted" not in ss:
    ss["booted"] = True
    ss["view"] = "library"
    with _seismic_spinner("Checking the saved-results library..."):
        _sync_library(force=True)                      # a restart / new server / redeploy never leaves the library empty
    _q = st.query_params.get("id") if hasattr(st, "query_params") else None
    if isinstance(_q, str) and _q.strip():
        if not _open_account(_q.strip()):
            _qp_id("")
if "draft" not in ss:
    ss["draft"] = _blank_draft()
ss.setdefault("nonce", 0)
if "inforce_reg" not in ss:
    ss["inforce_reg"] = _inforce_load()

# --------------------------------------------------------------------------
# Settings (values only - the Settings page edits them) and the top of the page
# --------------------------------------------------------------------------
CFG_DEFAULTS = {
    "host": _secret("RMS_HOST") or "api-euw1.rms.com",
    "model_profile_id": CONFIRMED_DEFAULTS["model_profile_id"],
    "event_rate_scheme_id": CONFIRMED_DEFAULTS["event_rate_scheme_id"],
    "output_profile_id": CONFIRMED_DEFAULTS["output_profile_id"],
    "vintage": CONFIRMED_DEFAULTS["vintage"],
    "geohaz_engine_type": CONFIRMED_DEFAULTS["geohaz_engine_type"],
    "geohaz_engine_version": CONFIRMED_DEFAULTS["geohaz_engine_version"],
    "hazard_layer_name": CONFIRMED_DEFAULTS["hazard_layer_name"],
    "skip_prev_geocoded": True,
}
if "cfg" not in ss:
    ss["cfg"] = dict(CFG_DEFAULTS)
cfg = ss["cfg"]
for _k, _v in CFG_DEFAULTS.items():
    cfg.setdefault(_k, _v)

_reg, _def_meta, _opts, INFORCE = _inforce_state()               # chosen on the In-force portfolio page
inforce_analysis_id = _inforce_effective_id(INFORCE)               # the long ID whenever it is known: no search needed


def _key_value(secret_name: str) -> str:
    """The key in use: a key pasted on the Settings page for this session, else the saved environment variable."""
    ovr = _ckey((ss.get("key_ovr") or {}).get(secret_name, ""))
    return ovr or _ckey(_env_value(secret_name)[0])


host = cfg["host"]
api_key = _key_value("LI_API_KEY")
rms_import_api_key = _key_value("RISKDATA_API_KEY")
grouping_api_key = _key_value("GROUPING_API_KEY")
grouping_rg_id = _secret("GROUPING_RESOURCE_GROUP_ID")
verify_ssl = True
rms_import_verify_ssl = verify_ssl
rms_import_host = host
model_profile_id = cfg["model_profile_id"]
event_rate_scheme_id = cfg["event_rate_scheme_id"]
output_profile_id = cfg["output_profile_id"]
vintage = cfg["vintage"]
geohaz_engine_type = cfg["geohaz_engine_type"]
geohaz_engine_version = cfg["geohaz_engine_version"]
hazard_layer_name = cfg["hazard_layer_name"]
skip_prev_geocoded = cfg["skip_prev_geocoded"]
_need_keys = not all(_key_value(k) for k in ("RISKDATA_API_KEY", "GROUPING_API_KEY", "LI_API_KEY"))

_top = st.container()
_ctx = ""
if ss.get("view") == "workspace":
    _k = ss["draft"]["account"].get("Account Key", "").strip()
    _ctx = f"Working on {_h.escape(_k)}" if _k else "New quote"
    _nl = len(ss["draft"].get("extra_layers") or []) + 1
    if _nl > 1:
        _ctx += f" &middot; {_nl} layers"


def _go_view(view: str) -> None:
    if ss.get("view") == "workspace":
        _save()
    ss["view"] = view
    if view != "workspace":
        _qp_id("")
    st.rerun()


def _inforce_strip() -> None:
    """One line, on every page: which in-force portfolio marginal impact compares against."""
    meta = INFORCE
    ident = meta.get("analysis_id") or meta.get("app_id") or meta.get("id") or "-"
    nm = meta.get("name") or ""
    when = f"as at {_fmt_asat(meta['as_at'])}" if meta.get("as_at") else "standing default (no month chosen)"
    age = _A.inforce_age_days(meta.get("as_at", ""))
    stale = ""
    if age is not None and age > 45:
        stale = f' &nbsp;<span style="color:#B23A48;font-weight:600">&middot; {age} days old - is there a newer month?</span>'
    elif meta.get("default"):
        stale = ' &nbsp;<span style="color:#8A5A12">&middot; set this month\'s portfolio on the In-force page</span>'
    st.markdown(f'<div class="ifstrip">Marginal impact compares against <b>{_h.escape(nm) or "analysis"} '
                f'{_h.escape(str(ident))}</b> &middot; {when}{stale}</div>', unsafe_allow_html=True)


def _main_bar() -> None:
    v = ss.get("view")
    n1, n2, n3, n4, n5, _sp = st.columns([0.78, 0.82, 0.82, 1.15, 0.72, 5.2], gap="small")
    if n1.button("Accounts", key="nav_lib_m", width="stretch", type="primary" if v == "library" else "secondary"):
        _go_view("library")
    if n2.button("New quote", key="nav_new_m", width="stretch", type="primary" if v in ("workspace", "start") else "secondary",
                 help="Start a new quote, or choose an EDM that is already in RMS."):
        _go_view("start")
    if n3.button("RMS EDMs", key="nav_edm_m", width="stretch", type="primary" if v == "edms" else "secondary",
                 help="Look through the EDMs already in RMS: view or pull results, re-run, replace locations."):
        _go_view("edms")
    if n4.button("In-force portfolio", key="nav_inf_m", width="stretch", type="primary" if v == "inforce" else "secondary",
                 help="Choose the monthly in-force portfolio that marginal impact compares against."):
        _go_view("inforce")
    if n5.button("Settings", key="nav_set_m", width="stretch", type="primary" if v == "settings" else "secondary"):
        _go_view("settings")
    _inforce_strip()
    if _need_keys and v != "settings":
        missing = [lbl for lbl, k in (("Location Intelligence", "LI_API_KEY"), ("Risk Data", "RISKDATA_API_KEY"),
                                      ("Grouping", "GROUPING_API_KEY")) if not _key_value(k)]
        st.warning("Missing API key: " + ", ".join(missing) + ". Add it on the Settings page (or save it as an environment "
                   "variable on Posit Connect) to use the parts of the app that need it.")


with _top:
    st.markdown(f'<div class="topbar"><div class="wm">Pacific<span>Point</span></div><div class="ttl">DIC Quote Desk</div>'
                f'<div class="sp"></div><div class="ctx">{_ctx}</div>'
                f'<div class="ver" title="Build {_h.escape(BUILD_ID)}">{_h.escape(BUILD_LABEL)}</div></div>', unsafe_allow_html=True)
    _main_bar()


# ==========================================================================
# SETTINGS VIEW
# ==========================================================================
def _wval(name: str, default):
    """A persistent value edited by a widget on this page: seeded from cfg each time the page is opened."""
    wk = f"w_{name}"
    if wk not in ss:
        ss[wk] = cfg.get(name, default)
    return wk


def _settings_view() -> None:
    st.markdown('<div class="pg-title">Settings</div><div class="pg-sub">RMS connection, API keys and the analysis '
                'settings. Keys saved as environment variables are used automatically.</div>', unsafe_allow_html=True)
    t_conn, t_an, t_help = st.tabs(["RMS connection", "Analysis settings", "Saving keys"])
    with t_conn:
        wk = _wval("host", "api-euw1.rms.com")
        st.text_input("Host", key=wk, help="Your tenant's RMS host - shared by all the APIs below.")
        cfg["host"] = ss[wk].strip() or CFG_DEFAULTS["host"]
        _k1, _k2, _k3 = st.columns(3)
        with _k1:
            _li, _s1 = _key_box("Location Intelligence key", "LI_API_KEY", "Geocoding and the hazard lookups (li/* endpoints).")
        with _k2:
            _rd, _s2 = _key_box("Risk Data key", "RISKDATA_API_KEY",
                                "EDM creation, import, analysis and results (riskdata / riskmodeler endpoints).")
        with _k3:
            _gr, _s3 = _key_box("Grouping key", "GROUPING_API_KEY", "Marginal impact (platform/grouping/v1). Its own dedicated key.")
        _n_saved = sum([_s1, _s2, _s3])
        st.caption(f"{_n_saved} of 3 keys are coming from saved environment variables."
                   + ("" if _n_saved == 3 else " Set the missing ones under the Vars tab and reload, or paste them above for this session."))
        st.caption("Grouping resource group: " + (f"`{grouping_rg_id}` (from GROUPING_RESOURCE_GROUP_ID)" if grouping_rg_id
                   else "the default from the VBA (`ff59ac00-c02f-4bb8-b37a-f4a9034c8ff5`). If RMS says 403, the app tries the "
                        "resource groups RMS lists for your key; or set GROUPING_RESOURCE_GROUP_ID."))
        _render_connection_test(cfg["host"], _key_value("LI_API_KEY"), _key_value("RISKDATA_API_KEY"),
                                _key_value("GROUPING_API_KEY"), grouping_rg_id, inforce_analysis_id, verify_ssl)
    with t_an:
        st.caption("Defaults come from the confirmed Controls block of the source workbook. "
                   "A wrong profile or scheme ID silently gives a wrong result - change with care.")
        _a1, _a2 = st.columns(2)
        with _a1:
            for nm, lbl in (("model_profile_id", "Model profile ID"), ("event_rate_scheme_id", "Event rate scheme ID"),
                            ("output_profile_id", "Output profile ID")):
                k_ = _wval(nm, CFG_DEFAULTS[nm])
                st.number_input(lbl, key=k_, step=1)
                cfg[nm] = int(ss[k_])
            k_ = _wval("vintage", CFG_DEFAULTS["vintage"])
            st.text_input("Vintage", key=k_)
            cfg["vintage"] = ss[k_].strip() or CFG_DEFAULTS["vintage"]
        with _a2:
            k_ = _wval("geohaz_engine_type", CFG_DEFAULTS["geohaz_engine_type"])
            st.text_input("Geohaz engine type", key=k_)
            cfg["geohaz_engine_type"] = ss[k_].strip() or CFG_DEFAULTS["geohaz_engine_type"]
            k_ = _wval("geohaz_engine_version", CFG_DEFAULTS["geohaz_engine_version"])
            st.text_input("Geohaz engine version", key=k_, help="RMS requires one decimal place, e.g. '25.0'.")
            cfg["geohaz_engine_version"] = ss[k_].strip() or CFG_DEFAULTS["geohaz_engine_version"]
            k_ = _wval("hazard_layer_name", CFG_DEFAULTS["hazard_layer_name"])
            st.text_input("Hazard layer", key=k_)
            cfg["hazard_layer_name"] = ss[k_].strip() or CFG_DEFAULTS["hazard_layer_name"]
            k_ = _wval("skip_prev_geocoded", True)
            st.checkbox("Skip re-geocoding in RMS (locations already have coordinates)", key=k_,
                        help="Only the geocode step is skipped. The hazard step always runs.")
            cfg["skip_prev_geocoded"] = bool(ss[k_])
    with t_help:
        st.markdown("Save the keys once so nobody has to paste them. On Posit Connect: the content's **Vars** tab (environment "
                    "variables), then reload the app. In Streamlit Cloud: **Manage app > Settings > Secrets**. The names below "
                    "are matched ignoring upper / lower case.")
        st.code('LI_API_KEY = "..."\nRISKDATA_API_KEY = "..."\nGROUPING_API_KEY = "..."\n'
                '# optional\nGROUPING_RESOURCE_GROUP_ID = "..."     # only if RMS says 403 and the default is wrong\n'
                'INFORCE_ANALYSIS_ID = "2667825"\nRMS_HOST = "api-euw1.rms.com"\n'
                'STORE_DIR = "/path/that/persists"\n'
                'ARCHIVE_DIR = "/mnt/from-posit/content/anv-eq-rms-modeller"   # default, only set to override\n'
                '# optional: sign-in button for email (if the Connect Microsoft integration is not attached)\n'
                'MS_TENANT_ID = "..."\nMS_CLIENT_ID = "..."\nEMAIL_DEFAULT_TO = "name@company.com"\n'
                '# optional: the geocode map uses free, key-less tiles (OpenStreetMap streets, USGS aerial). To use your own as well:\n'
                'MAP_TILE_URL = "https://tiles.example.com/{z}/{x}/{y}.png"\nMAP_ATTRIBUTION = "(c) your tile provider"\nMAP_TILE_MAX_ZOOM = "19"\n'
                '# optional: Google Maps (Map Tiles API) as the geocode basemap. Restrict the key in Google Cloud to this site + the Map Tiles API.\n'
                'GOOGLE_MAPS_API_KEY = "..."',
                language="toml")
    st.caption(f"Build {BUILD_LABEL} ({BUILD_ID})")


# ==========================================================================
# IN-FORCE PORTFOLIO VIEW  -  the one place the monthly portfolio is chosen
# ==========================================================================
def _inforce_view() -> None:
    reg, def_meta, opts, meta = _inforce_state()
    st.markdown('<div class="pg-title">In-force portfolio</div><div class="pg-sub">Marginal impact answers: <i>what does '
                'writing this quote add to the book we already have?</i> The book is the in-force portfolio analysis - '
                'refreshed each month. Pick the right month here; every quote you pull afterwards is compared against it.'
                '</div>', unsafe_allow_html=True)
    _m = ss.pop("inforce_msg", None)
    if _m:
        {"success": st.success, "warning": st.warning, "error": st.error}.get(_m[0], st.info)(_m[1])

    st.selectbox(
        "Compare quotes against the in-force portfolio as at", opts, key="inforce_pick",
        format_func=lambda k: _inforce_label(def_meta if k == "default" else reg["months"][k]),
        help="'Default' is the standing ID (INFORCE_ANALYSIS_ID, or the built-in one).")
    reg, def_meta, opts, meta = _inforce_state()
    ident = meta.get("analysis_id") or meta.get("app_id") or meta.get("id") or "-"
    age = _A.inforce_age_days(meta.get("as_at", ""))
    if _kpis:
        st.markdown(_kpis([
            ("In use now", _h.escape(meta.get("name") or f"Analysis {ident}"), _inforce_describe(meta), NAVY),
            ("Analysis ID", _h.escape(str(ident)), (f"app ID {meta['app_id']}" if meta.get("app_id") else "long RMS analysis ID"), "#2E7D5B"),
            ("As at", _fmt_asat(meta["as_at"]) if meta.get("as_at") else "not set",
             (f"{age} days ago" if age is not None else "choose a month below"),
             "#B23A48" if (age is not None and age > 45) else GOLD)]), unsafe_allow_html=True)
    if age is not None and age > 45:
        st.warning(f"This portfolio is as at {_fmt_asat(meta['as_at'])}, {age} days ago. If this month's in-force analysis has been "
                   "run, add it below.")
    elif meta.get("default"):
        st.info("No month is chosen, so the standing default is used. Add this month's portfolio below to make it explicit.")

    st.markdown('<div class="h-sec">Add this month\'s portfolio</div>', unsafe_allow_html=True)
    st.caption("Search RMS for the monthly in-force analysis (the portfolio-level earthquake analysis of the whole book), "
               "select it, and say which month-end it is as at. No need to know the ID.")
    f1, f2, f3, f4 = st.columns([3, 1.3, 1.5, 1.4])
    txt = f1.text_input("Name contains", key="inf_s_txt", placeholder=f"e.g. {(meta.get('name') or 'EQShake')[:14]}  - or an analysis ID")
    days = f2.number_input("Created in the last (days)", min_value=5, max_value=730, value=60, step=5, key="inf_s_days")
    eq_only = f3.checkbox("Earthquake only", value=True, key="inf_s_eq")
    f4.markdown('<div style="height:1.7rem"></div>', unsafe_allow_html=True)
    if f4.button("Search RMS", key="inf_s_go", type="primary", width="stretch"):
        if not rms_import_api_key:
            st.error("The Risk Data key is not set - add it on the Settings page.")
        else:
            with _seismic_spinner("Searching RMS..."):
                try:
                    ss["inf_cands"] = _A.search_analyses(_Http(verify_ssl), _Creds(
                        host=host, riskdata_key=rms_import_api_key, riskmodeler_key=rms_import_api_key, verify=verify_ssl),
                        text=txt, days=int(days), peril="EQ" if eq_only else "", hide_quotes=True)
                    ss.pop("inf_s_err", None)
                except Exception as exc:                                    # noqa: BLE001
                    ss["inf_cands"] = []
                    ss["inf_s_err"] = str(exc)
    if ss.get("inf_s_err"):
        st.error(ss["inf_s_err"])
    cands = ss.get("inf_cands")
    if cands is not None and not ss.get("inf_s_err"):
        if not cands:
            st.info("Nothing found. Widen the number of days, clear the name filter, or untick 'Earthquake only'. "
                    "Quote analyses and marginal-impact groups are hidden on purpose.")
        else:
            st.caption(f"{len(cands)} analysis(es), newest first. Select the one that is the whole in-force book.")
            cdf = pd.DataFrame([{"Analysis ID": c["analysis_id"], "App ID": c["app_id"], "Name": c["name"], "Created": c["created"],
                                 "Peril": c["peril"], "EDM / portfolio": c["edm"], "By": c["user"]} for c in cands[:300]])
            ev = st.dataframe(cdf, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
                              key="inf_s_tbl", height=int(min(38 + 35 * len(cdf), 300)))
            sel = list(getattr(getattr(ev, "selection", None), "rows", []) or [])
            if sel:
                pick = cands[sel[0]]
                g1, g2, g3 = st.columns([1.6, 2.4, 1.4])
                asat = g1.date_input("Portfolio as at", value=_A.month_end(), format="DD/MM/YYYY", key="inf_new_date",
                                     help="The month-end the portfolio represents (defaults to last month-end).")
                g2.markdown(f"<div style='padding-top:1.9rem'>Use <b>{_h.escape(pick['name'])}</b> "
                            f"(analysis {pick['analysis_id']}) for <b>{asat:%d/%m/%Y}</b></div>", unsafe_allow_html=True)
                g3.markdown('<div style="height:1.7rem"></div>', unsafe_allow_html=True)
                if g3.button("Save and use it", key="inf_use", type="primary", width="stretch"):
                    lvl, msg, key_ = _inforce_add(reg, host, rms_import_api_key, True, asat, pick["analysis_id"], False)
                    ss["inforce_msg"] = (lvl, msg)
                    if key_:
                        ss["inforce_pick_req"] = key_
                    st.rerun()
    with st.expander("I already know the analysis ID"):
        e1, e2, e3 = st.columns([1.6, 2, 1.4])
        asat2 = e1.date_input("Portfolio as at", value=_A.month_end(), format="DD/MM/YYYY", key="inf_man_date")
        newid = e2.text_input("Analysis ID", key="inf_new_id", placeholder="2667825 (long) or 65418 (app ID)")
        skip = e3.checkbox("Save without checking in RMS", key="inf_new_skip")
        if st.button("Check and save", key="inf_new_btn", type="primary"):
            lvl, msg, key_ = _inforce_add(reg, host, rms_import_api_key, True, asat2, newid, skip)
            ss["inforce_msg"] = (lvl, msg)
            if key_:
                ss["inforce_pick_req"] = key_
            st.rerun()

    if reg["months"]:
        st.markdown('<div class="h-sec">Months on file</div>', unsafe_allow_html=True)
        mdf = pd.DataFrame([{"As at": _fmt_asat(m["as_at"]), "Analysis ID": m.get("analysis_id") or m.get("id"),
                             "App ID": m.get("app_id") or "", "Name": m.get("name") or "",
                             "Checked in RMS": "yes" if m.get("checked") else "no"}
                            for m in sorted(reg["months"].values(), key=lambda m: m["as_at"], reverse=True)])
        st.dataframe(mdf, hide_index=True, width="stretch", height=int(min(38 + 35 * len(mdf), 260)))
        if ss.get("inforce_pick") != "default" and st.button("Remove the selected month", key="inf_del"):
            reg["months"].pop(ss.get("inforce_pick"), None)
            _inforce_save(reg)
            ss["inforce_msg"] = ("info", f"Removed {_fmt_asat(ss.get('inforce_pick'))}.")
            ss["inforce_pick_req"] = "default"
            st.rerun()
    st.caption("The list is saved in the shared results folder, so everyone using the app sees the same months.")


# ==========================================================================
# START VIEW  -  a new quote, or an EDM that is already in RMS
# ==========================================================================
def _start_view() -> None:
    st.markdown('<div class="pg-title">Start</div><div class="pg-sub">Is this a brand new quote, or are you working on an EDM '
                'that is already in RMS?</div>', unsafe_allow_html=True)
    c1, c2 = st.columns(2)
    with c1.container(border=True):
        st.markdown("#### New quote")
        st.markdown("Enter or paste the locations and the layer(s), geocode, and import into a new EDM.")
        if st.button("Start a new quote", key="start_new", type="primary", width="stretch"):
            _new_quote()
            st.rerun()
    with c2.container(border=True):
        st.markdown("#### An EDM already in RMS")
        st.markdown("Pull its results, run the analysis again, replace the locations once the account is bound, "
                    "load a new quote into it, or empty it.")
        if st.button("Choose an EDM", key="start_edm", width="stretch"):
            _go_view("edms")


# ==========================================================================
# RMS EDMs VIEW  -  previous EDMs: look inside, pull results, re-run, replace locations
# ==========================================================================
def _edm_view() -> None:
    st.markdown('<div class="pg-title">EDMs in RMS</div><div class="pg-sub">The ANV EDMs in RMS - not just what was '
                'run from this app (switch on <i>Show all EDMs</i> for the rest). Pick an EDM to see its portfolios, accounts '
                'and analyses, then pull its results, run the analysis again, replace its locations once the account is bound, '
                'or load a new quote into it.</div>', unsafe_allow_html=True)
    if render_edm_browser is None:
        st.error(f"The EDM browser could not load - {_LOAD_ERRORS.get('anv_ui') or 'see the logs'}")
        return
    lib = {str(r.get("edm_name", "")).lower() for r in STORE.list() if r.get("edm_name")}
    req = render_edm_browser(host=host, risk_key=rms_import_api_key, verify=verify_ssl, library_edms=lib)
    if req:
        _open_edm(req)


def _open_edm(req: dict) -> None:
    """Open an EDM from RMS in the workspace: results, run again, replace locations, or a new quote. Saved in the library."""
    edm, action = req["edm_name"], req["action"]
    if action == "newquote":
        _new_quote()
        key = (_account_from_edm(edm) if _account_from_edm else "") or re.sub(r"[^A-Za-z0-9._-]+", "_", edm)[:40]
        ss["draft"]["account"]["Account Key"] = key
        if "_" in key:
            ss["draft"]["account"]["Layer Name"] = key.split("_", 1)[0]
        ss["target_edm"] = {"edm_name": edm, "exposure_id": req["exposure_id"], "clear_first": bool(req.get("clear_first"))}
        st.rerun()
        return
    lib = next((r for r in STORE.list() if str(r.get("edm_name", "")).lower() == edm.lower()), None)
    opened = bool(lib) and _open_account(lib["id"])
    if not opened:
        _reset_workspace()
        ss["acct_id"] = None
        d = _blank_draft()
        key = (_account_from_edm(edm) if _account_from_edm else "") or req.get("account_number") or req.get("portfolio_number") \
            or req.get("portfolio_name") or re.sub(r"[^A-Za-z0-9._-]+", "_", edm)[:40]
        d["account"]["Account Key"] = key
        if "_" in key:
            d["account"]["Layer Name"] = key.split("_", 1)[0]
        ss["draft"] = d
    prev = ss.get("rms_import_job") or {}
    if prev.get("exposure_id") == req["exposure_id"] and not prev.get("recovered") and action != "run":
        job = prev
        if req.get("portfolio_id") and not job.get("portfolio_id"):
            job["portfolio_id"] = req["portfolio_id"]
    else:
        job = {"job_id": "", "exposure_id": req["exposure_id"], "portfolio_id": req.get("portfolio_id", ""),
               "edm_name": edm, "status_url": "", "import_status": "COMPLETED", "recovered": True}
        for k in ("pipeline_state", "verify_result", "verify_override", "launch_error", "layer_runs"):
            ss.pop(k, None)
    ss["rms_import_job"] = job
    ss["view"] = "workspace"
    if action == "open":
        aid = str(req.get("analysis_id") or "")
        cur = ss.get("res_state") or {}
        if cur.get("stage") == "done" and str(cur.get("quote_id")) == aid:
            ss["ws_step_req"] = S_RES                                   # already pulled: show what is saved
        else:
            ss.pop("res_state", None)
            ss["res_quote_override"] = aid
            ss["auto_pull_layers"] = {0}
            ss["ws_step_req"] = S_RES
    elif action == "run":
        ss["ws_step_req"] = S_RUN
    elif action == "update":
        ss["update_ctx"] = {"exposure_id": req["exposure_id"], "edm_name": edm, "portfolio_id": req.get("portfolio_id", ""),
                            "portfolio_name": req.get("portfolio_name", ""), "account_id": req.get("account_id", ""),
                            "account_number": req.get("account_number", ""), "cleaned": False, "old_accounts": []}
        ss["ws_step_req"] = S_QUOTE
    _save()
    _qp_id(ss.get("acct_id") or "")
    st.rerun()


# ==========================================================================
# LIBRARY VIEW
# ==========================================================================
def _storage_panel(rows) -> None:
    """Where results are kept, whether it is working, and - if not - exactly why."""
    with st.expander("Storage health", expanded=not ARCHIVE.on_share):
        rep_ = ss.get("sync_report") or {}
        vc = {n: len(v.metas()) for n, v in ARCHIVE.vaults()}
        local_n = max([c for n, c in vc.items() if n != "shared"] or [0])
        st.markdown(
            "| Item | Detail |\n|---|---|\n"
            f"| Library database | `{STORE.path}`  -  {STORE.kind_note} |\n"
            f"| Shared folder | `{ARCHIVE.share_root}`  -  " + ("**connected**" if ARCHIVE.on_share else "**NOT usable**") + " |\n"
            f"| Copies on this server | {len(ARCHIVE.local_roots)} folder(s): " + ", ".join(f"`{p}`" for p in ARCHIVE.local_roots) + " |\n"
            f"| Accounts | {len(rows)} in the database, {vc.get('shared', 'n/a')} in the shared folder, {local_n} in server copies |\n"
            f"| Last check | {_uk(rep_.get('at', '')) or 'not yet'} - {rep_.get('pulled', 0)} restored, "
            f"{rep_.get('pushed', 0)} copied out, {rep_.get('removed', 0)} removed |")
        for e_ in (rep_.get("errors") or [])[:4]:
            st.error(e_)
        if rep_.get("unreadable"):
            st.error(f"{len(rep_['unreadable'])} saved copy(ies) could not be read and were skipped.")
        lg = ss.get("legacy_report") or {}
        if lg.get("error"):
            st.warning("Older run folders could not be merged: " + lg["error"])
        elif lg.get("scanned"):
            st.caption(f"Older run folders merged: {lg.get('added', 0)} added, {lg.get('updated', 0)} updated.")

        _sm = ss.pop("share_msg", None)
        if _sm:
            {"success": st.success, "error": st.error}.get(_sm[0], st.info)(_sm[1])
        if not ARCHIVE.on_share:
            dg = ARCHIVE.diagnose()
            st.error("**Why the shared folder is not working:** " + dg["verdict"])
            st.markdown(
                "| Item | Detail |\n|---|---|\n"
                f"| Folder tried | `{dg['path']}` |\n"
                f"| This app runs as | {dg['user']} |\n"
                f"| Nearest folder that exists | `{dg['nearest']}`  (mode {dg['nearest_mode']}, owner {dg['nearest_owner']}) |\n"
                f"| Error | {dg['write_error'] or dg['error'] or '-'} |\n"
                "| Mounted drives seen | " + (", ".join(f"`{m}`" for m in dg["mounts"]) or "none under /mnt, /srv or /data") + " |\n"
                "| Inside /mnt | " + (", ".join(f"`{Path(m['name']).name}`" + (" (mount)" if m["mount"] else "") for m in dg["mnt"]) or "empty or not present") + " |")
            st.caption("Send the table above to whoever looks after Posit Connect - it is exactly what they need. Until the "
                       "share works, results are kept on this server and can be backed up with the download button.")
            s1, s2 = st.columns([3, 1.4])
            _try = s1.text_input("Try a different folder", key="sh_try", placeholder="/mnt/...",
                                 label_visibility="collapsed")
            if s2.button("Use this folder", key="sh_use", width="stretch"):
                _ok, _err = ARCHIVE.set_share(_try)
                if _ok:
                    _sync_library(force=True)
                    ss["share_msg"] = ("success", f"Now using {ARCHIVE.share_root}. Everything saved so far has been copied there.")
                else:
                    ss["share_msg"] = ("error", f"Could not use that folder: {_err}")
                st.rerun()
            if st.button("Look for folders this app can write to", key="sh_scan"):
                with _seismic_spinner("Looking..."):
                    ss["sh_found"] = _anv_store.Archive.scan_writable()
            _fnd = ss.get("sh_found")
            if _fnd is not None:
                if not _fnd:
                    st.info("No writable folders were found under /mnt, /srv, /data or /shared.")
                for _i, f_ in enumerate(_fnd):
                    f1, f2 = st.columns([4, 1.4])
                    f1.markdown(f"`{f_['path']}`" + ("  (mounted drive)" if f_["mount"] else ""))
                    if f2.button("Use", key=f"sh_pick_{_i}", width="stretch"):
                        _ok, _err = ARCHIVE.set_share(f_["path"] + "/anv-eq-rms-modeller")
                        ss["share_msg"] = (("success", f"Now using {ARCHIVE.share_root}.") if _ok
                                           else ("error", f"Could not use that folder: {_err}"))
                        if _ok:
                            _sync_library(force=True)
                        st.rerun()
            st.caption("To make a folder permanent, add a variable named ARCHIVE_DIR (Connect: Vars tab) with its path.")
        h1, h2, h3 = st.columns(3)
        if h1.button("Sync now", key="st_sync", width="stretch"):
            ARCHIVE.refresh()
            _sync_library(force=True)
            st.rerun()
        if h2.button("Check and repair", key="st_deep", width="stretch",
                     help="Reads every saved account back, repairs damaged ones from another copy, and re-copies "
                          "anything missing."):
            with _seismic_spinner("Checking every account..."):
                ARCHIVE.refresh()
                ss["deep_report"] = STORE.deep_check(ARCHIVE)
            _sync_library(force=True)
        if h3.button("Re-check shared folder", key="st_share", width="stretch"):
            ARCHIVE.refresh()
            st.rerun()
        dr = ss.get("deep_report")
        if dr:
            if not (dr["damaged"] or dr.get("vault_bad") or dr.get("vault_fixed")):
                st.success(f"Checked {dr['checked']} account(s): all saved results read back correctly.")
            else:
                if dr["repaired"]:
                    st.success("Repaired from another copy: " + ", ".join(dr["repaired"]))
                if dr.get("vault_fixed"):
                    st.success("Re-wrote damaged copies: " + ", ".join(dr["vault_fixed"]))
                if dr["unrepaired"]:
                    st.error("Could not repair (no good copy anywhere): " + ", ".join(dr["unrepaired"]) +
                             ". Open each one and use Pull results to rebuild it from RMS.")
                if dr.get("vault_bad"):
                    st.error("Damaged and could not be re-written: " + ", ".join(dr["vault_bad"]))


def _library_view():
    _sync_library()                                      # at most every 30 s; also heals a wiped / different server
    _storage_banner(with_backup=True)
    rows = STORE.list()
    if not rows:
        st.markdown("**No accounts on this server yet.** If you have run accounts before, restore them in one of three "
                    "ways: a backup file (below), the shared folder once it is working (see Storage health), or straight "
                    "from RMS on the *RMS EDMs* page - the analysis is still in RMS, so its "
                    "results can always be rebuilt.")
        _up0 = st.file_uploader("Restore from a backup file", type=["json"], key="bk_up_empty")
        if _up0 is not None and st.button("Restore this backup", key="bk_go_empty", type="primary"):
            try:
                _a0, _u0 = STORE.import_all(_up0.getvalue())
                _sync_library(force=True)
                st.success(f"Restored: {_a0} added, {_u0} updated.")
                st.rerun()
            except Exception as exc:                          # noqa: BLE001
                st.error(f"Could not restore: {exc}")
    st.markdown('<div class="pg-title">Accounts</div><div class="pg-sub">Every quote you run is saved here - '
                'open one to see its results again without re-running anything.</div>', unsafe_allow_html=True)

    done = sum(1 for r in rows if r["status"] == "Complete" and r.get("has_results"))
    broken = [r for r in rows if r["status"] == "Complete" and not r.get("has_results")]
    prog = sum(1 for r in rows if r["status"] in ("In RMS", "Analysed", "Geocoded"))
    drafts = sum(1 for r in rows if r["status"] == "Draft")
    if _kpis and rows:
        st.markdown(_kpis([("Accounts", f"{len(rows):,}", "in the library", NAVY),
                           ("Complete", f"{done:,}", "results saved", "#2E7D5B"),
                           ("In progress", f"{prog:,}", "geocoded / in RMS / analysed", GOLD),
                           ("Drafts", f"{drafts:,}", "not yet run", "#8A94A6")]), unsafe_allow_html=True)

    if broken:
        st.warning(f"{len(broken)} account(s) are marked Complete but their saved results are missing "
                   f"({', '.join((r['account_key'] or '?') for r in broken[:5])}{'...' if len(broken) > 5 else ''}). "
                   "Open one to rebuild its results from RMS, or run 'Check and repair' under Storage health.")
    c1, c2, c3 = st.columns([3, 3, 1.6])
    q = c1.text_input("Search", placeholder="Account key, layer, EDM...", label_visibility="collapsed", key="lib_q")
    flt = c2.segmented_control("Show", ["All", "Complete", "In progress", "Draft"], default="All",
                               label_visibility="collapsed", key="lib_flt") if hasattr(st, "segmented_control") else "All"
    if c3.button("New quote", type="primary", width="stretch", key="lib_new"):
        _new_quote()
        st.rerun()

    flt = flt or "All"
    ql = (q or "").strip().lower()
    view = []
    for r in rows:
        if flt == "Complete" and r["status"] != "Complete":
            continue
        if flt == "In progress" and r["status"] not in ("In RMS", "Analysed", "Geocoded"):
            continue
        if flt == "Draft" and r["status"] != "Draft":
            continue
        if ql and ql not in " ".join(str(r.get(k, "")) for k in ("account_key", "layer", "edm_name", "status")).lower():
            continue
        view.append(r)

    if not rows:
        st.markdown('<div class="empty"><b>No accounts yet</b><div>Start a new quote - once its analysis has run, '
                    'the results are kept here.</div></div>', unsafe_allow_html=True)
    elif not view:
        st.info("Nothing matches that search.")
    else:
        recs = []
        for r in view:
            s = r["summary"] or {}
            cur = s.get("currency") or ""
            mi = s.get("mi_pct")
            recs.append({
                "Account": r["account_key"] or "(unnamed)", "Layer": r["layer"] or "", "UW": s.get("uw") or "",
                "Locations": s.get("locations") or None, "TIV": _cmp(s.get("tiv"), cur),
                "Quote AAL": _cmp(s.get("aal"), cur),
                f"Quote 1 in {s.get('rp', 250)}": _cmp(s.get("q_rp"), cur),
                f"Impact 1 in {s.get('rp', 250)}": _cmp(s.get("mi_amt"), cur),
                f"Marginal impact (1 in {s.get('rp', 250)})": f"{mi * 100:+.3f}%" if isinstance(mi, (int, float)) else "-",
                "Status": r["status"] if (r["status"] != "Complete" or r.get("has_results")) else "Results missing",
                "Saved": {"shared": "Shared folder", "local": "This server only", "none": "Not backed up"}.get(
                    (ss.get("vault_state") or {}).get(r["id"]), "-"),
                "Updated": _uk(r["updated"]),
            })
        df = pd.DataFrame(recs)
        ev = st.dataframe(df, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
                          key="lib_tbl", height=int(min(38 + 35 * len(df), 560)))
        sel = list(getattr(getattr(ev, "selection", None), "rows", []) or [])
        if sel:
            rec = view[sel[0]]
            a1, a2, a3, a4 = st.columns([1.4, 1.4, 1.4, 4])
            if a1.button("Open", type="primary", width="stretch", key="lib_open"):
                if _open_account(rec["id"]):
                    st.rerun()
                st.error("Could not open that account.")
            if a2.button("Duplicate", width="stretch", key="lib_dup", help="New draft with the same inputs - for re-quoting."):
                nid = STORE.duplicate(rec["id"])
                if nid:
                    _open_account(nid)
                    st.rerun()
            with a3.popover("Delete"):
                st.write(f"Delete **{rec['account_key'] or 'this account'}** from the library? "
                         "Nothing is removed from RMS.")
                if st.button("Yes, delete", key="lib_del"):
                    STORE.delete(rec["id"], ARCHIVE)
                    ss.get("vault_state", {}).pop(rec["id"], None)
                    st.rerun()
        else:
            st.caption("Select a row to open, duplicate or delete it.")

    _storage_panel(rows)
    with st.expander("Backup and restore"):
        st.caption(f"The library database is on the app server ({STORE.path}). Every run is also saved to a "
                   f"timestamped folder: {ARCHIVE.label}.")
        if st.button("Restore library from the run folders", key="bk_arch", disabled=not ARCHIVE.on_share,
                     help="Reads the saved run folders back into the library. Newer copies win."):
            try:
                added, updated = STORE.restore_from_archive(ARCHIVE)
                st.success(f"Restored from run folders: {added} added, {updated} updated.")
            except Exception as exc:                          # noqa: BLE001
                st.error(f"Could not restore: {exc}")
        b1, b2 = st.columns(2)
        b1.download_button("Download library backup", data=STORE.export_all(), width="stretch",
                           file_name=f"ANV_quote_library_{datetime.now():%Y%m%d_%H%M}.json", mime="application/json",
                           key="bk_dl")
        up = b2.file_uploader("Restore from a backup file", type=["json"], key="bk_up", label_visibility="collapsed")
        if up is not None and st.button("Restore this backup", key="bk_go"):
            try:
                added, updated = STORE.import_all(up.getvalue())
                st.success(f"Restored: {added} added, {updated} updated.")
            except Exception as exc:                          # noqa: BLE001
                st.error(f"Could not restore: {exc}")


# ==========================================================================
# WORKSPACE VIEW
# ==========================================================================
def _tracker(rows) -> str:
    out = []
    for label, state, detail in rows:
        out.append(f'<div class="trk-row {state}"><span class="dot"></span><span class="lbl">{label}</span>'
                   f'<span class="det">{detail}</span></div>')
    return f'<div class="trk">{"".join(out)}</div>'


# ---- Step 1: quote ---------------------------------------------------------
def _update_banner() -> None:
    """Shown on every step while the locations of an account that is already in RMS are being replaced."""
    u = ss.get("update_ctx")
    if not u:
        return
    st.info(f"**Replacing the locations of an account that is already in RMS** - EDM **{u['edm_name']}**, portfolio "
            f"**{u.get('portfolio_name') or u.get('portfolio_id')}**"
            + (f", account **{u['account_number']}**" if u.get("account_number") else "") + ". "
            "Nothing changes in RMS until step 3: the new locations are imported first, checked, and only then is the old "
            "account removed.")


def _load_rms_locations(exposure_id: str, account_key: str):
    """The locations currently in the EDM (newest account) as an editor table. Best effort - see anv_locations."""
    creds = _Creds(host=host, riskdata_key=rms_import_api_key, riskmodeler_key=rms_import_api_key, verify=verify_ssl)
    rows, _m = _pull_locs(_Http(verify_ssl), creds, exposure_id, account_key or "", None, False)
    return _L.frame_from_rms_rows(rows)


def _set_locations(df, notice: str = "") -> None:
    ss["draft"]["locations"] = _L.value_check(df).to_dict("records") if len(df) else [LOCATION_INPUT_DEFAULTS.copy()]
    # EQSL defaults to off, but locations that arrive with EQSL = Y (from RMS or the SOV) keep it: switch to per-location.
    if any(str(r.get("EQSL Y/N", "")).strip().upper() == "Y" for r in ss["draft"]["locations"]):
        ss["draft"]["eqsl_mode"] = "By location"
        for k in [k for k in ss.keys() if str(k).startswith("eqsl_mode_")]:
            ss.pop(k, None)
    ss["loc_ver"] = ss.get("loc_ver", 0) + 1
    ss["imp_ctr"] = ss.get("imp_ctr", 0) + 1
    if notice:
        ss["import_notice"] = notice
    for k in ("acc_df", "loc_df", "preview_rows", "geo_failed", "geo_coarse", "preflight_issues"):
        ss.pop(k, None)                                           # the files built from the old table are now out of date


def _fmt_money(v) -> str:
    try:
        v = float(v)
    except (TypeError, ValueError):
        v = 0.0
    return f"{int(round(v)):,}" if abs(v - round(v)) < 1e-9 else f"{v:,.2f}"


def _money_fix(key: str, fallback, label: str = "") -> None:
    """on_change for a money box: tidy what was typed into 10,000,000 (also accepts 10000000, $10,000,000, 10M, 2.5m, 750k);
    anything that is not a number goes back to the previous value."""
    v = _L.to_number(ss.get(key, ""), None)
    if v is None or v < 0 or v > LARGE_NUMBER_MAX:
        st.toast(f"'{ss.get(key, '')}' is not a valid amount{' for ' + label if label else ''} - the previous value was kept.")
        ss[key] = _fmt_money(fallback)
    else:
        ss[key] = _fmt_money(v)


def _money_input(box, label: str, value, key: str, help: str | None = None) -> int:
    """A text box that shows and accepts amounts with thousands separators (10,000,000). Returns the amount as a number."""
    if key not in ss:
        ss[key] = _fmt_money(value)
    box.text_input(label, key=key, on_change=_money_fix, args=(key, value, label), label_visibility="collapsed", help=help)
    v = _L.to_number(ss.get(key, ""), None)
    return int(round(v)) if (v is not None and 0 <= v <= LARGE_NUMBER_MAX) else int(value or 0)


def _layers_editor(draft: dict, n: int) -> None:
    """The layers: the first one is the quote's own (policy limit, attachment...), 'Add another layer' adds more. The locations
    are entered once; every extra layer is copied from the first inside RMS (as the Excel does)."""
    a = draft["account"]
    extras = draft.setdefault("extra_layers", [])
    st.markdown('<div class="h-sec">Layers</div>', unsafe_allow_html=True)
    st.caption("One row per layer. The locations below are used for every layer - the first layer is imported into RMS, and the "
               "others are copied from it inside RMS. Each layer is analysed on its own and shown on its own tab.")
    hdr = st.columns([1.1, 1.3, 1.2, 1.2, 1, 1, .8, .5])
    for c, t in zip(hdr, ["Layer", "Policy limit", "Attachment", "Premium", "Min deductible", "Max deductible", "Share %", ""]):
        c.markdown(f"<div style='font-size:.72rem;opacity:.7;font-weight:600'>{t}</div>", unsafe_allow_html=True)
    # --- layer 1 (the master) ---
    r = st.columns([1.1, 1.3, 1.2, 1.2, 1, 1, .8, .5])
    a["Layer Name"] = r[0].text_input("Layer 1", value=a["Layer Name"], placeholder="25M", key=f"q_layer_{n}", label_visibility="collapsed").strip()
    a["Policy Limit"] = _money_input(r[1], "Limit 1", a["Policy Limit"], f"q_lim_{n}")
    a["Attachment"] = _money_input(r[2], "Attachment 1", a["Attachment"], f"q_att_{n}")
    a["Premium"] = _money_input(r[3], "Premium 1", a["Premium"], f"q_prem_{n}")
    a["Min Ded"] = _money_input(r[4], "Min ded 1", a["Min Ded"], f"q_mind_{n}")
    a["Max Ded"] = _money_input(r[5], "Max ded 1", a["Max Ded"], f"q_maxd_{n}")
    a["Share %"] = float(r[6].number_input("Share 1", value=float(a["Share %"]), step=5.0, min_value=0.0, max_value=1000.0,
                                           format="%.2f", key=f"q_share_{n}", label_visibility="collapsed",
                                           help="Participation as a percentage of the layer - 100% = full layer."))
    r[7].markdown("<div style='padding-top:.45rem;opacity:.5;font-size:.75rem'>first</div>", unsafe_allow_html=True)
    # --- the others ---
    drop = None
    for i, x in enumerate(extras):
        uid = x.setdefault("_id", uuid.uuid4().hex[:6])
        r = st.columns([1.1, 1.3, 1.2, 1.2, 1, 1, .8, .5])
        x["Layer Name"] = r[0].text_input(f"Layer {i + 2}", value=x.get("Layer Name", ""), placeholder="50M", key=f"q_xl_{uid}_name_{n}",
                                          label_visibility="collapsed").strip()
        x["Policy Limit"] = _money_input(r[1], f"Limit {i + 2}", x.get("Policy Limit", 0), f"q_xl_{uid}_lim_{n}")
        x["Attachment"] = _money_input(r[2], f"Attachment {i + 2}", x.get("Attachment", 0), f"q_xl_{uid}_att_{n}")
        x["Premium"] = _money_input(r[3], f"Premium {i + 2}", x.get("Premium", 0), f"q_xl_{uid}_prem_{n}")
        x["Min Ded"] = _money_input(r[4], f"Min ded {i + 2}", x.get("Min Ded", 0), f"q_xl_{uid}_mind_{n}")
        x["Max Ded"] = _money_input(r[5], f"Max ded {i + 2}", x.get("Max Ded", 0), f"q_xl_{uid}_maxd_{n}")
        x["Share %"] = float(r[6].number_input(f"Share {i + 2}", value=float(x.get("Share %", 100.0)), step=5.0, min_value=0.0,
                                               max_value=1000.0, format="%.2f", key=f"q_xl_{uid}_share_{n}", label_visibility="collapsed"))
        if r[7].button("✕", key=f"q_xl_{uid}_del_{n}", help="Remove this layer"):
            drop = i
    if drop is not None:
        extras.pop(drop)
        _save()
        st.rerun()
    defs = _layer_defs(draft)
    b1, b2 = st.columns([1.4, 5])
    if b1.button("＋ Add another layer", key=f"q_addlayer_{n}", disabled=len(defs) >= _MAX_LAYERS,
                 help="A new layer starts with the previous layer's limit, attachment and deductibles."):
        extras.append(_blank_extra_layer(extras[-1] if extras else {**a}))
        extras[-1]["_id"] = uuid.uuid4().hex[:6]
        _save()
        st.rerun()
    if len(defs) > 1:
        b2.caption("Account keys used in RMS: " + " · ".join(f"**{d['name'] or '?'}** → {d['key'] or '?'}" for d in defs))
    for msg in _check_layers(defs):
        st.warning(msg)


def _flag_colour(v):
    return {"OK": "background-color: #C6EFCE; color: #006100", "Review": "background-color: #FFC7CE; color: #9C0006"}.get(v, "")


def _replacement_value_check(edited, n: int) -> None:
    """The Excel's Required Min $/sf check (Data!AS:AV) as an explicit step: enter the values, press the button, review the
    flagged buildings, then geocode. The result is kept in ss['val_check'] with a fingerprint of the data it looked at."""
    _sec("Replacement value check")
    sig = _L.check_signature(edited)
    has_rows = _L.frame_summary(edited)["rows"] > 0
    c1, c2 = st.columns([2, 6])
    vc = ss.get("val_check")
    current = bool(vc and vc["sig"] == sig)
    if c1.button("Replacement value check", key=f"q_vcheck_{n}", type="secondary" if current else "primary", width="stretch",
                 disabled=not has_rows, help="Compares each building's value per sq ft with the minimum for its state and construction."):
        rep, summ = _L.value_check_report(edited)
        ss["val_check"] = {"sig": sig, "report": rep, "summary": summ, "at": datetime.now().strftime("%d/%m/%Y %H:%M")}
        vc, current = ss["val_check"], True
    if not has_rows:
        c2.caption("Enter or load the locations first.")
        return
    if vc is None:
        c2.caption("Each building's value divided by its floor area is compared with the minimum $/sq ft for its state and construction "
                   "(the Excel's Required Min $/sf). Fill in the state, construction, floor area and building value, then press the button.")
        return
    if not current:
        c2.warning("The locations have changed since the last check - run it again.")
        return
    summ, rep = vc["summary"], vc["report"]
    c2.caption(f"Checked {vc['at']}.")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Locations", f"{summ['locations']:,}")
    m2.metric("OK", f"{summ['ok']:,}")
    m3.metric("Review", f"{summ['review']:,}")
    m4.metric("Could not be checked", f"{summ['not_checked']:,}")
    if summ["review"]:
        st.warning(f"{summ['review']} building(s) are below the minimum $/sq ft. Building values would need to be {_cmp(summ['shortfall'])} "
                   "higher to reach the minimum. Correct any that are wrong in the table above and run the check again - or carry on "
                   "if the values are right.")
    elif summ["ok"]:
        st.success("Every building that could be checked meets the minimum $/sq ft.")
    if summ["not_checked"]:
        st.caption(f"{summ['not_checked']} location(s) could not be checked - see the Note column (usually no floor area).")
    only = st.toggle("Only show the buildings that need attention", value=bool(summ["review"]), key=f"q_vc_only_{n}") if len(rep) else False
    shown = rep[rep["Flag"] != "OK"] if only else rep
    money0 = lambda v: "" if not v else f"{v:,.0f}"
    sty = shown.style.format({"Sq ft": money0, "Building value": "{:,.0f}", "Current $/sf": lambda v: "" if not v else f"{v:,.2f}",
                              "Required min $/sf": money0, "Evaluated value": money0, "Shortfall": money0})
    sty = (sty.map if hasattr(sty, "map") else sty.applymap)(_flag_colour, subset=["Flag"])
    st.dataframe(sty, hide_index=True, width="stretch", height=int(min(38 + 35 * max(len(shown), 1), 330)))
    st.caption("Required min $/sf = Valuation Matrix by state and ATC construction class. Evaluated value = required minimum x floor area "
               "(only for buildings flagged Review).")


def _step_quote():
    n = ss["nonce"]
    draft = ss["draft"]
    a = draft["account"]
    draft.setdefault("extra_layers", [])
    uctx = ss.get("update_ctx")
    _update_banner()
    _notice = ss.pop("import_notice", None)
    if _notice:
        st.success(_notice)
    tgt = ss.get("target_edm")
    if tgt:
        st.info(f"This quote will be imported into the existing EDM **{tgt['edm_name']}**"
                + (" after **all of its portfolios are deleted**." if tgt.get("clear_first") else ", alongside what is already in it."))

    # ---- the table is re-seeded from the saved draft whenever this step is (re)entered, so edits are never lost ----
    ver = ss.get("loc_ver", 0)
    if ss.pop("_entered_quote", False):
        ver += 1
        ss["loc_ver"] = ver
    seed_key = f"loc_seed_{n}_{ver}"
    if seed_key not in ss:
        for k_ in [k for k in ss.keys() if str(k).startswith("loc_seed_")]:
            del ss[k_]
        ss[seed_key] = _loc_frame(draft.get("locations"))

    # ---- update mode: start from what is in RMS ----
    if uctx and _L.is_blank_frame(ss[seed_key]) and not uctx.get("autoloaded"):
        uctx["autoloaded"] = True
        if rms_import_api_key:
            with _seismic_spinner("Reading the locations that are in RMS now..."):
                try:
                    df0 = _load_rms_locations(uctx["exposure_id"], a.get("Account Key", ""))
                    if len(df0):
                        _set_locations(df0, f"Loaded {len(df0):,} locations from RMS (address, values, construction, occupancy, "
                                            "stories, year built). Limits, deductibles, floor area and secondary modifiers are "
                                            "not read back - check the Terms columns.")
                        st.rerun()
                except Exception as exc:                                              # noqa: BLE001
                    if type(exc).__name__ in ("RerunException", "StopException"):
                        raise
                    st.warning(f"Could not read the locations from RMS: {exc}")

    # ---- policy ----
    _sec("Policy")
    r1 = st.columns([2, 1])
    account_key = r1[0].text_input("Account key", value=a["Account Key"], placeholder="ABC123", key=f"q_key_{n}",
                                   help="The account name, e.g. ABC123 - used for the first layer as typed. Other layers become <layer>_ABC123.")
    underwriter = r1[1].text_input("Underwriter", value=a["Underwriter Initials"], placeholder="TR", key=f"q_uw_{n}")
    r2 = st.columns(4)
    inception_date = r2[0].date_input("Inception", value=date.fromisoformat(a["Inception Date"]), format="DD/MM/YYYY",
                                      key=f"q_inc_{n}")
    expiry_date = r2[1].date_input("Expiry", value=date.fromisoformat(a["Expiry Date"]), format="DD/MM/YYYY", key=f"q_exp_{n}",
                                   help="Defaults to one year after today - change it to match the policy.")
    a["Account Key"], a["Underwriter Initials"] = account_key.strip(), underwriter.strip()
    a["Inception Date"], a["Expiry Date"] = inception_date.isoformat(), expiry_date.isoformat()
    _layers_editor(draft, n)

    # ---- UW notes ----
    st.markdown('<div class="h-sec">Underwriter notes</div>', unsafe_allow_html=True)
    notes = st.text_area("Underwriter notes", value=draft.get("uw_notes", ""), height=110, key=f"q_notes_{n}",
                         label_visibility="collapsed", placeholder="Anything the reader of the report should know about this risk: "
                         "assumptions, data caveats, referral points... Saved with the quote and printed in the PDF / Excel report.")
    if notes != draft.get("uw_notes", ""):
        draft["uw_notes"] = notes
        _save()

    # ---- locations ----
    _sec("Locations")
    cur_df = ss[seed_key]
    blank = _L.is_blank_frame(cur_df)
    if location_import_panel is None:
        st.error(f"The location loader could not start - {_LOAD_ERRORS.get('anv_ui') or 'see the logs'}")
    else:
        open_loader = st.toggle("Load locations from Excel (paste) or an SOV file", value=blank,
                                key=f"loc_open_{n}_{ss.get('imp_ctr', 0)}")
        if open_loader:
            with st.container(border=True):
                res = location_import_panel(key=f"loc_imp_{n}_{ss.get('imp_ctr', 0)}",
                                            memory_path=str(STORE.path.parent / "sov_mappings.json"),
                                            current_rows=0 if blank else len(cur_df))
                if res:
                    new = res["df"]
                    if res["mode"] == "add" and not blank:
                        new = pd.concat([_loc_frame(draft.get("locations")), new], ignore_index=True)
                        msg = f"Added {len(res['df']):,} locations - the quote now has {len(new):,}."
                    else:
                        msg = f"Loaded {len(new):,} locations."
                    _set_locations(new, msg)
                    st.rerun()

    number_cfg = {f: st.column_config.NumberColumn(min_value=0, max_value=LARGE_NUMBER_MAX, step=1, format="localized")
                  for f in LARGE_NUMBER_FIELDS if f not in _L.VALUE_COLS}      # 10,000,000
    number_cfg.update({f: st.column_config.NumberColumn(min_value=0, max_value=LARGE_NUMBER_MAX, step=0.0001, format="%g",
                                                        help="Below 1 = a share of the value (0.02 is 2%). 1 or more = dollars.")
                       for f in LARGE_NUMBER_FIELDS if f.lower().endswith("deductible")})
    _labels = {"LOCNAME": "Location name", "STREETNAME": "Street", "CITY": "City", "COUNTY": "County", "STATE": "State", "ZIPCODE": "ZIP"}
    text_cfg = {f: st.column_config.TextColumn(_labels.get(f, f)) for f in TEXT_FIELDS}
    core = ["LOCNAME", "STREETNAME", "CITY", "COUNTY", "STATE", "ZIPCODE", "Building Value", "Contents", "BI", "Construction",
            "Occupancy", "Number of Stories", "Year Built (YYYY)", "Floor Area (SQ FT)", "Number of Buildings",
            "Site Limit", "Site Deductible", "Buildings Deductible", "Contents Deductible", "BI deductible", "EQSL Y/N", "EQSL  Susceptibility"]
    st.markdown("#### Earthquake sprinkler leakage")
    eqsl_modes = ["Exclude all", "Include all", "By location"]
    eqsl_mode = st.radio("EQSL coverage", eqsl_modes, horizontal=True,
                         index=eqsl_modes.index(draft.get("eqsl_mode", "By location")), key=f"eqsl_mode_{n}")
    draft["eqsl_mode"] = eqsl_mode
    st.caption("Include or exclude EQSL for the whole quote, or set Y/N separately for each location.")
    everything = [c for c in LOCATION_INPUT_DEFAULTS if c not in _L.VALUE_COLS]
    t1, t2, t3 = st.columns([1.6, 1.6, 4])
    show_all = t1.toggle("Show every column", value=False, key=f"loc_all_{n}",
                         help="Secondary modifiers, sprinkler details and so on.")
    if t2.button("Clear the table", key=f"loc_clear_{n}"):
        _set_locations(pd.DataFrame(columns=list(LOCATION_INPUT_DEFAULTS)), "")
        st.rerun()
    t3.caption("One row per location. Paste straight from Excel into the table, or use the loader above. "
               "Dropdowns map to the RMS ATC codes; ZIP stays text so a leading zero is never lost.")
    edited = st.data_editor(
        ss[seed_key],
        column_config={
            **text_cfg, **number_cfg,
            "Construction": st.column_config.SelectboxColumn(options=options_list(CONSTRUCTION)),
            "Occupancy": st.column_config.SelectboxColumn(options=options_list(OCCUPANCY)),
            "Contents Damageability Grade": st.column_config.SelectboxColumn(options=options_list(CONTENTS_DAMAGE)),
            "Construction Quality": st.column_config.SelectboxColumn(options=options_list(CONSTRUCTION_QUALITY)),
            "Plan Irregularity": st.column_config.SelectboxColumn(options=options_list(PLAN_IRREGULARITY)),
            "Soft Story": st.column_config.SelectboxColumn(options=options_list(SOFT_STORY)),
            "Vertical Irregularity": st.column_config.SelectboxColumn(options=options_list(VERTICAL_IRREGULARITY)),
            "Cladding Type": st.column_config.SelectboxColumn(options=options_list(CLADDING_TYPE)),
            "Frame Bolted": st.column_config.SelectboxColumn(options=options_list(FRAME_BOLTED)),
            "Anchoring": st.column_config.SelectboxColumn(options=options_list(ANCHORING)),
            "Engineered Foundation": st.column_config.SelectboxColumn(options=options_list(ENGINEERED_FOUNDATION)),
            "Sprinkler Type": st.column_config.SelectboxColumn(options=options_list(SPRINKLER_TYPE)),
            "EQSL  Susceptibility": st.column_config.SelectboxColumn(options=options_list(SPRINKLER_LEAKAGE)),
            "EQSL Y/N": st.column_config.SelectboxColumn(options=["N", "Y"]),
            "Number of Buildings": st.column_config.NumberColumn(min_value=0, step=1),
            "Number of Stories": st.column_config.NumberColumn(min_value=0, step=1),
            "Year Built (YYYY)": st.column_config.NumberColumn(min_value=0, max_value=2100, step=1, format="%d"),
            "Year Upgraded (YYYY)": st.column_config.NumberColumn(min_value=0, max_value=2100, step=1, format="%d"),
            "Floor Area (SQ FT)": st.column_config.NumberColumn(
                min_value=0, step=1, format="localized", help="Needed for the replacement value check (building value / floor area)."),
        },
        column_order=everything if show_all else core,
        num_rows="dynamic", hide_index=True, width="stretch", key=f"loc_editor_{n}_{ver}",
    )
    edited = _L.value_check(edited)                       # the workbook's Required Min $/sf flag, worked out live
    draft["locations"] = edited.to_dict("records")
    if eqsl_mode == "By location":
        _active = edited["STREETNAME"].astype(str).str.strip().ne("")
        _flags = edited["EQSL Y/N"].astype(str).str.strip().str.upper()
        _missing = int((_active & ~_flags.isin(["Y", "N"])).sum())
        if _missing: st.warning(f"Set EQSL Y/N for {_missing} location(s) before export.")
    sm = _L.frame_summary(edited)
    st.caption(f"{sm['rows']:,} locations with a street address - total value {_cmp(sm['tiv'])}"
               + (f" - {sm['no_zip']} without a ZIP" if sm["no_zip"] else "")
               + (f" - {sm['no_value']} with no value" if sm["no_value"] else ""))
    flagged = _L.value_flags(edited)
    _replacement_value_check(edited, n)
    vc = ss.get("val_check")
    check_current = bool(vc and vc["sig"] == _L.check_signature(edited))

    b = st.columns([5, 1.2, 1.2, 2.4])
    b[0].caption("Your changes are kept when you move between steps.")
    save_btn = b[1].button("Save draft", width="stretch", key=f"q_save_{n}")
    check_btn = b[2].button("Check data", width="stretch", key=f"q_check_{n}",
                            help="Runs the preflight checks without geocoding anything.")
    go_btn = b[3].button("Geocode and build files", type="primary", width="stretch", key=f"q_go_{n}", disabled=not check_current,
                         help=None if check_current else "Run the Replacement value check above first (and again after any change to the values).")
    if not check_current:
        st.caption("Next step: press **Replacement value check** above, then geocode.")
    if save_btn:
        if _save():
            st.toast("Draft saved")
    pf_blocked = False
    if check_btn or go_btn:
        if _preflight is None:
            ss["preflight_issues"] = None
        else:
            issues = list(_preflight(_rms_account(draft["account"]), draft["locations"], inception_date, expiry_date))
            for msg in _check_layers(_layer_defs(draft)):
                issues.append({"level": "error", "where": "Layers", "msg": msg})
            if len(flagged):
                issues.append({"level": "warn", "where": "Locations",
                               "msg": f"{len(flagged)} location(s) are below the minimum $/sq ft for their state and construction - "
                                      "review the building value."})
            ss["preflight_issues"] = issues
            pf_blocked = any(i["level"] == "error" for i in issues)
    pf = ss.get("preflight_issues")
    if pf is not None:
        s_ = _pf_summarize(pf)
        if s_["error"]:
            st.error(f"{s_['error']} problem(s) must be fixed before geocoding ({s_['warn']} warning(s)).")
        elif s_["warn"]:
            st.warning(f"Checks passed with {s_['warn']} warning(s) - worth a look, but you can continue.")
        else:
            st.success("Checks passed" + (f" ({s_['info']} note(s))." if s_["info"] else "."))
        if pf:
            with st.expander("Check details", expanded=bool(s_["error"] or s_["warn"])):
                st.markdown(_pf_markdown(pf))
    if go_btn and not pf_blocked:
        if not api_key:
            st.warning("Set LI_API_KEY (Posit Connect: Vars tab) or paste it on the Settings page to geocode.")
        elif not account_key.strip():
            st.warning("Enter an account key.")
        else:
            _build_locations = edited.copy(deep=True)
            _mode = draft.get("eqsl_mode", "By location")
            if _mode != "By location":
                _build_locations["EQSL Y/N"] = "Y" if _mode == "Include all" else "N"
            else:
                _active = _build_locations["STREETNAME"].astype(str).str.strip().ne("")
                _flags = _build_locations["EQSL Y/N"].astype(str).str.strip().str.upper()
                if (_active & ~_flags.isin(["Y", "N"])).any():
                    st.error("Select EQSL Y or N for every location."); st.stop()
            api = GeocodeApi(host.strip(), api_key, verify=verify_ssl)
            with _seismic_spinner("Geocoding locations and building the RMS files..."):
                acc_df, loc_df, preview_rows, ok_count, total_count = geocode_and_build(
                    api, _rms_account(draft["account"]), _build_locations,
                    details_api=RmsAnalysisApi(rms_import_host, rms_import_api_key, verify=rms_import_verify_ssl)
                    if rms_import_api_key else None)
            if total_count == 0:
                st.warning("No location has a street name - add at least one above.")
            else:
                for k in ("verify_result", "pipeline_state", "res_state", "verify_override", "layer_runs"):
                    ss.pop(k, None)                # new files = a new run
                for k in [k for k in ss.keys() if str(k).startswith("res_state__")]:
                    ss.pop(k, None)
                if not (ss.get("update_ctx") or (ss.get("rms_import_job") or {}).get("recovered")):
                    ss.pop("rms_import_job", None)
                for k in GEO_STATE_KEYS:
                    ss.pop(k, None)
                preview_rows = _geo.ensure_rows(preview_rows)
                loc_df = _geo.apply_to_loc(loc_df, preview_rows)        # blank the coordinates that are not sent
                ss["acc_df"], ss["loc_df"], ss["preview_rows"] = acc_df, loc_df, preview_rows
                ss["geo_failed"], ss["geo_coarse"] = geocode_quality(preview_rows)
                ss["geo_ok"] = (ok_count, total_count)
                ss["files_sig"] = _draft_sig()
                if ss.get("acct_id") and not ss.get("update_ctx"):
                    STORE.clear_part(ss["acct_id"], "run")
                    STORE.clear_part(ss["acct_id"], "results")
                _save()
                _goto(S_GEO)
    elif go_btn and pf_blocked:
        st.error("Fix the items above, then try again. Nothing was sent to RMS.")


# ---- Step 2: geocode review ---------------------------------------------------
GEO_COMP_KEY = "geo_comp"
GEO_NUDGE_FT = [1, 2, 5, 10, 25, 50, 100, 250, 500]
GEO_UNDO_MAX = 60


def _geo_rows() -> list:
    ss["preview_rows"] = _geo.ensure_rows(ss.get("preview_rows") or [])
    return ss["preview_rows"]


def _geo_apply(rows, say: str = "") -> None:
    """After ANY change to the review rows: rewrite the LOC table, re-judge the quality, and keep the quote saved. The table, the
    boxes and the map are re-seeded from the rows (geo_ev), so what is on screen is always what will go into the LOC file."""
    try:
        ss["loc_df"] = _geo.apply_to_loc(ss["loc_df"], rows)
    except ValueError as exc:
        ss["geo_msg"] = ("error", str(exc))
        return
    ss["preview_rows"] = rows
    ss["geo_failed"], ss["geo_coarse"] = geocode_quality(rows)
    ss["geo_ev"] = ss.get("geo_ev", 0) + 1
    if say:
        ss["geo_msg"] = ("info", say)
    _save()


def _geo_push(i: int) -> None:
    """Remember location i as it is now, so the next change to it can be undone (as many steps back as you like)."""
    rows = _geo_rows()
    st_ = ss.setdefault("geo_undo", [])
    st_.append({"idx": i, "snap": _geo.snapshot(rows[i])})
    del st_[:-GEO_UNDO_MAX]


def _geo_undo() -> None:
    st_ = ss.get("geo_undo") or []
    if not st_:
        return
    rows = _geo_rows()
    item = st_.pop()
    if 0 <= item["idx"] < len(rows):
        _geo.restore(rows[item["idx"]], item["snap"])
        ss["geo_sel"] = item["idx"]
        ss["geo_focus_req"] = "visible"
        _geo_apply(rows, f"Undone - row {item['idx'] + 1} is back where it was.")


def _geo_all(include: bool) -> None:
    rows = _geo_rows()
    n = _geo.set_include_all(rows, include)
    _geo_apply(rows, (f"Coordinates will be sent for all {len(rows)} locations." if include else
                      f"No coordinates will be sent - RMS will geocode all {len(rows)} locations.") if n else "")


def _geo_include_one(i: int, key: str) -> None:
    rows = _geo_rows()
    _geo_push(i)
    _geo.set_include(rows, i, bool(ss.get(key)))
    _geo_apply(rows)


def _geo_coords_typed(i: int, key: str) -> None:
    rows = _geo_rows()
    pt, why = _geo.parse_coordinates(ss.get(key, ""))
    if pt is None:
        ss["geo_msg"] = ("error", why)
        ss["geo_ev"] = ss.get("geo_ev", 0) + 1                    # put the old value back in the box
        return
    _geo_push(i)
    ok, msg = _geo.set_point(rows, i, pt[0], pt[1])
    if not ok:
        ss["geo_undo"].pop()
        ss["geo_msg"] = ("error", msg)
        ss["geo_ev"] = ss.get("geo_ev", 0) + 1
        return
    ss["geo_focus_req"] = "visible"
    _geo_apply(rows)
    if msg:
        ss["geo_msg"] = ("warning", msg)


def _geo_nudge(i: int, north: float, east: float) -> None:
    rows = _geo_rows()
    r = rows[i]
    if not _geo.has_coords(r):
        ss["geo_msg"] = ("error", "This location has no coordinates yet - drag its pin onto the map, or paste some.")
        return
    step = float(ss.get("geo_step", 10))
    lat, lon = _geo.nudge_ft(float(r["Latitude"]), float(r["Longitude"]), north * step, east * step)
    _geo_push(i)
    ok, msg = _geo.set_point(rows, i, lat, lon)
    if ok:
        ss["geo_focus_req"] = "visible"
        _geo_apply(rows)
        if msg:
            ss["geo_msg"] = ("warning", msg)
    else:
        ss["geo_undo"].pop()
        ss["geo_msg"] = ("error", msg)


def _geo_reset(i: int) -> None:
    rows = _geo_rows()
    _geo_push(i)
    _geo.reset_point(rows, i)
    ss["geo_focus_req"] = "visible"
    _geo_apply(rows, "Put back where the address was geocoded.")


def _geo_sel_changed() -> None:
    ss["geo_focus_req"] = "selected"                               # picked from the list: zoom the map to it


def _geo_map_events(rows) -> None:
    """What the map sent since the last run - handled BEFORE any widget is drawn, so the location list can follow a click on a pin.
    'select' = a pin was clicked; 'move' = a pin was dropped somewhere. Several quick moves arrive together and are all applied."""
    sid = ss.get("geo_sid")
    evs = _geomap.new_events(ss.get(GEO_COMP_KEY), sid, ss.get("geo_done", 0))
    if not evs:
        return
    changed, last_msg = False, None
    known = {x["id"] for x in _geo_sources()}
    for e in evs:
        ss["geo_done"] = max(ss.get("geo_done", 0), e["n"])
        if e["event"] == "layer":                                      # Map / Aerial switch: remembered, nothing else changes
            if e.get("src") in known:
                ss["geo_layer"] = e["src"]
            continue
        i = e["idx"]
        if not (0 <= i < len(rows)):
            continue
        if e["event"] == "select":
            ss["geo_sel"] = i
            ss["geo_from_map"] = i
        else:
            _geo_push(i)
            ok, msg = _geo.set_point(rows, i, e.get("lat"), e.get("lon"))
            if ok:
                changed = True
                ss["geo_sel"] = i
                ss["geo_from_map"] = i
                if msg:
                    last_msg = ("warning", msg)
            else:
                ss["geo_undo"].pop()
                last_msg = ("error", msg)
    if changed:
        _geo_apply(rows)
    if last_msg:
        ss["geo_msg"] = last_msg


def _geo_sources() -> list:
    """The map tile sources: OpenStreetMap streets and USGS aerial imagery - both free, no key. MAP_TILE_URL adds your own in front, and
    GOOGLE_MAPS_API_KEY (an environment variable - never written into this file) adds Google's satellite and road maps."""
    return _geomap.default_sources(_secret("MAP_TILE_URL"), _secret("MAP_ATTRIBUTION"), _secret("MAP_TILE_MAX_ZOOM"), _secret("GOOGLE_MAPS_API_KEY"))


def _geo_pins(rows) -> list:
    out = []
    for i, r in enumerate(rows):
        has, sent, moved = _geo.has_coords(r), bool(r.get("Include", True)), bool(r.get("Moved"))
        col = [140, 140, 140] if not sent else [37, 99, 235] if moved else list(resolution_marker_color(r.get("Resolution Code"), True))[:3]
        if not has:
            col = [234, 88, 12]
        p = {"idx": i, "num": i + 1, "has": has, "col": col, "sent": sent, "moved": moved,
             "label": f"{i + 1} · {r.get('STREETNAME', '')}, {r.get('CITY', '')}  -  {_geo.status_of(r)}"}
        if has:
            p["lat"], p["lon"] = float(r["Latitude"]), float(r["Longitude"])
        if moved and _geo._f(r.get("Orig Latitude")) is not None:
            p["olat"], p["olon"] = float(r["Orig Latitude"]), float(r["Orig Longitude"])
        out.append(p)
    return out


def _geo_fallback_deck(rows, sel: int):
    """Used only if the interactive map cannot be created here: every location, the selected one ringed; click a dot to select it."""
    pts, ring = [], []
    for i, r in enumerate(rows):
        if not _geo.has_coords(r):
            continue
        lat, lon = float(r["Latitude"]), float(r["Longitude"])
        col = [140, 140, 140, 190] if not r.get("Include", True) else [37, 99, 235, 235] if r.get("Moved") else resolution_marker_color(r.get("Resolution Code"), True)
        pts.append({"idx": i, "lon": lon, "lat": lat, "fill_color": col, "label": f"{i + 1} · {r.get('STREETNAME', '')}  -  {_geo.status_of(r)}"})
        if i == sel:
            ring.append({"lon": lon, "lat": lat})
    if not pts:
        return None
    layers = [pdk.Layer("ScatterplotLayer", data=pts, id="pts", get_position="[lon, lat]", get_fill_color="fill_color", get_radius=250,
                        radius_min_pixels=6, radius_max_pixels=18, pickable=True, stroked=True, get_line_color=[255, 255, 255], line_width_min_pixels=1)]
    if ring:
        layers.append(pdk.Layer("ScatterplotLayer", data=ring, id="ring", get_position="[lon, lat]", filled=False, stroked=True,
                                get_line_color=[234, 88, 12, 255], line_width_min_pixels=3, get_radius=10, radius_min_pixels=14, radius_max_pixels=26))
    lats, lons = [p["lat"] for p in pts], [p["lon"] for p in pts]
    lat0, lon0 = (min(lats) + max(lats)) / 2, (min(lons) + max(lons)) / 2
    span = max(_geo.haversine_m(min(lats), lon0, max(lats), lon0), _geo.haversine_m(lat0, min(lons), lat0, max(lons)), 400.0)
    return pdk.Deck(layers=layers, initial_view_state=pdk.ViewState(latitude=lat0, longitude=lon0, zoom=min(16.0, _geo.zoom_for_span(lat0, span * 1.4, 640))),
                    map_provider=None, tooltip={"html": "{label}"})       # no basemap: CARTO's now needs a key


def _geo_fallback_clicked(rows) -> None:
    ev = ss.get("geo_fb_map")
    try:
        objs = ev.selection.objects if ev else {}
        pt = (objs.get("pts") or [None])[0]
    except Exception:                                              # noqa: BLE001
        return
    if pt and pt.get("idx") is not None and int(pt["idx"]) != ss.get("geo_sel"):
        ss["geo_sel"] = int(pt["idx"])


def _step_geocode():
    if "acc_df" not in ss:
        st.info("Complete the quote and press **Geocode and build files** first.")
        if st.button("Back to the quote", key="geo_back"):
            _goto(S_QUOTE)
        return
    acc_df, loc_df = ss["acc_df"], ss["loc_df"]
    # Everything that can appear or disappear while a pin is being moved lives in ONE container that is always there. If an alert were
    # added or removed directly above the map, Streamlit would see the map at a new position and rebuild it - and a rebuilt map loses
    # the pan and zoom the user had.
    top_alerts = st.container()
    with top_alerts:
        _update_banner()
        _stale_files_warning()
    rows = _geo_rows()
    n = len(rows)
    comp = _geomap.get_component()
    if not ss.get("geo_sid"):
        ss["geo_sid"], ss["geo_done"] = uuid.uuid4().hex[:8], 0
        ss["geo_focus"] = {"token": 1, "mode": "fit"}
    if n:
        if not isinstance(ss.get("geo_sel"), int) or not (0 <= ss["geo_sel"] < n):
            ss["geo_sel"] = next((i for i, r in enumerate(rows) if not _geo.has_coords(r)), 0)
        if comp is not None:
            _geo_map_events(rows)                                      # a pin picked up / dropped since the last run
        else:
            _geo_fallback_clicked(rows)
    failed, coarse = ss.get("geo_failed") or [], ss.get("geo_coarse") or []
    cnt = _geo.counts(rows)
    tiv = _draft_tiv(ss["draft"])
    if _kpis:
        st.markdown(_kpis([
            ("Locations", f"{cnt['total']:,}", "with a street address", NAVY),
            ("Coordinates sent", f"{cnt['sent']:,} / {cnt['total']:,}", "hand-placed or from the SOV", TEAL if cnt["sent"] else "#8A94A6"),
            ("RMS will geocode", f"{cnt['rms_geocodes']:,}", "sent without coordinates", "#2E7D5B"),
            ("Placed by hand", f"{cnt['moved']:,}", "pin moved on the map", TEAL if cnt["moved"] else "#8A94A6"),
            ("Total TIV", _kfmt(tiv, True), "building + contents + BI", "#8A94A6")]), unsafe_allow_html=True)
    alerts = st.container()                                            # fixed slot: see the note above
    with alerts:
        if cnt["no_match"]:
            nomatch = [(k + 1, str(r.get("STREETNAME", ""))) for k, r in enumerate(rows) if not _geo.has_coords(r)]
            st.warning(f"{cnt['no_match']} location(s) did not geocode, so no coordinates are sent and RMS will geocode them: "
                       + "; ".join(f"row {k} ({street[:30]})" for k, street in nomatch[:8]) + (" ..." if len(nomatch) > 8 else "")
                       + ". You can also fix the address (step 1), or select the row and drag its pin from the corner of the map onto the building.")
        if coarse:
            st.warning(f"{len(coarse)} location(s) only matched to postcode level or coarser: "
                       + "; ".join(f"row {g['row']} ({g['street'][:24]} - {g['why']})" for g in coarse[:6])
                       + (" ..." if len(coarse) > 6 else "") + ". Drag the pin onto the building, or let RMS geocode them.")
        _nd = [(k + 1, r[_geo.GEO_NOTE]) for k, r in enumerate(rows) if _geo.sends_coords(r) and r.get(_geo.GEO_NOTE)]
        if _nd:
            st.warning(f"{len(_nd)} location(s) will be sent without a location code or confidence (GEOLOCCODE, GEOCONFIDENCE): "
                       + "; ".join(f"row {k} - {why}" for k, why in _nd[:3]) + (" ..." if len(_nd) > 3 else ""))
        _gm = ss.pop("geo_msg", None)
        if _gm:
            {"error": st.error, "warning": st.warning, "info": st.info}.get(_gm[0], st.info)(_gm[1])

    _sec("Coordinates")
    b1, b2, b3 = st.columns([2.2, 2.6, 4])
    b1.button("Use geocoder coordinates for all", key="geo_inc_all", width="stretch", on_click=_geo_all, args=(True,),
              help="Put the latitude / longitude shown here, and the geocoder's match details, into the LOC file for every location. RMS "
                   "then skips its own geocode for them (it always runs the hazard lookup), so results can differ from a normal RMS run.")
    b2.button("Let RMS geocode all (send none)", key="geo_exc_all", width="stretch", on_click=_geo_all, args=(False,),
              help="Leave latitude, longitude and the match details blank for every location, so RMS geocodes them itself during "
                   "the geocode + hazard step (the default).")
    b3.caption("By default RMS geocodes every address itself, so results match a normal RMS run; the map here is a check. "
               "Only a pin you place by hand, or coordinates from the SOV, are sent. Choose per location in the table, "
               "or on the right of the map.")

    if n:
        ss.setdefault("geo_step", 10)
        left, right = st.columns([2.2, 1])
        with right:
            st.markdown("**Move a point**")
            st.selectbox("Location", range(n), key="geo_sel", label_visibility="collapsed", on_change=_geo_sel_changed,
                         format_func=lambda i: f"{i + 1} · {str(rows[i].get('STREETNAME', ''))[:26]}, {str(rows[i].get('CITY', ''))[:14]}")
            i = int(ss["geo_sel"])
            r = rows[i]
            ev = ss.get("geo_ev", 0)
            st.caption(f"{_geo.status_of(r)}  ·  {r.get('Resolution Type') or 'no precision'}")
            ck = f"geo_txt_{i}_{ev}"
            if ck not in ss:
                ss[ck] = _geo.fmt_coords(r.get("Latitude"), r.get("Longitude"))
            st.text_input("Latitude, longitude", key=ck, on_change=_geo_coords_typed, args=(i, ck),
                          placeholder="37.789700, -122.399600",
                          help="Type or paste a latitude and longitude - for example the numbers you get by right-clicking a point on "
                               "Google Maps or Bing Maps, a Google Maps link, or degrees / minutes / seconds. Press Enter to apply.")
            st.selectbox("Nudge by", GEO_NUDGE_FT, key="geo_step", format_func=lambda ft: f"{ft} ft")
            # a compass: North at the top, South at the bottom, West on the left, East on the right (same as the map)
            pad_top, pad_mid, pad_bot = st.columns(3), st.columns(3), st.columns(3)
            pad_top[1].button("▲  N", key="geo_n", width="stretch", on_click=_geo_nudge, args=(i, 1, 0), help="Move the pin north (up on the map)")
            pad_mid[0].button("◀  W", key="geo_w", width="stretch", on_click=_geo_nudge, args=(i, 0, -1), help="Move the pin west (left on the map)")
            pad_mid[1].markdown("<div style='text-align:center;padding-top:.45rem;opacity:.55;font-size:.8rem'>"
                                f"{int(ss.get('geo_step', 10))} ft</div>", unsafe_allow_html=True)
            pad_mid[2].button("E  ▶", key="geo_e", width="stretch", on_click=_geo_nudge, args=(i, 0, 1), help="Move the pin east (right on the map)")
            pad_bot[1].button("▼  S", key="geo_s", width="stretch", on_click=_geo_nudge, args=(i, -1, 0), help="Move the pin south (down on the map)")
            ik = f"geo_inc_{i}_{ev}"
            st.toggle("Send these coordinates to RMS", value=bool(r.get("Include", True)) and _geo.has_coords(r), key=ik,
                      disabled=not _geo.has_coords(r), on_change=_geo_include_one, args=(i, ik),
                      help="Off: the coordinates are left out of the LOC file and RMS geocodes this location itself.")
            c1, c2 = st.columns(2)
            c1.button("Undo", key="geo_undo_btn", width="stretch", on_click=_geo_undo, disabled=not ss.get("geo_undo"),
                      help=f"Take back the last change ({len(ss.get('geo_undo') or [])} step(s) remembered).")
            c2.button("Put it back", key="geo_reset", width="stretch", on_click=_geo_reset, args=(i,),
                      disabled=not r.get("Moved"), help="Return to where the address was geocoded.")
            if _geo.has_coords(r):
                st.link_button("Open in Google Maps (satellite)", _geo.google_maps_url(float(r["Latitude"]), float(r["Longitude"])), width="stretch",
                               help="Opens a satellite view of this spot in a new tab. Right-click the building, click the coordinates "
                                    "that appear to copy them, and paste them into the box above.")
        with left:
            if comp is not None:
                fo = ss["geo_focus"]
                req = ss.pop("geo_focus_req", None)
                if req and ss.get("geo_from_map") != i:
                    fo = ss["geo_focus"] = {"token": fo["token"] + 1, "mode": req}
                ss["geo_from_map"] = None
                _geomap.render(comp, key=GEO_COMP_KEY, sid=ss["geo_sid"], ack=ss.get("geo_done", 0), pins=_geo_pins(rows), sel=i,
                               focus_token=fo["token"], focus=fo["mode"], height=560,
                               sources=_geo_sources(), layer=ss.get("geo_layer", ""))
                st.markdown('<div class="legend">Pin colour = geocode precision'
                            '<span style="background:#228B22"></span>street level or better'
                            '<span style="background:#FFC107"></span>postcode / city'
                            '<span style="background:#DC3545"></span>county or coarser'
                            '<span style="background:#2563EB"></span>placed by hand'
                            '<span style="background:#8C8C8C"></span>not sent (RMS geocodes)'
                            '<span style="background:#EA580C"></span>selected / no coordinates yet</div>', unsafe_allow_html=True)
                st.caption("Click a pin to select it. **Pick a pin up and drop it where the building is** - as many times as you like; "
                           "Undo takes the last move back. Drag the map to pan, scroll to zoom. Distances are in feet.")
            else:
                deck = _geo_fallback_deck(rows, i)
                if deck is None:
                    st.info("No location has coordinates to plot.")
                else:
                    try:
                        st.pydeck_chart(deck, on_select="rerun", selection_mode="single-object", key="geo_fb_map", height=520)
                    except TypeError:
                        st.pydeck_chart(deck)
                st.warning("The drag-and-drop map could not start here, so this plain map (no streets behind the dots) can only select a "
                           "location. Use the box on the right (or the compass buttons) to move a point.")

        with st.expander("Locations table  -  tick which locations send coordinates, or edit them", expanded=n <= 12):
            ev = ss.get("geo_ev", 0)
            tdf = pd.DataFrame([{"Send": bool(r.get("Include", True)) and _geo.has_coords(r), "#": k + 1,
                                 "Street": r.get("STREETNAME", ""), "City": r.get("CITY", ""), "State": r.get("State (resolved)", ""),
                                 "Precision": r.get("Resolution Type") or "", "Latitude": r.get("Latitude"),
                                 "Longitude": r.get("Longitude"), "Data source": _geo.data_source_label(r.get("Geo Data Source")),
                                 "Match code": r.get("Geo Match Code") or "",
                                 "Location code": r.get("Geo Loc Code") or "", "Confidence": r.get("Geo Confidence"), "Status": _geo.status_of(r)} for k, r in enumerate(rows)])
            ed = st.data_editor(tdf, hide_index=True, width="stretch", key=f"geo_tbl_{ev}", num_rows="fixed",
                                height=int(min(38 + 35 * n, 420)),
                                disabled=["#", "Street", "City", "State", "Precision", "Data source", "Match code", "Location code", "Confidence",
                                          "Status"],
                                column_config={"Send": st.column_config.CheckboxColumn(help="Tick to send this location's coordinates to RMS. "
                                                                                           "Untick to let RMS geocode it."),
                                               "Latitude": st.column_config.NumberColumn(format="%.6f"),
                                               "Longitude": st.column_config.NumberColumn(format="%.6f")})
            tbl = [{"Include": bool(a), "Latitude": b, "Longitude": c_} for a, b, c_ in zip(ed["Send"], ed["Latitude"], ed["Longitude"])]
            before = [(bool(r.get("Include", True)) and _geo.has_coords(r), _geo._f(r.get("Latitude")), _geo._f(r.get("Longitude")))
                      for r in rows]
            after = [(t["Include"], _geo._f(t["Latitude"]), _geo._f(t["Longitude"])) for t in tbl]
            if before != after:
                for k in range(n):
                    if before[k] != after[k]:
                        _geo_push(k)
                probs = _geo.apply_table(rows, tbl)
                _geo_apply(rows)
                if probs:
                    ss["geo_msg"] = ("warning", " ".join(probs[:4]))
                st.rerun()
            st.caption("Latitude and longitude can be edited here too. A point placed by hand is always sent.")
        if cnt["sent"] and not skip_prev_geocoded:
            st.warning("'Skip re-geocoding in RMS' is off on the Settings page, so RMS will geocode every location again and replace the "
                       "coordinates and match details sent from here. Turn it on to keep them.")
        elif cnt["sent"]:
            st.caption("When RMS runs the geocode step it is told to skip locations that already have coordinates, so the points above "
                       "are kept and only the ones sent without coordinates are geocoded by RMS. The hazard lookup always runs for every location.")

    with st.expander("RMS import files (ACC / LOC)"):
        t1, t2 = st.tabs(["ACC", "LOC"])
        t1.dataframe(acc_df, width="stretch", hide_index=True)
        t2.dataframe(ss["loc_df"], width="stretch", hide_index=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base = ss["draft"]["account"]["Account Key"] or "export"
        d1, d2 = st.columns(2)
        d1.download_button("Download ACC (.csv)", data=acc_df.to_csv(index=False).encode("utf-8"),
                           file_name=f"{base}_ACC_{stamp}.csv", mime="text/csv", width="stretch", key="dl_acc")
        d2.download_button("Download LOC (.csv)", data=ss["loc_df"].to_csv(index=False).encode("utf-8"),
                           file_name=f"{base}_LOC_{stamp}.csv", mime="text/csv", width="stretch", key="dl_loc")
    _update_compare_panel()
    st.markdown("")
    n1, n2, _ = st.columns([1.2, 1.6, 5])
    if n1.button("Back", key="geo_prev", width="stretch"):
        _goto(S_QUOTE)
    if n2.button("Continue to RMS", type="primary", key="geo_next", width="stretch"):
        _goto(S_RUN)


# ---- Step 3: RMS run -------------------------------------------------------------
import math as _math


def _edm_eta(elapsed: float) -> float:
    """Estimated share (0-1) of the EDM build done after `elapsed` seconds. Eases toward ~97%, never reaches 100%
    until RMS confirms the EDM - so the bar keeps moving but never claims to be finished early."""
    return min(0.97, 1.0 - _math.exp(-max(elapsed, 0.0) / 100.0))


def _edm_with_progress(rms_api, edm_name: str, tick):
    """Same result as rms_api.get_or_create_edm(), but ticks once a second so a progress bar can move smoothly.
    Returns (exposure_id, diagnostic_message); exposure_id is '' on failure."""
    eid = rms_api.resolve_exposure_id(edm_name)
    if eid:
        return eid, ""
    url = (f"https://{rms_api.host}/riskmodeler/v1/datasources"
           f"?datasourcename={quote(edm_name)}&operation=CREATE")
    status, text, _h = rms_api._post(url, "")
    if status != 409 and not (200 <= status < 300):
        return "", (f"EDM CREATE request was rejected by RMS.\nURL: {url}\n"
                    f"HTTP status: {status}\nResponse: {text}")
    limit = RMS_EDM_WAIT_ATTEMPTS * RMS_EDM_WAIT_SECONDS
    t0 = time.time()
    last_check = 0.0
    while True:
        elapsed = time.time() - t0
        tick(elapsed)
        if elapsed - last_check >= RMS_EDM_WAIT_SECONDS:
            last_check = elapsed
            eid = rms_api.resolve_exposure_id(edm_name)
            if eid:
                return eid, ""
        if elapsed > limit:
            break
        time.sleep(1)
    return "", (f"RMS accepted the EDM create request (HTTP {status}), but the EDM never became findable. "
                f"Waited {int(limit)}s for '{edm_name}'.\nCreate response: {text}")


_IMP_OK = ("COMPLETED", "COMPLETE", "SUCCESS", "SUCCEEDED", "FINISHED", "DONE")
_IMP_BAD = ("FAILED", "ERROR", "CANCELLED", "CANCELED")


def _refresh_import(job) -> None:
    """One status check. If RMS reports no recognisable end state, fall back to what is actually in RMS:
    if every location is already there, the import is finished."""
    api = RmsImportApi(rms_import_host, rms_import_api_key, verify=rms_import_verify_ssl)
    status, url, raw = api.check_job_status_once(job["job_id"], cached_status_url=job.get("status_url", ""))
    job["status_url"] = url
    ss["import_seen"] = status
    if status in _IMP_OK:
        job["import_status"] = "COMPLETED"
    elif status in _IMP_BAD:
        job["import_status"] = "FAILED"
        ss["import_log"] = (raw or "")[:1500]
    elif "loc_df" in ss and job.get("portfolio_id"):
        try:
            verifier = ImportVerifier(rms_import_host, rms_import_api_key, verify=rms_import_verify_ssl)
            res = verify_location_count(verifier, job["exposure_id"], job["portfolio_id"], len(ss["loc_df"]))
            if res.get("match") and not res.get("error"):
                job["import_status"] = "COMPLETED"
                ss["import_seen"] = f"{status} (locations confirmed in RMS)"
        except Exception:                                           # noqa: BLE001
            pass


def _run_import(edm_name: str, account_key: str, portfolio_id: str = "", wipe: bool = False) -> None:
    """Create/resolve the EDM, (optionally) delete what is already in it, make the portfolio (or use the one given), upload both
    files, submit the MRI import and poll it. While it runs an Abort button is on screen; if it is pressed Streamlit stops this
    function at its next update, and the next run finds `run_busy` still set and shows the Abort button again to carry it out."""
    ss["run_busy"] = time.time()
    _abort_button(ss.get("rms_import_job"), "run_abort_busy")
    _run_import_body(edm_name, account_key, portfolio_id, wipe)
    ss.pop("run_busy", None)                                  # only reached when the import ran to the end (or stopped itself)


def _run_import_body(edm_name: str, account_key: str, portfolio_id: str, wipe: bool) -> None:
    acc_bytes = ss["acc_df"].to_csv(index=False).encode("utf-8")
    loc_bytes = ss["loc_df"].to_csv(index=False).encode("utf-8")
    rms_api = RmsImportApi(rms_import_host.strip(), rms_import_api_key, verify=rms_import_verify_ssl)
    st.caption("Keep this page open while RMS builds the database - it usually takes a few minutes.")
    wave_slot = st.empty()
    wave_slot.markdown(_seismic_markup(1, "Starting import"), unsafe_allow_html=True)
    bar = st.progress(0.01, text="Starting import")
    _bar_last = [0.01]

    def bar_set(frac, text):
        _bar_last[0] = min(max(frac, 0.0), 1.0)
        bar.progress(_bar_last[0], text=text)
        wave_slot.markdown(_seismic_markup(_bar_last[0] * 100, text), unsafe_allow_html=True)

    def bar_stop(text):
        bar.progress(_bar_last[0], text=text)
        wave_slot.markdown(_seismic_markup(_bar_last[0] * 100, text), unsafe_allow_html=True)
    box = st.status("Starting import...", expanded=True)
    lines = []

    def log(msg):
        lines.append(msg)
        box.write(msg)
    try:
        box.update(label="Resolving or creating the EDM...")

        def tick(elapsed):
            mins, secs = divmod(int(elapsed), 60)
            bar_set(0.02 + 0.68 * _edm_eta(elapsed), f"Building the EDM in RMS  -  {mins}:{secs:02d} elapsed")
        log(f"Resolving EDM '{edm_name}'...")
        exposure_id, diag = _edm_with_progress(rms_api, edm_name, tick)
        if not exposure_id:
            log(f"Failed to resolve or create the EDM.\n{diag}")
            box.update(label="EDM creation failed", state="error")
            bar_stop("EDM creation failed")
            return
        log(f"EDM confirmed (exposureId {exposure_id})")
        if wipe:                                               # replace: the EDM is emptied first, then the new quote goes in
            http, creds = _Http(verify_ssl), _rms_creds()
            ports = _A.list_portfolios(http, creds, exposure_id)
            if ports:
                box.update(label=f"Deleting the {len(ports)} existing portfolio(s)...")
                bar_set(0.66, "Deleting what is already in the EDM")
                res = _A.delete_portfolios(http, creds, exposure_id, [p["portfolio_id"] for p in ports], log=log)
                if any(not r[1] for r in res):
                    log("A delete failed, so nothing was imported. Nothing else was changed.")
                    box.update(label="Could not empty the EDM", state="error")
                    bar_stop("Could not empty the EDM")
                    return
                gone = _A.wait_portfolios_gone(http, creds, exposure_id, [p["portfolio_id"] for p in ports], timeout=300,
                                               tick=lambda s, nleft: bar_set(0.66, f"RMS is deleting - {nleft} left ({s}s)"))
                if not gone:
                    log("RMS had not finished deleting after 5 minutes, so nothing was imported.")
                    box.update(label="The EDM was not emptied in time", state="error")
                    bar_stop("The EDM was not emptied in time")
                    return
                log("The EDM is empty.")
        bar_set(0.70, "EDM ready")
        box.update(label="Creating the portfolio...")
        bar_set(0.73, "Creating the portfolio")
        if not portfolio_id:                                   # an existing portfolio is used as it is (replace mode)
            portfolio_id = rms_api.ensure_portfolio_by_identifier(exposure_id, account_key)
        log(f"Portfolio ready (portfolioId {portfolio_id})" if portfolio_id
            else "Could not create or resolve a portfolio - the import would target the EDM directly.")
        box.update(label="Uploading the files...")
        bar_set(0.79, "Uploading the ACC and LOC files")
        folder_ok, folder_id, acc_upload, loc_upload = rms_api.create_import_folder()
        if not folder_ok:
            log("Failed to create the import folder.")
            box.update(label="Import folder creation failed", state="error")
            bar_stop("Import folder creation failed")
            return
        acc_ok, acc_err = rms_api.upload_file_to_s3(acc_upload, acc_bytes)
        log(f"ACC upload: {'OK' if acc_ok else acc_err}")
        loc_ok, loc_err = rms_api.upload_file_to_s3(loc_upload, loc_bytes)
        log(f"LOC upload: {'OK' if loc_ok else loc_err}")
        if not (acc_ok and loc_ok):
            box.update(label="File upload failed", state="error")
            bar_stop("File upload failed")
            return
        box.update(label="Submitting the import job...")
        bar_set(0.86, "Submitting the import job")
        job_id, raw = rms_api.submit_import_job(folder_id, exposure_id, portfolio_id, currency="USD")
        if not job_id:
            log(f"Import job submission failed.\nRaw response: {raw[:500]}")
            box.update(label="Import job submission failed", state="error")
            bar_stop("Import job submission failed")
            return
        log(f"Import job submitted (jobId {job_id})")
        for k in ("verify_result", "pipeline_state", "res_state", "verify_override", "launch_error", "run_stamp", "arch_hash",
                  "layer_runs", "abort_msg"):
            ss.pop(k, None)                                     # a new import job is a new run -> new folder
        for k in [k for k in ss.keys() if str(k).startswith("res_state__")]:
            ss.pop(k, None)
        if ss.get("acct_id"):
            STORE.clear_part(ss["acct_id"], "results")
        ss["rms_import_job"] = {"job_id": job_id, "exposure_id": exposure_id, "portfolio_id": portfolio_id,
                                "edm_name": edm_name, "status_url": "", "import_status": "RUNNING"}
        _save()
        box.update(label="Waiting for the import to finish...")
        bar_set(0.88, "Waiting for RMS to finish the import")
        final, status_url = "UNKNOWN", ""
        for i in range(1, 13):
            time.sleep(5)
            final, status_url, _raw = rms_api.check_job_status_once(job_id, cached_status_url=status_url)
            log(f"Import status {i}/12: {final}")
            bar_set(0.88 + 0.12 * i / 12, f"Waiting for RMS to finish the import  -  check {i} of 12")
            ss["rms_import_job"]["status_url"] = status_url
            if final in _IMP_OK or final in _IMP_BAD:
                break
        ss["rms_import_job"]["status_url"] = status_url
        if final in _IMP_OK:
            ss["rms_import_job"]["import_status"] = "COMPLETED"
            box.update(label="Import complete", state="complete")
            bar_set(1.0, "Import complete")
        elif final in _IMP_BAD:
            ss["rms_import_job"]["import_status"] = "FAILED"
            box.update(label="Import failed", state="error")
            bar_stop("Import failed in RMS")
        else:
            log("Still running - it is checked automatically below.")
            box.update(label=f"Import still running ({final})", state="running")
        _save()
    except Exception as exc:                                       # noqa: BLE001
        if type(exc).__name__ in ("RerunException", "StopException"):
            raise
        log(f"Unexpected error: {exc}")
        box.update(label="Import stopped on an unexpected error", state="error")


def _verify_now(job) -> None:
    verifier = ImportVerifier(rms_import_host, rms_import_api_key, verify=rms_import_verify_ssl)
    ss["verify_result"] = verify_location_count(verifier, job["exposure_id"], job["portfolio_id"], len(ss["loc_df"]))


_DONE_STAGES = ("done", "failed", "aborted")


def _draft_sig() -> str:
    d = ss.get("draft") or {}
    return hashlib.md5(json.dumps([d.get("account"), d.get("locations")], sort_keys=True, default=str).encode()).hexdigest()


def _stale_files_warning() -> None:
    if ss.get("files_sig") and ss["files_sig"] != _draft_sig():
        st.warning("The quote has been edited since the ACC and LOC files were built, so the files below are out of date. "
                   "Go back to step 1 and press **Geocode and build files** again.")


def _geo_skip() -> bool:
    """The geocode job's 'skip locations that already have coordinates' flag - see anv_geo.skip_prev_geocoded."""
    return _geo.skip_prev_geocoded(ss.get("preview_rows") or [], bool(skip_prev_geocoded))


def _rms_creds():
    return _Creds(host=host, riskdata_key=rms_import_api_key, riskmodeler_key=rms_import_api_key, verify=verify_ssl)


def _layer_runs() -> list:
    return ss.get("layer_runs") or []


def _run_is_busy() -> bool:
    t = ss.get("run_busy")
    return bool(t) and (time.time() - float(t)) < 900


# ---- abort ----------------------------------------------------------------------------------------------------------
def _abort_run(job) -> None:
    """Stop everything that is running for this quote: ask RMS to cancel the open jobs and mark every part aborted."""
    http, creds = _Http(verify_ssl), _rms_creds()
    notes = []
    ps = ss.get("pipeline_state")
    if ps and ps.get("stage") not in _DONE_STAGES:
        stg = ps["stage"]
        if stg == "held":
            ok, msg = True, "nothing running in RMS (the analysis had not been started)"
        else:
            url, jid, kind = ((ps.get("an_status_url"), ps.get("an_job_id"), "analysis") if stg == "analysis"
                              else (ps.get("haz_status_url"), ps.get("haz_job_id"), "geohaz") if stg == "hazard"
                              else (ps.get("geo_status_url"), ps.get("geo_job_id"), "geohaz"))
            ok, msg = _A.cancel_job(http, creds, url or "", jid or "", kind)
        notes.append(f"{stg}: {msg}")
        ps["stage"] = "aborted"
        ps["log"].append(f"Aborted by the user ({msg})")
    runs = _layer_runs()
    for lr in runs:
        if lr["stage"] not in _DONE_STAGES:
            _abort_layer(http, creds, lr, lambda u, j, k: _A.cancel_job(http, creds, u or "", j or "", k))
            notes.append(f"layer {lr.get('layer')}: {lr['log'][-1]}")
    if job and job.get("import_status") == "RUNNING":
        ok, msg = _A.cancel_job(http, creds, job.get("status_url", ""), job.get("job_id", ""), "import")
        job["import_status"] = "ABORTED"
        notes.append(f"import: {msg}")
    ss.pop("run_busy", None)
    ss.pop("launch_error", None)
    ss["abort_msg"] = ("Aborted. " + "; ".join(notes)) if notes else "Aborted. Nothing was running in RMS yet."
    _save()


def _abort_button(job, key: str) -> None:
    if st.button("Abort", key=key, help="Stops the run: asks RMS to cancel the jobs that are still running."):
        _abort_run(job)
        st.rerun()


# ---- the run tracker ----------------------------------------------------------------------------------------------------
def _stage_rows(pstate) -> list:
    combined = (pstate is None) or bool(pstate.get("combined"))
    if combined:
        order, names = ["geohaz", "analysis"], {"geohaz": "Geocode + hazard", "analysis": "Analysis"}
        keys = {"geohaz": "geo_status", "analysis": "an_status"}
    else:
        order, names = ["geocode", "hazard", "analysis"], {"geocode": "Geocode", "hazard": "Hazard", "analysis": "Analysis"}
        keys = {"geocode": "geo_status", "hazard": "haz_status", "analysis": "an_status"}
    stage = (pstate or {}).get("stage")
    cur = None
    if stage == "held":                                   # geocode + hazard done, the analysis waits for the layer copies
        return [(names[s], "done", "Complete") if s != "analysis" else (names[s], "pend", "Waiting for the layers to be copied")
                for s in order]
    if pstate:
        if stage == "done":
            cur = len(order)
        elif stage in ("failed", "aborted"):
            cur = (len(order) - 1 if pstate.get("an_job_id") else 1 if (not combined and pstate.get("haz_job_id")) else 0)
        else:
            cur = order.index(stage) if stage in order else 0
    rows = []
    for i, s in enumerate(order):
        if cur is None:
            rows.append((names[s], "pend", "Waiting"))
            continue
        status = pstate.get(keys[s]) or ""
        if i < cur:
            rows.append((names[s], "done", status.title() or "Complete"))
        elif i == cur and stage == "aborted":
            rows.append((names[s], "warn", "Aborted"))
        elif i == cur and stage == "failed":
            rows.append((names[s], "fail", status.title() or "Failed"))
        elif i == cur:
            rows.append((names[s], "act", status.title() or "Submitted"))
        else:
            rows.append((names[s], "pend", "Waiting"))
    return rows


def _layer_rows(lr: dict) -> list:
    """Three tracker rows per extra layer: copy + terms / geocode + hazard / analysis."""
    nm, stg, pipe = lr.get("layer") or f"layer {lr.get('idx', 0) + 1}", lr["stage"], (lr.get("pipe") or {})
    pst = pipe.get("stage") or ""
    copied = bool(pipe) or stg in ("pipe", "done")
    step = _LAYER_STEP_LABEL.get(lr.get("step", ""), "Copying")
    if stg == "waiting":
        a, b, c3 = ("pend", "Waiting for the first layer's geocode + hazard"), ("pend", "Waiting"), ("pend", "Waiting")
    elif stg == "copy":
        a, b, c3 = ("act", step + (f" - {lr['status']}" if lr.get("status") else "")), ("pend", "Waiting"), ("pend", "Waiting")
    elif stg == "pipe" or (stg in ("failed", "aborted") and copied):
        a = ("done", "Copied and terms set")
        if pst in ("geohaz", "geocode", "hazard"):
            b = ("fail" if stg == "failed" else "warn" if stg == "aborted" else "act", "Running in RMS" if stg == "pipe" else stg.title())
            c3 = ("pend", "Waiting")
        elif pst in ("analysis", "held"):
            b = ("done", "Complete")
            c3 = ("fail" if stg == "failed" else "warn" if stg == "aborted" else "act",
                  (pipe.get("an_status") or "Submitted").title() if stg == "pipe" else stg.title())
        else:
            b, c3 = ("act", "Submitted"), ("pend", "Waiting")
    elif stg == "done":
        a, b, c3 = ("done", "Copied and terms set"), ("done", "Complete"), ("done", "Complete")
    elif stg == "aborted":
        a, b, c3 = ("warn", "Aborted"), ("pend", "Skipped"), ("pend", "Skipped")
    else:
        a, b, c3 = ("fail", "Failed"), ("pend", "Skipped"), ("pend", "Skipped")
    return [(f"{nm}: copy + terms", *a), (f"{nm}: geocode + hazard", *b), (f"{nm}: analysis", *c3)]


def _pipeline_rows(job, pstate) -> list:
    imp = (job or {}).get("import_status", "")
    r_imp = (("done", "Complete") if imp == "COMPLETED" else ("fail", "Failed") if imp == "FAILED"
             else ("warn", "Aborted") if imp == "ABORTED"
             else ("act", "Running in RMS") if imp == "RUNNING" else ("pend", "Waiting"))
    vr = ss.get("verify_result")
    if vr:
        if vr.get("error"):
            r_ver = ("fail", "Could not be checked")
        elif vr.get("match"):
            r_ver = ("done", f"{vr['actual']} of {vr['expected']} locations present")
        else:
            r_ver = ("done" if ss.get("verify_override") else "warn",
                     f"{vr.get('actual')} of {vr['expected']} locations" + (" (accepted)" if ss.get("verify_override") else ""))
    else:
        r_ver = ("act", "Checking...") if imp == "COMPLETED" and not ss.get("launch_error") else ("pend", "Waiting")
    if (job or {}).get("recovered"):
        r_imp, r_ver = ("done", "Already in RMS"), ("done", "Not needed")
    rows = [("Create EDM and import", *r_imp), ("Verify locations", *r_ver)]
    first = (_layer_defs(ss["draft"])[0]["name"] if ss.get("draft") else "")
    multi = len(_layer_defs(ss["draft"])) > 1 if ss.get("draft") else False
    for lbl, stt, det in _stage_rows(pstate):
        rows.append((f"{first + ': ' if multi and first else ''}{lbl}", stt, det))
    for lr in _layer_runs():
        rows.extend(_layer_rows(lr))
    return rows


# ---- starting the analysis -----------------------------------------------------------------------------------------------
def _launch_pipeline(job) -> None:
    """Geocode + hazard in ONE RMS job (falling back to two) and, for the extra layers, the copy workflow."""
    effective_skip = _geo_skip()
    api = RmsAnalysisApi(rms_import_host, rms_import_api_key, verify=rms_import_verify_ssl)
    jid, raw, combined = api.submit_geohaz_job(job["edm_name"], job["portfolio_id"], hazard_layer_name, geohaz_engine_type,
                                               geohaz_engine_version, effective_skip)
    if not jid:
        ss["launch_error"] = f"The geocode / hazard job could not be submitted.\n{raw[:500]}"
        return
    ss["launch_error"] = ""
    defs = _layer_defs(ss["draft"])
    ss["layer_runs"] = [] if job.get("recovered") else [_new_layer_run(d) for d in defs[1:]]
    # copy first, then run: with extra layers the first layer's analysis waits until they have been copied
    ss["pipeline_state"] = new_pipeline_state(job["edm_name"], job["portfolio_id"], rms_import_host, "",
                                              rms_import_verify_ssl, jid, combined=combined, hold_analysis=bool(ss["layer_runs"]))
    ss.pop("abort_msg", None)
    _save()


def _release_hold(job, force: bool = False) -> None:
    """The first layer's analysis is held back while the other layers are being copied. Start it once every layer has been copied
    (or has failed / been aborted - a layer that could not be copied never blocks the others), or when `force` is set."""
    ps = ss.get("pipeline_state")
    if not ps or ps.get("stage") != "held":
        return
    if not force and any(r["stage"] in ("waiting", "copy") for r in _layer_runs()):
        return
    api = RmsAnalysisApi(rms_import_host, rms_import_api_key, verify=rms_import_verify_ssl)
    an_job_id, raw = api.submit_analysis_job(ps["edm_name"], ps["portfolio_id"], model_profile_id, event_rate_scheme_id,
                                             output_profile_id, vintage)
    if an_job_id:
        ps.update(an_job_id=an_job_id, stage="analysis")
        ps["log"].append(f"Layers copied - analysis job submitted - jobId={an_job_id}")
    else:
        ps["stage"] = "failed"
        ps["log"].append(f"Analysis job submission failed: {raw[:300]}")
    ss["pipeline_state"] = ps


def _advance_layers(job) -> None:
    """One small step for every extra layer (called every few seconds by the live fragment), then release the held analysis."""
    runs = _layer_runs()
    if runs and any(r["stage"] not in _DONE_STAGES for r in runs):
        draft = ss["draft"]
        defs = _layer_defs(draft)
        a = draft["account"]
        api = RmsAnalysisApi(rms_import_host, rms_import_api_key, verify=rms_import_verify_ssl)
        if "_rg_id" not in ss:
            ss["_rg_id"] = api.get_resource_group_id()
        http, creds = _Http(verify_ssl), _rms_creds()
        eff_skip = _geo_skip()

        def start_pipe(pid):
            jid, raw, combined = api.submit_geohaz_job(job["edm_name"], pid, hazard_layer_name, geohaz_engine_type,
                                                       geohaz_engine_version, eff_skip, skip_prev_hazard=False)
            if not jid:
                return None, raw
            return new_pipeline_state(job["edm_name"], pid, rms_import_host, "", rms_import_verify_ssl, jid, combined=combined), ""

        def adv_pipe(pipe):
            return advance_pipeline_once(api, pipe, model_profile_id, event_rate_scheme_id, output_profile_id, vintage,
                                         geohaz_engine_type, geohaz_engine_version, hazard_layer_name)
        master = ss.get("pipeline_state") or {}
        before = [(r["stage"], r.get("step")) for r in runs]
        for lr in runs:
            if lr["stage"] in _DONE_STAGES or lr["idx"] >= len(defs):
                continue
            ctx = {"exposure_id": job["exposure_id"], "edm_name": job["edm_name"], "master_portfolio_id": job["portfolio_id"],
                   "base_layer": defs[0]["name"], "layer": defs[lr["idx"]], "uw": a.get("Underwriter Initials", ""),
                   "inception": a["Inception Date"], "expiry": a["Expiry Date"], "rg": ss.get("_rg_id", "")}
            _advance_layer(http, creds, lr, master, ctx, start_pipe, adv_pipe)
        ss["layer_runs"] = runs
        if before != [(r["stage"], r.get("step")) for r in runs]:
            _save()                              # a closed browser must not lose where each layer got to
    _release_hold(job)


# ---- importing --------------------------------------------------------------------------------------------------------------
def _probe_edm(name: str, refresh: bool = False) -> dict:
    """Does an EDM of this name exist, and what is in it? Cached per name (one lookup, not one per click)."""
    cache = ss.setdefault("edm_probe", {})
    if refresh or name not in cache:
        res = {"exists": False, "exposure_id": "", "portfolios": [], "error": ""}
        try:
            http, creds = _Http(verify_ssl), _rms_creds()
            eid = _resolve_exposure_id(http, creds, name)
            if eid:
                res.update(exists=True, exposure_id=eid, portfolios=_A.list_portfolios(http, creds, eid))
        except Exception as exc:                                                        # noqa: BLE001
            res["error"] = str(exc)
        cache[name] = res
    return cache[name]


def _run_recovered_panel(job: dict, uctx) -> None:
    """Step 3 for an account that is already in RMS (opened from RMS EDMs)."""
    st.success(f"Loaded from RMS: EDM **{job['edm_name']}**" + (f", portfolio **{job['portfolio_id']}**" if job.get("portfolio_id") else "") + ".")
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Results**")
        st.caption("Pull the latest quote analysis on this EDM (and its marginal impact) from RMS.")
        if st.button("View results", type="primary", key="rec_view"):
            ss["auto_pull_layers"] = {0} if "res_state" not in ss else set()
            _goto(S_RES)
    with c2:
        st.markdown("**Run the analysis again**")
        st.caption("Geocode + hazard and the earthquake analysis on the portfolio, then pull the new results.")
        if not job.get("portfolio_id"):
            try:
                ports = _A.list_portfolios(_Http(verify_ssl), _rms_creds(), job["exposure_id"])
            except Exception as exc:                                                   # noqa: BLE001
                ports = []
                st.warning(f"Could not list the portfolios: {exc}")
            if ports:
                pi = st.selectbox("Portfolio", range(len(ports)), key="rec_port",
                                  format_func=lambda i: f"{ports[i]['name'] or ports[i]['number']}  (portfolio {ports[i]['portfolio_id']})")
                job["portfolio_id"] = ports[pi]["portfolio_id"]
        if st.button("Run geocode + hazard and analysis", key="rec_run", disabled=not (job.get("portfolio_id") and rms_import_api_key)):
            with _seismic_spinner("Submitting to RMS..."):
                _launch_pipeline(job)
            ss["res_quote_override"] = ""                       # the new run is a new analysis - find it by name
            ss.pop("res_state", None)
            st.rerun()
    if ss.get("launch_error"):
        st.error(ss["launch_error"])

    if uctx:
        st.markdown('<div class="h-sec">Replace the locations in RMS</div>', unsafe_allow_html=True)
        if "loc_df" not in ss:
            st.info("Edit the locations in step 1 and build the files in step 2 first - then come back here.")
            if st.button("Back to the quote", key="upd_back"):
                _goto(S_QUOTE)
            return
        _stale_files_warning()
        try:
            accts = _A.list_accounts(_Http(verify_ssl), _rms_creds(), job["exposure_id"], job["portfolio_id"]) if job.get("portfolio_id") else []
        except Exception as exc:                                                       # noqa: BLE001
            accts = []
            st.warning(f"Could not list the accounts: {exc}")
        n_new = len(ss["loc_df"])
        keep_ids = []
        if accts:
            st.markdown(f"**{n_new:,} new locations** will be imported into portfolio **{job.get('portfolio_id')}** of "
                        f"**{job['edm_name']}** as a new account. Then, once RMS confirms every location arrived, the accounts "
                        "you tick below are removed so the analysis does not count the same risk twice.")
            adf = pd.DataFrame([{"Replace": True, "Account": a["number"] or a["name"], "Account ID": a["account_id"],
                                 "Locations": a["locations"], "Created": a["created"]} for a in accts])
            ed = st.data_editor(adf, hide_index=True, width="stretch", key="upd_pick", disabled=["Account", "Account ID", "Locations", "Created"],
                                column_config={"Replace": st.column_config.CheckboxColumn(help="Remove this account after the new one is in")})
            keep_ids = [str(accts[i]["account_id"]) for i in range(len(accts)) if not bool(ed.iloc[i]["Replace"])]
            st.caption("Every account in a portfolio the app created is normally an earlier import of the same account, so "
                       "all are ticked. Untick an account that belongs to something else and should stay.")
        else:
            st.markdown(f"**{n_new:,} new locations** will be imported into portfolio **{job.get('portfolio_id')}** of **{job['edm_name']}**. "
                        "There is no existing account to remove.")
        st.caption("Safe order: import first, check, delete last. If anything fails before the delete, the old account is untouched.")
        if st.button("Import the new locations into RMS", type="primary", key="upd_go",
                     disabled=not (rms_import_api_key and job.get("portfolio_id"))):
            uctx["pre_ids"] = [str(a["account_id"]) for a in accts]
            uctx["old_accounts"] = [a for a in accts if str(a["account_id"]) not in keep_ids]
            uctx["cleaned"] = not uctx["old_accounts"]
            _run_import(job["edm_name"], ss["draft"]["account"]["Account Key"].strip(), portfolio_id=job["portfolio_id"])
            st.rerun()


def _replace_cleanup(job: dict, uctx: dict) -> None:
    """After the new account has been imported and checked: remove the old account(s)."""
    http, creds = _Http(verify_ssl), _rms_creds()
    old = uctx.get("old_accounts") or []
    old_ids = {str(a["account_id"]) for a in old}
    pre_ids = set(uctx.get("pre_ids") or old_ids)
    try:
        now = _A.list_accounts(http, creds, job["exposure_id"], job["portfolio_id"])
    except Exception as exc:                                                           # noqa: BLE001
        st.error(f"Could not list the accounts, so nothing has been deleted: {exc}")
        return
    new = [a for a in now if str(a["account_id"]) not in pre_ids]
    still_old = [a for a in now if str(a["account_id"]) in old_ids]
    st.markdown('<div class="h-sec">Remove the old account</div>', unsafe_allow_html=True)
    if not new:
        st.error("RMS does not show a new account after the import, so the old account has NOT been touched. "
                 "Check the import in RMS, then press Check again.")
        if st.button("Check again", key="upd_again"):
            st.rerun()
        return
    # count what is really in the new account(s) - not just that an account exists (cached until 'Check again')
    expected = len(ss.get("loc_df") if ss.get("loc_df") is not None else [])
    new_ids = {str(a["account_id"]) for a in new}
    ckey = (job["exposure_id"], tuple(sorted(new_ids)))
    cached = ss.get("_cleanup_count")
    if cached and cached[0] == ckey and cached[1] >= expected:
        in_new, lerr = cached[1], ""
    else:
        try:
            locs_all, lerr = ImportVerifier(rms_import_host, rms_import_api_key, verify=rms_import_verify_ssl).fetch_all_locations(job["exposure_id"])
        except Exception as exc:                                                       # noqa: BLE001
            locs_all, lerr = [], str(exc)
        in_new = 0
        for lw in locs_all:
            aid_ = safe_get(((lw or {}).get("location") or {}).get("property") or {}, "accountId")
            try:
                if str(int(float(aid_))) in new_ids:
                    in_new += 1
            except (TypeError, ValueError):
                continue
        ss["_cleanup_count"] = (ckey, in_new)
    if lerr or in_new < expected:
        st.error(f"The new account holds {in_new:,} of the {expected:,} locations that were imported"
                 + (f" ({lerr})" if lerr else "") + ", so the old account has NOT been touched. If the import is still "
                 "finishing in RMS, wait a minute and press Check again.")
        if st.button("Check again", key="upd_again2"):
            ss.pop("_cleanup_count", None)
            st.rerun()
        return
    st.success(f"The new account is in RMS with all {in_new:,} locations: " + ", ".join(
        f"{a['number'] or a['name']} (ID {a['account_id']})" for a in new) + ".")
    if not still_old:
        uctx["cleaned"] = True
        _save()
        st.rerun()
    st.markdown(f"The old account(s) still in the portfolio: " + ", ".join(
        f"{a['number'] or a['name']} (ID {a['account_id']}, {a['locations']:,} locations)" for a in still_old)
        + ". If they stay, the analysis would count the same locations twice.")
    ok_box = st.checkbox(f"Yes - delete {len(still_old)} old account(s) from {job['edm_name']}", key="upd_confirm")
    c1, c2, _ = st.columns([2.6, 1.8, 3])
    if c1.button("Delete the old account(s) and run the analysis", type="primary", key="upd_del", disabled=not ok_box):
        rg = _A.resource_group_id(http, creds)
        box = st.status("Deleting the old account(s)...", expanded=True)
        for a in still_old:
            ok, _loc, msg = _A.delete_account(http, creds, job["exposure_id"], str(a["account_id"]), rg)
            box.write(f"Account {a['account_id']}: {'delete requested' if ok else 'FAILED - ' + msg}")
            if not ok:
                box.update(label="A delete failed - nothing further was removed", state="error")
                return
            gone = _A.wait_account_gone(http, creds, job["exposure_id"], job["portfolio_id"], str(a["account_id"]), timeout=300)
            box.write(f"Account {a['account_id']}: {'gone' if gone else 'still listed after 5 minutes - RMS may still be deleting it'}")
            if not gone:
                box.update(label="RMS has not finished deleting yet - press the button again in a minute", state="error")
                return
        box.update(label="Old account(s) removed", state="complete")
        uctx["cleaned"] = True
        _save()
        st.rerun()
    if c2.button("Keep both accounts", key="upd_keep", help="Not recommended: every location would be counted twice."):
        uctx["cleaned"] = True
        st.rerun()


def _step_run():
    job = ss.get("rms_import_job")
    uctx = ss.get("update_ctx")
    recovered = bool(job and job.get("recovered"))
    _update_banner()
    # an import that is being built right now: the Abort button must exist on every rerun for a click to be seen
    if _run_is_busy():
        st.info("An import is in progress. If it does not seem to be moving, press Abort.")
        _abort_button(job, "run_abort_busy")
    if ss.get("abort_msg"):
        st.warning(ss["abort_msg"])
    if "acc_df" not in ss and not recovered:
        st.info("Build the ACC and LOC files first (steps 1 and 2).")
        if st.button("Back to the quote", key="run_back"):
            _goto(S_QUOTE)
        return
    acct_key = ss["draft"]["account"]["Account Key"]

    if recovered and "pipeline_state" not in ss:
        _run_recovered_panel(job, uctx)
        return

    if not job:
        _stale_files_warning()
        tgt = ss.get("target_edm")
        edm_default = (tgt or {}).get("edm_name") or _edm_default(acct_key)
        edm_name = st.text_input("EDM name", value=edm_default, key=f"edm_name_{ss['nonce']}", disabled=bool(tgt),
                                 help="Convention: EDM-ANV_<account key>_Y<yy>. An EDM that already exists is reused.")
        probe = _probe_edm(edm_name.strip()) if edm_name.strip() else {"exists": False, "portfolios": [], "error": ""}
        wipe = False
        if probe.get("error"):
            st.caption(f"Could not check whether this EDM exists yet ({probe['error'][:120]}).")
        elif probe["exists"] and probe["portfolios"]:
            ps_ = probe["portfolios"]
            st.info(f"**{edm_name}** already exists in RMS with **{len(ps_)} portfolio(s)**: "
                    + ", ".join(f"{p['name'] or p['number']}" for p in ps_[:8]) + (" ..." if len(ps_) > 8 else "") + ".")
            pick = st.radio("What should happen to what is already in it?",
                            ["Add this quote alongside it", f"Delete all {len(ps_)} portfolio(s) first, then import (replace)"],
                            index=1 if (tgt or {}).get("clear_first") else 0, key=f"edm_mode_{ss['nonce']}")
            wipe = pick.startswith("Delete")
            if wipe:
                wipe = st.checkbox(f"Yes - permanently delete all {len(ps_)} portfolio(s), their accounts and locations from {edm_name}",
                                   key=f"edm_wipe_ok_{ss['nonce']}")
                if not wipe:
                    st.caption("Tick the box to confirm - otherwise nothing is deleted and the import is blocked.")
        elif probe["exists"]:
            st.caption("This EDM exists and is empty.")
        elif edm_name.strip():
            st.caption("This EDM does not exist yet - it will be created.")
        wipe_pending = (not probe.get("error")) and probe.get("exists") and bool(probe.get("portfolios")) and \
            str(ss.get(f"edm_mode_{ss['nonce']}", "")).startswith("Delete") and not ss.get(f"edm_wipe_ok_{ss['nonce']}")
        failed = ss.get("geo_failed") or []
        _gc = _geo.counts(ss.get("preview_rows") or [])
        if _gc["excluded"]:
            st.info(f"{_gc['excluded']} location(s) are being sent without coordinates - RMS geocodes them itself during the "
                    "geocode + hazard step. (Change this on step 2.)")
        allow = True
        if failed:
            st.warning(f"{len(failed)} location(s) have no coordinates. RMS can geocode them during the analysis.")
            allow = st.checkbox("Import anyway and let RMS geocode them", value=False, key="allow_ungeo")
        defs = _layer_defs(ss["draft"])
        if len(defs) > 1:
            st.markdown("**Layers:** " + " · ".join(f"{d['name']} ({'imported' if d['master'] else 'copied in RMS'})" for d in defs)
                        + ". The first layer is imported and geocoded; the others are copied from it inside RMS and given their own terms.")
        c1, c2, _ = st.columns([2.2, 1.2, 4])
        go = c1.button("Import and run analysis", type="primary", width="stretch", key="run_go",
                       disabled=(not allow) or wipe_pending)
        if c2.button("Back", width="stretch", key="run_prev"):
            _goto(S_GEO)
        st.caption("One click does the lot: creates the EDM and portfolio, uploads and imports the files, confirms every "
                   "location arrived, then runs geocode + hazard (as one job) and the earthquake analysis"
                   + (", and copies the other layers." if len(defs) > 1 else "."))
        if go:
            if not rms_import_api_key:
                st.warning("Set RISKDATA_API_KEY (Posit Connect: Vars tab) and reload, or paste it on the Settings page.")
            elif not edm_name.strip():
                st.warning("Enter an EDM name.")
            else:
                ss.pop("abort_msg", None)
                _run_import(edm_name.strip(), acct_key.strip(), wipe=bool(wipe and probe.get("exists")))
                ss.pop("edm_probe", None)
                st.rerun()
        return

    # ---- a job exists: drive it forward ----
    imp = job.get("import_status", "")
    if imp == "RUNNING":
        if not _run_is_busy():
            _abort_button(job, "run_abort_imp")

        @st.fragment(run_every="5s")
        def _imp_watch():
            if not rms_import_api_key:
                st.warning("Set RISKDATA_API_KEY (Vars tab) or paste it on the Settings page so the import can be checked.")
                return
            _refresh_import(job)
            if job.get("import_status") != "RUNNING":
                _save()
                st.rerun()
            st.info(f"Import job {job['job_id']} - RMS reports: {ss.get('import_seen') or 'no status yet'}. "
                    "Checking automatically every 5 seconds.")
        _imp_watch()
        with st.expander("Import looks finished in RMS but this has not moved?"):
            st.caption("Marks the import complete. The next step still confirms every location is present.")
            if st.button("Treat the import as complete", key="imp_force"):
                job["import_status"] = "COMPLETED"
                _save()
                st.rerun()
    elif imp == "FAILED":
        st.error("The import job failed in RMS.")
        if ss.get("import_log"):
            st.code(ss["import_log"], language=None)

    if imp == "COMPLETED" and not job.get("portfolio_id"):
        st.error("No portfolio was created during the import, so the analysis cannot run. Start over and retry.")
    elif imp == "COMPLETED":
        if recovered:
            ready = True                                       # nothing was imported by this session - nothing to verify
        else:
            if "verify_result" not in ss:
                with _seismic_spinner("Confirming every location arrived in RMS..."):
                    _verify_now(job)
            vr = ss["verify_result"]
            if vr.get("error") or not vr.get("match"):
                if not ss.get("verify_override"):
                    (st.error if vr.get("error") else st.warning)(vr["message"].strip())
                    v1, v2, _ = st.columns([1.8, 1.4, 4])
                    if v1.button("Continue anyway", type="primary", key="ver_ok"):
                        ss["verify_override"] = True
                        st.rerun()
                    if v2.button("Check again", key="ver_again"):
                        ss.pop("verify_result", None)
                        st.rerun()
            ready = vr.get("match") or ss.get("verify_override")
        if ready and uctx and not uctx.get("cleaned") and "pipeline_state" not in ss:
            _replace_cleanup(job, uctx)                        # replace mode: the old account goes before the analysis runs
            return
        if ready and "pipeline_state" not in ss and not ss.get("launch_error") and not ss.get("abort_msg"):
            with _seismic_spinner("Submitting geocode + hazard and analysis..."):
                _launch_pipeline(job)
            ss["res_quote_override"] = ""
            st.rerun()
        if ss.get("launch_error"):
            st.error(ss["launch_error"])
            if st.button("Try again", key="launch_retry"):
                ss["launch_error"] = ""
                st.rerun()

    ps = ss.get("pipeline_state")
    runs = _layer_runs()
    active = bool((ps and ps.get("stage") not in _DONE_STAGES) or any(r["stage"] not in _DONE_STAGES for r in runs))
    if active and not _run_is_busy():
        _abort_button(job, "run_abort_pipe")

    @st.fragment(run_every="5s" if active else None)
    def _live():
        state = ss.get("pipeline_state")
        if state and state["stage"] not in _DONE_STAGES and not rms_import_api_key:
            st.warning("Set RISKDATA_API_KEY (Vars tab) or paste it on the Settings page to keep tracking this run.")
        elif rms_import_api_key and (state or _layer_runs()):
            if state and state["stage"] not in _DONE_STAGES:
                api = RmsAnalysisApi(rms_import_host, rms_import_api_key, verify=rms_import_verify_ssl)
                state = advance_pipeline_once(api, state, model_profile_id, event_rate_scheme_id, output_profile_id,
                                              vintage, geohaz_engine_type, geohaz_engine_version, hazard_layer_name)
                ss["pipeline_state"] = state
            _advance_layers(job)
            now_ps = ss.get("pipeline_state")
            now_active = bool((now_ps and now_ps.get("stage") not in _DONE_STAGES)
                              or any(r["stage"] not in _DONE_STAGES for r in _layer_runs()))
            if not now_active and active:
                done_idx = {r["idx"] for r in _layer_runs() if r["stage"] == "done"}
                if (now_ps or {}).get("stage") == "done":
                    done_idx.add(0)
                if done_idx:
                    ss["auto_pull_layers"] = done_idx
                _save()
                st.rerun()                       # one full refresh so the buttons below update
        st.markdown(_tracker(_pipeline_rows(ss.get("rms_import_job"), ss.get("pipeline_state"))), unsafe_allow_html=True)
        if ss.get("pipeline_state"):
            with st.expander("Run log"):
                for line in ss["pipeline_state"]["log"]:
                    st.write(line)
                for lr in _layer_runs():
                    st.markdown(f"**Layer {lr.get('layer')}**")
                    for line in lr["log"]:
                        st.write(line)
    _live()

    ps = ss.get("pipeline_state")
    runs = _layer_runs()
    if ss.get("abort_msg") and (imp == "COMPLETED" or imp == "ABORTED") and job.get("portfolio_id") and not active:
        c1, c2, _ = st.columns([2.8, 1.8, 3])
        if imp == "COMPLETED" and c1.button("Run geocode + hazard and analysis again", key="abort_rerun", type="primary"):
            ss.pop("pipeline_state", None)
            ss.pop("layer_runs", None)
            ss.pop("abort_msg", None)
            st.rerun()
    done_master = bool(ps and ps.get("stage") == "done")
    n_done = sum(1 for r in runs if r["stage"] == "done")
    if ps and ps.get("stage") == "held":
        st.info("The first layer's geocode + hazard are done. The other layer(s) are being copied inside RMS first; the analyses start "
                "as soon as the copies are in place (copy first, then run).")
        if st.button("Start the first layer's analysis now", key="release_now",
                     help="Do not wait for the other layers' copies - for example if one seems stuck."):
            _release_hold(job, force=True)
            st.rerun()
    if done_master:
        if runs and n_done < len(runs) and any(r["stage"] not in _DONE_STAGES for r in runs):
            st.info(f"The first layer's analysis has finished; {len(runs) - n_done} other layer(s) are still running. You can open "
                    "the results now and pull the others when they finish.")
        else:
            st.success("The analysis has finished" + (f" for all {len(runs) + 1} layers." if runs and n_done == len(runs) else "."))
        if st.button("View results", type="primary", key="to_results"):
            _goto(S_RES)
    elif ps and ps.get("stage") == "failed":
        st.error("The pipeline stopped - see the run log above for the reason.")
    for lr in runs:
        if lr["stage"] in ("failed", "aborted"):
            if lr["stage"] == "failed":
                st.error(f"Layer {lr.get('layer')} - {lr.get('error') or lr['log'][-1]}")
            if ps and ps.get("stage") in ("done", "analysis", "failed", "aborted") and st.button(
                    f"Retry layer {lr.get('layer')}", key=f"retry_layer_{lr['idx']}",
                    help="Runs the layer again from the start. Anything the earlier attempt already made (the copied account, the "
                         "portfolio) is found and reused - nothing is made twice."):
                _idx = lr["idx"]
                lr.clear()
                lr.update(_new_layer_run(_layer_defs(ss["draft"])[_idx]))
                lr["log"].append("Retry requested")
                if (ss.get("pipeline_state") or {}).get("stage") in ("analysis", "done"):
                    lr["log"].append("The first layer is already past geocode + hazard - copying now")
                _save()
                st.rerun()

    if job:
        with st.expander("Start over"):
            st.caption(f"Clears this run so the files can be imported again. The EDM **{job['edm_name']}** already "
                       "exists in RMS, so use a new EDM name (or the delete-all option) to avoid appending to it.")
            if st.button("Clear this run", key="run_clear"):
                for k in ("rms_import_job", "verify_result", "pipeline_state", "res_state", "verify_override", "launch_error",
                          "update_ctx", "layer_runs", "abort_msg", "target_edm"):
                    ss.pop(k, None)
                for k in [k for k in ss.keys() if str(k).startswith("res_state__")]:
                    ss.pop(k, None)
                if ss.get("acct_id"):
                    STORE.clear_part(ss["acct_id"], "run")
                    STORE.clear_part(ss["acct_id"], "results")
                st.rerun()


# ==========================================================================
# EMAIL THE RESULTS - sent as the signed-in user (SSO) through Microsoft Graph, with an account summary in the body and
# the results attached. Three ways to sign in, tried in this order:
#   1. Posit Connect's Microsoft Graph integration  (the viewer's own SSO login; no extra sign-in)
#   2. A Microsoft device-code sign-in              (needs MS_CLIENT_ID + MS_TENANT_ID; one click, then SSO in a new tab)
#   3. MSGRAPH_TOKEN environment variable           (local testing only)
# If none is available the same email can always be downloaded as an Outlook draft (.eml) with the attachments
# already on it - open it in Outlook and press Send. Nothing is sent without pressing the button.
# ==========================================================================
GRAPH_URL = "https://graph.microsoft.com/v1.0"
MS_SCOPES = ("https://graph.microsoft.com/Mail.Send https://graph.microsoft.com/Mail.ReadWrite "
             "https://graph.microsoft.com/User.Read offline_access")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
INLINE_ATTACH_LIMIT = 2_500_000        # bytes; above this the attachment goes through an upload session
CHUNK = 3_932_160                      # 12 x 320 KiB, a safe size for every Graph upload endpoint
try:
    from rms_pdf import build_report_pdf as _build_pdf
except Exception:                                    # noqa: BLE001
    _build_pdf = None
try:
    from rms_workbook import build_workbook as _build_xlsx
except Exception:                                    # noqa: BLE001
    _build_xlsx = None
try:
    from rms_results_ui import TARGET_RP as _TARGET_RP
except Exception:                                    # noqa: BLE001
    _TARGET_RP = 250


# ---- sign-in -------------------------------------------------------------------------------------------------------
def _connect_error_text(exc) -> str:
    code = getattr(exc, "error_code", None)
    if code == 219:
        return "Your Microsoft sign-in with Posit Connect has expired. Log out of Connect and log back in, then try again."
    return f"Posit Connect could not give this app a Microsoft token ({type(exc).__name__}: {str(exc)[:160]})."


def _ms_connect_token() -> tuple:
    """-> (access_token, error). The viewer's own Microsoft token from Posit Connect's Microsoft Graph integration."""
    session_token = ""
    try:
        session_token = st.context.headers.get("Posit-Connect-User-Session-Token") or ""
    except Exception:                                # noqa: BLE001
        pass
    if not session_token:
        return "", "not_on_connect"
    try:                                             # the official SDK, when it is installed
        from posit import connect as _pc
        creds = _pc.Client().oauth.get_credentials(session_token)
        tok = (creds or {}).get("access_token", "")
        return (tok, "") if tok else ("", "Posit Connect returned no access token.")
    except ImportError:
        pass
    except Exception as exc:                         # noqa: BLE001
        return "", _connect_error_text(exc)
    server, key = os.environ.get("CONNECT_SERVER", "").rstrip("/"), os.environ.get("CONNECT_API_KEY", "")
    if not (server and key):
        return "", "Add posit-sdk to requirements.txt (or make CONNECT_SERVER / CONNECT_API_KEY available) so the app can read your Microsoft token."
    try:
        r = requests.post(f"{server}/__api__/v1/oauth/integrations/credentials", headers={"Authorization": f"Key {key}"},
                          data={"grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                                "subject_token": session_token, "subject_token_type": "urn:posit:connect:user-session-token"},
                          timeout=20)
        if r.status_code == 200 and r.json().get("access_token"):
            return r.json()["access_token"], ""
        return "", f"Posit Connect refused the token request (HTTP {r.status_code}). Is the Microsoft Graph integration attached to this app?"
    except Exception as exc:                         # noqa: BLE001
        return "", f"Could not reach Posit Connect for a token ({type(exc).__name__})."


def _dev_cfg() -> tuple:
    return _secret("MS_TENANT_ID"), _secret("MS_CLIENT_ID")


def _dev_start() -> tuple:
    tenant, client = _dev_cfg()
    try:
        r = requests.post(f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/devicecode",
                          data={"client_id": client, "scope": MS_SCOPES}, timeout=20)
        d = r.json()
        if r.status_code == 200 and d.get("device_code"):
            d["_t0"] = time.time()
            return d, ""
        return None, d.get("error_description", f"HTTP {r.status_code}").split("\r")[0][:220]
    except Exception as exc:                         # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"


def _dev_poll(dev: dict) -> tuple:
    """One check. -> (token dict | None, 'ok' | 'pending' | error text)."""
    tenant, client = _dev_cfg()
    try:
        r = requests.post(f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
                          data={"grant_type": "urn:ietf:params:oauth:grant-type:device_code", "client_id": client,
                                "device_code": dev["device_code"]}, timeout=20)
        d = r.json()
    except Exception as exc:                         # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"
    if d.get("access_token"):
        d["expires_at"] = time.time() + int(d.get("expires_in", 3600)) - 60
        return d, "ok"
    if d.get("error") == "authorization_pending":
        return None, "pending"
    return None, (d.get("error_description") or d.get("error") or "sign-in failed").split("\r")[0][:220]


def _dev_refresh(tok: dict):
    tenant, client = _dev_cfg()
    try:
        r = requests.post(f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
                          data={"grant_type": "refresh_token", "client_id": client, "refresh_token": tok.get("refresh_token", ""),
                                "scope": MS_SCOPES}, timeout=20)
        d = r.json()
        if d.get("access_token"):
            d["expires_at"] = time.time() + int(d.get("expires_in", 3600)) - 60
            d.setdefault("refresh_token", tok.get("refresh_token"))
            return d
    except Exception:                                # noqa: BLE001
        pass
    return None


def _ms_mode() -> str:
    """Which sign-in is available right now (no network): 'device' (already signed in), 'env', 'connect', 'device_cfg', 'none'."""
    t = ss.get("ms_tok")
    if t and (t.get("expires_at", 0) > time.time() or t.get("refresh_token")):
        return "device"
    if os.environ.get("MSGRAPH_TOKEN"):
        return "env"
    try:
        if st.context.headers.get("Posit-Connect-User-Session-Token"):
            return "connect"
    except Exception:                                # noqa: BLE001
        pass
    tenant, client = _dev_cfg()
    return "device_cfg" if (tenant and client) else "none"


def _ms_token() -> tuple:
    """-> (access_token, error)."""
    mode = _ms_mode()
    if mode == "device":
        t = ss["ms_tok"]
        if t.get("expires_at", 0) <= time.time():
            t = _dev_refresh(t)
            if not t:
                ss.pop("ms_tok", None)
                return "", "Your Microsoft sign-in has expired. Sign in again."
            ss["ms_tok"] = t
        return t["access_token"], ""
    if mode == "env":
        return os.environ["MSGRAPH_TOKEN"], ""
    if mode == "connect":
        return _ms_connect_token()
    return "", "not_signed_in"


# ---- Graph calls ---------------------------------------------------------------------------------------------------------
def _graph_err(r) -> str:
    try:
        e = (r.json() or {}).get("error", {})
        txt = f"{e.get('code', '')}: {e.get('message', '')}".strip(": ")
    except Exception:                                # noqa: BLE001
        txt = (getattr(r, "text", "") or "")[:200]
    if r.status_code in (401, 403):
        return (f"Microsoft would not let this app send mail for you (HTTP {r.status_code}). The Microsoft Graph sign-in needs "
                f"the Mail.Send permission (and Mail.ReadWrite for attachments over 3 MB). {txt}")
    return f"HTTP {r.status_code} {txt}"


def _ms_whoami(tok: str) -> dict:
    try:
        r = requests.get(f"{GRAPH_URL}/me?$select=displayName,mail,userPrincipalName",
                         headers={"Authorization": f"Bearer {tok}"}, timeout=20)
        if r.status_code == 200:
            d = r.json()
            return {"name": d.get("displayName") or "", "mail": d.get("mail") or d.get("userPrincipalName") or ""}
    except Exception:                                # noqa: BLE001
        pass
    return {}


def _parse_addresses(text: str) -> tuple:
    """-> (valid list, invalid list). Accepts commas, semicolons, spaces and new lines; removes duplicates."""
    out, bad, seen = [], [], set()
    for part in re.split(r"[;,\s]+", text or ""):
        p = part.strip().strip("<>")
        if not p:
            continue
        if EMAIL_RE.match(p):
            if p.lower() not in seen:
                seen.add(p.lower())
                out.append(p)
        else:
            bad.append(p)
    return out, bad


def _file_att(name, data, mime) -> dict:
    return {"@odata.type": "#microsoft.graph.fileAttachment", "name": name, "contentType": mime,
            "contentBytes": base64.b64encode(data).decode("ascii")}


def _graph_send(tok: str, to: list, cc: list, subject: str, html_body: str, attachments: list) -> tuple:
    """Send as the signed-in user; it lands in their Sent Items. attachments = [(filename, bytes, mime)]. -> (ok, message)."""
    H = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}
    msg = {"subject": subject, "body": {"contentType": "HTML", "content": html_body},
           "toRecipients": [{"emailAddress": {"address": a}} for a in to],
           "ccRecipients": [{"emailAddress": {"address": a}} for a in cc]}
    total = sum(len(b) for _n, b, _m in attachments)
    try:
        if total <= INLINE_ATTACH_LIMIT:
            msg["attachments"] = [_file_att(n, b, m) for n, b, m in attachments]
            r = requests.post(f"{GRAPH_URL}/me/sendMail", headers=H, json={"message": msg, "saveToSentItems": True}, timeout=120)
            return (True, "") if r.status_code in (200, 202) else (False, _graph_err(r))
        r = requests.post(f"{GRAPH_URL}/me/messages", headers=H, json=msg, timeout=60)      # big: draft -> attach -> send
        if r.status_code not in (200, 201):
            return False, _graph_err(r)
        mid = r.json()["id"]

        def _drop():
            try:
                requests.delete(f"{GRAPH_URL}/me/messages/{mid}", headers=H, timeout=20)
            except Exception:                        # noqa: BLE001
                pass
        for n, b, m in attachments:
            if len(b) <= INLINE_ATTACH_LIMIT:
                ra = requests.post(f"{GRAPH_URL}/me/messages/{mid}/attachments", headers=H, json=_file_att(n, b, m), timeout=120)
                if ra.status_code not in (200, 201):
                    _drop()
                    return False, f"Could not attach {n}: {_graph_err(ra)}"
                continue
            rs = requests.post(f"{GRAPH_URL}/me/messages/{mid}/attachments/createUploadSession", headers=H, timeout=60,
                               json={"AttachmentItem": {"attachmentType": "file", "name": n, "size": len(b), "contentType": m}})
            if rs.status_code not in (200, 201):
                _drop()
                return False, f"Could not start the upload of {n}: {_graph_err(rs)}"
            url = rs.json()["uploadUrl"]
            for start in range(0, len(b), CHUNK):                     # the upload URL is pre-authorised: no Authorization header
                part = b[start:start + CHUNK]
                rp = requests.put(url, data=part, timeout=300,
                                  headers={"Content-Length": str(len(part)), "Content-Type": "application/octet-stream",
                                           "Content-Range": f"bytes {start}-{start + len(part) - 1}/{len(b)}"})
                if rp.status_code not in (200, 201, 202):
                    _drop()
                    return False, f"Upload of {n} failed at byte {start} (HTTP {rp.status_code})."
        rsend = requests.post(f"{GRAPH_URL}/me/messages/{mid}/send", headers=H, timeout=60)
        if rsend.status_code in (200, 202):
            return True, ""
        _drop()
        return False, _graph_err(rsend)
    except Exception as exc:                         # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


# ---- the summary, the attachments, the draft file ---------------------------------------------------------------------
def _money(cur, v, dec=0) -> str:
    try:
        return f"{cur} {float(v):,.{dec}f}"
    except (TypeError, ValueError):
        return "-"


def _uk_date(iso) -> str:
    try:
        return datetime.fromisoformat(str(iso)[:10]).strftime("%d/%m/%Y")
    except Exception:                                # noqa: BLE001
        return str(iso or "")


def _email_summary(state: dict, edm_name: str) -> list:
    """The account summary as [(section, [(label, value), ...])]."""
    a = (ss.get("draft") or {}).get("account", {})
    sm = {}
    try:
        sm = _summarize_state(state) or {}
    except Exception:                                # noqa: BLE001
        pass
    cur = sm.get("currency") or (state.get("quote_data") or {}).get("currencyCode") or "USD"
    rp = sm.get("rp") or _TARGET_RP
    acct = [("Account", a.get("Account Key") or "-"), ("Layer", a.get("Layer Name") or state.get("layer") or "-")]
    for lbl, k in (("Underwriter", "Underwriter Initials"), ("Line of business", "Line of Business")):
        if a.get(k):
            acct.append((lbl, a[k]))
    if a.get("Inception Date") and a.get("Expiry Date"):
        acct.append(("Policy period", f"{_uk_date(a['Inception Date'])} to {_uk_date(a['Expiry Date'])}"))
    terms = []
    if a.get("Share %") not in (None, ""):
        terms.append(f"share {float(a['Share %']):g}%")
    for lbl, k in (("limit", "Policy Limit"), ("attachment", "Attachment")):
        if a.get(k):
            terms.append(f"{lbl} {_money(cur, a[k])}")
    if terms:
        acct.append(("Terms", ", ".join(terms)))
    if a.get("Premium"):
        acct.append(("Premium", _money(cur, a["Premium"])))
    exp = []
    if sm.get("locations"):
        exp.append(("Locations", f"{int(sm['locations']):,}"))
    if sm.get("tiv"):
        exp.append(("Total insured value", _money(cur, sm["tiv"])))
    res = []
    if sm.get("aal") is not None:
        res.append(("Quote AAL (gross)", _money(cur, sm["aal"])))
    if sm.get("q_rp") is not None:
        res.append((f"Quote 1 in {rp:,} OEP (gross)", _money(cur, sm["q_rp"])))
    if sm.get("mi_amt") is not None:
        pct = f"  ({sm['mi_pct'] * 100:+.1f}% of the in-force loss)" if sm.get("mi_pct") is not None else ""
        res.append((f"Marginal impact, 1 in {rp:,} OEP (gross)", _money(cur, sm["mi_amt"]) + pct))
        res.append(("In-force portfolio", _inforce_describe(state.get("inforce") or INFORCE)))
    elif state.get("mi_error"):
        res.append(("Marginal impact", "not calculated - " + str(state["mi_error"])[:160]))
    res.append(("Run", state.get("pulled_at") or "-"))
    ref = [("EDM", edm_name or "-"), ("Quote analysis ID", str(state.get("quote_id") or "-"))]
    sections = [("Account", acct), ("Exposure", exp), ("Results", res), ("Reference", ref)]
    defs_ = _layer_defs(ss.get("draft") or {"account": a})
    if len(defs_) > 1:
        lay = []
        for i_, d_ in enumerate(defs_):
            s_ = ss.get(_sk(i_))
            bits = [f"limit {_money(cur, d_['limit'])}" if d_["limit"] else "", f"attachment {_money(cur, d_['attachment'])}" if d_["attachment"] else "",
                    f"premium {_money(cur, d_['premium'])}" if d_["premium"] else ""]
            if s_ and s_.get("stage") == "done" and _layer_numbers:
                n_ = _layer_numbers(s_)
                if n_["aal"] is not None:
                    bits.append(f"AAL {_money(cur, n_['aal'])}")
                if n_["marginal"] is not None:
                    bits.append(f"marginal impact {_money(cur, n_['marginal'])}" + (f" ({n_['impact'] * 100:+.2f}%)" if n_["impact"] is not None else ""))
            lay.append((d_["name"] or f"Layer {i_ + 1}", ", ".join(b_ for b_ in bits if b_) or "-"))
        sections.insert(1, ("Layers", lay))
    notes_ = (state.get("uw_notes") or (ss.get("draft") or {}).get("uw_notes") or "").strip()
    if notes_:
        sections.insert(1, ("Underwriter notes", [("Notes", notes_)]))
    return sections


def _summary_html(sections, intro: str) -> str:
    e = _h.escape
    body = "".join(f"<p style='margin:0 0 6px'>{e(l)}</p>" if l.strip() else "<p style='margin:0 0 6px'>&nbsp;</p>"
                   for l in (intro or "").splitlines())
    rows = []
    for title, items in sections:
        if not items:
            continue
        rows.append(f"<tr><td colspan='2' style='padding:10px 0 3px;font-weight:700;color:#14304D;border-bottom:1px solid #14304D'>"
                    f"{e(title)}</td></tr>")
        for k, v in items:
            rows.append(f"<tr><td style='padding:3px 18px 3px 0;color:#555;white-space:nowrap'>{e(str(k))}</td>"
                        f"<td style='padding:3px 0'>{e(str(v))}</td></tr>")
    return ("<div style=\"font-family:'Segoe UI',Arial,sans-serif;font-size:14px;color:#1b1b1b\">" + body +
            "<table style='border-collapse:collapse;margin-top:6px;min-width:420px'>" + "".join(rows) + "</table>"
            "<p style='margin-top:16px;color:#777;font-size:12px'>Sent from PacificPoint DIC Quote Desk. Results attached.</p></div>")


def _summary_text(sections, intro: str) -> str:
    out = [intro or "", ""]
    for title, items in sections:
        if items:
            out += [title.upper()] + [f"  {k}: {v}" for k, v in items] + [""]
    return "\n".join(out).rstrip() + "\n"


def _email_attachments(state: dict, edm_name: str, want_pdf: bool, want_xlsx: bool, want_csv: bool) -> tuple:
    """-> ([(filename, bytes, mime)], [problems]). Built from the same functions the Export tab uses; one failing
    attachment is reported and the others still go."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    key = re.sub(r"[^A-Za-z0-9._-]+", "_", str((ss.get("draft") or {}).get("account", {}).get("Account Key") or "account")).strip("_") or "account"
    atts, notes = [], []
    if want_pdf:
        try:
            if _build_pdf is None:
                raise RuntimeError("the PDF module did not load")
            defs_ = _layer_defs(ss.get("draft") or {"account": {}})
            done_ = [(d_["name"] or f"Layer {i_ + 1}", ss[_sk(i_)]) for i_, d_ in enumerate(defs_)
                     if ss.get(_sk(i_)) and ss[_sk(i_)].get("stage") == "done"]
            if len(defs_) > 1 and len(done_) > 1 and _build_multi_pdf is not None:
                terms_ = {(d_["name"] or f"Layer {i_ + 1}"): {"limit": d_["limit"], "attachment": d_["attachment"], "premium": d_["premium"]}
                          for i_, d_ in enumerate(defs_)}
                pdf_ = _build_multi_pdf(done_, "GR", "OEP", _TARGET_RP, "pct", True, edm_name,
                                        notes=(ss.get("draft") or {}).get("uw_notes", ""), terms=terms_, title=f"Quote results - {key}")
            else:
                pdf_ = _build_pdf(state, "GR", "OEP", _TARGET_RP, "pct", True, edm_name)
            atts.append((f"{key}_REPORT_{stamp}.pdf", pdf_, "application/pdf"))
        except Exception as exc:                     # noqa: BLE001
            notes.append(f"PDF report not attached ({type(exc).__name__}: {str(exc)[:120]})")
    if want_xlsx:
        try:
            data = state.get("xlsx")
            if not data:
                if _build_xlsx is None:
                    raise RuntimeError("the workbook module did not load")
                data = _build_xlsx(state["bundle"], notes=state.get("uw_notes", ""))
            atts.append((f"{key}_RESULTS_{stamp}.xlsx", data,
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))
        except Exception as exc:                     # noqa: BLE001
            notes.append(f"Excel workbook not attached ({type(exc).__name__}: {str(exc)[:120]})")
    if want_csv:
        for nm, k in (("ACC", "acc_df"), ("LOC", "loc_df")):
            try:
                if k in ss:
                    atts.append((f"{key}_{nm}_{stamp}.csv", ss[k].to_csv(index=False).encode("utf-8"), "text/csv"))
            except Exception as exc:                 # noqa: BLE001
                notes.append(f"{nm} file not attached ({type(exc).__name__})")
    return atts, notes


def _build_eml(to: list, cc: list, subject: str, html_body: str, text_body: str, attachments: list) -> bytes:
    """An unsent Outlook draft (X-Unsent: 1) with the attachments on it - open it in Outlook and press Send."""
    from email.message import EmailMessage
    m = EmailMessage()
    m["Subject"] = subject
    if to:
        m["To"] = ", ".join(to)
    if cc:
        m["Cc"] = ", ".join(cc)
    m["X-Unsent"] = "1"
    m.set_content(text_body)
    m.add_alternative(html_body, subtype="html")
    for n, b, mime in attachments:
        mt, _, sub = mime.partition("/")
        m.add_attachment(b, maintype=mt, subtype=sub or "octet-stream", filename=n)
    return m.as_bytes()


def _fmt_size(n: int) -> str:
    return f"{n / 1_000_000:.1f} MB" if n >= 1_000_000 else f"{max(1, round(n / 1000))} KB"


# ---- the panel -------------------------------------------------------------------------------------------------------------------
def _email_panel(state: dict, edm_name: str) -> None:
    if not (state and state.get("stage") == "done"):
        return
    aid = ss.get("acct_id") or "new"
    a = (ss.get("draft") or {}).get("account", {})
    mode = _ms_mode()
    with st.expander("Email these results", expanded=bool(ss.get("em_open"))):
        if mode in ("connect", "env"):
            st.caption("Sends from your own Microsoft 365 mailbox, signed in with your SSO. A copy lands in your Sent Items.")
        elif mode == "device":
            who = ss["ms_tok"].get("who") or {}
            st.caption(f"Signed in as {who.get('name') or who.get('mail') or 'your Microsoft account'}. "
                       "A copy lands in your Sent Items.")
        else:
            st.caption("Microsoft sign-in is not set up for this app, so use the Outlook draft below - it opens in your own "
                       "Outlook with everything attached. See the note at the bottom to enable one-click sending.")
        c1, c2 = st.columns(2)
        to_txt = c1.text_input("To", key=f"em_to_{aid}", value=ss.get("em_last_to") or _secret("EMAIL_DEFAULT_TO"),
                               placeholder="name@company.com; name2@company.com")
        cc_txt = c2.text_input("Cc", key=f"em_cc_{aid}", value=ss.get("em_last_cc", ""))
        subject = st.text_input("Subject", key=f"em_sub_{aid}",
                                value=f"EQ quote results - {a.get('Account Key') or 'account'}"
                                      + (f" - {a.get('Layer Name')}" if a.get("Layer Name") else ""))
        intro = st.text_area("Message", key=f"em_msg_{aid}", height=110,
                             value=f"Hi,\n\nPlease find the EQ modelling results for {a.get('Account Key') or 'this account'} attached, "
                                   "with the account summary below.\n\nRegards")
        k1, k2, k3, k4 = st.columns(4)
        w_pdf = k1.checkbox("PDF report", value=True, key=f"em_pdf_{aid}")
        w_xlsx = k2.checkbox("Excel results", value=True, key=f"em_xlsx_{aid}")
        w_csv = k3.checkbox("ACC + LOC files", value=False, key=f"em_csv_{aid}")
        w_me = k4.checkbox("Copy me", value=True, key=f"em_me_{aid}", help="Adds your own address to Cc when you send.")
        sections = _email_summary(state, edm_name)
        with st.container(border=True):
            for title, items in sections:
                if items:
                    st.markdown(f"**{title}**  \n" + "  \n".join(f"{k}: {v}" for k, v in items))
        to, bad_to = _parse_addresses(to_txt)
        cc, bad_cc = _parse_addresses(cc_txt)
        for b_ in bad_to + bad_cc:
            st.warning(f"'{b_}' does not look like an email address.")
        # ---- sign-in (only when needed) ----
        if mode == "device_cfg":
            dev = ss.get("ms_dev")
            if not dev:
                if st.button("Sign in with Microsoft", key="em_signin"):
                    d, err = _dev_start()
                    if d:
                        ss["ms_dev"], ss["em_open"] = d, True
                    else:
                        ss["em_msg_state"] = ("error", f"Could not start sign-in: {err}")
                    st.rerun()
            else:
                st.info(f"1. Open {dev.get('verification_uri', 'https://microsoft.com/devicelogin')}  \n2. Enter the code "
                        f"**{dev['user_code']}** and sign in with your work account (your normal SSO).  \n3. Come back and press the button.")
                b1, b2 = st.columns(2)
                if b1.button("I have signed in", key="em_signed", type="primary"):
                    tok, status = _dev_poll(dev)
                    if tok:
                        tok["who"] = _ms_whoami(tok["access_token"])
                        ss["ms_tok"] = tok
                        ss.pop("ms_dev", None)
                        ss["em_msg_state"] = ("success", "Signed in.")
                    elif status == "pending":
                        ss["em_msg_state"] = ("info", "Microsoft has not seen the sign-in yet - finish it in the other tab, then press again.")
                    else:
                        ss["em_msg_state"] = ("error", f"Sign-in failed: {status}")
                        ss.pop("ms_dev", None)
                    ss["em_open"] = True
                    st.rerun()
                if b2.button("Cancel sign-in", key="em_cancel"):
                    ss.pop("ms_dev", None)
                    st.rerun()
        elif mode == "device" and st.button("Sign out of Microsoft", key="em_signout"):
            ss.pop("ms_tok", None)
            st.rerun()
        m_ = ss.pop("em_msg_state", None)
        if m_:
            {"success": st.success, "error": st.error, "info": st.info}.get(m_[0], st.info)(m_[1])

        can_send = mode in ("connect", "env", "device") and bool(to) and not bad_to and not bad_cc
        s1, s2 = st.columns(2)
        send = s1.button("Send email", key="em_send", type="primary", disabled=not can_send, width="stretch",
                         help=None if can_send else "Needs a Microsoft sign-in and at least one valid To address.")
        prep = s2.button("Prepare Outlook draft (.eml)", key="em_prep", width="stretch",
                         help="Builds the email with everything attached, ready to open in Outlook.")
        if send:
            with _seismic_spinner("Building the attachments and sending..."):
                tok, terr = _ms_token()
                if not tok:
                    ss["em_result"] = ("error", terr if terr != "not_signed_in" else "Sign in with Microsoft first.")
                else:
                    atts, notes = _email_attachments(state, edm_name, w_pdf, w_xlsx, w_csv)
                    cc_all = list(cc)
                    if w_me:
                        me = _ms_whoami(tok).get("mail")
                        if me and me.lower() not in {x.lower() for x in to + cc_all}:
                            cc_all.append(me)
                    ok_, err_ = _graph_send(tok, to, cc_all, subject, _summary_html(sections, intro), atts)
                    if ok_:
                        ss["em_last_to"], ss["em_last_cc"] = ", ".join(to), ", ".join(cc)
                        ss.setdefault("em_log", []).append({"t": datetime.now().strftime("%d/%m/%Y %H:%M"), "to": to})
                        ss["em_result"] = ("success", f"Sent to {', '.join(to)} at {datetime.now():%H:%M} with "
                                           + (", ".join(f"{n} ({_fmt_size(len(b))})" for n, b, _m in atts) or "no attachments")
                                           + "." + (" Not attached: " + "; ".join(notes) if notes else ""))
                    else:
                        ss["em_result"] = ("error", "The email was NOT sent. " + err_ + " You can still download the Outlook draft below.")
            ss["em_open"] = True
            st.rerun()
        if prep:
            with _seismic_spinner("Building the draft..."):
                atts, notes = _email_attachments(state, edm_name, w_pdf, w_xlsx, w_csv)
                sec = sections
                ss["em_eml"] = {"data": _build_eml(to, cc, subject, _summary_html(sec, intro), _summary_text(sec, intro), atts),
                                "name": f"{re.sub(r'[^A-Za-z0-9._-]+', '_', str(a.get('Account Key') or 'results'))}_email_draft.eml",
                                "notes": notes, "atts": [(n, len(b)) for n, b, _m in atts]}
            ss["em_open"] = True
            st.rerun()
        r_ = ss.pop("em_result", None)
        if r_:
            {"success": st.success, "error": st.error}.get(r_[0], st.info)(r_[1])
        eml = ss.get("em_eml")
        if eml:
            st.download_button("Download the Outlook draft", data=eml["data"], file_name=eml["name"], key="em_dl_eml",
                               mime="message/rfc822", type="primary" if mode == "none" else "secondary", width="stretch")
            st.caption("Open the downloaded file in Outlook, check it, and press Send. Attached: "
                       + (", ".join(f"{n} ({_fmt_size(sz)})" for n, sz in eml["atts"]) or "nothing")
                       + (". Not attached: " + "; ".join(eml["notes"]) if eml["notes"] else "") + ". "
                       "If you change the recipients or message above, prepare the draft again.")
        if ss.get("em_log"):
            last = ss["em_log"][-1]
            st.caption(f"Last sent from this session: {last['t']} to {', '.join(last['to'])}")
        if mode == "none":
            st.caption("To enable one-click sending with your SSO, ask the Connect administrator to attach a Microsoft Graph "
                       "integration (with Mail.Send) to this app, and add posit-sdk to requirements.txt. Or set MS_TENANT_ID and "
                       "MS_CLIENT_ID (an Entra app registration that allows public client flows) for a sign-in button.")


def _update_compare_panel() -> None:
    """Replace mode, step 2: what changes in RMS if the new locations replace the ones that are there now."""
    u = ss.get("update_ctx")
    if not u:
        return
    with st.expander("Compare with what is in RMS now", expanded=False):
        if st.button("Read the current locations from RMS", key="upd_cmp"):
            if not rms_import_api_key:
                st.warning("The Risk Data key is not set.")
            else:
                with _seismic_spinner("Reading the EDM..."):
                    try:
                        ss["update_rms_df"] = _load_rms_locations(u["exposure_id"], ss["draft"]["account"].get("Account Key", ""))
                    except Exception as exc:                                              # noqa: BLE001
                        st.error(f"Could not read the locations: {exc}")
        old = ss.get("update_rms_df")
        if old is None:
            st.caption("Matches rows on street + city + ZIP. Shows what is new, what has gone, and what changed in value.")
            return
        d = _L.diff_locations(old, _loc_frame(ss["draft"]["locations"]))
        st.markdown(f"**{len(d['added'])} new** · **{len(d['removed'])} removed** · **{len(d['changed'])} changed** · "
                    f"{d['same']} unchanged  (in RMS now: {len(old):,}; after the update: {len(_loc_frame(ss['draft']['locations'])):,})")
        for title, key in (("New", "added"), ("Removed", "removed"), ("Changed", "changed")):
            if len(d[key]):
                st.markdown(f"*{title}*")
                st.dataframe(d[key], hide_index=True, width="stretch", height=int(min(38 + 35 * len(d[key]), 220)))


def _inforce_notice(state, ns: str = "") -> None:
    """Which in-force portfolio Marginal Impact used - and why it may not have run, or used another one."""
    if not ns:
        st.markdown(f"**Marginal impact compares against:** {_h.escape(_inforce_describe(INFORCE))}", unsafe_allow_html=False)
    for w_ in (state or {}).get("mi_warnings") or []:
        st.warning(w_)
    if state and state.get("mi_error"):
        st.warning("Marginal impact could not be calculated, but everything else was pulled and saved. "
                   + str(state["mi_error"]) + " Choose the in-force portfolio on the In-force page, then open "
                   "**Refresh from RMS** below.")
    if not (state and state.get("stage") == "done"):
        return
    used = dict(state.get("inforce") or {})
    ids = _inforce_ids(used)
    for v in ((state.get("group") or {}).get("portfolio_id"),
              ((state.get("bundle") or {}).get("mi") or {}).get("portfolio_id")):
        if v:
            ids.add(str(v))
    if not ids:
        return                                                  # Marginal Impact was not run for this account
    mismatch = not (ids & _inforce_ids(INFORCE))
    if mismatch:
        what = _inforce_describe(used) if used else "analysis " + ", ".join(sorted(ids))
        st.warning(f"These saved results compare against a different in-force portfolio ({what}), not the one chosen now.")
    with st.expander("Marginal impact details" + ("  -  uses a different in-force portfolio" if mismatch else "")):
        mi = (state.get("bundle") or {}).get("mi") or {}
        im = state.get("inforce_meta") or {}
        st.markdown(f"- Quote analysis: **{state.get('quote_id')}**\n"
                    f"- In-force analysis: **{mi.get('portfolio_id') or '-'}**" + (f" ({im['name']})" if im.get("name") else "") + "\n"
                    f"- Grouped analysis (quote + in-force): **{mi.get('group_id') or '-'}**\n"
                    f"- Pulled: {state.get('pulled_at') or state.get('from_library') or '-'}")
        if st.button("Re-run marginal impact against the in-force portfolio chosen now", key=f"mi_rerun{ns}",
                     type="primary" if mismatch else "secondary",
                     help="Creates a new grouping job in RMS for this quote + the selected in-force portfolio."):
            ss.pop("res_state" + ns, None)
            ss["auto_pull_layers"] = set(ss.get("auto_pull_layers") or set()) | {int(ns[2:]) if ns else 0}
            ss["res_force_once" + ns] = True
            st.rerun()


# ---- Step 4: results ----------------------------------------------------------------
def _sk(i: int) -> str:
    return "res_state" if i == 0 else f"res_state__{i}"


def _notes_box() -> str:
    """The underwriter notes (saved with the quote; printed in the PDF and the Excel report)."""
    draft = ss["draft"]
    with st.expander("Underwriter notes" + ("  ·  has notes" if (draft.get("uw_notes") or "").strip() else ""), expanded=False):
        notes = st.text_area("Underwriter notes", value=draft.get("uw_notes", ""), height=110, key=f"res_notes_{ss['nonce']}",
                             label_visibility="collapsed",
                             placeholder="Saved with the quote and included in the PDF and Excel report.")
        if notes != draft.get("uw_notes", ""):
            draft["uw_notes"] = notes
            for i in range(len(_layer_defs(draft))):
                s_ = ss.get(_sk(i))
                if s_:
                    s_["uw_notes"] = notes
                    s_["xlsx"] = None
            ss.pop("multi_pdf", None)
            _save()
            st.toast("Notes saved")
    return draft.get("uw_notes", "")


def _layer_summary_table(defs: list) -> None:
    rows, any_done = [], False
    for i, d in enumerate(defs):
        s_ = ss.get(_sk(i))
        base = {"Layer": d["name"] or f"Layer {i + 1}", "Limit": _cmp(d["limit"]) if d["limit"] else "-",
                "Attachment": _cmp(d["attachment"]) if d["attachment"] else "-", "Premium": _cmp(d["premium"]) if d["premium"] else "-"}
        if s_ and s_.get("stage") == "done" and _layer_numbers:
            n_ = _layer_numbers(s_)
            any_done = True
            base.update({"AAL": _cmp(n_["aal"]) if n_["aal"] is not None else "-",
                         f"In-force 1 in {_TARGET_RP}": _cmp(n_["inforce"]) if n_["inforce"] is not None else "-",
                         "Marginal impact": _cmp(n_["marginal"]) if n_["marginal"] is not None else "-",
                         "Impact %": f"{n_['impact'] * 100:+.3f}%" if n_["impact"] is not None else "-"})
        else:
            base.update({"AAL": "not pulled yet", f"In-force 1 in {_TARGET_RP}": "", "Marginal impact": "", "Impact %": ""})
        rows.append(base)
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", height=int(min(38 + 35 * len(rows), 260)))
    st.caption(f"Gross, OEP, 1 in {_TARGET_RP}. Each tab below shows one layer in full.")
    done_states = [(d["name"] or f"Layer {i + 1}", ss[_sk(i)]) for i, d in enumerate(defs)
                   if ss.get(_sk(i)) and ss[_sk(i)].get("stage") == "done"]
    if len(done_states) > 1 and _build_multi_pdf:
        c1, c2, _ = st.columns([2.2, 2.2, 3])
        if c1.button("Prepare one PDF for all layers", key="multi_pdf_go"):
            try:
                terms = {(d["name"] or f"Layer {i + 1}"): {"limit": d["limit"], "attachment": d["attachment"], "premium": d["premium"]}
                         for i, d in enumerate(defs)}
                ss["multi_pdf"] = _build_multi_pdf(done_states, "GR", "OEP", _TARGET_RP, "pct", True,
                                                   (ss.get("rms_import_job") or {}).get("edm_name", ""),
                                                   notes=ss["draft"].get("uw_notes", ""), terms=terms,
                                                   title=f"Quote results - {ss['draft']['account'].get('Account Key') or 'all layers'}")
            except Exception as exc:                                                       # noqa: BLE001
                st.error(f"The combined PDF could not be built: {type(exc).__name__}: {exc}")
        if ss.get("multi_pdf"):
            c2.download_button("Download the all-layers PDF", data=ss["multi_pdf"], key="multi_pdf_dl",
                               file_name=f"{ss['draft']['account'].get('Account Key') or 'quote'}_ALL_LAYERS_{datetime.now():%Y%m%d_%H%M%S}.pdf",
                               mime="application/pdf")


def _layer_results(i: int, ld: dict, defs: list, notes: str) -> None:
    """One layer's results area: the results if pulled (else the pull button)."""
    ns = "" if i == 0 else f"__{i}"
    sk = _sk(i)
    job = ss.get("rms_import_job")
    runs = _layer_runs()
    lr = runs[i - 1] if (i > 0 and i - 1 < len(runs)) else None
    state = ss.get(sk)
    pstate = (ss.get("pipeline_state") or {}) if i == 0 else (lr or {})
    have = bool(state and state.get("stage") == "done")
    if i == 0:
        ready = have or bool(job and (job.get("recovered") or pstate.get("stage") == "done"))
    else:
        ready = have or bool(lr and lr.get("stage") == "done")
    if not ready:
        if i > 0 and lr and lr["stage"] not in _DONE_STAGES:
            st.info(f"Layer {ld['name']} is still running in RMS ({lr['stage']}) - results appear here when it has finished.")
        elif i > 0 and lr and lr["stage"] in ("failed", "aborted"):
            st.error(f"Layer {ld['name']} did not finish: {lr['log'][-1]}")
        else:
            st.info("Results appear here once the analysis in step 3 has finished.")
            if job and i == 0 and st.button("Go to the RMS run", key=f"res_to_run{ns}"):
                _goto(S_RUN)
        return
    if have:
        state["uw_notes"] = notes

    def _done(new_state, _i=i):
        if new_state.get("group") and not new_state.get("inforce"):
            new_state["inforce"] = {k: v for k, v in INFORCE.items() if k in ("as_at", "id", "app_id", "analysis_id", "name")}
            new_state["inforce"]["default"] = bool(INFORCE.get("default"))
        new_state["uw_notes"] = ss["draft"].get("uw_notes", "")
        _inforce_learn(new_state)                      # remember the long ID RMS used for this month
        ss.pop("multi_pdf", None)
        _save(include_results=True)                    # never raises: a failed save cannot wipe the results screen

    ovr = (ss.get("res_quote_override") or "").strip() if i == 0 else ""
    auto_set = set(ss.get("auto_pull_layers") or set())
    auto = i in auto_set
    if auto:
        auto_set.discard(i)
        ss["auto_pull_layers"] = auto_set
    kw = dict(host=host, li_api_key=api_key, risk_api_key=rms_import_api_key, grouping_api_key=grouping_api_key,
              grouping_rg_id=grouping_rg_id, inforce_id=inforce_analysis_id, verify=verify_ssl,
              account_key=ld["key"] or ss["draft"]["account"]["Account Key"], loc_df=ss.get("loc_df"),
              job=job or {"edm_name": ""}, pstate=pstate, on_done=_done, inforce_desc=_inforce_describe(INFORCE),
              quote_hint=(f"analysis {ovr} (chosen in RMS EDMs)" if ovr else ""), ns=ns, show_options=(i == 0),
              layer_label=(ld["name"] if len(defs) > 1 else ""))
    _inforce_notice(state, ns)
    if have:
        note = f"Saved {_uk(state['from_library'])}" if state.get("from_library") else ""
        try:
            render_results(state, (job or {}).get("edm_name", ""), note, ns)
        except Exception as exc:                       # noqa: BLE001
            if type(exc).__name__ in ("RerunException", "StopException"):
                raise
            st.error("These saved results could not be displayed. The stored copy has NOT been changed.")
            st.code(f"{type(exc).__name__}: {exc}", language=None)
            if job and st.button("Rebuild the results from RMS", key=f"res_rebuild{ns}", type="primary"):
                ss.pop(sk, None)
                ss["auto_pull_layers"] = set(ss.get("auto_pull_layers") or set()) | {i}
                st.rerun()
        with st.expander("Refresh from RMS"):
            render_pull_panel(auto=False, **kw)
    else:
        render_pull_panel(auto=auto, **kw)


def _step_results():
    if render_results is None:
        st.error(f"The results module could not load - {_step6_error}")
        return
    _update_banner()
    draft = ss["draft"]
    defs = _layer_defs(draft)
    job = ss.get("rms_import_job")
    notes = _notes_box()
    if len(defs) > 1:
        _layer_summary_table(defs)
        tabs = st.tabs([d["name"] or f"Layer {i + 1}" for i, d in enumerate(defs)])
        for i, (tab, d) in enumerate(zip(tabs, defs)):
            with tab:
                _layer_results(i, d, defs, notes)
    else:
        _layer_results(0, defs[0], defs, notes)
    state = ss.get("res_state")
    if state and state.get("stage") == "done":
        try:
            _email_panel(state, (job or {}).get("edm_name", ""))
        except Exception as exc:                       # noqa: BLE001
            if type(exc).__name__ in ("RerunException", "StopException"):
                raise
            st.warning(f"The email panel hit a problem ({type(exc).__name__}: {str(exc)[:160]}). The results are not affected.")
        if ss.get("acct_id"):
            try:
                _bk = STORE.export_one_bytes(ss["acct_id"])
                if _bk:
                    st.download_button("Download a backup file of this account", data=_bk, key="bk_dl_acct",
                                       file_name=f"ANV_{(draft['account'].get('Account Key') or 'account')}_{datetime.now():%Y%m%d_%H%M}.json",
                                       mime="application/json",
                                       help="Restore it any time from the Accounts page (Restore from a backup file).")
            except Exception:                           # noqa: BLE001
                pass


# ---- workspace shell ------------------------------------------------------------------
def _workspace_view():
    _rs = ss.get("res_state")                            # safety net: results on screen are always written to the library
    if _rs and _rs.get("stage") == "done" and not _rs.get("_persisted") and time.time() >= ss.get("_persist_retry_at", 0):
        _save(include_results=True)
        if not _rs.get("_persisted"):
            ss["_persist_retry_at"] = time.time() + 20
    _storage_banner()
    a = ss["draft"]["account"]
    status = _derive_status()
    title = _h.escape(a["Account Key"] or "New quote")
    _defs = _layer_defs(ss["draft"])
    _lay = " + ".join(_h.escape(d["name"]) for d in _defs if d["name"]) if len(_defs) > 1 else _h.escape(a["Layer Name"])
    st.markdown(f'<div class="pg-title">{title}{_badge(status)}{_save_badge()}</div>'
                f'<div class="pg-sub">{_lay + " &middot; " if _lay else ""}'
                f'{_h.escape(a["Line of Business"]) + " &middot; " if a["Line of Business"] else ""}'
                f'{datetime.fromisoformat(a["Inception Date"]):%d/%m/%Y} to {datetime.fromisoformat(a["Expiry Date"]):%d/%m/%Y}'
                f'</div>', unsafe_allow_html=True)
    _si = ss.get("save_info")
    if _si and not _si.get("ok"):
        st.error("This account could not be saved, so it may not be there next time: " + (_si.get("error") or "unknown error")
                 + ". Your work is still on screen and will be retried; if this stays, tell me the message.")
    _on = ss.get("open_notice")
    if _on:
        if _rs and _rs.get("stage") == "done":
            ss.pop("open_notice", None)
        else:
            st.warning(_on)
    if "ws_step_req" in ss:
        ss["ws_step"] = ss.pop("ws_step_req")
    ss.setdefault("ws_step", S_QUOTE)
    if hasattr(st, "segmented_control"):
        pick = st.segmented_control("Step", SECTION_STEPS, key="ws_step", label_visibility="collapsed")
    else:
        pick = st.radio("Step", SECTION_STEPS, key="ws_step", horizontal=True, label_visibility="collapsed")
    if pick is None:                         # clicking the active step again would clear it - put it back
        ss["ws_step_req"] = ss.get("_last_step", S_QUOTE)
        st.rerun()
    step = pick
    ss["_entered_quote"] = (step == S_QUOTE and ss.get("_last_step") != S_QUOTE)
    ss["_last_step"] = step
    st.markdown("")
    if step == S_QUOTE:
        _step_quote()
    elif step == S_GEO:
        _step_geocode()
    elif step == S_RUN:
        _step_run()
    else:
        _step_results()


if ss.get("view") == "library":
    _library_view()
elif ss.get("view") == "start":
    _start_view()
elif ss.get("view") == "edms":
    _edm_view()
elif ss.get("view") == "inforce":
    _inforce_view()
elif ss.get("view") == "settings":
    _settings_view()
else:
    _workspace_view()
