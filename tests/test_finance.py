import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.audit import Audit
from kai.errors import Conflict, NotFound, Validation, install_handlers
from kai.finance.importer import date_order, decimal_style, parse_amount, parse_csv, parse_date
from kai.finance.service import Finance, build_finance, make_finance_api
from kai.hands import build_hands
from kai.policy import Ctx
from kai.store import Store
from kai.taint import TaintTracker
from kai.vault import MemoryBackend


def csv_bytes(text: str, enc="utf-8") -> bytes:
    return text.strip().replace("\n", "\r\n").encode(enc)


# ------------------------------------------------------------------ exact numbers
@pytest.mark.parametrize("raw,style,cents", [
    ("1,234.56", "dot", 123456), ("-45.10", "dot", -4510), ("(45.00)", "dot", -4500), ("₹ 1,00,000.50", "dot", 10000050),
    ("1.234,56", "comma", 123456), ("12,5", "comma", 1250), ("45.00 DR", "dot", -4500), ("45.00 CR", "dot", 4500),
    ("$0.10", "dot", 10), ("0.29", "dot", 29), ("19.99", "dot", 1999),
])
def test_parse_amount_is_exact_cents(raw, style, cents):
    assert parse_amount(raw, style)[0] == cents


def test_no_float_rounding_errors_on_awkward_amounts():
    assert sum(parse_amount(x, "dot")[0] for x in ["0.10", "0.20", "0.30", "0.10", "0.20", "0.30"]) == 120   # floats give 1.2000000000000002
    assert parse_amount("2.675", "dot")[0] == int((Decimal("2.675") * 100).to_integral_value())   # banker-free: exact decimal, 268


def test_decimal_style_is_decided_over_the_column():
    assert decimal_style(["1,234.56", "12.50", "7"]) == "dot"
    assert decimal_style(["1.234,56", "12,50", "7"]) == "comma"
    assert decimal_style(["1,234", "2,500", "999"]) == "dot"        # thousands separators only
    assert decimal_style(["12,50", "3,99"]) == "comma"


def test_ambiguous_number_and_junk_are_errors():
    for bad in ("", "abc", "1.2.3"):
        with pytest.raises(ValueError):
            parse_amount(bad, "dot")


def test_date_order_resolved_from_the_column_not_per_cell():
    assert date_order(["13/04/2026", "03/04/2026"]) == ("dmy", False)
    assert date_order(["04/13/2026", "03/04/2026"]) == ("mdy", False)
    assert date_order(["03/04/2026", "05/06/2026"], "dmy") == ("dmy", True)         # genuinely ambiguous: assumed, reported
    assert parse_date("03/04/2026", "dmy") == dt.date(2026, 4, 3) and parse_date("03/04/2026", "mdy") == dt.date(2026, 3, 4)
    assert parse_date("2026-04-03", "dmy") == dt.date(2026, 4, 3) and parse_date("3 Apr 2026", "mdy") == dt.date(2026, 4, 3)
    assert parse_date("Apr 3, 2026", "dmy") == dt.date(2026, 4, 3)
    with pytest.raises(ValueError):
        parse_date("31/02/2026", "dmy")
    with pytest.raises(ValueError):
        parse_date("someday", "dmy")


# ------------------------------------------------------------------ CSV formats
def test_amount_column_with_headers_in_any_case_and_bom():
    r = parse_csv(("﻿" + "Transaction Date,Details,Amount,Balance\n2026-09-01,SALARY ACME,50000.00,50000\n2026-09-02,ZOMATO ORDER 123,-450.50,49549.50").encode("utf-8"))
    assert [(x.cents, x.description) for x in r.rows] == [(5000000, "SALARY ACME"), (-45050, "ZOMATO ORDER 123")]
    assert r.columns["amount"] == "Amount"


def test_debit_credit_columns_semicolons_and_decimal_comma():
    r = parse_csv(csv_bytes("Date;Narration;Debit;Credit\n03/09/2026;RENT;12.000,00;\n05/09/2026;SALARY;;60.000,50"))
    assert [x.cents for x in r.rows] == [-1200000, 6000050] and any("decimal comma" in a for a in r.assumptions)
    assert r.rows[0].date == dt.date(2026, 9, 3)


def test_preamble_rows_before_the_header_are_skipped_and_latin1_decodes():
    r = parse_csv(csv_bytes("Account statement for X\nGenerated 01/10/2026\n\nDate,Description,Amount\n2026-09-01,Caf\xe9 Nero,-3.50", enc="latin-1"))
    assert r.rows[0].description == "Café Nero" and r.rows[0].cents == -350


def test_bad_rows_report_line_numbers_and_good_rows_survive():
    r = parse_csv(csv_bytes("Date,Description,Amount\n2026-09-01,ok,-1.00\nnot-a-date,bad date,-2.00\n2026-09-03,bad amt,abc\n2026-09-04,fine,-4.00"))
    assert [x.cents for x in r.rows] == [-100, -400]
    assert [(e["line"], e["reason"]) for e in r.errors] == [(3, "unrecognised date"), (4, "not a number")]


def test_both_debit_and_credit_filled_is_an_error_and_mixed_currency_is_reported():
    r = parse_csv(csv_bytes("Date,Description,Debit,Credit,Currency\n2026-09-01,x,5.00,5.00,INR\n2026-09-02,y,1.00,,USD\n2026-09-03,z,,2.00,INR"))
    assert len(r.rows) == 2 and r.errors[0]["line"] == 2 and "both debit and credit" in r.errors[0]["reason"]
    assert set(r.currencies) == {"USD", "INR"} and any("more than one currency" in a for a in r.assumptions)


@pytest.mark.parametrize("text", ["", "   \n  ", "just,some,words\n1,2,3", "Date,Description\n2026-09-01,x", "Date,Description,Amount\nbad,x,y"])
def test_unusable_files_give_a_typed_error_with_a_hint(text):
    with pytest.raises(Validation):
        parse_csv(csv_bytes(text) if text else b"")


# ------------------------------------------------------------------ service
BANK = """
Date,Description,Amount
2026-06-01,SALARY ACME PVT,60000.00
2026-06-03,BIGBASKET ORDER 7781,-2500.00
2026-06-05,NETFLIX.COM,-649.00
2026-06-09,ZOMATO 99812,-800.00
2026-06-12,UBER TRIP 4412,-350.00
2026-07-01,SALARY ACME PVT,60000.00
2026-07-04,BIGBASKET ORDER 8123,-2700.00
2026-07-05,NETFLIX.COM,-649.00
2026-07-10,ZOMATO 10233,-900.00
2026-07-20,MYSTERY SHOP 5,-120.00
2026-08-01,SALARY ACME PVT,60000.00
2026-08-03,BIGBASKET ORDER 9010,-2600.00
2026-08-05,NETFLIX.COM,-649.00
2026-08-11,ZOMATO 55521,-700.00
2026-08-15,TOWN HOSPITAL,-45000.00
"""


@pytest.fixture
def fin(tmp_path):
    st = Store(tmp_path / "d.db")
    return Finance(st, Audit(st))


def test_import_categorises_by_rules_dedupes_files_and_overlapping_rows(fin):
    r = fin.import_csv(csv_bytes(BANK), "bank.csv")
    assert r["added"] == 15 and r["duplicates_skipped"] == 0 and r["error_count"] == 0
    cats = {t["merchant"]: t["category"] for t in fin.txns(limit=100)}
    assert cats["NETFLIX COM"] == "Subscriptions" and cats["ZOMATO"] == "Dining" and cats["MYSTERY SHOP"] == "" and cats["TOWN HOSPITAL"] == "Health"
    with pytest.raises(Conflict):
        fin.import_csv(csv_bytes(BANK), "again.csv")                          # exact same file
    overlap = csv_bytes("Date,Description,Amount\n2026-08-15,TOWN HOSPITAL,-45000.00\n2026-09-01,SALARY ACME PVT,60000.00")
    r2 = fin.import_csv(overlap, "overlap.csv")
    assert r2["added"] == 1 and r2["duplicates_skipped"] == 1                 # same transaction from an overlapping export


def test_two_identical_purchases_on_one_day_are_both_kept(fin):
    r = fin.import_csv(csv_bytes("Date,Description,Amount\n2026-09-01,COFFEE SHOP,-3.50\n2026-09-01,COFFEE SHOP,-3.50"))
    assert r["added"] == 2


def test_summary_is_exact_and_complete(fin):
    fin.import_csv(csv_bytes(BANK))
    s = fin.summary()
    assert s["currency"] == "INR" and s["income_cents"] == 18000000
    spent = 2500 + 649 + 800 + 350 + 2700 + 649 + 900 + 120 + 2600 + 649 + 700 + 45000
    assert s["spending_cents"] == spent * 100 and s["net_cents"] == 18000000 - spent * 100
    assert [m["month"] for m in s["by_month"]] == ["2026-06", "2026-07", "2026-08"]
    assert s["by_category"][0]["category"] == "Health" and s["by_category"][0]["cents"] == 4500000
    assert abs(sum(c["pct"] for c in s["by_category"]) - 100) < 0.5
    assert s["period"] == {"from": "2026-06-01", "to": "2026-08-15"} and s["uncategorised"] == 1
    assert s["top_merchants"][0]["merchant"] == "TOWN HOSPITAL"
    with pytest.raises(NotFound):
        Finance(Store(fin.st.conn._raw.execute("pragma database_list").fetchone()[2].replace("d.db", "e.db"))).summary()


def test_recurring_and_anomaly_detection(fin):
    rows = [f"2026-{m:02d}-05,NETFLIX.COM,-649.00" for m in range(1, 8)] + [f"2026-{m:02d}-{d:02d},SUPERMARKET FRESH,-{a}.00"
            for m, d, a in [(1, 3, 120), (1, 12, 130), (2, 4, 110), (2, 19, 125), (3, 5, 118), (3, 22, 122), (4, 6, 127), (4, 18, 119), (5, 2, 121)]]
    fin.import_csv(csv_bytes("Date,Description,Amount\n" + "\n".join(rows + ["2026-05-20,SUPERMARKET FRESH,-9000.00"])))
    s = fin.summary()
    assert [r["merchant"] for r in s["recurring"]] == ["NETFLIX COM"]
    assert s["recurring"][0]["cents"] == 64900 and s["recurring"][0]["count"] == 7 and s["recurring"][0]["yearly_cents"] == 64900 * 12
    assert [a["cents"] for a in s["anomalies"]] == [900000] and s["anomalies"][0]["typical_cents"] < 20000


def test_user_category_is_remembered_for_the_merchant_and_next_import(fin):
    fin.import_csv(csv_bytes(BANK))
    tid = next(t["id"] for t in fin.txns() if t["merchant"] == "MYSTERY SHOP")
    r = fin.set_category(tid, "Gifts")
    assert r["remembered"] and fin.unknown_merchants() == []
    fin.import_csv(csv_bytes("Date,Description,Amount\n2026-09-02,MYSTERY SHOP 77,-50.00"))
    assert [t["category"] for t in fin.txns(q="mystery") if t["date"] == "2026-09-02"] == ["Gifts"]
    with pytest.raises(NotFound):
        fin.set_category(99999, "x")
    with pytest.raises(Validation):
        fin.set_category(tid, " ")


def test_budgets_flag_overspend_for_the_latest_month(fin):
    fin.import_csv(csv_bytes(BANK))
    fin.set_budget("Health", 20000 * 100)
    fin.set_budget("Dining", 1000 * 100)
    b = {x["category"]: x for x in fin.budget_status()}
    assert b["Health"]["over"] is True and b["Health"]["pct"] == 225.0 and b["Dining"]["over"] is False and b["Dining"]["month"] == "2026-08"
    fin.set_budget("Health", 0)
    assert [x["category"] for x in fin.budget_status()] == ["Dining"]
    with pytest.raises(Validation):
        fin.set_budget("Dining", -1)


def test_savings_plan_uses_real_monthly_net(fin):
    fin.import_csv(csv_bytes(BANK))
    p = fin.savings_plan(600_000 * 100, 12)
    assert p["monthly_needed_cents"] == 5_000_000 and len(p["milestones"]) == 12 and p["milestones"][-1]["cents"] == 600_000 * 100
    assert p["feasible"] in (True, False) and p["shortfall_cents"] >= 0


def test_llm_context_contains_only_aggregates(fin):
    fin.import_csv(csv_bytes(BANK))
    ctx = fin.llm_context()
    assert "Health" in ctx and "spending" in ctx
    for private in ("TOWN HOSPITAL", "ZOMATO", "BIGBASKET", "45000.00", "NETFLIX"):
        assert private not in ctx


def test_llm_category_suggestions_are_validated_and_only_name_the_merchant(fin):
    fin.import_csv(csv_bytes(BANK))
    seen = []

    def ask(text):
        seen.append(text)
        return '{"MYSTERY SHOP": "Shopping", "NOT A MERCHANT": "Dining", "OTHER": "Nonsense"}'
    ok = fin.suggest_categories(ask)
    assert ok == {"MYSTERY SHOP": "Shopping"} and "120" not in seen[0] and "-" not in seen[0].split("Merchants:")[1]
    assert fin.suggest_categories(lambda t: "garbage") == {}


def test_delete_import_removes_its_rows(fin):
    r = fin.import_csv(csv_bytes(BANK))
    assert fin.delete_import(r["import_id"]) == 15 and fin.txns() == []
    fin.import_csv(csv_bytes(BANK))            # the same file can be imported again after deletion


# ------------------------------------------------------------------ tools + API
@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    hands = build_hands(st, audit, tmp_path / "v.json")
    hands.vault.b = MemoryBackend()
    svc = SimpleNamespace(cfg=SimpleNamespace(home=tmp_path), st=st, audit=audit, hands=hands, computer=None, browser=None,
                          profile=SimpleNamespace(get=lambda: SimpleNamespace(country="India")))
    from kai.documents.service import build_documents
    svc.documents = build_documents(svc).docs
    svc.fin = build_finance(svc).fin
    return svc


def test_agent_tools_import_from_documents_and_summarise(env):
    d = env.documents.add("bank.csv", csv_bytes(BANK), source="upload")
    ex = env.hands.executor
    r = ex.execute("fin_import_document", {"document_id": d["id"]}, Ctx())
    assert r.ok and "imported 15 transactions" in str(r.value)
    tr = TaintTracker()
    s = ex.execute("fin_summary", {}, Ctx(), tr)
    assert s.ok and "spending" in s.value.text and s.value.data["currency"] == "INR" and tr.tainted
    tid = env.fin.txns()[0]["id"]
    assert ex.execute("fin_categorize", {"transaction_id": tid, "category": "Misc"}, Ctx()).ok
    dup = ex.execute("fin_import_document", {"document_id": d["id"]}, Ctx())
    assert dup.status == "error" and dup.error_code == "CONFLICT"


def test_finance_api(env):
    d = env.documents.add("bank.csv", csv_bytes(BANK), source="upload")
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_finance_api(env.fin, env.audit, lambda: env.documents))
    c = TestClient(app)
    assert c.get("/api/finance/summary").status_code == 404                     # nothing imported yet
    imp = c.post("/api/finance/import", json={"document_id": d["id"]}).json()
    assert imp["added"] == 15 and c.post("/api/finance/import", json={"document_id": d["id"]}).status_code == 409
    s = c.get("/api/finance/summary").json()
    assert s["count"] == 15 and "NETFLIX COM" in [r["merchant"] for r in s["recurring"]]
    t = c.get("/api/finance/transactions?category=Dining").json()["transactions"]
    assert {x["merchant"] for x in t} == {"ZOMATO"}
    assert c.put(f"/api/finance/transactions/{t[0]['id']}/category", json={"category": "Food"}).json()["remembered"]
    assert c.put("/api/finance/budgets", json={"category": "Food", "monthly_cents": 50000}).json()["budgets"][0]["category"] == "Food"
    assert c.put("/api/finance/budgets", json={"category": "Food", "monthly_cents": -5}).status_code == 422
    assert c.post("/api/finance/plan", json={"target_cents": 100000, "months": 10}).json()["monthly_needed_cents"] == 10000
    assert c.get("/api/finance/imports").json()["imports"][0]["rows"] == 15
    assert c.delete(f"/api/finance/imports/{imp['import_id']}").json()["deleted_rows"] == 15
