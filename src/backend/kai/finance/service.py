"""Finance service, tools and API (A-FIN1..FIN4). Local only: raw transactions never go to an external LLM; when the
"share with Claude" switch is off (default) a model only ever sees aggregates."""
import datetime
import hashlib
import json
import logging
import re
from pathlib import Path
from types import SimpleNamespace

from fastapi import APIRouter
from pydantic import BaseModel, Field

from ..errors import Conflict, NotFound, Validation
from ..store import dbcall
from ..tools_registry import Risk, Tool, ToolRegistry, Untrusted
from . import analysis
from .importer import parse_csv

log = logging.getLogger("kai.finance")
SCHEMA = """
create table if not exists fin_import(
  id integer primary key autoincrement, name text not null, sha256 text not null unique, created text not null,
  rows integer not null, skipped_dupes integer not null default 0, errors integer not null default 0, currency text not null default '');
create table if not exists fin_txn(
  id integer primary key autoincrement, import_id integer not null, date text not null, description text not null,
  merchant text not null, cents integer not null, currency text not null, category text not null default '',
  dedupe text not null unique, line integer);
create index if not exists fin_txn_date on fin_txn(date);
create index if not exists fin_txn_merchant on fin_txn(merchant);
create index if not exists fin_txn_import on fin_txn(import_id);
create table if not exists fin_merchant(merchant text primary key, category text not null, source text not null default 'user');
create table if not exists fin_budget(category text primary key, monthly_cents integer not null);
"""


def _now():
    return datetime.datetime.now(datetime.UTC).isoformat()


class Finance:
    def __init__(self, store, audit=None, default_order="dmy", default_currency="INR"):
        self.st, self.audit, self.order, self.currency = store, audit, default_order, default_currency
        store.conn.executescript(SCHEMA)

    # ---- import
    @dbcall
    def import_csv(self, data: bytes, name: str = "statement.csv") -> dict:
        digest = hashlib.sha256(data).hexdigest()
        if self.st.conn.execute("select 1 from fin_import where sha256=?", (digest,)).fetchone():
            raise Conflict("this exact file was already imported", "Import a different statement, or delete the earlier import first")
        res = parse_csv(data, self.order, self.currency)
        merchants = {r["merchant"]: r["category"] for r in self.st.conn.execute("select * from fin_merchant")}
        added = dupes = 0
        seen: dict[str, int] = {}
        with self.st.conn:
            cur = self.st.conn.execute("insert into fin_import(name,sha256,created,rows,errors,currency) values(?,?,?,?,?,?)",
                                       (Path(name).name[:80], digest, _now(), 0, len(res.errors), max(res.currencies, key=res.currencies.get)))
            iid = cur.lastrowid
            for r in res.rows:
                m = analysis.merchant_of(r.description)
                base = f"{r.date.isoformat()}|{r.cents}|{r.currency}|{m}"
                n = seen[base] = seen.get(base, 0) + 1     # two identical purchases on one day are two rows
                key = f"{base}|{n}"
                cat = r.category or merchants.get(m) or analysis.rule_category(r.description, r.cents) or ""
                try:
                    self.st.conn.execute(
                        "insert into fin_txn(import_id,date,description,merchant,cents,currency,category,dedupe,line) values(?,?,?,?,?,?,?,?,?)",
                        (iid, r.date.isoformat(), r.description, m, r.cents, r.currency, cat, key, r.line))
                    added += 1
                except Exception:  # noqa: BLE001 - sqlite IntegrityError: the same transaction from an overlapping export
                    dupes += 1
            self.st.conn.execute("update fin_import set rows=?, skipped_dupes=? where id=?", (added, dupes, iid))
        if self.audit:
            self.audit.record("user", "finance.import", Path(name).name[:40], meta={"rows": added, "dupes": dupes, "errors": len(res.errors)})
        return {"import_id": iid, "added": added, "duplicates_skipped": dupes, "errors": res.errors[:50], "error_count": len(res.errors),
                "assumptions": res.assumptions, "currencies": res.currencies, "columns": res.columns}

    @dbcall
    def imports(self) -> list[dict]:
        return [dict(r) for r in self.st.conn.execute("select * from fin_import order by id desc")]

    @dbcall
    def delete_import(self, iid: int) -> int:
        with self.st.conn:
            n = self.st.conn.execute("delete from fin_txn where import_id=?", (iid,)).rowcount
            self.st.conn.execute("delete from fin_import where id=?", (iid,))
        return n

    # ---- read
    @dbcall
    def txns(self, since="", until="", category="", q="", limit=200, offset=0) -> list[dict]:
        sql, a = "select * from fin_txn where 1=1", []
        for col, op, v in (("date", ">=", since), ("date", "<=", until), ("category", "=", category)):
            if v:
                sql += f" and {col} {op} ?"
                a.append(v)
        if q:
            sql += " and lower(description) like ?"
            a.append("%" + q.lower() + "%")
        return [dict(r) for r in self.st.conn.execute(sql + " order by date desc, id desc limit ? offset ?", (*a, limit, offset))]

    def _all(self, since="", until="") -> list[dict]:
        return self.txns(since, until, limit=1_000_000)

    @dbcall
    def summary(self, since="", until="", currency=None) -> dict:
        rows = self._all(since, until)
        if not rows:
            raise NotFound("no transactions yet", "Import a bank statement CSV first")
        s = analysis.summarize(rows, currency)
        cur_rows = [t for t in rows if t["currency"] == s["currency"]]
        s["recurring"] = analysis.recurring(cur_rows)
        s["anomalies"] = analysis.anomalies(cur_rows)
        s["budgets"] = self.budget_status(cur_rows)
        return s

    @dbcall
    def llm_context(self, since="", until="") -> str:
        """What a model may see: category totals and a period, never merchants' individual amounts or descriptions."""
        s = self.summary(since, until)
        cats = "; ".join(f"{c['category']} {c['cents'] / 100:.0f}" for c in s["by_category"][:8])
        return (f"Spending summary {s['period']['from']}..{s['period']['to']} in {s['currency']}: income {s['income_cents'] / 100:.0f}, "
                f"spending {s['spending_cents'] / 100:.0f}, net {s['net_cents'] / 100:.0f}. By category: {cats}.")

    # ---- categories + budgets
    @dbcall
    def set_category(self, txn_id: int, category: str, remember=True) -> dict:
        category = category.strip()[:40]
        if not category:
            raise Validation("category is required")
        r = self.st.conn.execute("select merchant from fin_txn where id=?", (txn_id,)).fetchone()
        if r is None:
            raise NotFound("transaction not found")
        with self.st.conn:
            if remember:
                self.st.conn.execute("insert or replace into fin_merchant(merchant,category,source) values(?,?,'user')", (r["merchant"], category))
                n = self.st.conn.execute("update fin_txn set category=? where merchant=?", (category, r["merchant"])).rowcount
            else:
                n = self.st.conn.execute("update fin_txn set category=? where id=?", (category, txn_id)).rowcount
        return {"updated": n, "merchant": r["merchant"], "remembered": remember}

    @dbcall
    def unknown_merchants(self, limit=20) -> list[str]:
        return [r["merchant"] for r in self.st.conn.execute(
            "select merchant, count(*) n from fin_txn where category='' group by merchant order by n desc limit ?", (limit,))]

    @dbcall
    def suggest_categories(self, ask) -> dict:
        """Optional: ask a model for a category per unseen merchant NAME (no amounts). `ask(text)->str` JSON. User can correct."""
        names = self.unknown_merchants()
        if not names:
            return {}
        try:
            out = json.loads(re.search(r"\{.*\}", ask("Categorise each merchant into one of: " + ", ".join(c for c, _ in analysis.RULES) +
                                                       ". Reply JSON {merchant: category}. Merchants: " + ", ".join(names)), re.S).group(0))
        except (ValueError, AttributeError):
            return {}
        allowed = {c for c, _ in analysis.RULES}
        ok = {m: c for m, c in out.items() if m in names and c in allowed}
        with self.st.conn:
            self.st.conn.executemany("insert or ignore into fin_merchant(merchant,category,source) values(?,?,'llm')",
                                     [(m, c) for m, c in ok.items()])
            self.st.conn.executemany("update fin_txn set category=? where merchant=? and category=''",
                                     [(c, m) for m, c in ok.items()])
        return ok

    @dbcall
    def set_budget(self, category: str, monthly_cents: int):
        if monthly_cents < 0:
            raise Validation("budget cannot be negative")
        with self.st.conn:
            if monthly_cents == 0:
                self.st.conn.execute("delete from fin_budget where category=?", (category,))
            else:
                self.st.conn.execute("insert or replace into fin_budget(category,monthly_cents) values(?,?)", (category, monthly_cents))

    @dbcall
    def budget_status(self, rows: list[dict] | None = None, month: str = "") -> list[dict]:
        rows = rows if rows is not None else self._all()
        month = month or max((t["date"][:7] for t in rows), default="")
        spent: dict[str, int] = {}
        for t in rows:
            if t["cents"] < 0 and t["date"][:7] == month:
                spent[t["category"] or "Uncategorised"] = spent.get(t["category"] or "Uncategorised", 0) - t["cents"]
        out = []
        for b in self.st.conn.execute("select * from fin_budget order by category"):
            s = spent.get(b["category"], 0)
            out.append({"category": b["category"], "month": month, "budget_cents": b["monthly_cents"], "spent_cents": s,
                        "pct": round(100 * s / b["monthly_cents"], 1), "over": s > b["monthly_cents"]})
        return out

    @dbcall
    def savings_plan(self, target_cents: int, months: int) -> dict:
        s = self.summary()
        nm = max(1, len(s["by_month"]))
        return analysis.savings_plan(s["net_cents"] // nm, target_cents, months)


# ------------------------------------------------------------------ tools + API
class ImportDoc(BaseModel):
    document_id: str


class SummaryArgs(BaseModel):
    since: str = ""
    until: str = ""


class CatArgs(BaseModel):
    transaction_id: int
    category: str
    remember: bool = True


def register_finance_tools(reg: ToolRegistry, fin: Finance, documents=lambda: None) -> list[str]:
    def fin_import_document(document_id):
        d = documents()
        if d is None:
            raise Validation("documents are not available")
        r = fin.import_csv(d.read_bytes(document_id), d.get(document_id)["name"])
        return (f"imported {r['added']} transactions ({r['duplicates_skipped']} duplicates skipped, {r['error_count']} bad rows)"
                + ("; " + "; ".join(r["assumptions"]) if r["assumptions"] else ""))

    def fin_summary(since="", until=""):
        s = fin.summary(since, until)
        cats = ", ".join(f"{c['category']} {c['cents'] / 100:.2f} ({c['pct']}%)" for c in s["by_category"][:8])
        rec = ", ".join(f"{r['merchant']} {r['cents'] / 100:.2f}/mo" for r in s["recurring"][:5])
        return Untrusted("finance", f"{s['period']['from']}..{s['period']['to']} {s['currency']}: income {s['income_cents'] / 100:.2f}, "
                         f"spending {s['spending_cents'] / 100:.2f}, net {s['net_cents'] / 100:.2f}. Categories: {cats}."
                         + (f" Recurring: {rec}." if rec else ""), data=s)

    def fin_categorize(transaction_id, category, remember=True):
        r = fin.set_category(transaction_id, category, remember)
        return f"set {r['merchant']} to {category} ({r['updated']} transactions)"

    T = Tool
    tools = [
        T("fin_import_document", "Import a bank statement CSV from Documents.", ImportDoc, Risk.WRITE_LOCAL, fin_import_document),
        T("fin_summary", "Summarise imported spending: totals, categories, recurring payments.", SummaryArgs, Risk.READ, fin_summary,
          untrusted_output=True),
        T("fin_categorize", "Set the category of a transaction (and remember it for that merchant).", CatArgs, Risk.WRITE_LOCAL, fin_categorize),
    ]
    for t in tools:
        reg.register(t, replace=True)
    return [t.name for t in tools]


class BudgetBody(BaseModel):
    category: str
    monthly_cents: int = Field(ge=0)


class CategoryBody(BaseModel):
    category: str
    remember: bool = True


class PlanBody(BaseModel):
    target_cents: int = Field(gt=0)
    months: int = Field(ge=1, le=120)


def make_finance_api(fin: Finance, audit, documents=lambda: None) -> APIRouter:
    r = APIRouter()

    @r.post("/api/finance/import")
    def import_document(b: ImportDoc):
        d = documents()
        if d is None:
            raise Validation("documents are not available")
        return fin.import_csv(d.read_bytes(b.document_id), d.get(b.document_id)["name"])

    @r.get("/api/finance/imports")
    def imports():
        return {"imports": fin.imports()}

    @r.delete("/api/finance/imports/{iid}")
    def delete_import(iid: int):
        audit.record("user", "finance.import.delete", str(iid))
        return {"deleted_rows": fin.delete_import(iid)}

    @r.get("/api/finance/summary")
    def summary(since: str = "", until: str = ""):
        return fin.summary(since, until)

    @r.get("/api/finance/transactions")
    def transactions(since: str = "", until: str = "", category: str = "", q: str = "", limit: int = 100, offset: int = 0):
        return {"transactions": fin.txns(since, until, category, q, min(limit, 500), offset)}

    @r.put("/api/finance/transactions/{tid}/category")
    def set_cat(tid: int, b: CategoryBody):
        return fin.set_category(tid, b.category, b.remember)

    @r.put("/api/finance/budgets")
    def budget(b: BudgetBody):
        fin.set_budget(b.category, b.monthly_cents)
        return {"budgets": fin.budget_status()}

    @r.get("/api/finance/budgets")
    def budgets():
        return {"budgets": fin.budget_status()}

    @r.post("/api/finance/plan")
    def plan(b: PlanBody):
        return fin.savings_plan(b.target_cents, b.months)

    return r


def build_finance(svc) -> SimpleNamespace:
    try:
        country = getattr(svc.profile.get(), "country", "India")
    except Exception:  # noqa: BLE001 - no profile yet: day-first is the safe default outside the US
        country = "India"
    order = "mdy" if country in ("United States", "USA", "US") else "dmy"
    fin = Finance(svc.st, svc.audit, default_order=order)
    register_finance_tools(svc.hands.registry, fin, lambda: getattr(svc, "documents", None))
    return SimpleNamespace(fin=fin)
