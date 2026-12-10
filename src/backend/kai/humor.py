"""Omnichannel Humor and Motivation Generator (E-RT1.2).

Provides witty programming/tech jokes and inspiring developer motivation quotes
for morning briefings, conversational routines, and autonomous co-worker interactions.
Supports optional LLM-assisted generation with deterministic curated fallbacks.
"""
import logging
import random

log = logging.getLogger("kai.humor")

JOKES: dict[str, list[str]] = {
    "programming": [
        "Why do programmers prefer dark mode? Because light attracts bugs.",
        "There are 10 types of people in the world: those who understand binary, and those who don't.",
        "A SQL query walks into a bar, walks up to two tables and asks: 'Can I join you?'",
        "How many programmers does it take to change a light bulb? None, it's a hardware problem.",
        "!false — it's funny because it's true.",
        "Debugging: Being the detective in a crime movie where you are also the murderer.",
        "A programmer's wife tells him: 'Go to the store and get a loaf of bread. If they have eggs, get a dozen.' He comes back with 12 loaves of bread.",
        "Why do Java developers wear glasses? Because they don't C#.",
        "Real programmers count from 0.",
        "Algorithm: Word used by programmers when they don't want to explain what they did.",
    ],
    "tech": [
        "Hardware is the part of a computer that you can kick; software is the part you can only curse at.",
        "There's no place like 127.0.0.1.",
        "To err is human; to really foul things up requires a computer.",
        "Have you tried turning it off and on again?",
        "Cloud computing: Just someone else's computer with better marketing.",
    ],
    "general": [
        "I told my suitcase there will be no vacation this year. Now I'm dealing with emotional baggage.",
        "Parallel lines have so much in common. It's a shame they'll never meet.",
        "My keyboard is completely fine, it just likes to push my buttons.",
    ],
}

MOTIVATION: dict[str, list[str]] = {
    "focus": [
        "Focus is a muscle. Practice saying no to the trivial so you can say yes to the essential.",
        "Simplicity is prerequisite for reliability. — Edsger W. Dijkstra",
        "Make it work, make it right, make it fast. — Kent Beck",
        "The best error message is the one that never shows up. — Thomas Fuchs",
    ],
    "coding": [
        "First, solve the problem. Then, write the code. — John Johnson",
        "Programs must be written for people to read, and only incidentally for machines to execute. — Harold Abelson",
        "The code you write today is the foundation of what you build tomorrow.",
        "Any fool can write code that a computer can understand. Good programmers write code that humans can understand. — Martin Fowler",
    ],
    "persistence": [
        "Small daily improvements over time lead to stunning results.",
        "It's not that I'm so smart, it's just that I stay with problems longer. — Albert Einstein",
        "Continuous improvement is better than delayed perfection. — Mark Twain",
    ],
    "daily": [
        "Today is a clean commit. Make it count!",
        "Every master was once a beginner who didn't quit.",
        "Great things are done by a series of small things brought together. — Vincent van Gogh",
    ],
}


def tell_joke(category: str = "programming", ask=None) -> str:
    """Generate or retrieve a witty, clean joke."""
    cat = category.lower().strip() if category else "programming"
    pool = JOKES.get(cat) or JOKES.get("programming") or JOKES["general"]
    if callable(ask):
        try:
            prompt = f"Tell a short, witty, clean 1-2 line joke about {cat}. Output only the joke without introductory text."
            res = ask(prompt)
            if res and isinstance(res, str) and len(res.strip()) > 5:
                return res.strip()
        except Exception:  # noqa: BLE001
            log.debug("model joke generation failed, using curated fallback", exc_info=True)
    return random.choice(pool)


def give_motivation(category: str = "focus", ask=None) -> str:
    """Generate or retrieve an inspiring developer motivational quote."""
    cat = category.lower().strip() if category else "focus"
    pool = MOTIVATION.get(cat) or MOTIVATION.get("focus") or MOTIVATION["daily"]
    if callable(ask):
        try:
            prompt = f"Give one inspiring, crisp motivational quote or reflection for a software developer/builder regarding {cat}. Output only the quote and attribution."
            res = ask(prompt)
            if res and isinstance(res, str) and len(res.strip()) > 5:
                return res.strip()
        except Exception:  # noqa: BLE001
            log.debug("model motivation generation failed, using curated fallback", exc_info=True)
    return random.choice(pool)
