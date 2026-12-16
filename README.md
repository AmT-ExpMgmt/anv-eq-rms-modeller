
# ANV EQ Quote Desk (`anv-eq-rms-modeller`) - v20.3

**App file: `anv_eq_quote_desk_v20_3.py`**. The build number (v20.3) shows top right on every page.

## New in v20.3 - the Geocode step (step 2)

* **Send or leave out coordinates.** "Send coordinates for all" / "Let RMS geocode all (send none)", plus a Send tick per location (table) and a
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

RMS always runs its own geocode and hazard for every location (the "skip previously geocoded" option is no longer used:
skipping it gave different results even with the same latitude / longitude). By default only a pin placed by hand, or
latitude / longitude from the SOV, is sent (as resolution code 1, Coordinate); the app's own geocode and map are a check.
After a run, the Results step warns if RMS stored a point more than 150 ft from the one that was sent.

To see why two runs of the same account differ, compare their results workbooks:
`python tools/compare_locations.py run_A.xlsx run_B.xlsx --out differences.csv` (distance between the points, geocode
resolution, soil, liquefaction, landslide and MMI per location).

## Source layout and build

`streamlit_app.py` is **generated**: do not edit it. The code lives in `src/`:

* `src/app.py` - the app (pages, RMS import / analysis / geocode clients, settings, email).
* `src/<module>.py` - the helper modules (`anv_ref`, `rms_preflight`, `rms_results`, `anv_rms`, `anv_layers`, `rms_workbook`,
  `rms_pdf`, `anv_store`, `anv_locations`, `anv_geo`, `anv_geomap`, `rms_results_ui`, `anv_ui`).

`python build.py` compresses each module into `streamlit_app.py`, so only that one file needs uploading. Run it after every change
and commit `src/` and `streamlit_app.py` together; `python build.py --check` fails if they are out of step. A new module must be
added to `MODULES` in `build.py`, after any module it imports.

To try changes locally without building: `streamlit run src/app.py`.

## Deploying
Run `python build.py`, then upload `streamlit_app.py` and `README.md` (the entrypoint in `manifest.json` is `streamlit_app`).
`requirements.txt` is unchanged. Keys come from environment variables on Posit Connect (Vars tab): `LI_API_KEY`,
`RISKDATA_API_KEY`, `GROUPING_API_KEY`.
