"""CSV bank statement parsing (A-FIN1): delimiter/encoding detection, header mapping, exact decimal amounts, locale-safe
numbers and dates, row errors with line numbers. Nothing is guessed silently: assumptions are reported."""
import codecs
import csv
import datetime as dt
import io
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from ..errors import Validation

HEADERS = {
    "date": ("date", "transaction date", "txn date", "posting date", "posted", "value date", "booking date"),
    "description": ("description", "details", "narration", "memo", "payee", "particulars", "transaction details", "merchant", "name", "remarks"),
    "amount": ("amount", "amt", "transaction amount", "value"),
    "debit": ("debit", "withdrawal", "withdrawals", "dr", "money out", "paid out", "debit amount"),
    "credit": ("credit", "deposit", "deposits", "cr", "money in", "paid in", "credit amount"),
    "currency": ("currency", "ccy"),
    "category": ("category",),
    "balance": ("balance", "running balance", "closing balance"),
}
CURRENCY_SYMBOLS = {"₹": "INR", "$": "USD", "€": "EUR", "£": "GBP", "rs": "INR", "inr": "INR", "usd": "USD", "eur": "EUR", "gbp": "GBP"}
MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


@dataclass
class Row:
    line: int
    date: dt.date
    description: str
    cents: int
    currency: str
    category: str = ""
    raw: str = ""


@dataclass
class ParseResult:
    rows: list[Row] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    columns: dict = field(default_factory=dict)
    currencies: dict = field(default_factory=dict)


def decode(data: bytes) -> str:
    """UTF-16 only with a BOM (any even-length bytes would "decode" as UTF-16 and turn Latin-1 files into garbage)."""
    if data[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE):
        return data.decode("utf-16")
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeError:
            continue
    return data.decode("latin-1")


def sniff_delimiter(text: str) -> str:
    head = "\n".join(text.splitlines()[:10])
    try:
        return csv.Sniffer().sniff(head, delimiters=",;\t|").delimiter
    except csv.Error:
        return max(",;\t|", key=head.count)


def map_columns(header: list[str]) -> dict[str, int]:
    norm = [re.sub(r"\s+", " ", h.strip().lower()) for h in header]
    out: dict[str, int] = {}
    for key, names in HEADERS.items():
        for i, h in enumerate(norm):
            if i not in out.values() and h in names:
                out[key] = i
                break
    if "date" not in out:
        for i, h in enumerate(norm):
            if "date" in h and i not in out.values():
                out["date"] = i
                break
    if "description" not in out:
        for i, h in enumerate(norm):
            if any(w in h for w in ("desc", "detail", "narr", "payee", "particular")) and i not in out.values():
                out["description"] = i
                break
    return out


# ------------------------------------------------------------------ numbers
def _clean_number(s: str) -> tuple[str, str, bool]:
    """-> (digits with separators, currency, negative)"""
    s = s.strip()
    cur = ""
    neg = False
    low = s.lower()
    for sym, code in CURRENCY_SYMBOLS.items():
        if sym in low:
            cur = cur or code
            low = low.replace(sym, "")
    s = low
    if re.search(r"\bdr\b|\(|^-|-$", s):
        neg = True
    if re.search(r"\bcr\b", s):
        neg = False
    s = re.sub(r"[^\d.,]", "", s)
    return s, cur, neg


def decimal_style(samples: list[str]) -> str:
    """'dot' (1,234.56) or 'comma' (1.234,56). Decided over the whole column, never per cell."""
    dot = comma = 0
    for raw in samples:
        s, _, _ = _clean_number(raw)
        if "," in s and "." in s:
            if s.rfind(".") > s.rfind(","):
                dot += 2
            else:
                comma += 2
        elif "," in s:
            tail = s.rsplit(",", 1)[1]
            comma += 1 if len(tail) != 3 else 0
            dot += 1 if len(tail) == 3 else 0
        elif "." in s:
            tail = s.rsplit(".", 1)[1]
            dot += 1 if len(tail) != 3 else 0
            comma += 1 if len(tail) == 3 and s.count(".") > 1 else 0
    return "comma" if comma > dot else "dot"


def parse_amount(raw: str, style: str) -> tuple[int, str]:
    """-> (signed cents, currency). Exact: goes through Decimal, never float."""
    s, cur, neg = _clean_number(raw)
    if not raw.strip():
        raise ValueError("empty amount")
    if not re.search(r"\d", s):
        raise ValueError("not a number")
    if style == "comma":
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", "")
    if s.count(".") > 1:
        raise ValueError("ambiguous number")
    try:
        d = Decimal(s)
    except InvalidOperation as e:
        raise ValueError("not a number") from e
    cents = int((d * 100).to_integral_value())
    return (-cents if neg else cents), cur


# ------------------------------------------------------------------ dates
def _parts(s: str):
    s = s.strip()
    m = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m:
        return ("ymd", int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.match(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", s)
    if m:
        y = int(m.group(3))
        return ("xy", int(m.group(1)), int(m.group(2)), y + 2000 if y < 100 else y)
    m = re.match(r"^(\d{1,2})[ -]([A-Za-z]{3})[a-z]*[ ,-]+(\d{2,4})", s)
    if m and m.group(2).lower() in MONTHS:
        y = int(m.group(3))
        return ("dmy", int(m.group(1)), MONTHS[m.group(2).lower()], y + 2000 if y < 100 else y)
    m = re.match(r"^([A-Za-z]{3})[a-z]*[ ]+(\d{1,2}),?[ ]+(\d{4})", s)
    if m and m.group(1).lower() in MONTHS:
        return ("dmy", int(m.group(2)), MONTHS[m.group(1).lower()], int(m.group(3)))
    return None


def date_order(samples: list[str], default: str = "dmy") -> tuple[str, bool]:
    """('dmy'|'mdy', assumed?) over the whole column."""
    dmy = mdy = 0
    for raw in samples:
        p = _parts(raw)
        if p and p[0] == "xy":
            if p[1] > 12:
                dmy += 1
            if p[2] > 12:
                mdy += 1
    if dmy and not mdy:
        return "dmy", False
    if mdy and not dmy:
        return "mdy", False
    return default, not (dmy or mdy) and any((_parts(r) or ("",))[0] == "xy" for r in samples)


def parse_date(raw: str, order: str) -> dt.date:
    p = _parts(raw)
    if p is None:
        raise ValueError("unrecognised date")
    kind, a, b, c = p
    try:
        if kind == "ymd":
            return dt.date(a, b, c)
        if kind == "dmy":
            return dt.date(c, b, a)
        return dt.date(c, b, a) if order == "dmy" else dt.date(c, a, b)
    except ValueError as e:
        raise ValueError("invalid calendar date") from e


# ------------------------------------------------------------------ main
def parse_csv(data: bytes, default_date_order="dmy", default_currency="INR", max_rows=200_000) -> ParseResult:
    text = decode(data)
    if not text.strip():
        raise Validation("the file is empty")
    delim = sniff_delimiter(text)
    lines = list(csv.reader(io.StringIO(text), delimiter=delim))
    hdr_idx = next((i for i, r in enumerate(lines) if len(map_columns(r)) >= 2 and "date" in map_columns(r)), None)
    if hdr_idx is None:
        raise Validation("could not find a header row with a date column", "The first row should name the columns, e.g. Date, Description, Amount")
    cols = map_columns(lines[hdr_idx])
    if "amount" not in cols and not ("debit" in cols or "credit" in cols):
        raise Validation("no amount column found", "Expected Amount, or Debit and Credit columns")
    res = ParseResult(columns={k: lines[hdr_idx][v] for k, v in cols.items()})
    body = [(i + 1, r) for i, r in enumerate(lines) if i > hdr_idx and any(c.strip() for c in r)]
    if len(body) > max_rows:
        raise Validation(f"too many rows (max {max_rows})")

    def col(r, k):
        i = cols.get(k)
        return r[i].strip() if i is not None and i < len(r) else ""

    order, assumed = date_order([col(r, "date") for _, r in body], default_date_order)
    if assumed:
        res.assumptions.append(f"dates like 03/04/2026 are ambiguous; read as {'day/month' if order == 'dmy' else 'month/day'}/year")
    amt_cells = [col(r, k) for _, r in body for k in ("amount", "debit", "credit") if col(r, k)]
    style = decimal_style(amt_cells)
    if style == "comma":
        res.assumptions.append("numbers use a decimal comma (1.234,56)")
    for line, r in body:
        try:
            d = parse_date(col(r, "date"), order)
            if "amount" in cols and col(r, "amount"):
                cents, cur = parse_amount(col(r, "amount"), style)
            else:
                deb, cred = col(r, "debit"), col(r, "credit")
                if deb and cred and parse_amount(deb, style)[0] and parse_amount(cred, style)[0]:
                    raise ValueError("both debit and credit are filled")
                if deb:
                    c0, cur = parse_amount(deb, style)
                    cents = -abs(c0)
                elif cred:
                    c0, cur = parse_amount(cred, style)
                    cents = abs(c0)
                else:
                    raise ValueError("no amount")
            cur = col(r, "currency").upper() or cur or default_currency
            desc = re.sub(r"\s+", " ", col(r, "description"))[:200]
            res.rows.append(Row(line, d, desc, cents, cur, col(r, "category"), delim.join(r)[:300]))
            res.currencies[cur] = res.currencies.get(cur, 0) + 1
        except ValueError as e:
            res.errors.append({"line": line, "reason": str(e), "raw": delim.join(r)[:120]})
    if not res.rows:
        raise Validation("no valid transactions were found", f"{len(res.errors)} row(s) had problems; first: line {res.errors[0]['line']}: {res.errors[0]['reason']}" if res.errors else "")
    if len(res.currencies) > 1:
        res.assumptions.append("more than one currency in this file: totals are shown per currency")
    return res
