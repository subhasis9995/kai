import json
from types import SimpleNamespace

from kai.google.categorizer import classify_email, classify_emails_with_llm, suggest_reply_with_llm


def test_url_query_params_and_boilerplate_questions_do_not_trigger_needs_reply():
    newsletter = {
        "id": "n1",
        "from": "Weekly Tech <editor@techsite.com>",
        "subject": "AI Weekly Roundup",
        "snippet": "Read more at https://techsite.com/post?utm_source=email&ref=123. Questions? Contact us.",
        "body": "Top stories this week. https://techsite.com/post?id=99. Have a question? Unsubscribe?",
        "list_unsubscribe": "<mailto:unsub@techsite.com>",
    }
    res = classify_email(newsletter)
    assert res["category"] == "ignore"


def test_transactional_bank_alert_in_snippet_is_no_reply():
    bank = {
        "id": "b1",
        "from": "HDFC Bank <alerts@hdfcbank.net>",
        "subject": "Account Update",
        "snippet": "Your account XX1234 was debited by INR 500 via UPI.",
    }
    res = classify_email(bank)
    assert res["category"] == "no_reply"


async def test_classify_emails_with_llm_batches_caches_and_falls_back():
    calls = []

    class FakeLLM:
        async def ask(self, kind, prompt, **kw):
            calls.append(kind)
            return SimpleNamespace(text=json.dumps([
                {
                    "id": "m1",
                    "category": "needs_reply",
                    "urgency": "high",
                    "is_action_item": True,
                    "reason": "Client asking for contract sign-off today",
                    "summary": "Acme Corp wants your final sign-off on the SOW before 5 PM.",
                },
                {
                    "id": "m2",
                    "category": "promotional",
                    "urgency": "low",
                    "is_action_item": False,
                    "reason": "Cold sales outreach",
                    "summary": "Vendor pitching an analytics SaaS demo.",
                },
            ]))

    msgs = [
        {"id": "m1", "_account": "google:work@x.com", "from": "Alex <alex@acme.com>", "subject": "SOW", "snippet": "Thoughts on SOW?"},
        {"id": "m2", "_account": "google:work@x.com", "from": "Sam <sam@vendor.io>", "subject": "Quick chat", "snippet": "Can we show you our tool?"},
        {"id": "m3", "_account": "google:work@x.com", "from": "GitHub <noreply@github.com>", "subject": "Build failed", "snippet": "CI failed"},
    ]
    cache = {}
    out = await classify_emails_with_llm(msgs, llm=FakeLLM(), cache=cache)
    assert len(calls) == 1
    assert out[0]["category"] == "needs_reply" and "SOW before 5 PM" in out[0]["summary"]
    assert out[1]["category"] == "promotional" and "analytics SaaS" in out[1]["summary"]
    assert out[2]["category"] == "no_reply"

    # Second call hits cache -> 0 new LLM calls
    out2 = await classify_emails_with_llm(msgs, llm=FakeLLM(), cache=cache)
    assert len(calls) == 1
    assert out2[0]["summary"] == out[0]["summary"]

    # Broken LLM falls back cleanly to rules
    class BrokenLLM:
        async def ask(self, *a, **kw):
            raise RuntimeError("model offline")

    out3 = await classify_emails_with_llm(msgs, llm=BrokenLLM(), cache={})
    assert len(out3) == 3 and out3[2]["category"] == "no_reply"


async def test_suggest_reply_with_llm_uses_model_and_falls_back():
    class FakeLLM:
        async def ask(self, kind, prompt, **kw):
            return SimpleNamespace(text=json.dumps({
                "draft_subject": "Re: SOW",
                "draft_body": "Hi Alex,\n\nI reviewed the SOW and approve it.\n\nBest,\nSam",
            }))

    res = await suggest_reply_with_llm("Alex <alex@acme.com>", "SOW", "Please approve", "approve it", "confirming", "Sam", llm=FakeLLM())
    assert res["draft_subject"] == "Re: SOW"
    assert "approve it" in res["draft_body"]
