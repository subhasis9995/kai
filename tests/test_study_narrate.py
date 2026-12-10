"""Read-aloud instructor: sections become spoken paragraphs; diagrams, pictures, tables and code are explained, not read out as symbols."""

from kai.study.narrate import explain_mermaid, narrate_section

FLOW = """flowchart LR
  C[Client] -->|HTTP request| LB[Load balancer]
  LB --> A[App server 1]
  LB --> B[App server 2]
  A --> DB[(Database)]
"""
SEQ = """sequenceDiagram
  participant U as User
  participant S as Server
  U->>S: Login with password
  S-->>U: Session token
"""


def test_text_is_read_without_markdown_links_or_citations():
    out = narrate_section("Containers", [{"type": "markdown", "text": "A **container** packs code [1]. See [docs](https://x.io/a) now."}], first=True)
    assert out["chunks"][0] == "Let's begin with Containers."
    assert "container packs code." in out["text"] and "[1]" not in out["text"] and "https" not in out["text"] and "**" not in out["text"]


def test_later_sections_open_with_now():
    assert narrate_section("Ports", [])["chunks"] == ["Now, Ports."]


def test_flowchart_is_explained_in_words():
    said = " ".join(explain_mermaid(FLOW, alt="How a request reaches the app"))
    assert "How a request reaches the app" in said
    assert "starts at Client" in said
    assert "Client sends HTTP request to Load balancer" in said
    assert "From Load balancer, it can go to App server 1 and App server 2" in said
    assert "-->" not in said and "[" not in said


def test_sequence_diagram_walks_through_messages():
    said = " ".join(explain_mermaid(SEQ))
    assert "User and Server" in said
    assert "First, User tells Server: Login with password." in said
    assert "Finally, Server answers User: Session token." in said


def test_unknown_diagram_falls_back_to_caption_and_labels():
    said = " ".join(explain_mermaid("mindmap\n  root((Cloud))\n    a[Compute]\n    b[Storage]", caption="Cloud areas"))
    assert "Cloud areas" in said and "Compute" in said and "Storage" in said


def test_picture_chart_table_are_described_not_dumped():
    blocks = [
        {"type": "image", "src": "/x.png", "alt": "a ship carrying containers"},
        {"type": "chart", "kind": "bar", "labels": ["A", "B"], "series": [{"name": "Speed", "values": [3, 9]}]},
        {"type": "table", "columns": ["Tool", "Use"], "rows": [["Docker", "Run"], ["Helm", "Package"]]},
    ]
    said = narrate_section("Tour", blocks)["text"]
    assert "This picture shows a ship carrying containers." in said
    assert "highest is B at 9" in said and "lowest is A at 3" in said
    assert "This table compares Tool and Use." in said and "Tool: Docker; Use: Run." in said


def test_code_is_not_read_aloud_and_solutions_stay_hidden():
    said = narrate_section(
        "Try",
        [
            {"type": "code", "lang": "python", "text": "import os\nprint(os.name)\n", "output": "nt"},
            {"type": "exercise", "prompt": "Print your name.", "hint": "use print", "solution": "print('Ana')"},
        ],
    )["text"]
    assert "Python example of about 2 lines" in said and "import os" not in said
    assert "Print your name." in said and "print('Ana')" not in said and "use print" not in said


def test_buttons_and_unknown_blocks_are_silent():
    assert narrate_section("X", [{"type": "followups", "items": ["more?"]}, {"type": "actions", "items": []}, {"type": "weird"}, "junk"])["chunks"] == [
        "Now, X."
    ]


def test_line_breaks_in_labels_are_not_spoken_and_replies_sound_like_replies():
    said = " ".join(
        explain_mermaid(
            "sequenceDiagram\n  participant A as App<br/>(API)\n  participant B as Store\n  A->>B: save\n  B-->>A: ok\n  A->>B: read\n  B-->>A: data"
        )
    )
    assert "<br" not in said and "App (API)" in said
    assert "Store answers App (API): ok." in said and "Finally" in said
    assert said.count("Then,") <= 2


def test_table_overflow_is_grammatical():
    t = {"type": "table", "columns": ["A"], "rows": [["1"], ["2"], ["3"], ["4"], ["5"]]}
    assert "There is 1 more row in the table" in " ".join(narrate_section("T", [t])["chunks"])
