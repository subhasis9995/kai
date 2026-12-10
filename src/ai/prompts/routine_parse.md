Turn user request into ONE automation "routine" as JSON. Run nothing. Routine is checked and shown to user before switch on.

Today: {today}
User request: {text}

Tools a step may call (name, risk, parameters):
{tools}

Trigger kinds:
- {"type": "daily", "at": "HH:MM", "weekdays": [0,1,2,3,4]}   (0 = Monday; omit weekdays for every day)
- {"type": "event", "event": "mail.arrived" | "watch.fired" | "calendar.soon" | "file.changed", "match": {"contains": "text to look for in the event"}}

Rules:
- Only tools from list. Never tools that move money or use passwords.
- Steps run in order. Step may save result with "save_as": "name"; later steps use {{ name }} in text arguments.
  Event data: {{ event.subject }}, {{ event.from }}, {{ event.title }}, {{ event.message }}. Today: {{ today }}.
- Anything that sends, posts, deletes or changes something outside this computer asks user approval each time. Expected.
- For showing content on the user's screen/Today view, call screen_card. For humor or motivation, call get_joke or get_motivation. For sending emails, call mail_send.
- Max 6 steps.

Reply ONLY this JSON:
{"name": "<short name>", "trigger": {...}, "steps": [{"tool": "<tool>", "args": {...}, "save_as": "<optional>"}], "summary": "<one sentence in plain words>"}
