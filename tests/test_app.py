"""The app itself (the built single file), on the made-up RMS: every page opens, and a saved account shows its results."""
import copy
import os
import sys
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import anv_ref
import anv_store
import anv_style
import build
import fakerms as F
from test_rms import pull

ROOT = Path(__file__).resolve().parent.parent
APP = str(ROOT / "streamlit_app.py")
SOME = [{**anv_ref.LOCATION_INPUT_DEFAULTS, "STREETNAME": s, "CITY": c, "STATE": "CA", "ZIPCODE": z, "Building Value": 15_000_000, "Contents": 4_000_000,
         "Construction": "ATC 16 - Tilt-Up", "Occupancy": "ATC 5 - Retail", "Floor Area (SQ FT)": 80_000} for s, c, z, *_ in F.ST]


def ok(at):
    assert not at.exception, at.exception[0].value + "".join(at.exception[0].stack_trace or [])
    return at


def new(**state):
    at = AppTest.from_file(APP, default_timeout=120)
    for k, v in state.items():
        at.session_state[k] = v
    return at


def draft(layers=0):
    d = {"account": {"Account Key": "PCLOG", "Layer Name": "25M", "Underwriter Initials": "TR", "Line of Business": "ANV_PacificPoint", "Inception Date": "2026-12-24",
                     "Expiry Date": "2027-12-24", "Share %": 100.0, "Premium": 500000, "Policy Limit": 25_000_000, "Attachment": 10_000_000, "Min Ded": 0, "Max Ded": 0},
         "extra_layers": [], "eqsl_mode": "Exclude all", "uw_notes": "", "locations": copy.deepcopy(SOME)}
    d["extra_layers"] = [{"_id": f"x{i}", "Layer Name": f"{50 + i}M", "Policy Limit": 5e7, "Attachment": 3e7, "Premium": 1e5, "Min Ded": 0, "Max Ded": 0, "Share %": 100.0} for i in range(layers)]
    return d


def saved(state, layers=0, status="Complete"):
    st = anv_store.Store(os.environ["STORE_DIR"])
    res = anv_store.strip_secrets(state)
    if layers:
        res["layer_results"] = {str(i + 1): anv_store.strip_secrets(state) for i in range(layers)}
    return st.upsert("", account_key="PCLOG", layer="25M", edm_name="EDM-ANV_PCLOG_Y26", status=status, inputs=draft(layers), results=res,
                     run={"job": {"job_id": "55", "exposure_id": "70000", "portfolio_id": "601", "edm_name": "EDM-ANV_PCLOG_Y26", "import_status": "COMPLETED"},
                          "pipeline": {"stage": "done", "log": ["x"], "combined": True, "geo_status": "FINISHED", "an_status": "FINISHED", "an_job_id": "62"}})


def says(at):
    return " ".join(str(getattr(x, "value", "")) for kind in ("markdown", "warning", "error", "info", "caption", "success") for x in getattr(at, kind))


def test_the_built_file_matches_the_sources():
    assert build._plain(build.build()) == build._plain((ROOT / "streamlit_app.py").read_text(encoding="utf-8"))


@pytest.mark.parametrize("page,title", [("Accounts", "Accounts"), ("New quote", "New quote"), ("RMS EDMs", "EDMs in RMS"), ("In-force portfolio", "In-force portfolio"), ("Settings", "Settings")])
def test_every_page_opens_from_the_menu(page, title):
    at = ok(new().run())
    at.button_group(key="nav").set_value([page])
    ok(at.run())
    assert f'<div class="pg-title">{title}' in says(at)


def test_menu_follows_the_app():
    at = ok(new().run())
    at.button_group(key="nav").set_value(["New quote"])
    ok(at.run())
    ok(next(b for b in at.button if b.key == "start_new").click().run())
    assert at.session_state["view"] == "workspace" and at.session_state["nav"] == "New quote"
    ok(at.run())                                                        # an ordinary click inside the quote stays there
    assert at.session_state["view"] == "workspace"
    at.session_state["view"] = "library"
    ok(at.run())
    assert at.session_state["nav"] == "Accounts" and at.session_state["view"] == "library"


@pytest.mark.parametrize("layers", [0, 2])
def test_a_saved_account_shows_its_results(layers):
    state, _ = pull()
    at = new()
    at.query_params["id"] = saved(state, layers)
    ok(at.run())
    text = says(at)
    assert text.count('class="rms-kpis big"') == layers + 1 and "Marginal impact, 1 in 250" in text and "Quote 1 in 250" in text
    ok(at.radio(key="res_mode").set_value("usd").run())
    ok(at.selectbox(key="res_rp").set_value(100).run())
    text = says(at)
    assert "Marginal impact, 1 in 100" in text and "1 in 250 impact" in text          # the 1 in 250 is always on the page
    ok(at.run())


def test_results_without_marginal_impact_say_so():
    state, _ = pull(run_mi=False)
    state["mi_error"] = "The in-force analysis was not found."
    at = new()
    at.query_params["id"] = saved(state)
    assert "No marginal impact" in says(ok(at.run()))


def test_quote_to_geocode_keeps_the_order_of_the_table():
    at = ok(new(view="workspace", draft=draft(), acct_id=None, booted=True).run())
    assert "Storage" in says(at)
    ok(next(b for b in at.button if b.key.startswith("q_vcheck")).click().run())
    F.CALLS.clear()
    ok(next(b for b in at.button if b.key.startswith("q_go")).click().run())
    rows = at.session_state["preview_rows"]
    assert [r["STREETNAME"] for r in rows] == [s["STREETNAME"] for s in SOME] == list(at.session_state["loc_df"]["STREETNAME"])
    assert [round(r["Latitude"], 4) for r in rows] == [round(x[3], 4) for x in F.ST]


def test_backup_is_only_made_when_asked_for(monkeypatch):
    saved(pull()[0])
    ok(new().run())
    made, store = [], sys.modules["anv_store"].Store                    # the one inside the built file
    real = store.export_all
    monkeypatch.setattr(store, "export_all", lambda self: made.append(1) or real(self))
    at = ok(new().run())
    ok(at.run())
    assert not made
    ok(at.button(key="bk_prep").click().run())
    ok(at.run())
    assert len(made) == 1


def test_stylesheet_is_whole():
    assert anv_style.CSS.count("{") == anv_style.CSS.count("}") and "prefers-reduced-motion" in anv_style.CSS
    assert 'clip-path:inset(0 60.0% 0 0)' in anv_style.wave_markup(40, "x") and "Working" in anv_style.wave_markup(label="a <b>") and "<b>" not in anv_style.wave_markup(label="a <b>")


def test_dark_mode_has_every_colour_and_never_leaks_into_light():
    import re
    dark = set(re.findall(r"(--[a-z0-9-]+):", anv_style._DARK_VARS))
    used = set(re.findall(r"var\((--[a-z0-9-]+)\)", anv_style.CSS))
    root = set(re.findall(r"(--[a-z0-9-]+):", anv_style.BASE.split("}")[0]))
    assert used <= root | {"--ic"} and root - dark == {"--r", "--ease", "--font"} and dark <= root
    assert all(x.strip().startswith(':root[data-pp="dark"]') for ln in anv_style._scoped(anv_style._DARK).splitlines() for x in ln.split("{")[0].split(","))
    at = ok(new().run())
    assert 'class="pp-theme"' in " ".join(m.value for m in at.markdown)
