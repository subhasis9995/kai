"""Course export (PST-70 / ST-5.6): one Markdown file or one self-contained, escaped HTML page (no scripts) of the whole course.

Citations stay as `[n]` and the source list is numbered the same way, so every marker in the text can be checked against a page that was read."""
import html
import re

_SAFE_HREF = re.compile(r"^https?://[^\s\"'<>]+$", re.I)


def _cell(t) -> str:
    return str(t).replace("|", "\\|").replace("\n", " ")


def block_md(b: dict) -> str:
    t = b["type"]
    if t == "markdown":
        return b["text"]
    if t == "callout":
        label = {"info": "Note", "tip": "Tip", "warn": "Careful", "error": "Warning"}.get(b.get("tone"), "Note")
        return "\n".join(f"> {ln}" if i else f"> **{label}:** {ln}" for i, ln in enumerate(b["text"].split("\n")))
    if t == "keypoints":
        return "\n".join(f"- {i['text']}" for i in b["items"])
    if t == "steps":
        return "\n".join(f"{n}. **{i['title']}**" + (f" {i['detail']}" if i.get("detail") else "") for n, i in enumerate(b["items"], 1))
    if t == "code":
        out = f"```{b.get('lang', '')}\n{b['text']}\n```"
        return out + (f"\n\nOutput:\n\n```\n{b['output']}\n```" if b.get("output") else "")
    if t == "diagram":
        return (f"*{b['alt']}*\n\n" if b.get("alt") else "") + f"```mermaid\n{b['mermaid']}\n```"
    if t == "table":
        head = "| " + " | ".join(_cell(c) for c in b["columns"]) + " |"
        return "\n".join([head, "|" + "---|" * len(b["columns"]), *("| " + " | ".join(_cell(c) for c in r) + " |" for r in b["rows"])])
    if t == "timeline":
        return "\n".join(f"- **{i['date']}**: {i['title']}" + (f". {i['detail']}" if i.get("detail") else "") for i in b["items"])
    if t == "list":
        return "\n".join(f"- {i['title']}" + (f": {i['subtitle']}" if i.get("subtitle") else "") for i in b["items"])
    if t == "checklist":
        return "\n".join(f"- [{'x' if i.get('done') else ' '}] {i['text']}" for i in b["items"])
    if t == "quote":
        return f"> {b['text']}" + (f"\n> — {b['who']}" if b.get("who") else "")
    if t == "math":
        return f"$$ {b['tex']} $$"
    if t == "image":
        return f"*[Image: {b.get('alt', 'illustration')}]*" + (f" {b['caption']}" if b.get("caption") else "")
    if t == "exercise":
        return f"**Try it:** {b['prompt']}" + (f"\n\n*Hint:* {b['hint']}" if b.get("hint") else "") + (f"\n\n*Solution:* {b['solution']}" if b.get("solution") else "")
    return ""


def _care(course: dict) -> str:
    from .scope import CARE_TEXT  # noqa: PLC0415 - tiny, avoids loading the scope rules unless a course is exported
    return CARE_TEXT.get((course.get("flags") or {}).get("care", ""), "")


def to_markdown(course: dict, modules: list[dict], lessons: list[dict], sources: list[dict]) -> str:
    title = (course.get("outline") or {}).get("title") or course["subject"]
    out = [f"# {title}", "", course.get("summary", "")]
    if _care(course):
        out += ["", f"> **Please note:** {_care(course)}"]
    if course.get("objectives"):
        out += ["", "## What you will learn", "", *(f"- {o}" for o in course["objectives"])]
    for mi, m in enumerate(modules, 1):
        out += ["", f"## Module {mi}: {m['title']}"]
        if m.get("summary"):
            out += ["", f"*{m['summary']}*"]
        for li, les in enumerate((x for x in lessons if x["module"] == m["id"]), 1):
            out += ["", f"### {mi}.{li} {les['title']}"]
            if les["status"] != "ready":
                out += ["", "*This lesson has not been written yet.*"]
                continue
            for s in les["sections"]:
                out += ["", f"#### {s['title']}"]
                for b in s["blocks"]:
                    body = block_md(b)
                    if body:
                        out += ["", body]
    if sources:
        out += ["", "## Sources", "", *(f"{n}. {s['title'] or s['url']} — {s['url']}" for n, s in enumerate(sources, 1))]
    return "\n".join(out).strip() + "\n"


_CSS = ("body{font:16px/1.6 system-ui,sans-serif;max-width:46rem;margin:2rem auto;padding:0 1rem;color:#1b1b1b}h1,h2,h3,h4{line-height:1.25}"
        "pre{background:#f4f4f5;padding:.75rem;overflow:auto;border-radius:6px;white-space:pre-wrap}code{font-family:ui-monospace,monospace}"
        "blockquote{border-left:4px solid #6b7cff;margin:1rem 0;padding:.25rem 1rem;background:#f6f7ff}table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:.3rem .6rem}"
        "details{margin:.5rem 0}.out{background:#eef7ee}@media print{body{margin:0}h2{page-break-before:always}}")


def _e(t) -> str:
    return html.escape(str(t), quote=True)


def _inline(text: str) -> str:
    """Escaped text with **bold**, `code` and paragraphs; nothing else is interpreted."""
    t = _e(text)
    t = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*([^*\n]+)\*\*", r"<strong>\1</strong>", t)
    return "".join(f"<p>{p.replace(chr(10), '<br>')}</p>" for p in t.split("\n\n") if p.strip())


def block_html(b: dict) -> str:
    t = b["type"]
    if t == "markdown":
        return _inline(b["text"])
    if t == "callout":
        return f"<blockquote>{_inline(b['text'])}</blockquote>"
    if t == "keypoints":
        return "<ul>" + "".join(f"<li>{_e(i['text'])}</li>" for i in b["items"]) + "</ul>"
    if t == "steps":
        return "<ol>" + "".join(f"<li><strong>{_e(i['title'])}</strong> {_e(i.get('detail', ''))}</li>" for i in b["items"]) + "</ol>"
    if t == "code":
        return f"<pre><code>{_e(b['text'])}</code></pre>" + (f"<pre class=\"out\">{_e(b['output'])}</pre>" if b.get("output") else "")
    if t == "diagram":
        return f"<p><em>{_e(b.get('alt', 'Diagram'))}</em></p><pre>{_e(b['mermaid'])}</pre>"
    if t == "table":
        return ("<table><tr>" + "".join(f"<th>{_e(c)}</th>" for c in b["columns"]) + "</tr>"
                + "".join("<tr>" + "".join(f"<td>{_e(c)}</td>" for c in r) + "</tr>" for r in b["rows"]) + "</table>")
    if t == "timeline":
        return "<ul>" + "".join(f"<li><strong>{_e(i['date'])}</strong>: {_e(i['title'])} {_e(i.get('detail', ''))}</li>" for i in b["items"]) + "</ul>"
    if t == "list":
        return "<ul>" + "".join(f"<li>{_e(i['title'])}{(': ' + _e(i['subtitle'])) if i.get('subtitle') else ''}</li>" for i in b["items"]) + "</ul>"
    if t == "checklist":
        return "<ul>" + "".join(f"<li>{'&#9745;' if i.get('done') else '&#9744;'} {_e(i['text'])}</li>" for i in b["items"]) + "</ul>"
    if t == "quote":
        return f"<blockquote>{_e(b['text'])}{(' — ' + _e(b['who'])) if b.get('who') else ''}</blockquote>"
    if t == "math":
        return f"<pre>{_e(b['tex'])}</pre>"
    if t == "image":
        return f"<p><em>[Image: {_e(b.get('alt', 'illustration'))}]</em> {_e(b.get('caption', ''))}</p>"
    if t == "exercise":
        return (f"<p><strong>Try it:</strong> {_e(b['prompt'])}</p>" + (f"<details><summary>Hint</summary>{_e(b['hint'])}</details>" if b.get("hint") else "")
                + (f"<details><summary>Solution</summary>{_e(b['solution'])}</details>" if b.get("solution") else ""))
    return ""


def to_html(course: dict, modules: list[dict], lessons: list[dict], sources: list[dict]) -> str:
    title = (course.get("outline") or {}).get("title") or course["subject"]
    out = [f"<!doctype html><html lang=\"{_e(course.get('lang', 'en'))}\"><head><meta charset=\"utf-8\"><title>{_e(title)}</title>"
           f"<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><style>{_CSS}</style></head><body>", f"<h1>{_e(title)}</h1>", _inline(course.get("summary", "")),
           f"<blockquote><strong>Please note:</strong> {_e(_care(course))}</blockquote>" if _care(course) else ""]
    if course.get("objectives"):
        out.append("<h2>What you will learn</h2><ul>" + "".join(f"<li>{_e(o)}</li>" for o in course["objectives"]) + "</ul>")
    for mi, m in enumerate(modules, 1):
        out.append(f"<h2>Module {mi}: {_e(m['title'])}</h2>")
        for li, les in enumerate((x for x in lessons if x["module"] == m["id"]), 1):
            out.append(f"<h3>{mi}.{li} {_e(les['title'])}</h3>")
            if les["status"] != "ready":
                out.append("<p><em>This lesson has not been written yet.</em></p>")
                continue
            out.extend(f"<h4>{_e(s['title'])}</h4>" + "".join(block_html(b) for b in s["blocks"]) for s in les["sections"])
    if sources:
        items = "".join(f"<li>{_e(s['title'] or s['url'])} — " + (f"<a href=\"{_e(s['url'])}\" rel=\"noopener noreferrer\">{_e(s['url'])}</a>" if _SAFE_HREF.match(s["url"]) else _e(s["url"])) + "</li>" for s in sources)
        out.append(f"<h2>Sources</h2><ol>{items}</ol>")
    out.append("</body></html>")
    return "".join(out)
