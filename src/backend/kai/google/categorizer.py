"""Intelligent email categorizer and summarizer.
Categorizes emails into:
  - needs_reply: direct personal inquiries, manager requests, deadlines, action items directed at user
  - no_reply: automated system notifications, receipts, verification codes, CI/CD, password resets
  - promotional: marketing offers, sales discounts, coupons, product pitches, deals
  - ignore: informational broadcasts, general newsletters, terms updates, low-priority FYIs
Generates concise 1-2 sentence executive summaries and context-aware AI reply drafts.
"""
import email.utils
import json
import logging
import re
from typing import Any

log = logging.getLogger("kai.google.categorizer")

URL_RE = re.compile(r"https?://\S+", re.I)

BOT_SENDER_RE = re.compile(
    r"^(?:no-?reply|do-?not-?reply|donotreply|notifications?|alerts?|updates?|mailer-daemon|bounce|postmaster|"
    r"support|billing|receipts?|invoices?|security|accounts?|auth|verify|orders?|delivery|shipping|automated|"
    r"system|devops|builds?|gitlab|jira|feedback|info|team|hello|hi|contact)(?:[+.][^@]*)?@",
    re.IGNORECASE,
)

PROMO_SENDER_RE = re.compile(
    r"^(?:promo|deals?|offers?|marketing|newsletters?|sales?|store|shop|discounts?|rewards|campaign|commercial)@",
    re.IGNORECASE,
)

ACTION_REQUIRED_KEYWORDS = (
    r"\b(?:action required|action needed|immediate action|verify your|verification required|"
    r"confirm your details|update your contact|kyc verification|account suspended|coverage at risk|"
    r"policy lapsed|fix indexing|indexing issues?|search console issue|fix issue|security notice requiring action|"
    r"verify email|verify mobile|confirm contact details)\b"
)
ACTION_REQUIRED_RE = re.compile(ACTION_REQUIRED_KEYWORDS, re.IGNORECASE)

PROMO_DOMAINS_RE = re.compile(
    r"(?:mailchimp|sendgrid|substack|medium|constantcontact|hubspot|salesforce|klaviyo|marketo|promotions|marketing|campaign-monitor)\b",
    re.IGNORECASE,
)

PROMO_KEYWORDS = (
    r"\b(?:% off|percent off|discount|deal of the day|clearance|special offer|limited time offer|coupon code|"
    r"promo code|flash sale|black friday|cyber monday|save \$|save up to|free shipping|cashback|voucher|"
    r"buy 1 get 1|bogo|exclusive deal|festive offer|shop now|buy now|claim your discount|pricing plan|sale starts)\b"
)
PROMO_KW_RE = re.compile(PROMO_KEYWORDS, re.IGNORECASE)

TRANSACTIONAL_KEYWORDS = (
    r"\b(?:security alert|verification code|one-time password|otp|password reset|sign-in from|new device logged in|"
    r"receipt for|your order #|order confirmation|shipping confirmation|out for delivery|has been delivered|"
    r"payment received|payment receipt|debited|credited|account statement|e-statement|bank alert|upi|"
    r"booking confirmed|itinerary|e-ticket|pnr|tax|tds|gst|"
    r"invoice #|subscription renewed|build passed|build failed|pipeline succeeded|pull request #|deployed to)\b"
)
TRANSACTIONAL_KW_RE = re.compile(TRANSACTIONAL_KEYWORDS, re.IGNORECASE)

MANAGER_SIGNALS = (
    r"\b(?:manager|director|vp|head of|lead|quarterly review|performance review|1:1|sync|roadmap|"
    r"action required|urgent|priority|eod|by tomorrow|deadline|deliverable|blocker|sign-off|approval needed|"
    r"please review|status update|progress update)\b"
)
MANAGER_RE = re.compile(MANAGER_SIGNALS, re.IGNORECASE)

BOILERPLATE_Q_RE = re.compile(
    r"(?:questions\?\s*(?:contact|reply|visit|email)|have a question\?|need help\?|trouble viewing|unsubscribe\?|why did i get this\?)",
    re.IGNORECASE,
)

QUESTION_PATTERNS = (
    r"(?:\?|"
    r"\b(?:can you|could you|would you|please let me know|are you available|what do you think|your thoughts|"
    r"thoughts\?|waiting on your|need your|can we meet|when can you|please confirm|please check|could you please|"
    r"please update|have you had a chance|any updates on|let me know if you|do you have time)\b)"
)
QUESTION_RE = re.compile(QUESTION_PATTERNS, re.IGNORECASE)

INFORMATIONAL_KEYWORDS = (
    r"\b(?:weekly digest|monthly roundup|newsletter|round-up|terms of service update|privacy policy update|"
    r"community update|product release notes|what's new in|announcement|webinar recap|fyi|for your information)\b"
)
INFO_KW_RE = re.compile(INFORMATIONAL_KEYWORDS, re.IGNORECASE)


def parse_sender_info(raw_from: str) -> tuple[str, str]:
    """Returns (display_name, email_address)."""
    name, addr = email.utils.parseaddr(raw_from or "")
    addr = addr.lower().strip()
    name = name.strip()
    if not name and "@" in addr:
        name = addr.split("@")[0].replace(".", " ").title()
    return name or raw_from, addr or raw_from


def classify_email(msg: dict[str, Any]) -> dict[str, Any]:
    """Classifies an email and returns categorization metadata + summary."""
    raw_from = str(msg.get("from") or "")
    name, addr = parse_sender_info(raw_from)
    subject = str(msg.get("subject") or "").strip()
    snippet = str(msg.get("snippet") or "").strip()
    body = str(msg.get("body") or snippet).strip()
    full_text = f"{subject}\n{snippet}\n{body[:1500]}"
    clean_for_q = BOILERPLATE_Q_RE.sub(" ", URL_RE.sub(" ", full_text))

    auto_submitted = str(msg.get("auto_submitted") or "").lower().strip()
    list_unsub = str(msg.get("list_unsubscribe") or "").strip()
    precedence = str(msg.get("precedence") or "").lower().strip()

    is_automated_header = bool(auto_submitted and auto_submitted != "no")
    is_bulk = precedence in ("bulk", "list", "junk") or bool(list_unsub)

    # 0. Check for critical user action items (verification, account security, KYC, insurance, technical alerts)
    action_match = ACTION_REQUIRED_RE.search(subject) or ACTION_REQUIRED_RE.search(snippet[:300])
    is_sales_deal = bool(PROMO_KW_RE.search(subject))
    if action_match and not is_sales_deal:
        matched_str = action_match.group(0).capitalize()
        reason = f"Action required: {matched_str} on your account/service"
        summary = _generate_summary(name, subject, snippet, "needs_reply", is_action_item=True)
        return {
            "category": "needs_reply",
            "category_label": "Needs Reply / Action",
            "is_manager": False,
            "urgency": "high",
            "attention_reason": reason,
            "summary": summary,
            "action_needed": "action",
            "reply_signals": [f"Action required: {action_match.group(0)}"],
            "allowed_actions": ["reply", "archive", "dismiss"],
        }

    # 1. Check for automated/no-reply next
    if is_automated_header or BOT_SENDER_RE.match(addr):
        reason = "Automated system notification — no response needed"
        summary = _generate_summary(name, subject, snippet, "no_reply")
        return {
            "category": "no_reply",
            "category_label": "No-Reply & Automated",
            "is_manager": False,
            "urgency": "low",
            "attention_reason": reason,
            "summary": summary,
            "allowed_actions": ["archive", "delete", "dismiss"],
        }

    # Check for transactional keywords in subject or snippet
    if TRANSACTIONAL_KW_RE.search(subject) or TRANSACTIONAL_KW_RE.search(snippet[:200]):
        reason = "Automated transactional update"
        summary = _generate_summary(name, subject, snippet, "no_reply")
        return {
            "category": "no_reply",
            "category_label": "No-Reply & Automated",
            "is_manager": False,
            "urgency": "low",
            "attention_reason": reason,
            "summary": summary,
            "allowed_actions": ["archive", "delete", "dismiss"],
        }

    # 2. Check for promotional / offers (and bulk mail BEFORE question checks)
    is_promo_sender = bool(PROMO_SENDER_RE.match(addr) or PROMO_DOMAINS_RE.search(addr))
    promo_match = PROMO_KW_RE.search(clean_for_q)
    if is_promo_sender or (is_bulk and promo_match) or (promo_match and not QUESTION_RE.search(clean_for_q)):
        reason = f"Promotional offer: {promo_match.group(0)}" if promo_match else "Promotional deal / marketing campaign"
        summary = _generate_summary(name, subject, snippet, "promotional")
        return {
            "category": "promotional",
            "category_label": "Offer & Promo",
            "is_manager": False,
            "urgency": "low",
            "attention_reason": reason,
            "summary": summary,
            "allowed_actions": ["archive", "delete", "dismiss"],
        }

    if is_bulk:
        reason = "Informational newsletter or bulk mailing"
        summary = _generate_summary(name, subject, snippet, "ignore")
        return {
            "category": "ignore",
            "category_label": "Informational & FYI",
            "is_manager": False,
            "urgency": "low",
            "attention_reason": reason,
            "summary": summary,
            "allowed_actions": ["archive", "delete", "dismiss"],
        }

    # 3. Check for manager signals or explicit questions seeking reply
    is_manager = bool(MANAGER_RE.search(clean_for_q) or MANAGER_RE.search(name))
    has_question = bool(QUESTION_RE.search(clean_for_q))

    if is_manager or has_question:
        urgency = "high" if (is_manager or re.search(r"\b(?:urgent|asap|eod|today|deadline|critical)\b", full_text, re.I)) else "medium"
        if is_manager and has_question:
            reason = "Direct inquiry / action item from lead or manager"
        elif is_manager:
            reason = "High-priority update or request from leadership"
        else:
            reason = "Direct question or response requested from you"

        summary = _generate_summary(name, subject, snippet, "needs_reply", is_manager=is_manager)
        return {
            "category": "needs_reply",
            "category_label": "Needs Reply",
            "is_manager": is_manager,
            "urgency": urgency,
            "attention_reason": reason,
            "summary": summary,
            "allowed_actions": ["reply", "archive", "dismiss"],
        }

    # 4. Check for informational newsletters / roundups
    if is_bulk or INFO_KW_RE.search(full_text):
        reason = "Informational newsletter or broadcast update"
        summary = _generate_summary(name, subject, snippet, "ignore")
        return {
            "category": "ignore",
            "category_label": "Informational & FYI",
            "is_manager": False,
            "urgency": "low",
            "attention_reason": reason,
            "summary": summary,
            "allowed_actions": ["archive", "delete", "dismiss"],
        }

    # 5. Default fallback: If from a human but no explicit question, classify as informational
    summary = _generate_summary(name, subject, snippet, "ignore")
    return {
        "category": "ignore",
        "category_label": "Informational & FYI",
        "is_manager": False,
        "urgency": "low",
        "attention_reason": "General communication for your information",
        "summary": summary,
        "allowed_actions": ["archive", "delete", "dismiss"],
    }


def _clean_text(s: str) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _generate_summary(
    sender: str,
    subject: str,
    snippet: str,
    category: str,
    is_manager: bool = False,
    is_action_item: bool = False,
) -> str:
    """Creates a concise 1-2 sentence executive summary."""
    clean_subj = _clean_text(subject) or "(no subject)"
    clean_snip = _clean_text(snippet)

    # Extract first sentence or clause from snippet
    snip_first = re.split(r"(?<=[.!?])\s+", clean_snip)[0] if clean_snip else ""
    if len(snip_first) > 120:
        snip_first = snip_first[:117] + "..."

    if category == "needs_reply":
        if is_action_item:
            clean_brief = (
                clean_snip.replace("Dear Customer,", "")
                .replace("Dear Customer", "")
                .strip()
            )
            if len(clean_brief) > 130:
                clean_brief = clean_brief[:127] + "..."
            detail = clean_brief or snip_first or "Please review and take the requested action."
            return f"{sender} requires action on '{clean_subj}'. {detail}"
        mgr_prefix = " (manager)" if is_manager else ""
        if snip_first and not snip_first.lower().startswith("hi") and not snip_first.lower().startswith("hey"):
            return f"{sender}{mgr_prefix} reached out regarding '{clean_subj}'. {snip_first}"
        return f"{sender}{mgr_prefix} requested your attention and feedback regarding '{clean_subj}'."

    if category == "promotional":
        promo = PROMO_KW_RE.search(clean_subj + " " + clean_snip)
        highlight = f" highlighting {promo.group(0)}" if promo else ""
        return f"{sender} sent a promotional offer for '{clean_subj}'{highlight}."

    if category == "no_reply":
        return f"Automated notification from {sender} regarding '{clean_subj}'."

    # ignore / informational
    if snip_first:
        return f"{sender} shared an informational update on '{clean_subj}'. {snip_first}"
    return f"{sender} sent an update on '{clean_subj}'."


def suggest_reply_draft(
    from_addr: str,
    subject: str,
    body: str,
    instruction: str = "",
    tone: str = "confirming",
    user_name: str = "",
) -> dict[str, Any]:
    """Generates an intelligent context-aware reply draft based on tone and instruction."""
    name, _ = parse_sender_info(from_addr)
    first_name = name.split()[0] if name else "there"

    # Ensure subject starts with Re:
    reply_subject = subject.strip()
    if not reply_subject.lower().startswith("re:"):
        reply_subject = f"Re: {reply_subject}"

    if instruction.strip():
        inst = instruction.strip()
        if not inst.endswith("."):
            inst += "."
        draft = (
            f"Hi {first_name},\n\n"
            f"Thanks for reaching out regarding this. {inst}\n\n"
            f"Please let me know if you need anything else.\n\n"
            f"Best regards,\n{user_name}"
        )
    elif tone == "brief":
        draft = (
            f"Hi {first_name},\n\n"
            f"Got it, thanks for flagging. On it now and will follow up shortly.\n\n"
            f"Best,\n{user_name}"
        )
    elif tone == "polite_decline":
        draft = (
            f"Hi {first_name},\n\n"
            f"Thanks for checking in on this. Unfortunately, I won't be able to take this on right now "
            f"due to existing commitments. Apologies for any inconvenience.\n\n"
            f"Best regards,\n{user_name}"
        )
    elif tone == "request_info":
        draft = (
            f"Hi {first_name},\n\n"
            f"Thanks for your message. Could you share a bit more context or specifics on this "
            f"so I can review and assist properly?\n\n"
            f"Best regards,\n{user_name}"
        )
    else:  # confirming / default
        draft = (
            f"Hi {first_name},\n\n"
            f"Thanks for following up on this. I've reviewed your note and everything looks good from my side. "
            f"I'll proceed accordingly and keep you posted on progress.\n\n"
            f"Best regards,\n{user_name}"
        )

    tones = [
        {"id": "confirming", "label": "Confirm & Proceed"},
        {"id": "brief", "label": "Brief Acknowledgement"},
        {"id": "polite_decline", "label": "Polite Decline"},
        {"id": "request_info", "label": "Request More Details"},
    ]

    return {
        "draft_subject": reply_subject,
        "draft_body": draft,
        "suggested_tones": tones,
    }


_CAT_LABELS = {
    "needs_reply": "Needs Reply",
    "promotional": "Offer & Promo",
    "no_reply": "No-Reply & Automated",
    "ignore": "Informational & FYI",
}

_ALLOWED_BY_CAT = {
    "needs_reply": ["reply", "archive", "dismiss"],
    "promotional": ["archive", "delete", "dismiss"],
    "no_reply": ["archive", "delete", "dismiss"],
    "ignore": ["archive", "delete", "dismiss"],
}


def _extract_json(text: str) -> Any:
    s = (text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.S).strip()
    return json.loads(s)


def is_obvious_auto(msg: dict[str, Any], base: dict[str, Any]) -> bool:
    """True for plainly automated or bulk mail that the rules already settled: the LLM adds nothing there."""
    _, addr = parse_sender_info(str(msg.get("from") or ""))
    return base["category"] in ("no_reply", "promotional") and bool(
        BOT_SENDER_RE.match(addr) or PROMO_SENDER_RE.match(addr) or PROMO_DOMAINS_RE.search(addr))


def clean_topics(raw: Any) -> list[str]:
    """At most three short lowercase tags, no duplicates."""
    out: list[str] = []
    for t in raw if isinstance(raw, list) else []:
        t = re.sub(r"\s+", " ", str(t or "").strip().lower())[:24].strip()
        if t and t not in out:
            out.append(t)
    return out[:3]


async def classify_emails_with_llm(
    msgs: list[dict[str, Any]],
    llm: Any = None,
    cache: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Classify emails with deterministic pre-checks + batched local LLM intelligence for real summaries and nuance."""
    baseline = [classify_email(m) for m in msgs]
    if llm is None or not msgs:
        return baseline

    to_analyze: list[tuple[int, dict[str, Any]]] = []
    for idx, (m, base) in enumerate(zip(msgs, baseline, strict=True)):
        ckey = f"{m.get('_account', '')}:{m.get('id', '')}:{str(m.get('subject', ''))[:40]}"
        if cache is not None and ckey in cache:
            baseline[idx] = cache[ckey]
            continue
        # Only skip LLM for obvious automated/bulk spam; send everything else (needs_reply, ignore, ambiguous)
        if not is_obvious_auto(m, base):
            to_analyze.append((idx, m))

    if not to_analyze:
        return baseline

    batch = to_analyze[:12]
    payload = [
        {
            "id": str(m.get("id") or i),
            "from": str(m.get("from") or "")[:100],
            "subject": str(m.get("subject") or "")[:140],
            "snippet": URL_RE.sub("", str(m.get("body") or m.get("snippet") or ""))[:400].strip(),
        }
        for i, (_, m) in enumerate(batch)
    ]
    prompt = (
        "You are an executive email triage assistant. Classify each email below accurately.\n"
        "Categories:\n"
        "- needs_reply: A real human asking a question, requesting work/decision/meeting, or an urgent personal/financial/account action item.\n"
        "- no_reply: Automated notifications, receipts, OTPs, shipping, bank alerts, CI/CD, system updates.\n"
        "- promotional: Marketing, sales, discounts, cold outreach/pitches, product promos.\n"
        "- ignore: Newsletters, digests, general FYIs, non-urgent announcements.\n\n"
        "Return ONLY a JSON array of objects, one per email, with keys: "
        'id, category, urgency ("high"|"medium"|"low"), is_action_item (bool), reason (max 12 words, specific), summary (1-2 concise sentences of what the email actually says), '
        'topics (1-3 short lowercase subject tags, e.g. "invoice", "travel", "recruiter").\n\n'
        f"Emails:\n{json.dumps(payload, ensure_ascii=False)}"
    )
    try:
        res = await llm.ask("mail_triage", prompt, tier="local", feature="mail_triage")
        parsed = _extract_json(getattr(res, "text", str(res)))
        if not isinstance(parsed, list):
            return baseline
        by_id = {str(x.get("id")): x for x in parsed if isinstance(x, dict) and x.get("id")}
        for idx, m in batch:
            mid = str(m.get("id") or "")
            ai = by_id.get(mid)
            if not ai:
                continue
            cat = str(ai.get("category") or "").strip()
            if cat not in _CAT_LABELS:
                continue
            urg = str(ai.get("urgency") or "medium").strip()
            if urg not in ("high", "medium", "low"):
                urg = "medium"
            updated = {
                **baseline[idx],
                "category": cat,
                "category_label": _CAT_LABELS[cat],
                "urgency": urg,
                "attention_reason": str(ai.get("reason") or baseline[idx]["attention_reason"])[:160],
                "summary": str(ai.get("summary") or baseline[idx]["summary"])[:320],
                "allowed_actions": _ALLOWED_BY_CAT[cat],
                "topics": clean_topics(ai.get("topics")),
            }
            if ai.get("is_action_item") and cat == "needs_reply":
                updated["action_needed"] = "action"
            baseline[idx] = updated
            if cache is not None:
                ckey = f"{m.get('_account', '')}:{mid}:{str(m.get('subject', ''))[:40]}"
                if len(cache) > 500:
                    cache.clear()
                cache[ckey] = updated
    except Exception as e:  # noqa: BLE001 - LLM triage is an enhancement; never break mail loading
        log.warning("LLM email triage fallback to rules: %s", e)

    return baseline


async def suggest_reply_with_llm(
    from_addr: str,
    subject: str,
    body: str,
    instruction: str = "",
    tone: str = "confirming",
    user_name: str = "",
    llm: Any = None,
) -> dict[str, Any]:
    """Generate a real, context-aware reply draft via BrainLLM, falling back to template if unavailable."""
    base = suggest_reply_draft(from_addr, subject, body, instruction, tone, user_name)
    if llm is None:
        return base
    prompt = (
        f"Write a concise, natural email reply as {user_name}.\n"
        f"Original From: {from_addr}\n"
        f"Subject: {subject}\n"
        f"Tone: {tone}\n"
        + (f"User instruction: {instruction}\n" if instruction.strip() else "")
        + f"Original email:\n{body[:2000]}\n\n"
        'Return ONLY JSON: {"draft_subject": "...", "draft_body": "..."}'
    )
    try:
        res = await llm.ask("mail_reply", prompt, feature="mail_reply")
        parsed = _extract_json(getattr(res, "text", str(res)))
        if isinstance(parsed, dict) and parsed.get("draft_body"):
            return {
                "draft_subject": str(parsed.get("draft_subject") or base["draft_subject"]),
                "draft_body": str(parsed["draft_body"]).strip(),
                "suggested_tones": base["suggested_tones"],
            }
    except Exception as e:  # noqa: BLE001
        log.warning("LLM reply suggestion fallback to template: %s", e)
    return base
