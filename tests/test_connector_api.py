from types import SimpleNamespace

from pydantic import BaseModel

from kai.activity_api import build_catalogue
from kai.activity_api import test_app as run_app_test
from kai.plugins import Connector, ConnectorAuth, ConnectorRegistry
from kai.tools_registry import Risk, Tool, ToolRegistry


class DummyArgs(BaseModel):
    query: str


def test_connector_registration_and_catalogue():
    reg = ToolRegistry()
    conn_reg = ConnectorRegistry(tool_registry=reg)

    dummy_tool = Tool(
        name="slack_post_message",
        description="Post message to Slack channel",
        params=DummyArgs,
        risk=Risk.WRITE_EXTERNAL,
        handler=lambda query: f"Posted: {query}",
    )

    slack_connector = Connector(
        id="slack",
        name="Slack",
        description="Team messaging and notifications",
        group="Social",
        auth=ConnectorAuth(kind="oauth", configured=True, details={"team": "Engineering"}),
        tools=[dummy_tool],
        health_fn=lambda: {"ok": True, "status": "connected", "detail": "Connected to Engineering workspace"},
        test_fn=lambda: {"ok": True, "detail": "Slack webhook responded 200 OK"},
    )

    conn_reg.register(slack_connector)
    assert conn_reg.has("slack")
    assert reg.has("slack_post_message")

    svc = SimpleNamespace(
        hands=SimpleNamespace(registry=reg),
        connectors=conn_reg,
        browser=None,
        computer=None,
        google=None,
        documents=None,
        finance=None,
        automation=None,
    )

    # 1. Catalogue picks it up
    cat = build_catalogue(svc)
    slack_item = next((item for item in cat if item["id"] == "slack"), None)
    assert slack_item is not None
    assert slack_item["name"] == "Slack"
    assert slack_item["status"] == "connected"
    assert slack_item["group"] == "Social"
    assert len(slack_item["capabilities"]) == 1
    assert slack_item["capabilities"][0]["tool"] == "slack_post_message"

    # 2. Test app delegates to connector.test()
    test_res = run_app_test(svc, "slack")
    assert test_res["ok"] is True
    assert "Slack webhook responded 200 OK" in test_res["detail"]

    # 3. Unregister removes tool and catalogue entry
    conn_reg.unregister("slack")
    assert not conn_reg.has("slack")
    assert not reg.has("slack_post_message")
    cat_after = build_catalogue(svc)
    assert not any(item["id"] == "slack" for item in cat_after)


def test_connector_with_idea_source():
    from kai.automation.ideas import FnIdeaSource

    custom_source = FnIdeaSource("slack_ideas", "mcp", lambda: ["unread_mention"],
                                 lambda data: [{"title": "Reply on Slack", "kind": "mcp", "dedupe": "slack:1"}])
    conn = Connector(
        id="slack",
        name="Slack",
        description="Messaging",
        idea_source=custom_source,
    )
    reg = ConnectorRegistry()
    reg.register(conn)
    sources = reg.idea_sources()
    assert len(sources) == 1
    assert sources[0].name == "slack_ideas"
    item = conn.to_catalogue_item()
    assert item["has_ideas"] is True
