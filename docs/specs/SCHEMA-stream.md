# SCHEMA — Streaming Protocol (A-CH5)

Specification and JSON Schemas for the Kai streaming chat protocol.

## Protocol Overview

- **Transport:** HTTP POST to `/api/chat/sessions/{sid}/messages`
- **Content-Type (Request):** `application/json`
  - Body: `{"text": string, "client_id": string | null}`
- **Content-Type (Response):** `application/x-ndjson; charset=utf-8`
  - Each chunk is a single JSON line terminated by `\n`.
  - Disconnect / Stop: Client aborting the connection triggers generator closure on the server; partial text accumulated up to that point is saved with `\n\n(stopped)`.
- **SSE Transport (Events/Notifications):** `text/event-stream` on `/api/events`

---

## Event Sequence Contract

1. **User echo (`user`):** The first event emitted on a new turn is the persisted `user` message with database row ID and timestamp.
2. **Ephemeral progress (`status`):** Emitted during long steps (searching web, deliberating, tool calls).
3. **Text chunks (`delta`):** Incremental text tokens streamed as generated.
4. **Tool calls (`tool_start`, `tool_result`):** Ephemeral execution events when sub-tools or cognitive agents invoke registered tools.
5. **Human-in-the-loop (`needs_you`, `review`):** Emitted when gated actions or handoffs occur.
6. **Completion (`final`):** The concluding event of every turn containing the full, persisted assistant message record in the database.

---

## JSON Schemas

### 1. ChatMessage Model

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://kai.local/schemas/chat-message.json",
  "title": "ChatMessage",
  "type": "object",
  "required": ["id", "session", "role", "kind", "content", "ts"],
  "properties": {
    "id": { "type": "integer", "description": "Auto-increment primary key in chat table" },
    "session": { "type": "string", "description": "Session UUID or name" },
    "role": { "type": "string", "enum": ["user", "assistant", "system"] },
    "kind": {
      "type": "string",
      "enum": ["text", "proposal", "task", "search", "tasklist", "ask_location", "notice"]
    },
    "content": { "type": "string", "description": "Text payload or markdown" },
    "task_id": { "type": ["integer", "null"], "description": "Associated task ID if task-bound" },
    "ts": { "type": "string", "description": "ISO 8601 UTC timestamp" },
    "client_id": { "type": ["string", "null"], "description": "Idempotency key from client" },
    "meta": {
      "type": ["object", "null"],
      "properties": {
        "tier": { "type": "string" },
        "sources": {
          "type": "array",
          "items": {
            "type": "object",
            "required": ["n", "title", "url"],
            "properties": {
              "n": { "type": "integer" },
              "title": { "type": "string" },
              "url": { "type": "string" },
              "source": { "type": "string" }
            }
          }
        },
        "cards": {
          "type": "array",
          "items": { "type": "object" }
        },
        "browser_run": { "type": "string" },
        "steps": { "type": "array", "items": { "type": "string" } },
        "ext_tokens": { "type": "integer" },
        "local_tokens": { "type": "integer" }
      },
      "additionalProperties": true
    }
  }
}
```

### 2. Stream Events

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://kai.local/schemas/stream-event.json",
  "title": "StreamEvent",
  "type": "object",
  "required": ["type"],
  "discriminator": { "propertyName": "type" },
  "oneOf": [
    {
      "title": "UserEvent",
      "type": "object",
      "required": ["type", "message"],
      "properties": {
        "type": { "const": "user" },
        "message": { "$ref": "https://kai.local/schemas/chat-message.json" }
      }
    },
    {
      "title": "StatusEvent",
      "type": "object",
      "required": ["type", "text"],
      "properties": {
        "type": { "const": "status" },
        "text": { "type": "string" }
      }
    },
    {
      "title": "DeltaEvent",
      "type": "object",
      "required": ["type", "text"],
      "properties": {
        "type": { "const": "delta" },
        "text": { "type": "string" }
      }
    },
    {
      "title": "ToolStartEvent",
      "type": "object",
      "required": ["type", "tool", "args"],
      "properties": {
        "type": { "const": "tool_start" },
        "tool": { "type": "string" },
        "args": { "type": "object" }
      }
    },
    {
      "title": "ToolResultEvent",
      "type": "object",
      "required": ["type", "tool", "outcome"],
      "properties": {
        "type": { "const": "tool_result" },
        "tool": { "type": "string" },
        "outcome": { "type": "string", "enum": ["ok", "fail", "uncertain"] },
        "summary": { "type": "string" },
        "data": { "type": "object" }
      }
    },
    {
      "title": "NeedsYouEvent",
      "type": "object",
      "required": ["type", "kind", "reason", "link"],
      "properties": {
        "type": { "const": "needs_you" },
        "kind": { "type": "string", "enum": ["review", "handoff", "auth", "input"] },
        "reason": { "type": "string" },
        "link": { "type": "string" },
        "ref": { "type": "string" }
      }
    },
    {
      "title": "ReviewEvent",
      "type": "object",
      "required": ["type", "review_id", "tool", "risk", "summary"],
      "properties": {
        "type": { "const": "review" },
        "review_id": { "type": "string" },
        "tool": { "type": "string" },
        "risk": { "type": "string" },
        "summary": { "type": "string" }
      }
    },
    {
      "title": "ErrorEvent",
      "type": "object",
      "required": ["type", "error"],
      "properties": {
        "type": { "const": "error" },
        "error": { "type": "string" },
        "code": { "type": "string" },
        "hint": { "type": "string" }
      }
    },
    {
      "title": "FinalEvent",
      "type": "object",
      "required": ["type", "message"],
      "properties": {
        "type": { "const": "final" },
        "message": { "$ref": "https://kai.local/schemas/chat-message.json" }
      }
    }
  ]
}
```

---

## Idempotency and Stop Semantics

- **Idempotency:** When the client supplies `client_id`, the engine checks whether a message with that `(session, client_id)` already exists. If found, it yields the existing `user` event followed immediately by the saved `final` assistant message(s), avoiding duplicate generation.
- **Stop (Abort):** When the client closes the connection (e.g. user clicks Stop in UI), the generator catches `GeneratorExit`. It trims the accumulated text, appends `\n\n(stopped)`, and persists it into the SQLite database.
