"""Fakes for the study track: a scripted model gateway, a canned web, a code runner. No test here touches a real model or site."""
import inspect
import json
from types import SimpleNamespace

from kai.errors import ProviderDown


class FakeGateway:
    """`ask(kind, prompt, tier=, ref=, feature=)` like GatewayLLM. `script[kind]` is a reply text, a list of texts (popped in order, the last one
    repeats), or a callable(prompt, tier) -> text. An Exception instance is raised."""

    def __init__(self, script=None, tokens=(1000, 500)):
        self.script, self.calls, self.tokens = dict(script or {}), [], tokens

    async def ask(self, kind, prompt, *, tier=None, ref="", feature="", cache=False, fallback=None):
        self.calls.append({"kind": kind, "prompt": prompt, "tier": tier, "ref": ref, "feature": feature})
        v = self.script.get(kind)
        if callable(v):
            v = v(prompt, tier)
            if inspect.isawaitable(v):
                v = await v
        elif isinstance(v, list):
            v = v.pop(0) if len(v) > 1 else v[0]
        if isinstance(v, Exception):
            raise v
        if v is None:
            raise ProviderDown(f"no scripted reply for {kind}")
        if not isinstance(v, str):
            v = json.dumps(v)
        return SimpleNamespace(text=v, tier=tier or "local", provider=tier or "local", model="fake", in_tokens=self.tokens[0], out_tokens=self.tokens[1], ms=1)

    def kinds(self):
        return [c["kind"] for c in self.calls]


SCOPE_OK = {"subject": "Docker networking", "mode": "technical", "level": "beginner", "goal": "understand how containers talk", "quick": False, "hours": 0}

CURRICULUM = {
    "title": "Docker Networking from Scratch", "summary": "How containers talk to each other and the world.",
    "objectives": ["Explain bridge networks", "Publish ports", "Debug connectivity"],
    "modules": [
        {"title": "Basics", "summary": "The model", "lessons": [
            {"title": "What is a container network", "goal": "name the parts", "minutes": 8},
            {"title": "Bridge networks", "goal": "use the default bridge", "minutes": 10}]},
        {"title": "In practice", "summary": "Hands on", "lessons": [
            {"title": "Publishing ports", "goal": "expose a service", "minutes": 8}]},
    ],
}


def lesson_json(title="Lesson", with_code=True, cite=None, n_sections=7):
    """A valid technical lesson the writer fake can return. `cite` is a source number used as an inline [n] marker."""
    mark = f" [{cite}]" if cite else ""
    sections = [
        {"id": "why", "title": "Why it matters", "blocks": [{"type": "callout", "tone": "info", "text": f"{title} matters because services must talk.{mark}"}]},
        {"id": "core", "title": "Core idea", "blocks": [{"type": "markdown", "text": "A network joins containers like a switch joins computers."}]},
        {"id": "how", "title": "How it works", "blocks": [
            {"type": "diagram", "mermaid": "flowchart LR\n  subgraph Host\n    A[Container A] --> B[Bridge]\n    B --> C[Container B]\n  end", "alt": "two containers joined by a bridge"},
            {"type": "diagram", "mermaid": "sequenceDiagram\n  A->>B: packet\n  B->>C: forward", "alt": "a packet crossing the bridge"}]},
        {"id": "example", "title": "Example", "blocks": ([{"type": "code", "lang": "python", "filename": "demo.py", "text": "print('hello network')"}] if with_code else [{"type": "markdown", "text": "See the docs."}])},
        {"id": "mistakes", "title": "Common mistakes", "blocks": [{"type": "list", "items": ["Using localhost between containers"]}]},
        {"id": "try", "title": "Try it", "blocks": [{"type": "exercise", "prompt": "List the networks on your machine.", "hint": "docker network ls", "solution": "Run docker network ls."}]},
        {"id": "recap", "title": "Recap", "blocks": [{"type": "keypoints", "items": [{"text": "Networks join containers"}, {"text": "Bridge is the default"}]}]},
    ]
    return {"sections": sections[:n_sections]}


class FakeWeb:
    """search(queries) -> list of {url,title,body}; fetch(url) -> text."""

    def __init__(self, pages=None):
        self.pages = pages or {
            "https://docs.example.com/networking": ("Docker networking overview", "Docker networking connects containers. A bridge network is the default driver and joins containers on one host. Docker networking uses virtual ethernet pairs."),
            "https://blog.example.com/ports": ("Publishing ports in Docker", "Docker networking tip: publish a port with -p 8080:80 so the host can reach a container service. Docker networking needs this for inbound traffic."),
            "https://other.example.com/cooking": ("Best pasta recipes", "Boil water, add salt, cook the pasta for ten minutes."),
        }
        self.searches, self.fetched = [], []

    async def search(self, queries):
        self.searches.append(list(queries))
        return [{"url": u, "title": t, "body": b[:120]} for u, (t, b) in self.pages.items()]

    async def fetch(self, url):
        self.fetched.append(url)
        return self.pages[url][1] if url in self.pages else ""


class FakeRunner:
    """run(lang, code) -> {ok, stdout, stderr}. Fails when the code contains 'boom'."""

    def __init__(self):
        self.runs = []

    async def __call__(self, lang, code):
        self.runs.append((lang, code))
        if "boom" in code:
            return {"ok": False, "stdout": "", "stderr": "NameError: boom"}
        return {"ok": True, "stdout": "hello network\n", "stderr": ""}
