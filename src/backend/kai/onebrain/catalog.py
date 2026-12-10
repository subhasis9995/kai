"""Capability catalog (PO-10..12, SPEC-onebrain OB-3): everything the brain can use, in one list.

A capability is a registry tool (incl. MCP tools), a skill (a SKILL.md playbook), or an agent that runs as its own durable run
(browser, desktop, Claude Code delegate, stock review), plus two built-ins the brain answers itself (`reply`, `task_status`).
Each card says what it does, when to use it, example requests (English + Bengali), trigger patterns, risk and health.

Curated cards (`CARDS`) add the "when to use" knowledge a tool's own description lacks; a registry tool without a card still gets
one from its description, so a new tool or MCP server is selectable on day one. A card whose capability is not really available
(tool not registered, probe failed, agent not wired) is kept with `healthy=False` and a reason: shown, never offered (ADR-008 D5)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TOOL, SKILL, MCP, AGENT, BUILTIN = "tool", "skill", "mcp", "agent", "builtin"
ROLE, TEAM = "role", "team"   # PTM-30: planner-catalog only (teams/catalog.py); `agent` already means a durable job, so roles get their own kind


@dataclass
class Capability:
    name: str
    kind: str = TOOL
    description: str = ""
    when_to_use: str = ""
    examples: tuple = ()
    triggers: tuple = ()  # regex sources; a match is strong evidence the request wants this capability
    negative_phrases: tuple = ()  # phrases that suppress auto-selection
    risk: str = "READ"
    cost: str = "low"  # low | model | external
    latency: str = "fast"  # fast | slow | background
    healthy: bool = True
    reason: str = ""  # why it is unavailable
    tools: tuple = ()  # skill: the tools its playbook uses (pinned when the skill is picked)
    body: str = ""  # skill: the playbook text
    prior: float = 0.5  # learned success rate for this capability (PO-42)
    strength: float = 3.0  # weight of a trigger match: specific capabilities beat generic ones (web_search, reply)
    lessons: list = field(default_factory=list)  # learned advice lines (PO-41)
    scope: Any = None  # optional AgentScope for micro-agent restriction

    def text(self) -> str:
        """What lexical/embedding matching sees."""
        return " ".join([self.name.replace("_", " "), self.description, self.when_to_use, *self.examples])

    def line(self) -> str:
        """One line for a plan/loop prompt."""
        tip = f" Use when: {self.when_to_use}" if self.when_to_use else ""
        learned = f" Note from past runs (data): {self.lessons[-1]}" if self.lessons else ""
        return f"- {self.name} [{self.kind}, {self.risk}] {self.description[:90]}{tip[:120]}{learned[:140]}"

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "kind": self.kind,
            "description": self.description,
            "when_to_use": self.when_to_use,
            "risk": self.risk,
            "latency": self.latency,
            "healthy": self.healthy,
            "reason": self.reason,
            "prior": round(self.prior, 3),
            "lessons": list(self.lessons[-3:]),
            "negative_phrases": list(self.negative_phrases),
            "scope": getattr(self.scope, "scope_id", None) if self.scope else None,
        }


_BN_STOCK = r"শেয়ার|স্টক"
# name -> curated card. Triggers are written for meaning (verbs + objects), en + bn; examples are for lexical/embedding match.
CARDS: dict[str, dict] = {
    "thread_capture": dict(
        kind=TOOL,
        risk="WRITE_LOCAL",
        latency="fast",
        cost="low",
        description="Keep a note, link, idea or goal as a thread (a goal is pursued, a note is remembered).",
        when_to_use="the user asks to take a note, remember or save something, keep a link, or sets a goal or target",
        examples=("take a note of this link", "remember to read this article later", "my goal is to run a marathon", "set a goal to learn Rust", "নোট রাখো", "লক্ষ্য"),
        triggers=(
            r"\b(?:take|make|add|save|keep)\s+(?:a\s+)?note\b",
            r"\bremember\s+(?:this|to\s+read)\b",
            r"\bkeep\s+(?:track\s+of|a\s+record\s+of)\b",
            r"\b(set|create|add|new)\b.{0,10}\bgoal\b",
            r"\bmy goal is to\b",
            r"নোট রাখো|নোট নাও|মনে রেখো|লক্ষ্য ঠিক",
        ),
    ),
    "thread_list": dict(
        kind=TOOL,
        risk="READ",
        latency="fast",
        cost="low",
        description="List or search the user's threads (notes and goals) and how each is going.",
        when_to_use="the user asks to view, list or find their notes, goals or threads, or how they are doing on them",
        examples=("show my notes", "what notes do I have", "progress on my goals", "show my threads", "what is on my plate", "নোট দেখাও", "লক্ষ্য"),
        triggers=(
            r"\b(?:show|list|find|view|search|get)\s+(?:my\s+)?(?:notes|threads|goals)\b",
            r"\bwhat\s+(?:notes|threads|goals)\s+do\s+i\s+have\b",
            r"\b(my|on my)\s+goals?\b|\bgoals? progress\b",
            r"\bwhat(?:'s| is) on my plate\b",
            r"নোট দেখাও|আমার নোট|লক্ষ্য",
        ),
    ),
    "thread_get": dict(risk="READ", description="Show one thread: its text, links, plan, health and open questions.",
                       when_to_use="the user asks about one particular thread, note or goal by its T-number or name",
                       examples=("show T-12", "how is my Rust goal going", "open the kafka note"),
                       triggers=(r"\bT-\d+\b",)),
    "thread_update": dict(risk="WRITE_LOCAL", description="Change a thread's title, text, links, tags, pin or start day.",
                          when_to_use="the user renames or edits a note or goal, adds a link or tag to it, or pins it",
                          examples=("rename the kafka note", "add a tag to my rust goal", "pin that note"),
                          triggers=(r"\b(rename|retitle|edit|update|pin)\b.{0,20}\b(thread|note|goal)\b",)),
    "thread_pursue": dict(risk="WRITE_LOCAL", description="Start pursuing a thread: what done means, the first steps, how much Kai may do alone.",
                          when_to_use="the user wants Kai to work toward something they already noted, or to plan a goal",
                          examples=("pursue that", "start working on my rust goal", "plan this goal"),
                          triggers=(r"\b(pursue|work toward|start working on)\b.{0,30}\b(thread|goal|this|that)\b",)),
    "thread_state": dict(risk="WRITE_LOCAL", description="Park, resume, stop pursuing, resolve (done, kept, dropped) or reopen a thread.",
                         when_to_use="the user finishes, shelves, drops or reopens a note or goal",
                         examples=("park my marathon goal", "mark the rust goal done", "I finished the first milestone", "reopen that note"),
                         triggers=(r"\b(park|shelve|reopen|resolve)\b.{0,20}\b(thread|goal|note)\b",
                                   r"\b(mark|set)\b.{0,20}\b(goal|note|thread)\b.{0,15}\b(done|complete|finished)\b", r"\bstop pursuing\b")),
    "thread_link": dict(risk="WRITE_LOCAL", description="Link a thread to another thread, a task, watch, idea, routine, document or note.",
                        when_to_use="the user ties a note or goal to something else",
                        examples=("link this note to my rust goal", "attach that task to the marathon goal"),
                        triggers=(r"\b(link|attach)\b.{0,25}\b(thread|goal|note)\b",)),
    "thread_merge": dict(risk="WRITE_LOCAL", description="Fold one thread into another; the source is closed and keeps its history.",
                         when_to_use="the user says two notes or goals are the same thing",
                         examples=("merge these two notes", "T-5 is the same as T-2"),
                         triggers=(r"\bmerge\b.{0,25}\b(threads?|notes?|goals?)\b",)),
    "thread_ask_answer": dict(risk="WRITE_LOCAL", description="Record the user's answer to a question a pursued thread is waiting on.",
                              when_to_use="the user answers a question Kai asked about one of their goals",
                              examples=("the first option", "use Rustlings")),
    "thread_history": dict(risk="READ", description="Show a thread's timeline: what was captured, decided, done and by whom.",
                           when_to_use="the user asks what happened on a note or goal, or who changed it",
                           examples=("what happened on T-12", "show the history of my rust goal"),
                           triggers=(r"\b(history|timeline|audit)\b.{0,20}\b(thread|goal|note)\b",)),
    "thread_run": dict(risk="WRITE_LOCAL", description="Start a technical blog or a study course from a thread.",
                       when_to_use="the user says to write a blog or build a course from a note or goal they have",
                       examples=("turn that note into a blog", "start a course from my rust goal"),
                       triggers=(r"\b(turn|make|start)\b.{0,25}\b(note|thread|goal)\b.{0,25}\b(blog|course)\b",)),
    "blog_write": dict(
        kind=AGENT,
        risk="WRITE_LOCAL",
        latency="background",
        cost="external",
        description="Researches and authors a publication-grade technical blog post with visual layout prompts and verified code examples.",
        when_to_use="the user wants to write or draft a technical blog post, deep dive article, tutorial, benchmark, or architecture post",
        examples=(
            "write a technical blog on Kafka rebalancing",
            "draft a deep dive article about Raft consensus",
            "write a tutorial on Go concurrency patterns",
            "টেকনিক্যাল ব্লগ লেখো",
        ),
        triggers=(
            r"\b(?:write|create|draft|generate)\b.{0,20}\b(?:technical blog|blog post|medium post|engineering blog)\b",
            r"\b(?:technical blog|engineering blog)\b.{0,20}\b(?:on|about|for)\b",
            r"\b(?:write|create|draft|generate|compose)\b(?:\s+(?:me|a|an|the|my|new|short|quick|detailed|long|good))*\s+blog\b(?!\s+(?:app|site|website|engine|platform|system|feature|page|backend|api|template))",
            r"\b(?:write|draft)\b.{0,20}\b(?:a deep dive|deep dive article|tutorial)\b.{0,20}\b(?:on|about)\b",
            r"টেকনিক্যাল ব্লগ|ব্লগ লেখো|আর্টিকেল লেখো",
        ),
    ),
    "deep_research": dict(
        kind=AGENT,
        risk="WRITE_LOCAL",
        latency="background",
        cost="external",
        description="Deep, cited research on any topic: plans the questions, reads the web for each, and writes a report with tables and charts (competitor and market analysis, PhD-style literature review, or everything about a subject).",
        when_to_use="the user wants thorough research, a competitor or market analysis, a literature-style review, or to understand everything about a topic they do not know yet",
        examples=(
            "do a deep research on the EV battery market in India",
            "competitor analysis of Notion",
            "tell me everything about CRISPR",
            "PhD level research on transformer attention",
            "research the state of the art in battery recycling",
            "গভীর গবেষণা করো কোয়ান্টাম কম্পিউটিং নিয়ে",
        ),
        triggers=(
            r"\b(?:deep|detailed|thorough|in[- ]depth|comprehensive|phd(?:[- ]level)?|exhaustive)\s+(?:research|investigation)\b",
            r"\b(?:competitor|competitive|market)\s+(?:analysis|research|landscape|study|report)\b",
            r"\b(?:tell me|explain|find out|i want to know|i need to know)\b.{0,15}\beverything\b.{0,10}\b(?:about|on|regarding)\b",
            r"\b(?:literature review|systematic review|phd[- ]level)\b",
            r"^\s*(?:please\s+|can you\s+|could you\s+)?(?:do\s+|run\s+|conduct\s+)?(?:a\s+|some\s+)?research\s+(?:on|about|into)\b",
            r"^\s*(?:please\s+)?research\s+(?!papers?\b|shows?\b|says?\b)\w+",
            r"^\s*(?:do\s+)?(?:a\s+)?deep[- ]dive\s+(?:into|on)\b",
            r"গভীর গবেষণা|গবেষণা করো|রিসার্চ করো|বিস্তারিত রিসার্চ",
        ),
    ),
    "build_app": dict(
        kind=AGENT,
        risk="WRITE_EXTERNAL",
        latency="background",
        cost="external",
        description="Builds a whole application with the BMAD method: product brief, PRD, architecture, small stories, code and tests, with your approval at each gate and a Build page to follow it.",
        when_to_use="the user has a product or app idea and wants it planned and built end to end, not one script or one file",
        examples=(
            "I have an idea for an expense tracker app, build it end to end",
            "build a complete todo web app with login using BMAD",
            "develop a full product from this idea with PRD and architecture first",
            "plan and build a React dashboard for my invoices",
        ),
        triggers=(
            r"\bbmad\b",
            r"\b(?:build|develop|create|make)\b.{0,25}\b(?:full|complete|whole|end[- ]to[- ]end|production[- ]ready)\b.{0,20}\b(?:app|application|product|website|web ?app|saas|platform)\b",
            r"\b(?:plan|design)\s+(?:and|then)\s+(?:build|develop)\b.{0,30}\b(?:app|application|product|website|dashboard|platform)\b",
            r"^\s*i have an idea (?:for|to build)\b.{0,60}\b(?:app|application|product|website|saas|platform|startup)\b",
        ),
    ),
    "skill_author": dict(
        kind=AGENT,
        risk="WRITE_LOCAL",
        latency="background",
        cost="external",
        description="Create, change, delete or restore one of your own skills (a saved playbook Kai follows) from a plain request; Claude writes it, Kai checks and trial-runs it, you approve it.",
        when_to_use="the user wants to make a new skill, or change, delete, restore or list their skills (not to use or run an existing one)",
        examples=(
            "make me a skill that summarises my standup notes",
            "create a skill for drafting polite follow-up emails",
            "change my standup skill so it also lists blockers",
            "delete the standup skill",
            "restore the skill I deleted",
        ),
        negative_phrases=("run my skill", "use my skill", "use the skill", "which skills do i have to"),
        triggers=(
            (r"\b(?:make|create|build|write|add|author|set up|design)\s+(?:me\s+)?(?:a|an|the|my|new)?\s*(?:new\s+)?(?:\w+\s+){0,3}skill\b", 6.0),
            (r"\b(?:change|edit|update|modify|improve|fix|delete|remove|restore|undelete)\s+(?:my|the)\s+(?:\w+\s+){0,4}skill\b", 6.0),
            (r"\b(?:new|custom)\s+skill\b", 6.0),
        ),
    ),
    "agent_author": dict(
        kind=AGENT,
        risk="WRITE_LOCAL",
        latency="background",
        cost="external",
        description="Create, change, delete or restore one of your saved agents (a specialist role that team runs can use) from a plain request; Claude writes it, Kai checks and trial-runs it, you approve it.",
        when_to_use="the user wants a new saved or reusable agent (a specialist role for teams), or to change, delete or restore one",
        examples=(
            "make me a reusable agent that checks freelancer tax rules",
            "create a new specialist agent for reviewing contracts",
            "change my tax checker agent so it also lists penalties",
            "delete the contract reviewer agent",
        ),
        negative_phrases=("build an ai agent", "agent framework", "run my agent", "use my agent"),
        triggers=(
            (r"\b(?:make|create|add|set up|design|save)\s+(?:me\s+)?(?:a|an|the|my)?\s*(?:new|reusable|saved|custom|specialist)\s+(?:\w+\s+)?agent\b", 6.0),
            (r"\b(?:change|edit|update|improve|delete|remove|restore)\s+(?:my|the)\s+(?:\w+\s+){0,3}agent\b", 6.0),
            (r"\bnew agent\b", 6.0),
        ),
    ),
    "team_run": dict(
        kind=AGENT,
        risk="WRITE_LOCAL",
        latency="background",
        cost="external",
        description="Give a task to a small team of agents that work in parallel (researchers, an evaluator, a synthesiser) and join their work into one cited answer.",
        when_to_use="the user wants brainstorming from several angles, independent critics or a multi-perspective review, or says team / swarm of agents",
        examples=(
            "brainstorm ideas for a side project with several independent angles",
            "review this plan from several perspectives",
            "get a team of agents to compare these options",
        ),
        negative_phrases=("do it yourself", "no team", "single agent"),
        triggers=(
            (r"\b(?:team|swarm|group) of (?:agents|researchers|reviewers)\b", 12.0),
            (r"\bbrainstorm\w*\b.{0,60}\b(?:several|multiple|different|independent)\s+(?:\w+\s+)?(?:angles|perspectives|viewpoints)\b", 6.0),
            (r"\bfrom (?:several|multiple|different|all)\s+(?:\w+\s+)?(?:angles|perspectives|viewpoints)\b", 6.0),
        ),
    ),
    "stock_analysis": dict(
        kind=AGENT,
        latency="background",
        cost="external",
        description="Full review of an Indian (NSE/BSE) listed company: fundamentals, balance sheet, 2-year news, management, verdict.",
        when_to_use="the user wants an analysis, review, research or buy/sell/hold opinion on a stock or company share",
        examples=("analyse the shares of a company", "is this stock a good buy", "fundamental review of a listed company", "কোম্পানির শেয়ার বিশ্লেষণ"),
        triggers=(
            r"\b(stock|share|equity)s?\s+(analysis|analyse|analyze|review|research|report)",
            r"\b(analy[sz]e|analysis of|review|research)\b.{0,40}\b(stock|share|shares|equity|company)\b",
            r"\b(should i|worth|good time to)\s+(buy|sell|hold|invest)",
            r"\b(buy|sell|hold)\b.{0,30}\b(stock|share|shares)\b.{0,40}\b(review|analysis|verdict)",
            rf"({_BN_STOCK}).{{0,30}}(বিশ্লেষণ|কেনা উচিত|কিনব|বেচব)|(বিশ্লেষণ).{{0,30}}({_BN_STOCK})",
        ),
    ),
    "study_course": dict(
        kind=AGENT,
        risk="WRITE_LOCAL",
        latency="background",
        cost="external",
        description="Research a subject and write a full study course: lessons with diagrams, code samples, quiz and flashcards, read on the Study page.",
        when_to_use="the user wants to study, learn or be taught a whole subject, or asks for study material or a course on it (not a one-off question or a how-to for a task)",
        examples=(
            "I want to study Docker networking",
            "teach me linear algebra from scratch",
            "make a course on the French Revolution",
            "study material for the GATE exam",
            "আমি পাইথন শিখতে চাই",
        ),
        triggers=(
            r"\bi\s+(?:want|need|would like|wanna)\s+to\s+(?:study|learn|master|revise)\b(?!.{0,20}\bhow\s+to\b)",
            r"\b(?:teach me|help me (?:learn|study|understand))\b(?!\s+how\s+to\b)",
            r"\b(?:make|create|build|prepare|write|give)\b.{0,15}\b(?:course|study (?:material|plan|guide|notes)|curriculum|syllabus|lessons?)\b.{0,15}\b(?:on|about|for)\b",
            r"\bstudy (?:material|plan|guide|notes)\b.{0,15}\b(?:on|about|for|of)\b",
            r"\b(?:learn|study|explain)\b.{0,40}\bfrom (?:scratch|the basics|zero)\b",
            r"শিখতে চাই|শিখতে চাচ্ছি|পড়তে চাই|স্টাডি ম্যাটেরিয়াল|কোর্স বানাও|পড়াও|শেখাও",
        ),
    ),
    "study_open": dict(
        description="Find one of the user's study courses and say how far they are and what to read next.",
        when_to_use="the user wants to continue, open or check progress on a course they already have",
        examples=("continue my Docker course", "open my study course", "how far am I in the Python course"),
        triggers=(r"\b(?:continue|resume|open|show)\b.{0,15}\b(?:my )?(?:study )?(?:course|lessons?)\b", r"\bhow far (?:am i|have i got).{0,25}\bcourse\b"),
    ),
    "study_quiz_me": dict(
        risk="WRITE_LOCAL",
        description="Make a short quiz for a lesson of the user's study course and say where to take it.",
        when_to_use="the user asks to be quizzed or tested on something from a course they are studying",
        examples=("quiz me on my docker course", "test me on the bridge networks lesson", "practice questions for my study course"),
        triggers=(r"\b(?:quiz|test) me on\b.{0,40}\b(?:course|lesson|chapter|module)\b", r"\bpractice questions\b.{0,30}\b(?:course|lesson)\b"),
    ),
    "study_due": dict(
        description="How many study flashcards are due for review today.",
        when_to_use="the user asks what flashcards or reviews are due, or what to revise today",
        examples=("what flashcards are due today", "what should I revise today"),
        triggers=(r"\b(?:flash ?cards?|cards)\b.{0,20}\b(?:due|today|to review)\b", r"\bwhat (?:should|do) i (?:revise|review)\b"),
    ),
    "market_quote": dict(
        description="Live, timestamped price of a listed share or index.",
        when_to_use="the user asks the current price, quote or trading level of a share or index",
        examples=("current share price", "what is the stock trading at", "শেয়ারের দাম কত"),
        triggers=(
            r"\b(share|stock)\s+price\b",
            r"\btrading at\b",
            r"\bprice of\b.{0,30}\b(share|stock)s?\b",
            r"\bhow much is\b.{0,30}\bshares?\b",
            r"\bone share of\b",
            r"\bshares?\b.{0,30}\b(right now|now|today)\b",
            r"\b(nifty|sensex)\b.{0,20}\b(now|today|level|at)\b",
            rf"({_BN_STOCK}).{{0,20}}(দাম|দর)|(দাম|দর).{{0,20}}({_BN_STOCK})",
        ),
    ),
    "mail_search": dict(
        kind=TOOL,
        description="Search the user's connected mailboxes (all readable mailboxes by default, or one via account_id).",
        when_to_use="the user asks about their email: mails from someone, unread mail, a mail about something, or in a specific mailbox (work/personal)",
        examples=("did I get an email from", "show unread mail", "inbox messages about the invoice", "check my work email", "মেইল এসেছে"),
        triggers=(r"\b(e-?mails?|mails?|inbox|unread)\b", r"মেইল|ইমেইল|ই-মেইল"),
    ),
    "mail_read_thread": dict(
        description="Read one mail thread in full.",
        when_to_use="the user wants what a specific mail or thread says",
        examples=("what did that email say", "open the mail from the bank"),
        triggers=(r"\b(what did|what does)\b.{0,30}\b(e-?mail|mail)\b.{0,10}\bsay",),
    ),
    "mail_draft": dict(
        risk="WRITE_EXTERNAL",
        description="Draft a mail or a reply (saved as a draft; sending is reviewed).",
        when_to_use="the user asks to write, draft or reply to a mail",
        examples=("write a reply to", "draft an email to", "উত্তর লিখে দাও"),
        triggers=(r"\b(draft|write|compose)\b.{0,20}\b(reply|e-?mail|mail|response)\b", r"\breply to\b"),
    ),
    "mail_send": dict(
        risk="WRITE_EXTERNAL",
        description="Send a mail (always reviewed).",
        when_to_use="the user asks to send a mail now",
        examples=("send the mail",),
        triggers=(r"\bsend\b.{0,20}\b(e-?mail|mail)\b",),
    ),
    "cal_list": dict(
        description="List calendar events for a day or range.",
        when_to_use="the user asks what is on their calendar, agenda or schedule",
        examples=("my meetings tomorrow", "agenda for today", "what's my schedule", "কাল কী মিটিং"),
        triggers=(
            r"\b(calendar|agenda|schedule|meetings?|events?)\b.{0,25}\b(today|tomorrow|tonight|this week|next week|on \w+day)\b",
            r"\bwhat'?s on my (calendar|schedule|agenda)\b",
            r"\b(am i|are we) (busy|free)\b",
            r"\b(today|tomorrow)'?s?\b.{0,15}\b(meetings?|agenda|schedule)\b",
            r"মিটিং|ক্যালেন্ডার",
        ),
    ),
    "cal_find_free": dict(
        description="Find free time slots in the calendar.",
        when_to_use="the user wants a free slot or availability",
        examples=("when am I free", "find a free hour", "a slot on Friday"),
        triggers=(r"\b(free|available)\b.{0,15}\b(slot|time|hour|hours|window)\b", r"\bfind (me )?(a )?(free|slot)\b", r"\bwhen am i free\b"),
    ),
    "cal_create": dict(
        risk="WRITE_EXTERNAL",
        description="Create a calendar event (reviewed).",
        when_to_use="the user asks to book, schedule or add a meeting or event",
        examples=("book a meeting", "schedule a call with", "add an event"),
        triggers=(r"\b(book|schedule|set up|add)\b.{0,20}\b(meeting|call|event|appointment)\b",),
    ),
    "web_search": dict(
        strength=2.0,
        description="Search the web for fresh facts, news, prices, schedules, comparisons.",
        when_to_use="the answer depends on current or outside information: news, weather, travel options, rates, product comparisons",
        examples=("latest news on", "weather today", "trains between two cities", "best phones under", "ট্রেন কোনগুলো"),
        triggers=(
            r"\b(latest|news|weather|forecast|rain|raining|temperature|today'?s|right now|current)\b",
            r"\b(trains?|buses|bus|flights?)\b.{0,30}\b(from|to|between)\b|\bfrom\b.{0,30}\bto\b.{0,30}\b(trains?|bus|buses|flights?)\b",
            r"\b(best|top \d+|cheapest|compare|vs\.?|versus)\b",
            r"\b(rate|exchange)\b.{0,15}\b(usd|inr|eur|dollar|rupee)\b|\busd to inr\b",
            r"ট্রেন|বাস|আবহাওয়া|খবর|বৃষ্টি|তাপমাত্রা",
        ),
    ),
    "read_page": dict(
        description="Read one web page and focus on what the question needs.",
        when_to_use="the user gives a URL or asks about a page",
        examples=("summarise this link", "what does this page say"),
        triggers=(r"https?://",),
    ),
    "recall_memory": dict(
        description="Recall what the user told Kai before (people, preferences, facts about their life).",
        when_to_use="the user asks what Kai knows or remembers about them, their family, preferences or past statements",
        examples=("what did I tell you about", "do you remember my", "what do you know about me", "মনে আছে"),
        triggers=(r"\b(what did i (tell|say)|do you remember|what do you know about me|remind me what i)\b", r"মনে আছে|আমার সম্পর্কে কী জানো"),
    ),
    # AG-2 / AG-7 (S3): loop-internal tools - offered by the agent loop itself, reachable by plain words only via these triggers
    "tool_output": dict(
        description="Read the full text of an earlier tool result that was shortened to a ref (tc_...).",
        when_to_use="a step's result was cut to a preview with 'read with tool_output ref=tc_...' and the details are needed",
        examples=("show the full tool output ref=tc_0123456789ab", "read cached output tc_0123456789ab"),
        triggers=(r"\btc_[0-9a-f]{12}\b",),
    ),
    "memory_promote": dict(
        description="Save the decisions of this agent run as one lasting memory (never after reading untrusted content).",
        when_to_use="the user asks to keep or remember the decisions this run made, for next time",
        examples=("promote the decisions of this run to memory", "save what we decided in this run as a memory"),
        triggers=(r"\b(promote|save|keep)\b.{0,30}\bdecisions?\b.{0,40}\b(memory|remember)\b",
                  r"\bsave what we decided\b.{0,30}\b(memory|remember)\b"),
    ),
    "search_docs": dict(
        description="Search inside the user's documents and PDFs.",
        when_to_use="the user asks what their documents, PDFs or files say, or to find a document",
        examples=("find the agreement in my documents", "what does my policy pdf say", "চুক্তিটা খুঁজে দাও"),
        triggers=(
            r"\b(my )?(documents?|docs|pdfs?|files?|agreement|policy|contract|receipt)\b.{0,30}\b(say|says|find|search|about|in my)\b",
            r"\b(find|search)\b.{0,30}\b(document|docs|pdf|agreement|contract|policy)\b",
            r"\bin my (documents|docs|files)\b",
            r"চুক্তি|ডকুমেন্ট|নথি",
        ),
    ),
    "doc_list": dict(
        description="List the user's documents.", when_to_use="the user wants to see their documents", examples=("show my documents", "list my files"),
        triggers=(r"\b(show|list|see)\b.{0,10}\b(my )?(stored |saved )?documents\b",),
    ),
    "doc_read_text": dict(description="Read one document's text.", when_to_use="the user asks about one specific document",
                          examples=("read the document called", "open my resume document"),
                          triggers=(r"\b(read|open)\b.{0,20}\b(the )?document\b",)),
    # PCH-03: cards for user-facing tools that only had a description (never a confident pick before)
    "mail_label": dict(risk="WRITE_EXTERNAL", description="Archive, label or mark mails read or unread (asks first).",
                       when_to_use="the user asks to archive, label, mark read/unread or tidy mails",
                       examples=("archive that mail", "mark the bank emails as read", "label it as invoices"),
                       triggers=(r"\b(archive|label|mark)\b.{0,25}\b(e-?mails?|mails?|as (un)?read)\b",)),
    "mail_save_attachment": dict(risk="WRITE_LOCAL", description="Save a mail attachment into the workspace.",
                                 when_to_use="the user wants an attachment from a mail saved or downloaded",
                                 examples=("save the attachment from that mail", "download the invoice attachment"),
                                 triggers=(r"\b(save|download|get)\b.{0,20}\battachments?\b",)),
    "cal_update": dict(risk="WRITE_EXTERNAL", description="Move or change a calendar event (asks first).",
                       when_to_use="the user asks to reschedule, move or change a meeting or event",
                       examples=("move my 3pm meeting to 4", "reschedule the call with Ravi", "change the meeting title"),
                       triggers=(r"\b(reschedule|move|push|postpone|shift|change)\b.{0,25}\b(meeting|call|event|appointment)\b",)),
    "cal_delete": dict(risk="WRITE_EXTERNAL", description="Cancel or delete a calendar event (asks first).",
                       when_to_use="the user asks to cancel or delete a meeting or event",
                       examples=("cancel my meeting tomorrow", "delete the dentist appointment"),
                       triggers=(r"\b(cancel|delete|remove)\b.{0,25}\b(meeting|call|event|appointment)\b",)),
    "todo_done": dict(risk="WRITE_LOCAL", description="Mark a to-do done.", when_to_use="the user says a to-do is done or finished",
                      examples=("mark buy milk as done", "I finished the report to-do"),
                      triggers=(r"\b(mark|tick|check off)\b.{0,30}\b(done|complete|finished)\b", r"\b(to-?do|todo)\b.{0,20}\b(done|finished)\b")),
    "todo_remove": dict(risk="WRITE_LOCAL", description="Remove a to-do.", when_to_use="the user asks to remove or delete a to-do",
                        examples=("remove buy milk from my to-dos",),
                        triggers=(r"\b(remove|delete|drop)\b.{0,25}\b(to-?dos?|todos?|reminders?)\b",)),
    "watch_list": dict(description="List what is being watched and the last values.", when_to_use="the user asks what Kai is watching or tracking",
                       examples=("what are you watching for me", "list my alerts"),
                       triggers=(r"\b(list|show|what)\b.{0,15}\b(watches|alerts|watching)\b",)),
    "watch_delete": dict(risk="WRITE_LOCAL", description="Stop watching something.", when_to_use="the user asks to stop an alert or watch",
                         examples=("stop watching the iphone price", "delete that alert"),
                         triggers=(r"\b(stop|delete|remove|cancel)\b.{0,15}\b(watch|watching|alert|tracking)\b",)),
    "pdf_inspect": dict(description="List the form fields of a stored PDF.", when_to_use="the user asks which fields a PDF form has",
                        examples=("what fields does this pdf form have",),
                        triggers=(r"\b(fields?|form)\b.{0,20}\bpdf\b|\bpdf\b.{0,20}\b(fields?|form)\b",)),
    "pdf_fill": dict(risk="WRITE_LOCAL", description="Fill a stored PDF form into a new copy.", when_to_use="the user asks to fill in a PDF form",
                     examples=("fill this pdf form with my details", "fill the application form"),
                     triggers=(r"\bfill\b.{0,20}\b(pdf|form)\b",)),
    "fin_import_document": dict(risk="WRITE_LOCAL", description="Import a bank statement CSV from Documents.",
                                when_to_use="the user asks to import or load a bank statement",
                                examples=("import my bank statement", "load the HDFC statement csv"),
                                triggers=(r"\b(import|load|add)\b.{0,20}\b(bank )?statement\b",)),
    "fin_categorize": dict(risk="WRITE_LOCAL", description="Set a transaction's spending category (remembered for the merchant).",
                           when_to_use="the user re-categorises a payment or merchant",
                           examples=("Swiggy is food, not shopping", "categorize this transaction as travel"),
                           triggers=(r"\b(categori[sz]e|category)\b.{0,30}\b(transaction|payment|merchant|as)\b",)),
    "get_motivation": dict(description="A motivating quote or reflection.", when_to_use="the user asks for motivation or an inspiring quote",
                           examples=("motivate me", "give me an inspiring quote"),
                           triggers=(r"\bmotivat\w*\b|\binspir\w*\s+quote\b",)),
    "todo_add": dict(
        risk="WRITE_LOCAL",
        description="Add a to-do or reminder.",
        when_to_use="the user asks to be reminded or to add a to-do",
        examples=("remind me to", "add to my to-do", "মনে করিয়ে দিও"),
        triggers=(
            r"\bremind me\b(?! what)",
            r"\b(need|have|got) to remember to\b|\bdon'?t let me forget\b",
            r"\badd\b.{0,20}\b(to-?do|todo|task list)\b",
            r"মনে করিয়ে",
        ),
    ),
    "todo_list": dict(
        description="List open to-dos.",
        when_to_use="the user asks what is on their to-do list",
        examples=("my to-do list", "what do I have to do"),
        triggers=(r"\b(to-?do|todo)\s*list\b", r"\bmy (to-?dos|todos)\b"),
    ),
    "routine_create": dict(
        risk="WRITE_LOCAL",
        strength=4.0,
        description="Create a recurring routine (runs on a schedule).",
        when_to_use="the user wants something done every day/week/morning at a time",
        examples=("every morning send me", "each friday summarise", "প্রতিদিন সকালে পাঠাও"),
        triggers=(
            r"\b(every|each)\s+(day|morning|evening|night|week|weekday|monday|tuesday|wednesday|thursday|friday|saturday|sunday|month|\d+\s*(hours?|minutes?))\b",
            r"\bdaily at\b",
            r"প্রতিদিন|প্রতি সপ্তাহে|রোজ",
        ),
    ),
    "watch_create": dict(
        risk="WRITE_LOCAL",
        description="Watch a page/price/topic and notify on change.",
        when_to_use="the user asks to be told when something changes, drops or appears",
        examples=("tell me when the price drops", "alert me if", "notify me when"),
        triggers=(
            r"\b(tell|notify|alert|ping)\s+me\s+(when|if)\b",
            r"\blet me know (when|if)\b",
            r"\b(goes|is) on sale\b|\bprice drops?\b",
            r"\bwatch\b.{0,20}\b(price|page|for)\b",
        ),
    ),
    "fin_summary": dict(
        description="Spending and income summary from imported statements.",
        when_to_use="the user asks how much they spent or earned, budgets, spending by category",
        examples=("how much did I spend on", "my expenses last month", "খরচ"),
        triggers=(r"\b(spend|spent|spending|expenses?|budget)\b", r"\b(my )?money\b.{0,30}\b(go|went|goes|spent|spend)\b", r"খরচ|ব্যয়"),
    ),
    "browser_run": dict(
        kind=AGENT,
        risk="WRITE_EXTERNAL",
        latency="slow",
        cost="model",
        description="Drive the browser: open a site, click, type, fill forms, check something on a website.",
        when_to_use="the user asks to open a website and do something there, or check something only a website shows",
        examples=("open the shopping site and find", "go to the railway site and check", "book on the website"),
        triggers=(
            r"\b(open|go to|visit|log ?in to)\b.{0,40}\b(and|to)\b.{0,40}\b(find|check|search|book|buy|order|look)\b",
            r"\bon (the )?(website|site|web)\b",
            r"\bopen\s+[a-z0-9.-]+\.(com|in|org|net)\b",
        ),
    ),
    "desktop_run": dict(
        kind=AGENT,
        risk="WRITE_LOCAL",
        latency="slow",
        cost="model",
        description="Operate Windows apps on this PC (click, type, focus windows).",
        when_to_use="the user asks to open or use a desktop application",
        examples=("open notepad and type", "in excel click", "switch to the calculator"),
        triggers=(r"\b(open|launch|start|use)\s+(notepad|excel|word|paint|calculator|explorer|outlook|powerpoint|settings)\b",),
    ),
    # PCH-01: the user's real PC. Picking either card pins the whole host_* family (brain.AGENT_TOOLS); the model writes the commands.
    "host_query": dict(
        kind=TOOL,
        risk="READ",
        latency="fast",
        description="Look at this PC directly (read-only PowerShell): hardware, RAM, GPU, CPU, disks and free space, OS, "
                    "processes, installed apps, network, files and folder sizes.",
        when_to_use="the user asks about their own computer: its specs, RAM, GPU, CPU, disk space, battery, OS, what is running or installed, IP or network, what is in a folder",
        examples=("find my system RAM, hardware and GPU", "how much disk space do I have left", "what GPU does my laptop have",
                  "which apps are using the most memory", "what is my IP address", "how big is my downloads folder",
                  "আমার কম্পিউটারের র‍্যাম কত"),
        triggers=(
            (r"\b(?:my|our|this)\s+(?:pc|computer|laptop|machine|system|desktop|device|notebook)\b", 2.0),   # weak alone: "a blog about my laptop"
            r"\b(?:my|this)\b.{0,25}\b(?:ram|gpu|vram|graphics card|cpu|processor|cores|disk space|hard ?drive|ssd|battery|hardware|specs|specifications|ip address|wi-?fi|drivers?|uptime|windows version)\b",
            r"\b(?:ram|gpu|graphics card|cpu|processor|disk space|storage|hardware|specs)\b.{0,30}\b(?:do i have|i have|installed|left|free|available|used)\b",
            r"\b(?:what|which)\s+(?:apps|programs|processes|software)\b.{0,30}\b(?:running|installed|using)\b",
            r"আমার (?:কম্পিউটার|ল্যাপটপ|পিসি)|র‍্যাম|জিপিইউ",
        ),
        negative_phrases=("in my memory", "remember", "my notes"),
    ),
    "host_shell": dict(
        kind=TOOL,
        risk="WRITE_LOCAL",
        latency="fast",
        description="Do things on this PC with PowerShell: create files and folders, clean temp files, empty the recycle bin, "
                    "flush DNS, start or stop apps and services, change settings. Risky commands are shown to the user first.",
        when_to_use="the user asks to do something on their own computer: make, move, rename or delete files or folders, clean up, free space, fix or speed up the PC, run a command",
        examples=("create a folder called projects on my desktop", "clean up my temp files", "empty the recycle bin", "flush dns",
                  "delete old files in my downloads folder", "kill chrome", "run a powershell command", "ডেস্কটপে একটা ফোল্ডার বানাও"),
        triggers=(
            r"\b(?:create|make|add|new)\b.{0,20}\b(?:folder|directory|text file|file)\b.{0,40}\b(?:desktop|documents|downloads|drive|pc|computer|laptop|[a-z]:\\)",
            r"\b(?:clean(?:\s*up)?|clear|delete|empty|remove|free up|wipe)\b.{0,25}\b(?:temp(?:orary)? files?|tmp|%temp%|recycle bin|trash|junk files?|disk space|cache files?)\b",
            r"\bflush\b.{0,10}\bdns\b|\b(?:release|renew)\b.{0,10}\bip\b",
            r"\b(?:kill|restart|stop|end)\b.{0,15}\b(?:process|service|task|chrome|explorer|teams|outlook)\b",
            r"\b(?:delete|remove|move|rename|copy|zip|unzip|compress|extract)\b.{0,30}\b(?:files?|folders?)\b.{0,30}\b(?:my|desktop|documents|downloads|drive|pc|computer)\b",
            r"\b(?:speed up|optimi[sz]e|clean|fix)\b.{0,15}\b(?:my\s+|this\s+)?(?:pc|computer|laptop|machine|system)\b",
            r"\b(?:run|execute)\b.{0,15}\b(?:powershell|cmd|command line|terminal command|shell command)\b",
            r"\b(?:install|uninstall)\b.{0,30}\bon (?:my|this) (?:pc|computer|laptop|machine)\b",
            r"ফোল্ডার বানাও|রিসাইকেল বিন|টেম্প ফাইল",
        ),
    ),
    "delegate": dict(
        kind=AGENT,
        risk="WRITE_LOCAL",
        latency="background",
        cost="external",
        description="Hand coding work to Claude Code in an allowed folder (plan mode first).",
        when_to_use="the user asks to fix, write, refactor, debug or review code in a repository or folder",
        examples=("fix the failing tests in my repo", "refactor this module", "add a feature to my project"),
        triggers=(
            r"\b(fix|refactor|debug|implement|write tests?|add a feature|review the code)\b.{0,50}\b(repo|repository|code|module|tests?|project|codebase|function)\b",
            r"\b(failing|broken)\s+tests?\b",
        ),
    ),
    "code_task": dict(
        kind=AGENT,
        risk="WRITE_LOCAL",
        latency="background",
        cost="external",
        description="Run a coding task in the scratch workspace (branch per task).",
        when_to_use="the user asks to write a script or small program",
        examples=("write a python script that", "make a small program to"),
        triggers=(r"\b(write|make|create)\b.{0,15}\b(script|program|tool)\b",),
    ),
    "image_generate": dict(
        kind=TOOL,
        risk="WRITE_LOCAL",
        cost="external",
        description="Generate an image from a description.",
        when_to_use="the user asks to draw, make or generate a picture or image",
        examples=("make an image of", "draw a picture of", "ছবি বানাও"),
        triggers=(r"\b(make|create|generate|draw)\b.{0,15}\b(image|picture|photo|illustration|logo|drawing)\b", r"ছবি"),
    ),
    "explore_ideas": dict(
        kind=AGENT,
        risk="WRITE_LOCAL",
        latency="slow",
        cost="external",
        description="New ideas from fresh outside signals (papers, repos, launches, news) matched to the user.",
        when_to_use="the user asks for new ideas, what to learn or build next, or what is new worth trying",
        examples=("give me ideas", "what should I learn next", "something new to build", "নতুন আইডিয়া দাও"),
        triggers=(
            r"\b(new )?ideas?\b.{0,30}\b(learn|build|try|start|for me)\b",
            r"\bwhat should i (learn|build)\b",
            r"\bgive me (some )?(new )?ideas\b",
            r"\b(something|anything) new\b.{0,30}\b(build|learn|try)\b",
            r"\bnew\b.{0,30}\b(tools?|repos?|models?|projects?)\b.{0,20}\b(try|learn|use)\b",
            r"আইডিয়া",
        ),
    ),
    "idea_list": dict(
        description="Suggestions from the user's own mail, goals, calendar and budgets (follow-ups, overdue goals).",
        when_to_use="the user asks what they should follow up on or which suggestions are pending",
        examples=("any suggestions for me", "what should I follow up on"),
    ),
    "get_joke": dict(description="Tell a joke.", when_to_use="the user asks for a joke", examples=("tell me a joke",), triggers=(r"\bjoke\b", r"জোক|মজার")),
    "task_status": dict(
        kind=BUILTIN,
        description="Status, result or details of the user's tasks and runs.",
        when_to_use="the user asks how a task or run went, its status or result",
        examples=("how did that task go", "status of my task", "is it done yet"),
        triggers=(
            r"\btask\s*#?\d+\b|#\d+\b",
            r"\b(status|progress|result)\b.{0,20}\b(task|run|job)\b",
            r"\bhow did (that|the|my)\b.{0,20}\b(task|run|job)\b.{0,10}\bgo\b",
            r"\b(list|show|my)\b.{0,10}\btasks\b",
            r"\b(is it running|is anything running|what is running|any jobs running)\b",
            r"\bjob\s*(?:id)?\b.{0,30}\bstatus\b",
            (
                r"\b(did|has|is)\b.{0,50}\bi asked\b.{0,30}\b(finish|finished|done|complete|ready)\b|\b(did|has|is) (the|my|that)\b.{0,40}\b(finish|finished|done|complete|ready)\b",
                4.5,
            ),
        ),
    ),
    "reply": dict(
        kind=BUILTIN,
        strength=1.5,
        description="Answer directly: greetings, thanks, explanations and stable general knowledge.",
        when_to_use="small talk, or a question whose answer does not change over time and needs no tool",
        examples=("hello", "thank you", "explain how", "what is the meaning of", "নমস্কার", "ধন্যবাদ"),
        triggers=(
            (r"^\W*(hi+|hello+|hey+|yo|thanks?|thank you|thx|ok(ay)?|bye|good (morning|afternoon|evening|night))\b[\w\s,!.]{0,20}$", 6.0),
            (r"^\W*(নমস্কার|নমস্তে|হ্যালো|ধন্যবাদ|শুভ (সকাল|রাত্রি|সন্ধ্যা|দুপুর))\W*$", 6.0),
            r"^\W*(hi+|hello+|hey+|thanks?|thank you)\b",
            r"^\W*(what is|what are|explain|define|why (is|are|does|do)|how does|how do|who was|meaning of)\b",
            r"(কী|কি|কেন)\s*\??\s*$",
        ),
    ),
}

# Capabilities that are not registry tools: who is behind them is wired by the host (chat engine / services).
NON_TOOL = frozenset({"browser_run", "desktop_run", "task_status", "reply", "code_task", "skill_author", "team_run", "agent_author"})   # PCH-02: code_task = the chat task path (proposal)
ALWAYS_ON = ("web_search", "read_page", "recall_memory")  # offered with every selection (OB-3)
# PCH-02: registry tools with no card ON PURPOSE - the parts of a family a card or agent drives (the browser agent's steps, the
# desktop/host hands pinned by their card, a delegate job's follow-ups). A new user-facing tool must get a card instead
# (tests/test_catalog_coverage.py).
LOOP_ONLY_PREFIXES = ("browser_", "desktop_", "host_fs_", "computer_", "delegate_")
LOOP_ONLY = frozenset({"request_user", "look_at_page", "stock_review_status", "screen_card", "doc_to_workspace", "workspace_to_doc"})


def _front(text: str) -> tuple[dict, str]:
    m = re.match(r"---\r?\n(.*?)\r?\n---\r?\n?(.*)", text, re.S)
    if not m:
        return {}, text
    meta = {}
    for ln in m.group(1).splitlines():
        if ":" in ln:
            k, v = ln.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta, m.group(2)


def skill_card_from_text(name: str, text: str, status: str = "active") -> Capability:
    """One SKILL.md as a capability card (shared by the disk scan and by PSK candidates under test)."""
    fm, body = _front(text)
    neg_val = fm.get("negative_phrases", ())
    if isinstance(neg_val, str):
        neg_phrases = tuple(x.strip() for x in neg_val.split(",") if x.strip())
    elif isinstance(neg_val, (list, tuple)):
        neg_phrases = tuple(str(x).strip() for x in neg_val if str(x).strip())
    else:
        neg_phrases = ()
    return Capability(
        name=f"skill:{name}",
        kind=SKILL,
        description=fm.get("description", ""),
        when_to_use=fm.get("when_to_use", ""),
        examples=tuple(x.strip() for x in fm.get("examples", "").split("|") if x.strip()),
        negative_phrases=neg_phrases,
        # PCH-03: `triggers: re1 | re2` (space-pipe-space between patterns) lets an approved skill be a confident pick
        triggers=tuple(x.strip() for x in fm.get("triggers", "").split(" | ") if x.strip()),
        tools=tuple(x.strip() for x in fm.get("tools", "").split(",") if x.strip()),
        body=body.strip()[:2000],
        healthy=status == "active",
        reason="" if status == "active" else f"skill is {status}",
    )


def skill_cards(skills_dir: Path | str | None) -> list[Capability]:
    """Every active skill as a capability. Frontmatter: description, when_to_use, examples (a | b | c), triggers (re | re), tools (a, b)."""
    out = []
    root = Path(skills_dir) if skills_dir else None
    if root is None or not root.exists():
        return out
    for p in sorted(root.glob("*/SKILL.md")):
        name = p.parent.name
        try:
            text = p.read_text(encoding="utf-8")
            status = "active"
            meta = p.parent / "meta.json"
            if meta.exists():
                import json  # noqa: PLC0415 - only needed when skills exist

                status = json.loads(meta.read_text(encoding="utf-8")).get("status", "active")
        except (OSError, ValueError):
            continue
        out.append(skill_card_from_text(name, text, status))
    return out


class Catalog:
    def __init__(self, caps: Iterable[Capability]):
        self._caps = {c.name: c for c in caps}

    # ---- building
    @classmethod
    def build(cls, registry=None, *, skills_dir=None, agents: dict | None = None, curated_only: bool = False) -> Catalog:
        """`registry=None` (or `curated_only`) = the curated cards, all healthy (the offline eval). Otherwise a card is healthy only
        when its tool is registered or, for `NON_TOOL` capabilities, `agents[name]` is truthy."""
        agents = agents or {}
        caps: list[Capability] = []
        tools = {} if registry is None else {t.name: t for t in registry.list()}
        degraded = {} if registry is None else dict(registry.degraded())
        for name, card in CARDS.items():
            c = Capability(name=name, **card)
            if registry is not None and not curated_only:
                if name in NON_TOOL:
                    c.healthy = bool(agents.get(name))
                    c.reason = "" if c.healthy else "not wired in this install"
                elif name in tools:
                    c.risk = tools[name].risk.name
                else:
                    c.healthy = False
                    c.reason = degraded.get(name) or "tool not registered (not connected or not installed)"
            caps.append(c)
        for name, t in tools.items():
            if name in CARDS or "internal" in (t.tags or ()):   # PRF-51: an internal tool is code's, never the brain's
                continue
            kind = MCP if name.startswith("mcp_") or "mcp" in (t.tags or ()) else TOOL
            caps.append(Capability(name=name, kind=kind, description=" ".join(str(t.description or "").split())[:240], risk=t.risk.name))
        for name, why in degraded.items():
            if name not in CARDS and name not in tools:
                caps.append(Capability(name=name, description="", healthy=False, reason=why))
        caps.extend(skill_cards(skills_dir))
        return cls(caps)

    def with_candidate(self, cap: Capability, healthy: bool | None = None) -> Catalog:
        """PSK-03: a copy of this catalog with `cap` added (or replacing the card of the same name), for testing a skill that is not live
        yet. `healthy=True` makes a draft pickable inside the copy only; the real catalog is never touched."""
        import copy  # noqa: PLC0415 - rarely used
        cand = copy.copy(cap)
        if healthy is not None:
            cand.healthy = healthy
            cand.reason = "" if healthy else cand.reason
        caps = {n: copy.copy(c) for n, c in self._caps.items()}
        caps[cand.name] = cand
        return Catalog(caps.values())

    # ---- reading
    def get(self, name: str) -> Capability | None:
        return self._caps.get(name)

    def all(self, healthy_only: bool = False) -> list[Capability]:
        return [c for c in self._caps.values() if c.healthy or not healthy_only]

    def names(self) -> list[str]:
        return list(self._caps)

    def __len__(self) -> int:
        return len(self._caps)

    def apply_learning(self, priors: dict[str, float] | None = None, lessons: dict[str, list[str]] | None = None) -> None:
        for name, p in (priors or {}).items():
            if name in self._caps:
                self._caps[name].prior = float(p)
        for name, ls in (lessons or {}).items():
            if name in self._caps:
                self._caps[name].lessons = list(ls)[-5:]
