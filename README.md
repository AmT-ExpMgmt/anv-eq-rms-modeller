
# ANV EQ Quote Desk (`anv-eq-rms-modeller`) - v20.2

**App file: `anv_eq_quote_desk_v20_2.py`** (the manifest entrypoint points at it). The build number shows top right on every page.

## What is new in v20.2 - extra layers are now copied the way the CRA app does it, then run

Extra layers (Quote step -> *Add another layer*) are made inside RMS, **copy first, then run**:

1. The first layer is imported, geocoded and hazarded as before.
2. For each extra layer: **copy the first layer's ACCOUNT** (a real, independent copy - locations and policy come with it) ->
   **create the layer's portfolio** (or reuse one an earlier attempt made) -> **attach the copied account** -> **set the layer's terms**
   on the copied policy (Part of = limit, Excess of = attachment, blanket limit = share, premium, deductibles, dates) -> **read it back**
   and compare -> geocode + hazard on the new portfolio (locations already done are skipped).
3. Only then do the **analyses start**: the first layer's analysis is held until the copies are in place, so nothing is analysing a
   portfolio while it is being copied. A layer that cannot be copied never blocks the others.

Why not copy the portfolio (what v20.0 / v20.1 did, like the Excel)? RMS's portfolio copy links the new portfolio to the ORIGINAL accounts,
so renaming "its" accounts renames the originals; the Excel has to detach them first. Copying accounts and attaching the copies can
never touch an original account (the app also stops with a SAFETY message if a copy ever turns out to be an original).

* Account copy tries the platform Copy API (`POST /platform/copy/v1/jobs`, resourceType ACCOUNT) first and the Excel's Risk Modeler call
  (`POST /riskmodeler/v2/accounts/{id}/copy`) if RMS refuses or the job fails. Attach and policy terms use the Excel's calls.
* Every step is repeatable: *Retry layer* reuses the account and portfolio an earlier attempt made - nothing is made twice.
* When RMS says no, the run page shows the call, HTTP status and RMS's own words (and what was sent).
* **Abort** now cancels platform jobs with `{"status": "CANCELED"}` (the documented value; RMS only cancels jobs that are still queued).
* The tracker shows three rows per layer: copy + terms / geocode + hazard / analysis. A "Start the first layer's analysis now" button
  is there if a copy ever seems stuck.

## Earlier changes (v20.1)
Amounts with thousands separators (10,000,000) and the Replacement value check before geocoding (the Excel's Required Min $/sf).

## Deploying
Upload `anv_eq_quote_desk_v20_2.py`, `manifest.json`, `requirements.txt` (unchanged), `README.md`; remove the old app file from the bundle.
Keys come from environment variables on Posit Connect (Vars tab): `LI_API_KEY`, `RISKDATA_API_KEY`, `GROUPING_API_KEY`.
