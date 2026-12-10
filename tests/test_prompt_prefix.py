import os

from kai import prompts


def test_agent_chat_step_has_stable_prefix():
    tools = "- read_web [READ] (q:str) Read page\n- mail_send [WRITE] (to:str) Send mail"
    p1 = prompts.get("agent_chat_step", tools=tools, today="2026-10-11", goal="check the weather", history="none")
    p2 = prompts.get("agent_chat_step", tools=tools, today="2026-10-12", goal="send an email to Alice", history="earlier conv")
    prefix = os.path.commonprefix([p1, p2])
    assert tools in prefix, f"Expected rendered tools in common prefix, got prefix:\n{prefix}"
