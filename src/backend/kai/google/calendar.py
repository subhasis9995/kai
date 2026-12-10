"""Google Calendar adapter (A-GO3): list, free slots, create/update/delete with ETag guards, time zones and DST,
recurrence rules (series edits choose this / all / following explicitly)."""
import datetime as dt
import logging
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..errors import AuthRequired, Conflict, Validation
from .client import GoogleClient

log = logging.getLogger("kai.google.calendar")
RRULE = re.compile(r"^RRULE:FREQ=(DAILY|WEEKLY|MONTHLY|YEARLY)(;[A-Z]+=[A-Za-z0-9,+\-]+)*$")
SERIES_SCOPES = ("this", "all", "following")


def tzinfo(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, KeyError) as e:
        raise Validation(f"unknown time zone: {name!r}", "Use a name like Asia/Kolkata") from e


def resolve_local(local: str, tz: str) -> tuple[dt.datetime, bool]:
    """Parse 'YYYY-MM-DDTHH:MM[:SS]' as wall-clock time in `tz`. Returns (aware datetime, ambiguous).
    A time skipped by a clock change does not exist and is rejected; a repeated hour is flagged ambiguous."""
    try:
        naive = dt.datetime.fromisoformat(local)
    except ValueError as e:
        raise Validation(f"not a valid date-time: {local!r}", "Use YYYY-MM-DDTHH:MM") from e
    if naive.tzinfo is not None:
        raise Validation("give the time without an offset and set the time zone separately")
    z = tzinfo(tz)
    first, second = naive.replace(tzinfo=z, fold=0), naive.replace(tzinfo=z, fold=1)
    round_trip = first.astimezone(dt.UTC).astimezone(z).replace(tzinfo=None)
    if round_trip != naive:
        raise Validation(f"{local} does not exist in {tz} (clock change)", "Pick a time outside the skipped hour")
    return first, first.utcoffset() != second.utcoffset()


def _event(e: dict) -> dict:
    return {"id": e["id"], "etag": e.get("etag", ""), "summary": e.get("summary", "(no title)"),
            "description": e.get("description", ""), "location": e.get("location", ""),
            "start": e.get("start", {}), "end": e.get("end", {}), "status": e.get("status", ""),
            "attendees": [a.get("email", "") for a in e.get("attendees", []) or []], "recurrence": e.get("recurrence", []) or [],
            "recurring_event_id": e.get("recurringEventId", ""), "link": e.get("htmlLink", "")}


def _when(e: dict, key: str) -> dt.datetime | None:
    v = e.get(key, {})
    s = v.get("dateTime") or v.get("date")
    if not s:
        return None
    d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=dt.UTC)


def diff(before: dict, after: dict) -> str:
    """Human-readable before/after for the review card."""
    lines = [f"{k}: {before.get(k, '') or '-'} -> {after.get(k, '') or '-'}"
             for k in ("summary", "location", "description") if before.get(k, "") != after.get(k, "")]
    for k in ("start", "end"):
        b, a = before.get(k, {}), after.get(k, {})
        bv, av = b.get("dateTime") or b.get("date"), a.get("dateTime") or a.get("date")
        if bv != av:
            lines.append(f"{k}: {bv} -> {av}")
    if before.get("attendees", []) != after.get("attendees", []):
        lines.append(f"attendees: {', '.join(before.get('attendees', [])) or '-'} -> {', '.join(after.get('attendees', [])) or '-'}")
    return "; ".join(lines) or "no visible change"


class CalendarProvider:
    name = "gcal"

    def __init__(self, auth, sleep=None):
        self.auth = auth
        self.c = GoogleClient(auth) if sleep is None else GoogleClient(auth, sleep)
        self.base = auth.ep.calendar

    def _need(self, scope="calendar.read"):
        if not self.auth.has_scope(scope):
            raise AuthRequired("Calendar permission is missing", f"Turn on '{scope}' in Settings > Connectors > Google")

    def account_id(self):
        return self.auth.account_id()

    # ---- read
    async def list_events(self, time_min: str, time_max: str, calendar="primary", limit=50) -> list[dict]:
        self._need("calendar.read")
        r = await self.c.request("GET", f"{self.base}/calendars/{calendar}/events",
                           params={"timeMin": time_min, "timeMax": time_max, "singleEvents": "true", "orderBy": "startTime",
                                   "maxResults": max(1, min(limit, 100))})
        return [_event(e) for e in r.get("items", []) if e.get("status") != "cancelled"]

    async def get_event(self, event_id: str, calendar="primary") -> dict:
        self._need("calendar.read")
        return _event(await self.c.request("GET", f"{self.base}/calendars/{calendar}/events/{event_id}"))

    async def find_free(self, tz: str, day: str, duration_min: int = 30, start_hour=9, end_hour=18, calendar="primary") -> list[dict]:
        """Free slots (whole-hour-aligned starts every 30 min) inside working hours on `day`, avoiding all events."""
        z = tzinfo(tz)
        try:
            d = dt.date.fromisoformat(day)
        except ValueError as e:
            raise Validation("day must be YYYY-MM-DD") from e
        lo = dt.datetime.combine(d, dt.time(start_hour), z)
        hi = dt.datetime.combine(d, dt.time(end_hour), z)
        busy = []
        for e in await self.list_events(lo.isoformat(), hi.isoformat(), calendar, 100):
            s, en = _when(e, "start"), _when(e, "end")
            if s and en:
                busy.append((s, en))
        out, cur, step = [], lo, dt.timedelta(minutes=30)
        need = dt.timedelta(minutes=duration_min)
        while cur + need <= hi and len(out) < 12:
            if not any(cur < en and cur + need > s for s, en in busy):
                out.append({"start": cur.isoformat(), "end": (cur + need).isoformat()})
            cur += step
        return out

    # ---- write
    def _times(self, start: str, end: str, tz: str) -> dict:
        s, amb = resolve_local(start, tz)
        e, _ = resolve_local(end, tz)
        if e <= s:
            raise Validation("the event must end after it starts")
        return {"start": {"dateTime": s.isoformat(), "timeZone": tz}, "end": {"dateTime": e.isoformat(), "timeZone": tz}, "_ambiguous": amb}

    async def create_event(self, summary, start, end, tz, *, attendees=(), description="", location="", recurrence=None,
                     calendar="primary") -> dict:
        self._need("calendar.write")
        if not summary.strip():
            raise Validation("title is required")
        body = {"summary": summary.strip(), "description": description, "location": location}
        t = self._times(start, end, tz)
        amb = t.pop("_ambiguous")
        body.update(t)
        if attendees:
            body["attendees"] = [{"email": a} for a in attendees]
        if recurrence:
            for r in recurrence:
                if not RRULE.match(r):
                    raise Validation(f"unsupported recurrence rule: {r!r}", "Use RRULE:FREQ=WEEKLY;COUNT=5 style rules")
            body["recurrence"] = list(recurrence)
        ev = _event(await self.c.request("POST", f"{self.base}/calendars/{calendar}/events", json=body,
                                   params={"sendUpdates": "none"}))
        ev["ambiguous_time"] = amb
        return ev

    async def preview_update(self, event_id: str, changes: dict, tz: str = "UTC", calendar="primary") -> tuple[dict, dict]:
        before = await self.get_event(event_id, calendar)
        return before, self._apply(before, changes, tz)

    @staticmethod
    def _apply(before: dict, changes: dict, tz: str) -> dict:
        after = dict(before)
        for k in ("summary", "description", "location"):
            if k in changes:
                after[k] = changes[k]
        if "start" in changes or "end" in changes:
            cur_s, cur_e = before["start"].get("dateTime", ""), before["end"].get("dateTime", "")
            s, _ = resolve_local(changes.get("start") or cur_s[:19], tz)
            e, _ = resolve_local(changes.get("end") or cur_e[:19], tz)
            if e <= s:
                raise Validation("the event must end after it starts")
            after["start"] = {"dateTime": s.isoformat(), "timeZone": tz}
            after["end"] = {"dateTime": e.isoformat(), "timeZone": tz}
        if "attendees" in changes:
            after["attendees"] = list(changes["attendees"])
        return after

    async def update_event(self, event_id: str, changes: dict, etag: str, tz="UTC", scope="this", calendar="primary") -> dict:
        self._need("calendar.write")
        if scope not in SERIES_SCOPES:
            raise Validation(f"scope must be one of {SERIES_SCOPES}")
        before = await self.get_event(event_id, calendar)
        if before["etag"] != etag:
            raise Conflict("that event changed since you looked", "Open it again and re-check")
        target = before
        if before["recurring_event_id"] and scope in ("all", "following"):
            if scope == "all":
                target = await self.get_event(before["recurring_event_id"], calendar)
            else:
                return await self._split_following(before, changes, tz, calendar)
        after = self._apply(target, changes, tz)
        body = {k: after[k] for k in ("summary", "description", "location", "start", "end")}
        if "attendees" in changes:
            body["attendees"] = [{"email": a} for a in after["attendees"]]
        return _event(await self.c.request("PATCH", f"{self.base}/calendars/{calendar}/events/{target['id']}", json=body,
                                     headers={"If-Match": target["etag"]}, params={"sendUpdates": "none"}))

    async def _split_following(self, instance: dict, changes: dict, tz: str, calendar: str) -> dict:
        master = await self.get_event(instance["recurring_event_id"], calendar)
        start = _when(instance, "start")
        until = (start - dt.timedelta(seconds=1)).astimezone(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
        rules = [re.sub(r";(UNTIL|COUNT)=[^;]+", "", r) for r in master["recurrence"] if r.startswith("RRULE:")]
        if not rules:
            raise Validation("this event is not part of a repeating series")
        await self.c.request("PATCH", f"{self.base}/calendars/{calendar}/events/{master['id']}",
                       json={"recurrence": [r + f";UNTIL={until}" for r in rules]}, headers={"If-Match": master["etag"]})
        after = self._apply(instance, changes, tz)
        body = {k: after[k] for k in ("summary", "description", "location", "start", "end")}
        body["recurrence"] = rules
        return _event(await self.c.request("POST", f"{self.base}/calendars/{calendar}/events", json=body))

    async def delete_event(self, event_id: str, etag: str, scope="this", calendar="primary"):
        self._need("calendar.write")
        ev = await self.get_event(event_id, calendar)
        if ev["etag"] != etag:
            raise Conflict("that event changed since you looked", "Open it again and re-check")
        target = ev["recurring_event_id"] if (scope == "all" and ev["recurring_event_id"]) else event_id
        await self.c.request("DELETE", f"{self.base}/calendars/{calendar}/events/{target}", raw=True, headers={"If-Match": etag if target == event_id else "*"})
