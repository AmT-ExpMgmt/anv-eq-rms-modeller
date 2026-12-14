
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

## Deploying
Upload `anv_eq_quote_desk_v20_3.py` and `README.md`, set the entrypoint in `manifest.json` to `anv_eq_quote_desk_v20_3`, and remove the old
app file (`anv_eq_quote_desk_v20_2.py`) from the bundle. `requirements.txt` is unchanged. Keys come from environment variables on Posit Connect
(Vars tab): `LI_API_KEY`, `RISKDATA_API_KEY`, `GROUPING_API_KEY`.
