"""The monthly in-force books: found by name, picked by date, kept with the quote."""
import pytest

import anv_rms as A
import fakerms as F
import rms_results as R
from test_app import draft, new, ok, saved, says
from test_rms import C, pull

NOV, OCT = "2026-11-30", "2026-10-31"


@pytest.mark.parametrize("name,want", [
    ("EDM-ANV_PacificPoint_Bound_2026_11", NOV), ("EDM-ANV_PacificPoint_Bound_2026_11: PORTFOLIO: X", NOV), ("edm-anv_pacificpoint_bound_2026_12", "2026-12-31"),
    ("EDM-ANV_PacificPoint_Bound_2028_02", "2028-02-29"), ("EDM-ANV_PacificPoint_Bound_2026_13", ""), ("EDM-ANV_PacificPoint_Y26", ""), ("", "")])
def test_the_month_is_in_the_name(name, want):
    assert A.bound_month(name) == want


@pytest.mark.parametrize("like", [True, False])
def test_books_are_found(monkeypatch, like):
    monkeypatch.setattr(F, "LIKE", [like])
    got = A.find_bound(R.Http(), C)
    assert {k: [a["analysis_id"] for a in d["analyses"]] for k, d in got.items()} == {OCT: ["2700010"], NOV: ["2700012", "2700011"], "2026-12-31": []}


def test_the_search_no_longer_hides_them():
    names = [x["analysis_id"] for x in A.search_analyses(R.Http(), C)]
    assert "2700011" in names and "2900001" not in names                       # the bound book is not a quote; a quote still is


def picker(at, where="res"):
    return next(x for x in at.selectbox if str(x.key).startswith(f"mi_month_{where}"))


def test_pick_the_date_and_run_again():
    state, _ = pull(inforce_id="2700010")
    state["inforce"] = {"as_at": OCT, "id": "2700010", "analysis_id": "2700010"}
    at = new()
    at.query_params["id"] = saved(state)
    ok(at.run())
    assert picker(at).value == OCT and "Different in-force portfolio" not in says(at)     # an old quote keeps its month
    assert picker(at).options[0].startswith("November 2026")
    ok(picker(at).set_value(NOV).run())
    assert "Different in-force portfolio" in says(at) and at.session_state["draft"]["inforce_month"] == NOV
    F.CALLS.clear()
    ok(at.button(key="mi_rerun").click().run())
    at = ok(at.run())
    st = at.session_state["res_state"]
    assert (st.get("group") or {}).get("portfolio_id") == "2700012" and picker(at).value == NOV
    assert any(m == "POST" and "grouping" in u for m, u in F.CALLS)


def test_a_new_quote_starts_with_the_newest_and_the_page_lists_them():
    at = ok(new(view="inforce", booted=True).run())
    assert "New quotes start with **November 2026**" in says(at) and "No earthquake analysis yet in: EDM-ANV_PacificPoint_Bound_2026_12" in says(at)
    ok(at.selectbox(key=f"inf_multi_a_{NOV}").set_value("2700011").run())
    ok(at.button(key="inf_multi_go").click().run())
    ok(at.button(key="inf_find").click().run())
    assert at.session_state["inforce_reg"]["months"][NOV]["analysis_id"] == "2700011"     # a choice by hand survives the check
    at.session_state["draft"] = draft()
    at.session_state["view"] = "workspace"
    ok(at.run())
    assert "In-force <b>November 2026" in says(at)


def test_the_date_is_locked_while_rms_is_grouping():
    state, _ = pull()
    at = new()
    at.query_params["id"] = saved(state)
    ok(at.run())
    at.session_state["res_state"].update(stage="grouping", creds=C, verify=True, log=[])
    assert not picker(at).disabled
    at.session_state["res_state"]["group"].update(job_url="https://h/platform/grouping/v1/jobs/78", group_id="", status="RUNNING", polls=1)
    assert picker(ok(at.run())).disabled


def test_rms_down_is_said_and_nothing_is_lost(monkeypatch):
    import sys
    monkeypatch.setattr(sys.modules["anv_rms"], "find_bound", lambda *a: (_ for _ in ()).throw(RuntimeError("HTTP 503")))
    at = ok(new(view="inforce", booted=True).run())
    assert "HTTP 503" in says(at) and "In-force portfolio" in says(at)
