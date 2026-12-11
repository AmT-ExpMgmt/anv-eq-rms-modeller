
# ANV EQ Quote Desk (`anv-eq-rms-modeller`)

Streamlit app that turns a quote's locations into RMS ACC / LOC files, imports them into an EDM, runs the earthquake
analysis for one or more layers, and shows the results (with **marginal impact** against the monthly in-force portfolio)
by layer. The Excel workbook (`DIC_EQ_RMS_Cleansing`) is the reference for field mapping, the layer workflow and the RMS calls.

The build number (v20.0) is shown top right on every page and on the Settings page.

## Pages

| Page | What it is for |
|---|---|
| **Accounts** | Every quote that has been run, saved. Open one to see its results again. |
| **New quote** | Choose **a new quote** or **an EDM already in RMS**. A quote is: 1 Quote -> 2 Geocode -> 3 RMS run -> 4 Results. |
| **RMS EDMs** | The ANV EDMs in RMS (*Show all EDMs* for the rest). Pick one: view / pull results, run again, replace the locations, start a new quote in it, or empty it. |
| **In-force portfolio** | Choose the monthly in-force analysis that marginal impact compares against. |
| **Settings** | RMS host, the three API keys, analysis settings, connection test. |

## Layers

Enter the locations once. **Add another layer** adds a row (limit, attachment, premium, deductibles, share). Account keys follow the
Excel: `<layer>_<account>` (25M_1234 -> 50M_1234). The first layer is imported, geocoded and hazarded as before; every other layer is
**copied inside RMS** from it (Copy API -> rename -> copy the account -> attach -> set identity -> set the layer's policy terms), then
analysed - exactly the Excel's `PC_ApplyLayerTerms` workflow, so locations are never re-imported or re-geocoded. Results are shown on
one tab per layer, with a layer summary table and one PDF for all layers.

## Geocode + hazard

Submitted as **one RMS job** (both layers in one request). If RMS refuses that, the app falls back to geocode then hazard.

## Abort

An **Abort** button is on the RMS run step while anything is running: it asks RMS to cancel the open jobs (import, geocode + hazard,
analysis, copy) and marks the run aborted. Layers can be retried individually.

## EDMs: existing, replace, empty

* New quote -> step 3 detects an EDM of that name that already exists and offers **add alongside it** or **delete all its portfolios
  first** (confirmation box; done only at the moment of import).
* RMS EDMs -> **Replace the locations** (account is bound): the new locations are imported as a new account, checked location by
  location, and only then are the old accounts you leave ticked deleted.
* RMS EDMs -> **Empty this EDM** deletes every portfolio (`deleteType=PORTFOLIO_ALL_ACCOUNTS`, the Excel's *Delete Portfolios*).

## Underwriter notes

A notes box on the Quote step (also on Results) is saved with the quote and printed in the PDF (and the all-layers PDF) and in a
`UW Notes` sheet of the Excel results workbook, and included in the email summary.

## Minimum $/sq ft flag

Building value / floor area is compared with the Valuation Matrix minimum for the state and ATC construction class (the Excel's
Data!AS:AV). Locations below it are listed under the table as **Review the value** (with the evaluated value and the shortfall) and
counted as a preflight warning. Nothing is changed for you.

## Deploying

Single file: upload `streamlit_app.py` (the helper modules are embedded in it). `requirements.txt` is unchanged. Keys come from
environment variables on Posit Connect (Vars tab): `LI_API_KEY`, `RISKDATA_API_KEY`, `GROUPING_API_KEY`; optional `INFORCE_ANALYSIS_ID`,
`RMS_HOST`, `GROUPING_RESOURCE_GROUP_ID`, `STORE_DIR`, `ARCHIVE_DIR`.
