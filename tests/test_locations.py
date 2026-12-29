"""The location loader: the workbook's secondary modifiers reach the LOC file as the right RMS codes."""
import pandas as pd
import pytest

import anv_locations as L
import anv_ref as R

HEAD = {"STREETNAME": "1 A St", "STATE": "CA", "Building Value ": "100", "Construction": "ATC 7 - RM Shear Wall"}
MODS = {"Contents Damageability Grade": ("Moderately Damageable", 2), "Construction Quality": ("Good", 1),
        "Plan Irregularity": ("Irregular (L, T shapes, etc.)", 2), "Soft Story": ("Yes (open/weak first floor)", 2),
        "Vertical Irregularity": ("No", 1), "Cladding Type": ("URM - Full Thickness", 3), "Frame Bolted": ("Unbolted", 2),
        "Anchoring": ("Not properly anchored (Tilt-up)", 2), "Engineered Foundation": ("Yes", 1), "Sprinkler Type": ("Dry", 2),
        "EQSL  Susceptibility": ("High", 2)}
RMS = {"CONQUAL": "Construction Quality", "SHAPECONF": "Plan Irregularity", "STORYPROF": "Soft Story", "OVERPROF": "Vertical Irregularity",
       "CLADDING": "Cladding Type", "FRAMEBOLT": "Frame Bolted", "TILTUPRET": "Anchoring", "ENGFOUND": "Engineered Foundation",
       "SPNKLRTYPE": "Sprinkler Type", "EQSLSUSCEPTIBILITY": "EQSL  Susceptibility", "EQCV2CVM": "Contents Damageability Grade", "EQSLINS": "EQSL Y/N"}


def test_every_input_column_can_be_loaded():
    assert set(R.LOCATION_INPUT_DEFAULTS) - set(L.VALUE_COLS) == set(L.FIELD_KEYS)


def test_workbook_headings_and_values():
    raw = pd.DataFrame([{**HEAD, **{k: v for k, (v, _c) in MODS.items()}, "EQSL Y/N": "Y"}])
    row = L.build_locations(raw, L.suggest_mapping(raw.columns)).iloc[0]
    for f, (_v, code) in MODS.items():
        assert R.desc_to_code(L.SELECT_FIELDS[f], row[f]) == code, f
        assert not L.unresolved_values(raw, L.suggest_mapping(raw.columns), f)
    assert row["EQSL Y/N"] == "Y" and row["Construction"] == "ATC 7 - RM Shear Wall"


def test_rms_column_names():
    got = L.suggest_mapping(["STREETNAME", "BLDGCLASS", *RMS])
    assert {got[f]: f for f in RMS.values()} == RMS


@pytest.mark.parametrize("field,value,want", [
    ("Frame Bolted", "yes", ("Bolted", True)), ("Frame Bolted", "No", ("Unbolted", True)), ("Soft Story", "Y", ("Yes (open/weak first floor)", True)),
    ("Anchoring", "properly anchored", ("Properly anchored (Tilt-up)", True)), ("Soft Story", "1", ("No", False)), ("Cladding Type", "9", ("Unknown", False)),
    ("Cladding Type", "", ("Unknown", True)), ("Cladding Type", "brick", ("Unknown", False)), ("EQSL Y/N", "0", ("N", True)), ("EQSL Y/N", "maybe", ("N", False))])
def test_other_ways_of_writing_it(field, value, want):
    assert L.resolve_option(value, field) == want


def test_a_layout_remembered_before_modifiers(tmp_path):
    cols = ["STREETNAME", "COUNTY", "Frame Bolted"]
    old = {"mapping": {"STREETNAME": "STREETNAME"}}
    got = L.remembered_mapping(old, cols)
    assert got["Frame Bolted"] == "Frame Bolted" and got["COUNTY"] == ""             # COUNTY was left out on purpose
    L.save_memory(tmp_path / "m.json", "s", {"STREETNAME": "STREETNAME", "Frame Bolted": ""})
    assert L.remembered_mapping(L.load_memory(tmp_path / "m.json")["s"], cols)["Frame Bolted"] == ""
