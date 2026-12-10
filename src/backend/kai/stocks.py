"""Stock review inside Kai (PS-10..PS-19 / S-*): `/stock <name>` in chat and the `stock_analysis` tool.

The work is done by `kai.stockreview` (Screener.in + Yahoo numbers, dated news, one model call for the words, rules for the verdict) as a
durable background job. Nothing here needs Claude Code, a skill folder or a delegate permission: the model call goes through the normal
gateway (Claude first, local model as fallback), so cost and failures are metered and audited like every other model call.
The Claude Code skill in `.claude/skills/stock-analysis` is the same idea for use inside Claude; Kai does not depend on it."""
import logging

from pydantic import BaseModel, Field

from .errors import AppError, ProviderDown, Validation
from .stockreview.names import clean_symbol
from .stockreview.report import to_markdown
from .stockreview.research import StockResearch
from .stockreview.service import StockReviews
from .tools_registry import Risk, Tool, Untrusted
from .usage import job_meta

log = logging.getLogger("kai.stocks")
__all__ = ["StockArgs", "StatusArgs", "build_stocks", "clean_symbol", "on_stock_review_finished", "register_stock_tools", "resolve_stock_name", "run_stock_command"]


async def resolve_stock_name(reviews: StockReviews, arg: str) -> dict:
    """Settle WHICH company before a minute-long job starts (typo, stray words, look-alikes): the user is asked, the job never
    starts on a guess and never dies on "check the spelling".
    -> {"go": "<symbol to run>"} or {"ask": "<question>", "options": [{"label", "query"}]}. A dead data source -> go with the raw text,
    so the job reports the outage honestly as before."""
    market = getattr(getattr(reviews, "research", None), "market", None)
    if market is None or not hasattr(market, "candidates") or not arg.strip():
        return {"go": arg}
    try:
        clean_symbol(arg)
    except Validation:
        return {"go": arg}   # not a name at all: `run_stock_command` refuses it in plain words
    try:
        found = await market.candidates(arg)
    except Validation:
        return {"ask": "Which company should I review? Give me its name or NSE symbol, for example Reliance or HDFC Bank.", "options": []}
    except ProviderDown:
        return {"go": arg}
    except AppError:
        found = {"name": arg, "exact": False, "options": []}
    opts = found["options"]
    if found["exact"] and found.get("match"):
        return {"go": found["name"]}   # the user's own words, minus filler: the job resolves them to the same one company
    if not opts:
        return {"ask": f"I could not find a listed company called **{found['name']}**. Which company did you mean? Give me the name or the NSE symbol.", "options": []}
    options = [{"label": f"{o['name']} ({o['symbol']})", "query": o["symbol"]} for o in opts]
    if len(options) == 1:
        return {"ask": f"I could not find **{found['name']}** exactly. Did you mean **{options[0]['label']}**? Reply **yes**, or tell me the company you meant.", "options": options}
    lines = chr(10).join(f"{i}. {o['label']}" for i, o in enumerate(options, 1))
    return {"ask": f"**{found['name']}** could be more than one company. Which one should I review?{chr(10)}{chr(10)}{lines}{chr(10)}{chr(10)}"
                   "Reply with the number or the name.", "options": options}


async def run_stock_command(reviews: StockReviews, arg: str, session: str | None = None) -> tuple[str, dict]:
    """`/stock <name>` -> (reply text, message meta). Failures are plain sentences, never a stack trace."""
    if not arg.strip():
        return "Usage: /stock <company or NSE symbol>, for example /stock Reliance. It takes a minute or two.", {}
    try:
        row = await reviews.start(arg, session=session)
    except Exception as e:  # noqa: BLE001 - always answer in chat
        msg = getattr(e, "message", None) or "something went wrong."
        return f"I could not start the stock review: {msg} {getattr(e, 'hint', '') or ''}".strip(), {}
    return (f"Started the stock review for {row['query']}. I read the financials, prices and recent news, then write it up; "
            "it takes a minute or two and I will post it here when it is done."), {"stock_review": row["id"], "status": row["status"], "work": {"source": "stocks", "id": row["id"]}}


async def on_stock_review_finished(chat, row: dict) -> None:
    """Post the finished (or failed) review into the chat that asked for it, mark it unread, notify once. Never raises."""
    sid = row.get("session")
    if not sid:
        return
    try:
        if row["status"] == "done":
            body = to_markdown(row["report"], f"/api/stocks/reviews/{row['id']}/report", short=True)
        else:
            body = f"I could not finish the stock review for {row['query']}: {row.get('error') or row['status']}"
        await chat._final(sid, "text", body, meta={"agent": "stocks", "stock_review": row["id"], "status": row["status"], **await job_meta(getattr(chat, "ledger", None), row["id"])})  # noqa: SLF001
        await chat.st.a.set_session_unread(sid, True)
        bus = getattr(chat, "event_bus", None)
        if bus is not None:
            bus.publish("notification", {"title": "Stock review " + ("ready" if row["status"] == "done" else "failed"), "body": row.get("name") or row["query"], "kind": "info"})
            bus.publish("chat_turn_done", {"session_id": sid})
    except Exception:  # noqa: BLE001 - the review is saved; this is only the courtesy post
        log.warning("posting the stock review to chat failed", exc_info=True)


class StockArgs(BaseModel):
    symbol: str = Field(min_length=1, max_length=60, description="Company name or NSE symbol, e.g. 'HDFC Bank' or 'RELIANCE'")


class StatusArgs(BaseModel):
    review_id: str


def register_stock_tools(reg, reviews: StockReviews) -> list[str]:
    """`stock_analysis` starts a review (WRITE_LOCAL + network: it spends model tokens and reads the web, so a run holding untrusted text
    must have it reviewed); `stock_review_status` reads it back as untrusted text (it quotes web content)."""

    async def stock_analysis(symbol):
        row = await reviews.start(symbol)
        return {"review_id": row["id"], "status": row["status"],
                "note": "Running in the background (about a minute or two); use stock_review_status with this review_id to read it."}

    async def stock_review_status(review_id):
        row = reviews.get(review_id, full=True)
        head = f"stock review {row['id']} [{row['status']}] {row.get('name') or row['query']}"
        return Untrusted("stocks", f"{head}\n{row.get('markdown') or row.get('error') or row.get('step') or ''}".strip())

    tools = [
        Tool("stock_analysis", "Full review of an Indian (NSE/BSE) stock: fundamentals, year-wise changes, balance sheet, 2-year news, management, world events, "
             "and a BUY/HOLD/SELL verdict with an exit plan. Runs in the background; returns a review id.", StockArgs, Risk.WRITE_LOCAL, stock_analysis,
             tags=("network",), preview_fn=lambda a: f"Stock review of {str(a.get('symbol'))[:60]} (web research and one model call)"),
        Tool("stock_review_status", "Read a stock review's progress or its finished text.", StatusArgs, Risk.READ, stock_review_status, untrusted_output=True),
    ]
    names = []
    for t in tools:
        registered = reg.register(t, replace=True)
        if registered is not None:
            names.append(registered.name)
    return names


def build_stocks(svc) -> StockReviews:
    """Composition for `services._COMPONENTS_POST`: the review service on the shared model gateway, plus its tools."""
    reviews = StockReviews(svc.st, StockResearch(svc.llm), bus=getattr(svc, "bus", None), audit=getattr(svc, "audit", None))
    if getattr(svc, "hands", None) is not None:
        register_stock_tools(svc.hands.registry, reviews)
    return reviews
