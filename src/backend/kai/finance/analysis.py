"""Finance analysis (A-FIN2): all numbers are computed in code from exact cents. An LLM may only suggest a category for a
merchant name it has not seen; totals, trends and anomalies never come from a model."""
import datetime as dt
import re
import statistics
from collections import defaultdict

RULES = [
    ("Income", ("salary", "payroll", "wages", "stipend", "interest credit", "dividend", "refund", "cashback", "reimburse")),
    ("Rent", ("rent", "landlord", "lease")),
    ("Groceries", ("supermarket", "grocery", "mart", "bigbasket", "blinkit", "zepto", "dmart", "whole foods", "tesco", "aldi", "kroger", "spar")),
    ("Dining", ("restaurant", "cafe", "coffee", "zomato", "swiggy", "pizza", "burger", "starbucks", "mcdonald", "kfc", "bakery", "dominos")),
    ("Transport", ("uber", "ola ", "lyft", "fuel", "petrol", "diesel", "metro", "railway", "parking", "toll", "fastag", "bus ")),
    ("Utilities", ("electric", "water bill", "gas bill", "broadband", "internet", "jio", "airtel", "vodafone", "bsnl", "recharge", "mobile bill")),
    ("Subscriptions", ("netflix", "spotify", "prime", "youtube", "hotstar", "disney", "apple.com/bill", "icloud", "adobe", "subscription", "membership")),
    ("Health", ("pharmacy", "apollo", "hospital", "clinic", "medical", "doctor", "dental", "lab ", "diagnostic")),
    ("Shopping", ("amazon", "flipkart", "myntra", "ebay", "walmart", "target", "ikea", "mall", "store")),
    ("Travel", ("airline", "airways", "indigo", "irctc", "hotel", "booking.com", "airbnb", "makemytrip", "goibibo", "expedia")),
    ("Entertainment", ("cinema", "movie", "pvr", "inox", "bookmyshow", "game", "steam", "concert")),
    ("Education", ("school", "college", "tuition", "course", "udemy", "coursera", "university", "books")),
    ("Insurance", ("insurance", "lic ", "premium", "policy")),
    ("Cash", ("atm", "cash withdrawal", "cash wdl")),
    ("Fees", ("fee", "charge", "penalty", "gst", "tax", "fine")),
    ("Transfers", ("transfer", "neft", "imps", "rtgs", "upi", "paytm", "gpay", "phonepe", "zelle", "venmo")),
]
INCOME = {"Income"}


def merchant_of(description: str) -> str:
    """Stable merchant key: drop reference numbers, dates, card fragments and channel words."""
    s = re.sub(r"\b(upi|pos|imps|neft|rtgs|ach|debit|credit|card|purchase|payment|txn|ref|no|id)\b", " ", description.lower())
    s = re.sub(r"[\d*#/\\_\-:.,()@]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return " ".join(s.split()[:3]).upper() or "UNKNOWN"


def rule_category(description: str, cents: int) -> str | None:
    low = " " + description.lower() + " "
    for cat, words in RULES:
        if any(w in low for w in words):
            if cat == "Income" and cents < 0:
                continue        # "refund" style words on a debit are not income
            return cat
    return "Income" if cents > 0 and not any(w in low for w in ("transfer", "upi")) else None


def summarize(txns: list[dict], currency: str | None = None) -> dict:
    """txns: dicts with date(ISO), cents, category, merchant, currency. Returns everything the UI card needs."""
    curs = defaultdict(int)
    for t in txns:
        curs[t["currency"]] += 1
    cur = currency or (max(curs, key=curs.get) if curs else "")
    rows = [t for t in txns if t["currency"] == cur]
    income = sum(t["cents"] for t in rows if t["cents"] > 0 and t["category"] != "Transfers")
    spending = -sum(t["cents"] for t in rows if t["cents"] < 0)
    by_cat: dict[str, int] = defaultdict(int)
    for t in rows:
        if t["cents"] < 0:
            by_cat[t["category"] or "Uncategorised"] += -t["cents"]
    by_month: dict[str, dict] = defaultdict(lambda: {"income": 0, "spending": 0})
    for t in rows:
        m = t["date"][:7]
        by_month[m]["income" if t["cents"] > 0 else "spending"] += abs(t["cents"])
    merchants: dict[str, dict] = defaultdict(lambda: {"cents": 0, "n": 0})
    for t in rows:
        if t["cents"] < 0:
            merchants[t["merchant"]]["cents"] += -t["cents"]
            merchants[t["merchant"]]["n"] += 1
    total_sp = spending or 1
    return {
        "currency": cur, "other_currencies": {c: n for c, n in curs.items() if c != cur},
        "count": len(rows), "income_cents": income, "spending_cents": spending, "net_cents": income - spending,
        "period": {"from": min((t["date"] for t in rows), default=""), "to": max((t["date"] for t in rows), default="")},
        "by_category": [{"category": k, "cents": v, "pct": round(100 * v / total_sp, 1)} for k, v in sorted(by_cat.items(), key=lambda kv: -kv[1])],
        "by_month": [{"month": k, **v, "net": v["income"] - v["spending"]} for k, v in sorted(by_month.items())],
        "top_merchants": [{"merchant": k, **v} for k, v in sorted(merchants.items(), key=lambda kv: -kv[1]["cents"])[:8]],
        "uncategorised": sum(1 for t in rows if not t["category"]),
    }


def recurring(txns: list[dict], min_hits=3) -> list[dict]:
    """Same merchant, similar amount (+-12%), roughly monthly (25-35 days) at least `min_hits` times."""
    by: dict[str, list[dict]] = defaultdict(list)
    for t in txns:
        if t["cents"] < 0:
            by[t["merchant"]].append(t)
    out = []
    for m, items in by.items():
        items.sort(key=lambda t: t["date"])
        if len(items) < min_hits:
            continue
        amts = [-t["cents"] for t in items]
        med = statistics.median(amts)
        if any(abs(a - med) > 0.12 * med for a in amts):
            continue
        days = [(dt.date.fromisoformat(b["date"]) - dt.date.fromisoformat(a["date"])).days for a, b in zip(items, items[1:], strict=False)]
        if days and all(25 <= d <= 35 for d in days):
            out.append({"merchant": m, "cents": int(med), "count": len(items), "last": items[-1]["date"], "yearly_cents": int(med) * 12})
    return sorted(out, key=lambda r: -r["cents"])


def anomalies(txns: list[dict]) -> list[dict]:
    """Spending far above what is normal for its merchant or category (median x3 and z > 3)."""
    by_cat: dict[str, list[int]] = defaultdict(list)
    for t in txns:
        if t["cents"] < 0:
            by_cat[t["category"] or "Uncategorised"].append(-t["cents"])
    out = []
    for t in txns:
        if t["cents"] >= 0:
            continue
        vals = by_cat[t["category"] or "Uncategorised"]
        if len(vals) < 6:
            continue
        med = statistics.median(vals)
        mad = statistics.median(abs(v - med) for v in vals)      # robust to the outlier itself (unlike mean/stdev)
        a = -t["cents"]
        if a > med * 3 and (mad == 0 or 0.6745 * (a - med) / mad > 3.5):
            out.append({"id": t["id"], "date": t["date"], "merchant": t["merchant"], "cents": a, "category": t["category"], "typical_cents": int(med)})
    return sorted(out, key=lambda r: -r["cents"])[:10]


def savings_plan(net_monthly_cents: int, target_cents: int, months: int) -> dict:
    """Milestones toward a savings goal (equal monthly steps) and whether current net saving can meet it."""
    months = max(1, months)
    step = -(-target_cents // months)
    return {"monthly_needed_cents": step, "feasible": net_monthly_cents >= step,
            "shortfall_cents": max(0, step - net_monthly_cents),
            "milestones": [{"month": i + 1, "cents": min(target_cents, step * (i + 1))} for i in range(min(months, 24))]}
