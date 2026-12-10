"""Bot/verification challenge detection (A-BR..): the model is asked never to solve a captcha, but nothing stops
it from giving up with a `final` instead of handing off - so the tools themselves check the page and force a
`request_user` handoff when they land on one, regardless of what the model decides to do next."""

CHALLENGE_MARKERS = (
    "recaptcha", "hcaptcha", "unusual traffic from your computer", "verify you are human",
    "verify you're human", "i'm not a robot", "checking your browser before accessing",
    "attention required! | cloudflare", "please complete the security check", "/sorry/index",
    "just a moment...", "press and hold", "confirm you are a human", "prove you're not a robot",
)


def challenge_reason(url: str, title: str, text: str = "") -> str | None:
    """The marker that matched, or None. Checked against url+title+text together so a captcha page with an
    uninformative title (many are) is still caught by its URL or body text."""
    hay = f"{url}\n{title}\n{text}".lower()
    for marker in CHALLENGE_MARKERS:
        if marker in hay:
            return marker
    return None
