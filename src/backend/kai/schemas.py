"""API response contracts. The UI's TypeScript types are GENERATED from these models (tools/gen_types.py) and
tests/test_contract.py validates the live endpoints against them, so backend and frontend cannot drift apart.
`extra=allow`: adding a field never breaks the UI; removing/renaming one fails a test."""
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class M(BaseModel):
    model_config = ConfigDict(extra="allow")


class Source(M):
    n: int | None = None
    title: str | None = None
    url: str | None = None
    source: str | None = None
    published: str | None = None
    summary: str | None = None
    image: str | None = None


class Card(M):
    id: int
    uid: str | None = None
    day: str
    kind: str
    category: str
    title: str
    body: str
    sources: list[Source]
    tier: str
    tokens: int
    starred: int
    read: int
    dismissed: int
    created_at: str


class CardCounts(M):
    count: int
    unread: int


class CardsResponse(M):
    cards: list[Card]
    counts: CardCounts | None = None


class DayInfo(M):
    day: str
    count: int
    unread: int
    starred: int


class FeedbackRecord(M):
    id: int
    ts: str
    target: str
    ref: str
    signal: str
    note: str = ""
    run_id: str | None = None
    tier: str | None = None
    tools: list[str] = []


class DaysResponse(M):
    days: list[DayInfo]


class WorkStep(M):
    step: str
    at: str


class WorkItem(M):
    """One row of the work board (kai.work): anything long-running, from any source."""
    source: str
    kind: str
    id: str | int
    key: str
    title: str
    status: Literal["queued", "running", "waiting", "done", "failed", "cancelled"]
    step: str = ""
    progress: float | None = None
    started: str | None = None
    updated: str | None = None
    finished: str | None = None
    session: str | None = None
    link: str = "/activity"
    cancel: bool = False
    steps: list[WorkStep] = []
    plan: list[str] | None = None            # a planned job's sub-steps (chat sub-questions): the card shows a checklist
    plan_status: dict[str, str] | None = None  # step label -> todo | running | done | empty | failed | skipped


class Job(M):
    name: str
    at: str
    enabled: bool
    last_run_day: str | None = None
    last_status: str | None = None
    last_error: str | None = None
    last_run_at: str | None = None
    attempts: int
    running: bool


class JobsResponse(M):
    jobs: list[Job]


class Meter(M):
    daily_used: int
    daily_cap: int
    daily_pct: int
    monthly_used: int
    monthly_cap: int
    monthly_pct: int
    level: Literal["ok", "warn", "stop"]
    local_today: int
    cost_today: float
    cost_month: float


class UsageWindow(M):
    external_tokens: int
    local_tokens: int
    cost_usd: float
    calls: int


class UsageSummary(M):
    today: UsageWindow
    month: UsageWindow


class UsageDay(M):
    day: str
    external_tokens: int
    local_tokens: int
    cost_usd: float
    calls: int


class UsageFeature(M):
    feature: str
    provider: str
    external: bool
    tokens: int
    calls: int


class UsageResponse(M):
    summary: UsageSummary
    budget: Meter
    by_day: list[UsageDay]
    by_feature: list[UsageFeature]


class AuditEvent(M):
    id: int
    ts: str
    actor: str
    action: str
    target: str
    outcome: str
    error_code: str | None = None
    latency_ms: int | None = None
    cid: str | None = None
    meta: dict[str, Any]


class AuditResponse(M):
    events: list[AuditEvent]


class Memory(M):
    id: int
    text: str
    kind: str
    pinned: int
    deleted: int
    confidence: float
    created_at: str
    updated_at: str
    use_count: int


class MemoryList(M):
    memories: list[Memory]
    share_claude: bool


class StyleInfo(M):
    text: str
    locked: bool
    updated: str | None = None


class Profile(M):
    name: str
    city: str
    state: str
    country: str
    timezone: str
    languages: list[str]
    brief_language: str
    interests: list[str]
    topics: list[str]
    brief_time: str
    tone: str


class ProfileOptions(M):
    languages: dict[str, str]
    tones: list[str]
    timezones: list[str]


class ChatSession(M):
    id: str
    title: str
    task_id: int | None = None
    created_at: str
    updated_at: str
    archived: int
    running: bool | None = None   # a reply or run is in progress (list view only)
    unread: bool | None = None    # a reply finished while the chat was closed


class ChatSessions(M):
    sessions: list[ChatSession]


class MessageMeta(M):
    tier: str | None = None
    sources: list[Source] | None = None
    steps: list[str] | None = None
    notes: list[str] | None = None
    ext_tokens: int | None = None
    local_tokens: int | None = None


class ChatMessage(M):
    id: int
    session: str
    role: str
    kind: str
    content: str
    task_id: int | None = None
    ts: str
    client_id: str | None = None
    meta: MessageMeta | None = None


class TaskSnapshot(M):
    id: int
    status: str
    message: str
    cloud_tokens: int
    done_steps: int
    total_steps: int
    result: str | None = None
    approval: dict[str, Any] | None = None


class ChatMessages(M):
    session: ChatSession
    messages: list[ChatMessage]
    tasks: dict[str, TaskSnapshot]


class Task(M):
    id: int
    channel: str
    sender: str
    message: str
    status: str
    plan: str | None = None
    result: str | None = None
    cloud_tokens: int
    created_at: str
    done_at: str | None = None
    workspace: str | None = None


class TraceStep(M):
    task_id: int
    seq: int
    agent: str | None = None
    thought: str | None = None
    action: str | None = None
    observation: str | None = None
    ts: str


class Breaker(M):
    state: str
    fails: int


class ResourceInfo(M):
    threads: list[str]
    thread_count: int
    rss_mb: int | None = None
    models: dict[str, Any]


class Health(M):
    status: Literal["ok", "degraded"]
    breakers: dict[str, Breaker]
    budget: str
    recent_errors: list[dict[str, Any]]
    resources: ResourceInfo | None = None


class SearchResults(M):
    cards: list[dict[str, Any]]
    memories: list[dict[str, Any]]
    chats: list[dict[str, Any]]
    tasks: list[dict[str, Any]]
    total: int


class VoiceStatus(M):
    model: str
    installed: bool
    downloading: bool
    loaded: bool
    error: str | None = None
    approx_mb: int | None = None
    languages: list[str]


class AutostartStatus(M):
    enabled: bool
    command: str | None = None
    current: bool


class Notification(M):
    id: int | None = None
    title: str
    body: str
    kind: str


class ApiError(M):
    code: str
    message: str
    hint: str = ""
    cid: str = "-"


class ErrorEnvelope(M):
    error: ApiError


# Server-sent events (/api/events): event name -> payload model
EVENTS: dict[str, Any] = {"jobs": list[Job], "meter": Meter, "models": dict[str, Any], "tasks": list[dict[str, Any]],
                          "notification": Notification, "work": list[WorkItem]}

# Everything exported to TypeScript
EXPORT = [WorkStep, WorkItem, Source, Card, CardsResponse, DaysResponse, DayInfo, Job, JobsResponse, Meter, UsageResponse, AuditResponse,
          Memory, MemoryList, StyleInfo, Profile, ProfileOptions, ChatSession, ChatSessions, ChatMessage, MessageMeta,
          ChatMessages, TaskSnapshot, Task, TraceStep, Health, SearchResults, VoiceStatus, AutostartStatus, Notification,
          ErrorEnvelope, FeedbackRecord]
