
# PacificPoint DIC Quote Desk (`anv-eq-rms-modeller`) - v22.5

**App file: `streamlit_app.py`** (built from `src/`). The build number shows top right on every page.

## New in v22.5

* **Pull results** shows one progress bar for the whole job, with the time taken and a line for each part: quote losses, RDS events, locations (counted),
  top locations, in-force portfolio, marginal impact and report. While RMS runs the grouping job the bar uses the percentage RMS gives; if it gives
  none, the figure is estimated from the time taken and says "about". The job's technical details are under **Details**.

## New in v22.4

* **Dark mode:** the sun and moon switch at the top right. It changes at once without re-running anything, and each browser remembers its own choice.
  Printed pages, the PDF and the Excel files stay light, and so does the map. The colours are the variables at the top of `src/anv_style.py`; `_DARK`
  there covers what Streamlit colours by itself, so look at it again after a Streamlit upgrade.

## New in v22.3

* **In-force portfolio, Exposure and results:** pick a month and see the book itself, after RMS Controller's exposure report: TIV, locations, accounts,
  premium, AAL, EP curves, county, CRESTA, construction, occupancy, largest accounts and locations, RDS events, and an Excel file. It covers the
  accounts of the analysed portfolio only. TIV that appears again in another account (layers) is pointed out in the notes. See `src/anv_book.py`.
* **Backup:** the file from **Prepare a backup** also holds the list of in-force months, and a restore puts back the ones that are missing or were
  chosen by hand. Older backup files still work.

## New in v22.2 - in-force portfolio by month

* The monthly in-force books are found by name, `EDM-ANV_PacificPoint_Bound_YYYY_MM` (the EDM, or the analysis itself), and the newest earthquake
  analysis in each is used. Before, the search took these for quotes because of the `EDM-ANV_` prefix and hid them.
* The date is picked in the quote, before the RMS run and above the results. It is kept with the quote, so an old quote keeps its month.
  A new quote starts with the newest. After changing the date on finished results, press **Re-run marginal impact**.
* The In-force page lists the months, lets you pick another analysis when a month has several, and takes a book with another name by ID.
  To change the name looked for, edit `BOUND_PREFIX` and `_BOUND_RX` in `src/anv_rms.py`.

## New in v22.1

* The location loader maps the workbook's secondary modifiers and sprinkler columns, by the workbook's headings or the RMS column names:
  construction quality, plan irregularity, soft story, vertical irregularity, cladding, frame bolted, anchoring, engineered foundation,
  contents damageability, EQSL Y/N, sprinkler type and EQSL susceptibility. Before, they could only be typed in, and loaded as Unknown.
* A column layout remembered by an earlier version picks these up by itself. A modifier that is set shows in the locations table.

## New in v22.0 - new look, and much less waiting

* **Look:** the same design as RMS Controller. One header with lamps for the in-force portfolio, the keys and storage; a menu that stays in view;
  steps that turn green as they are done; shorter text. All of it is in `src/anv_style.py`. Movement is off for anyone whose computer asks for less.
* **Results:** the three headline figures, then the detail. They are shown once (they used to be repeated on the Summary tab); notes, email and
  the marginal impact details are underneath.
* **Side by side instead of one at a time:** addresses are geocoded 8 at once, results and hazards are read 10 locations at once, and the parts of a
  pull that do not depend on each other run together. Buildings at the same point are asked about once. If RMS says "too many requests" (429) the
  calls wait as long as it asks and carry on. The numbers are the same as before: `tests/` checks that.
  To slow it down, change `GEOCODE_WORKERS` in `src/app.py` and `PULL_WORKERS` in `src/rms_results.py`.
* **Fewer connections and less disk:** connections to RMS stay open between clicks; the shared folder is read side by side; the library backup is
  only made when you press **Prepare a backup**.

## New in v21.10

* The storage warnings are folded into **Storage notes** (v22: **Storage**, on the Accounts page). A save that fails is still shown in full.
* Step 2 no longer warns when `GEOLOCCODE` / `GEOCONFIDENCE` are blank; the locations table shows which rows have them.

## New in v21.9

* A location sent with the geocoder's coordinates now also carries the geographic ids RMS fills in when it geocodes: `LOCNCODE`,
  `COUNTYCODE`, `SUBCRESTA`, `COUNTRYGEOID`, `ADMIN1EXTGEOID`, `ADMIN2EXTGEOID`, `POSTCODEEXTGEOID`, `TOWNEXTGEOID`, `UGID` and
  `GEOPRODUCTVERSION` (whichever the geocoders return). Before, RMS skipped its geocode for these locations and the ids stayed empty.
* Deductibles show in the import preview when a column is mapped to them, and as typed (0.02, not 0) in the locations table.
* A `STREETNAME` column is matched to the street address. The line of business is always `ANV_PacificPoint` and is not asked for.

## New in v21.8 - geocoder match details in the LOC file

* Two ways to geocode in step 2: **Let RMS geocode all (send none)**, or **Use geocoder coordinates for all**. The second sends the
  coordinates with the geocoder's match details, named as in an RMS multi-relational export: `GEOMATCHCODE`, `GEOLOCCODE`,
  `GEODATASOURCE` and `GEOCONFIDENCE` (in that file `CONFIDENCE` is the flood lookup confidence, not the geocode's).
* `/li/geocode` returns only the match code and data source. The location code and confidence come from a second call per address,
  `POST /riskmodeler/v1/locations/geocode` (Risk Data key), and are used only when both geocoders agree on the point. If they cannot
  be read they are left blank.
* A moved pin (or a point from the SOV) keeps the address match's details but is sent as `ADDRMATCH` 1 (Coordinate).
* When any coordinates are sent, RMS skips locations that already have them. Before, one address with no match turned this off for all.
  The hazard lookup always runs.

## New in v21.7 - PacificPoint look

* The app now follows the anvpacificpoint.com style: one navy, slate secondary text, pale blue-grey surfaces, light
  headings, plain text tabs for the pages and a quiet stepper for the quote steps. Colour is kept for status (ok / check / problem).
* The theme moved from `config.toml` to `.streamlit/config.toml`, the only place Streamlit reads it. Upload it with the app.

## New in v20.3 - the Geocode step (step 2)

* **Send or leave out coordinates.** "Use geocoder coordinates for all" / "Let RMS geocode all (send none)", plus a Send tick per location (table) and a
  toggle for the selected location. A location that is left out has LATITUDE, LONGITUDE and ADDRMATCH blank in the LOC file, so RMS geocodes
  it itself during the geocode + hazard job. When some locations send coordinates and others do not (or a pin was placed by hand), the geocode
  job is told to skip locations that already have coordinates, so the points you sent are kept.
* **Move a point on the map.** Three map views: *All locations* (click a dot to select it), *Zoom to selected*, and *Click to place* (a grid
  of squares appears around the selected location; click the square the building is in and the pin moves there; square size 2-100 m).
  Placed points are blue, joined by a line to where the address was geocoded, with *Put it back*.
* **Other ways to place a pin:** type or paste "37.7897, -122.3996" (also reads Google Maps links, degrees/minutes/seconds, and longitude-first
  pairs), nudge N/S/E/W by 1-250 m, or edit latitude / longitude in the table. Points outside the US are refused; a point more than 500 m from the
  geocoded one gets a warning.
* Quotes saved by v20.2 open normally.

## Geocoding and RMS

By default RMS geocodes every address itself during the geocode + hazard job, so a run gives the same results as a run where
nothing was sent; the app's geocode and map are a check. Coordinates are only sent for a pin placed by hand, or when the SOV
supplies latitude / longitude. Those are sent with resolution code 1 (Coordinate), never the address match's code. "Use
geocoder coordinates for all" is still there, but then RMS skips its own geocode for those locations and results can differ.

To see why two runs of the same account differ, compare their results workbooks:
`python tools/compare_locations.py run_A.xlsx run_B.xlsx --out differences.csv` (distance between the points, geocode
resolution, soil, liquefaction, landslide and MMI per location).

## Source layout and build

`streamlit_app.py` is **generated**: do not edit it. The code lives in `src/`:

* `src/app.py` - the app (pages, RMS import / analysis / geocode clients, settings, email).
* `src/<module>.py` - the helper modules (`anv_ref`, `anv_style`, `rms_preflight`, `rms_results`, `anv_rms`, `anv_layers`, `rms_workbook`,
  `rms_pdf`, `anv_store`, `anv_locations`, `anv_geo`, `anv_geomap`, `rms_results_ui`, `anv_ui`).

`python build.py` compresses each module into `streamlit_app.py`, so only that one file needs uploading. Run it after every change
and commit `src/` and `streamlit_app.py` together; `python build.py --check` fails if they are out of step. A new module must be
added to `MODULES` in `build.py`, after any module it imports.

To try changes locally without building: `streamlit run src/app.py`. To test: `python -m pytest -q tests` (a made-up RMS; nothing leaves the
computer). The build also refreshes the checksums in `manifest.json`.

## Deploying
Run `python build.py`, then upload `streamlit_app.py`, `README.md` and `.streamlit/config.toml` (the theme; the entrypoint in
`manifest.json` is `streamlit_app`).
`requirements.txt` is unchanged. Keys come from environment variables on Posit Connect (Vars tab): `LI_API_KEY`,
`RISKDATA_API_KEY`, `GROUPING_API_KEY`.
