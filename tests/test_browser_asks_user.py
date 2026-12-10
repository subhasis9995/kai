"""BF-F2: a run that ends on a question is a hand-over (needs_user), so the question reaches the chat instead of being lost."""
import pytest

from kai.browser.runs import asks_user


@pytest.mark.parametrize("text", [
    "The goal is to open 'messo'. I need to verify the correct website. Please confirm if 'messo' is the intended site?",
    "Which product should I search for?",
    "I could not tell which Apple product you mean. Please specify the model.",
])
def test_questions_are_handovers(text):
    assert asks_user(text)


@pytest.mark.parametrize("text", [
    "", "The heading says: 'Example Domain'.",
    "The iPhone 15 costs $799 on amazon.com. Want me to check another store?",
    "Could not load the page for amazon.in.",
])
def test_answers_and_failures_are_not(text):
    assert not asks_user(text)
