"""The in-force portfolio on its own, and the backup of the month list."""
import io
import json
import types
from urllib.parse import parse_qs, urlsplit

import pandas as pd
import pytest

import anv_book as B
import rms_results as R
from test_app import new, ok, saved, says
from test_rms import C, pull

NOV = "2026-11-30"


def loc(i, acc, tiv, county, street=None, year=1995):
    return {"tiv": tiv, "location": {"property": {"locationId": i, "locationNumber": str(i), "locationName": "=cmd()", "accountId": acc, "buildingClass": {"name": "ATC 7 - RM Shear Wall"},
                                                  "occupancyType": {"name": "ATC 5 - Retail"}, "stories": 2, "yearBuilt": year},
                                     "address": {"admin1Name": "California", "admin2Name": county, "streetAddress": street or f"{i} <Main> St", "postalCode": "90001", "cityName": "Town"}}}


class Rms:
    """One EDM, two portfolios: accounts 1 and 2 are analysed (2 is a layer of 1), account 9 is not. Pages are capped at 2 rows."""
    def __init__(self, **broken):
        self.broken, self.calls = broken, []

    def get(self, url, key="", **kw):
        u = urlsplit(url)
        q = parse_qs(u.query)
        self.calls.append(url)
        last = u.path.split("/")[-1]
        name = "own" if last == "accounts" else last
        if name in self.broken:
            return types.SimpleNamespace(status=self.broken[name], text="no", headers={})
        o = int(q.get("offset", ["0"])[0])
        lists = {"locations": [loc(11, 1, 100e6, "Kern"), loc(12, 1, 50e6, "Napa"), loc(21, 2, 100e6, "Kern", "11 <Main> St"), loc(91, 9, 900e6, "Marin")],
                 "portfolios": [{"portfolioId": 7, "portfolioName": "BOUND"}, {"portfolioId": 8, "portfolioName": "OLD"}],
                 "own": [{"accountId": 1, "accountNumber": "25M_A", "accountName": "A"}, {"accountId": 2, "accountNumber": "50M_A", "accountName": "A"}],
                 "policies": [{"policyId": 1, "accountId": 1, "peril": "EQ", "blanketPremium": 3e6}, {"policyId": 2, "accountId": 2, "peril": "EQ", "blanketPremium": 1e6},
                              {"policyId": 3, "accountId": 2, "peril": "FL", "blanketPremium": 1e6}, {"policyId": 9, "accountId": 9, "peril": "EQ", "blanketPremium": 7e6}],
                 "location-aal": [{"locationId": 11, "aal": 3e5}, {"locationId": 12, "aal": 1e5}, {"locationId": 21, "aal": 1e5}]}
        if name in lists:
            body = lists[name][o:o + 2]
        elif name == "ep":
            body = [{"epType": "OEP", "value": {"returnPeriods": R.RP_LIST, "positionValues": [float(r) * 1e4 for r in R.RP_LIST]}}]
        elif name == "stats":
            body = [{"purePremium": 5e5, "totalStdDev": 1e6, "cv": 2}]
        elif name == "exposures":
            body = [{"exposureId": 3, "exposureName": "EDM_B"}]
        elif "/v2/analyses/" in url:
            body = [{"eventId": list(R.EVENT_MAP)[0], "perspvalue": 9e6}] if name == "elt" else {"analysisName": "x", "exposureId": "7"}
        else:
            body = {"analysisId": 2700099, "appAnalysisId": 99, "analysisName": "BOUND EQ", "exposureName": "EDM_B", "exposureResourceType": "PORTFOLIO", "exposureResourceId": 7,
                    "currency": {"currencyCode": "USD"}}
        return types.SimpleNamespace(status=200, text=json.dumps(body), headers={})


def test_only_the_analysed_portfolio_is_counted():
    b = B.read_book(Rms(), C, "2700099", fresh=True)
    assert b["tiv"] == 250e6 and len(b["rows"]) == 3 and [a["number"] for a in b["accounts"]] == ["25M_A", "50M_A"]
    assert b["premium"] == 4e6                                                   # the same 1m on two perils is one premium; account 9 is not in it
    assert B.split(b["rows"], "Admin2")[0] == ("Kern", 2, 200e6, 4e5) and b["data"]["statsDict"]["GR"][0] == 5e5 and len(b["rds"]) == 1
    assert any("100.0M of the TIV (40%)" in n for n in b["notes"]) and any("counted once" in n for n in b["notes"])
    quiet = Rms()
    assert B.read_book(quiet, C, "2700099") is b and not quiet.calls             # kept


def test_what_is_missing_is_said():
    b = B.read_book(Rms(own=404, policies=403), C, "2700099", fresh=True)
    assert b["tiv"] == 250e6 and b["premium"] is None                            # falls back to the accounts with a loss
    assert any("did not list" in n for n in b["notes"]) and any("policies" in n and "403" in n for n in b["notes"])
    b = B.read_book(Rms(locations=500), C, "2700099", fresh=True)
    assert not b["rows"] and any("too low" in n for n in b["notes"]) and b["data"]["epDict"]["GR_OEP"]


def test_excel_holds_text_as_text():
    x = pd.read_excel(io.BytesIO(B.workbook(B.read_book(Rms(), C, "2700099", fresh=True))), sheet_name=None)
    assert x["Locations"]["Location Name"].tolist() == ["=cmd()"] * 3 and x["Accounts"]["TIV"].sum() == 250e6 and len(x["EP"]) == len(R.RP_LIST)


def test_the_tab_shows_the_book():
    at = ok(new(view="inforce", booted=True).run())
    assert "Total insured value" not in says(at)
    ok(at.button(key="inf_book_go").click().run())
    text = says(at)
    assert "Total insured value" in text and "Ten largest accounts" in text and "4.50M" in text and "Analysis 27000" in text
    ok(at.radio(key="inf_book_persp").set_value("GU").run())
    ok(at.selectbox(key="inf_book_rp").set_value(100).run())
    assert "1 in 100 loss" in says(at)


@pytest.mark.parametrize("old", [False, True])
def test_backup_brings_the_months_back(old):
    saved(pull()[0])
    at = ok(new().run())
    hand = {"as_at": "2026-09-30", "id": "2700077", "analysis_id": "2700077", "app_id": "", "name": "By hand", "pinned": True}
    at.session_state["inforce_reg"]["months"]["2026-09-30"] = hand
    ok(at.button(key="bk_prep").click().run())
    data = json.loads(at.session_state["bk_file"]["data"])
    assert data["accounts"] and data["inforce_months"]["2026-09-30"] == hand
    if old:
        data.pop("inforce_months")
    data.setdefault("inforce_months", {})["bad"] = {"as_at": "bad", "id": "1"}
    del at.session_state["inforce_reg"]["months"]["2026-09-30"]
    import ast
    src = open(B.__file__.replace("anv_book.py", "app.py"), encoding="utf-8").read()
    fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "_restore_file")
    from datetime import date
    reg, wrote = {"months": {NOV: {"as_at": NOV, "id": "5", "pinned": True}}}, []
    ns = {"json": json, "date": date, "ss": {"inforce_reg": reg}, "STORE": types.SimpleNamespace(import_all=lambda raw: (1, 0)), "_inforce_save": wrote.append}
    exec(compile(ast.Module([fn], []), "app", "exec"), ns)
    said = ns["_restore_file"](json.dumps(data).encode())
    assert reg["months"][NOV]["id"] == "5" and ("2026-09-30" in reg["months"]) is (not old) and "bad" not in reg["months"]
    assert ("in-force month" in said) is (not old) and bool(wrote) is (not old)
