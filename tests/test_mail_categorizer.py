from kai.google.categorizer import classify_email, suggest_reply_draft


def test_classify_no_reply_senders():
    msg = {
        "from": "GitHub <no-reply@github.com>",
        "subject": "Run failed: CI / build (main)",
        "snippet": "Workflow CI failed on commit a1b2c3",
        "body": "Click here to view logs.",
    }
    res = classify_email(msg)
    assert res["category"] == "no_reply"
    assert "no response needed" in res["attention_reason"].lower()
    assert "archive" in res["allowed_actions"]
    assert "reply" not in res["allowed_actions"]

def test_classify_promotional_email():
    msg = {
        "from": "Zomato Deals <deals@zomato.com>",
        "subject": "Get 50% OFF on your lunch order today!",
        "snippet": "Use code DELICIOUS50 for up to 50% discount on top restaurants.",
        "body": "Terms and conditions apply. Limited time offer.",
    }
    res = classify_email(msg)
    assert res["category"] == "promotional"
    assert "50% off" in res["summary"].lower() or "promotional" in res["summary"].lower()
    assert "delete" in res["allowed_actions"]
    assert "reply" not in res["allowed_actions"]

def test_classify_manager_asking_question():
    msg = {
        "from": "Alex Rivera <alex.rivera@company.com>",
        "subject": "Q4 Roadmap: Can you review slide 4 before our 2 PM sync?",
        "snippet": "Hey, please check slide 4 and let me know your thoughts before 2 PM.",
        "body": "Hi, our manager requested we finalize this roadmap by EOD. Can you review slide 4?",
    }
    res = classify_email(msg)
    assert res["category"] == "needs_reply"
    assert res["is_manager"] is True
    assert res["urgency"] == "high"
    assert "reply" in res["allowed_actions"]
    assert "Alex Rivera" in res["summary"]

def test_classify_colleague_direct_question():
    msg = {
        "from": "Priya Sharma <priya@company.com>",
        "subject": "Quick question on API spec",
        "snippet": "Are you available for a 5-minute call today to discuss the endpoint?",
        "body": "Hey, could you please confirm if we should use REST or gRPC?",
    }
    res = classify_email(msg)
    assert res["category"] == "needs_reply"
    assert "reply" in res["allowed_actions"]

def test_classify_informational_newsletter():
    msg = {
        "from": "Tech Weekly <digest@techweekly.org>",
        "subject": "Issue #120: Trends in WebAssembly and Cloud Edge",
        "snippet": "Here is what happened this week in frontend and cloud architecture.",
        "body": "Read full article online. Unsubscribe anytime.",
        "list_unsubscribe": "<mailto:unsub@techweekly.org>",
    }
    res = classify_email(msg)
    assert res["category"] == "ignore"
    assert "reply" not in res["allowed_actions"]

def test_suggest_reply_draft():
    reply = suggest_reply_draft(
        from_addr="Alex Rivera <alex.rivera@company.com>",
        subject="Q4 Roadmap Draft",
        body="Can you check slide 4?",
        tone="brief",
        user_name="Sam",
    )
    assert reply["draft_subject"] == "Re: Q4 Roadmap Draft"
    assert "Alex" in reply["draft_body"]
    assert "Sam" in reply["draft_body"]

    custom = suggest_reply_draft(
        from_addr="Alex Rivera <alex.rivera@company.com>",
        subject="Q4 Roadmap Draft",
        body="Can you check slide 4?",
        instruction="I'll have the reviewed slides ready by Thursday 3 PM.",
        user_name="Sam",
    )
    assert "Thursday 3 PM" in custom["draft_body"]

def test_classify_action_required_insurance_verification():
    # Like Bima Central: info@ sender with Action Required and verification details
    msg = {
        "from": "Bima Central by CAMS Repository <info@bimacentral.camsrepository.com>",
        "subject": "Action Required. Verify your contact details on Bima Central",
        "snippet": "Dear Customer, Your email id and mobile number need to be verified in your Bima Central account.",
        "body": "Please confirm your contact details to stay ready for claims across your insurance policies.",
    }
    res = classify_email(msg)
    assert res["category"] == "needs_reply"
    assert res["urgency"] == "high"
    assert "reply" in res["allowed_actions"]
    assert "Action required" in res["attention_reason"]
    assert "Bima Central" in res["summary"]

def test_classify_action_required_google_indexing_fix():
    # Google Search Console notification with technical action required
    msg = {
        "from": "Google Search Console <sc-noreply@google.com>",
        "subject": "Action required: Fix indexing issues detected on your site",
        "snippet": "Search Console has identified that your site is affected by 3 new indexing issues.",
        "body": "Please review and fix these issues to ensure your pages remain indexed.",
    }
    res = classify_email(msg)
    assert res["category"] == "needs_reply"
    assert res["urgency"] == "high"
    assert "reply" in res["allowed_actions"]

def test_classify_action_required_fake_sales_pitch_stays_promo():
    # Marketing pitch disguising discount as action required
    msg = {
        "from": "Mega Deals <deals@shop.com>",
        "subject": "Action required: Claim your 50% discount before midnight!",
        "snippet": "Use promo code FLASH50 to save up to 50% off on all items.",
        "body": "Limited time offer. Shop now.",
    }
    res = classify_email(msg)
    assert res["category"] == "promotional"
