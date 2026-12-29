"""Work that is done side by side must give the same answer, in the same order, as one at a time."""
import json
import tempfile

import pytest

import anv_rms
import anv_store
import fakerms as F
import rms_results as R

C = R.Creds(host="h", riskdata_key="r" * 20, riskmodeler_key="r" * 20, grouping_key="g" * 20, hazard_key="l" * 20)
CTX = {"edm_name": "EDM-ANV_PCLOG_Y26", "exposure_id": "70000", "account_key": "PCLOG", "portfolio_name": "PCLOG", "inforce_id": "2667825",
       "run_mi": True, "run_locations": True, "run_hazard": True, "run_toploc": True}


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(R, "retry_wait", lambda *a, **k: 0.001)
    F.BUSY[0] = 0


def pull(monkeypatch=None, workers=None, **kw):
    if workers:
        real = R.pull_locations_and_hazards
        monkeypatch.setattr(R, "pull_locations_and_hazards", lambda *a, **k: real(*a, workers=workers, **k))
    log = []
    st = R.pull_quote_stage(R.Http(), C, {**CTX, **kw}, log.append)
    if st["stage"] == "grouping":
        st = R.advance_grouping(R.Http(), C, st, log.append)
    return st, log


def test_side_by_side_equals_one_at_a_time(monkeypatch):
    monkeypatch.setenv("FAKE_LOCS", "40")
    many, log = pull()
    one, log1 = pull(monkeypatch, workers=1)
    assert many["stage"] == one["stage"] == "done" and len(many["bundle"]["locations"]) == 40
    assert json.dumps(many["bundle"], default=str) == json.dumps(one["bundle"], default=str)
    assert log == log1 and [r["LocID"] for r in many["bundle"]["locations"]] == [str(i + 1) for i in range(40)]


def test_too_many_requests_waits_and_carries_on():
    F.BUSY[0] = 12
    st, _log = pull()
    assert F.BUSY[0] == 0 and st["stage"] == "done" and not any("Error" in map(str, r.values()) for r in st["bundle"]["locations"])


def test_a_missing_inforce_keeps_the_rest(monkeypatch):
    monkeypatch.setattr(R, "resolve_inforce_analysis", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no such analysis")))
    st, log = pull()
    assert st["stage"] == "done" and st["mi_error"] == "no such analysis" and len(st["bundle"]["locations"]) == 8 and "skipped" in log[-1]


def test_the_page_is_only_written_to_from_the_calling_thread():
    import threading
    who, seen = threading.get_ident(), []
    R.pull_quote_stage(R.Http(), C, {**CTX, "report": lambda parts: seen.append(threading.get_ident())}, lambda m: seen.append(threading.get_ident()))
    assert set(seen) == {who}


def test_edm_is_read_side_by_side(monkeypatch):
    d = anv_rms.read_edm(R.Http(), C, "70000", "EDM-ANV_PCLOG_Y26")
    assert len(d["portfolios"]) == 3 and set(d["accounts"]) == {p["portfolio_id"] for p in d["portfolios"]} and d["analyses"] and not d["errors"]
    monkeypatch.setattr(anv_rms, "list_portfolios", lambda *a: (_ for _ in ()).throw(RuntimeError("HTTP 500")))
    d = anv_rms.read_edm(R.Http(), C, "70000", "EDM-ANV_PCLOG_Y26")
    assert d["errors"] == ["HTTP 500"] and d["analyses"]


def test_connections_are_shared_but_keys_and_cookies_are_not():
    a, b = R.shared_session(), R.shared_session()
    assert a.get_adapter("https://h") is b.get_adapter("https://h") and a is not b
    a.headers["Authorization"] = "x"
    assert "Authorization" not in b.headers


def test_library_copies(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    st, ar = anv_store.Store(str(tmp_path / "s")), anv_store.Archive(str(tmp_path / "share"), tmp_path / "local")
    (tmp_path / "share").mkdir(exist_ok=True)
    ids = [st.upsert("", account_key=f"A{i}", inputs={"n": i}) for i in range(12)]
    rep = st.sync(ar)
    assert rep["counts"]["shared"] == 12 and not rep["errors"] and set(rep["state"].values()) == {"shared"}
    assert st.push(ar, ids[0])["shared"] is True
    empty = anv_store.Store(str(tmp_path / "s2"))                    # a new server gets everything back
    assert empty.sync(ar)["pulled"] == 12 and empty.get(ids[3])["inputs"] == {"n": 3}
    (ar.vaults()[0][1]._rec(ids[1])).unlink()                        # a meta file without its record does not count
    assert ids[1] not in ar.vaults()[0][1].metas()
    st.delete(ids[0], ar)
    assert ids[0] not in ar.vaults()[0][1].metas()
    folder = ar.write_run("A", "2026-12-24_000000", record={"r": 1}, files={"acc_csv": "a", "loc_csv": "b"}, inputs={"x": 1}, run={}, results=None)
    assert {p.name for p in folder.iterdir()} == {"ACC.csv", "LOC.csv", "inputs.json", "run.json", "run_metadata.json", "record.json"}


def test_progress_goes_forward_only_and_reaches_every_part(monkeypatch):
    from rms_results_ui import PULL_STEPS, PullProgress
    monkeypatch.setenv("FAKE_LOCS", "40")
    p, seen = PullProgress({k for k, _n, _w in PULL_STEPS}, hazards=True), []

    def report(parts):
        p.report(parts)
        seen.append(p.frac)
    st = R.pull_quote_stage(R.Http(), C, {**CTX, "report": report, "force_regroup": True}, lambda m: None)
    assert seen == sorted(seen) and 0.45 < seen[-1] <= 0.5 and p.note["locs"] == "40 of 40, with hazards"
    assert {k for k, v in p.state.items() if v == "done"} == {"quote", "rds", "locs", "top", "inforce"} and p.state["impact"] == "act"
    g = {**st["group"], "status": "RUNNING", "progress": 60}
    p.grouping(g)
    assert abs(p.frac - 0.788) < 1e-6 and "about" not in p.html()
    p.grouping({**g, "progress": 10})
    assert abs(p.frac - 0.788) < 1e-6                                              # never back
    p.grouping({**g, "progress": None})
    assert "about 79%" in p.html()
    p.writing()
    assert p.frac == 0.98 and p.state["impact"] == "done"
    p.failed()
    assert "stopped here" in p.html() and 'class="pull bad"' in p.html()


def test_a_failed_part_still_raises(monkeypatch):
    monkeypatch.setattr(R, "fetch_analysis_data", lambda *a, **k: None)
    with pytest.raises(RuntimeError, match="Could not fetch analysis meta"):
        pull()
