"""H-C2 / ADR-019 D2: prompts reach CLI models through stdin, never argv (Windows caps a command line at 32,767 chars)."""

GEMINI_STDIN_NOTE = "Follow the instructions given on standard input."


def claude_argv(exe: str, *flags: str) -> list[str]:
    return [exe, "-p", *flags]  # `claude -p` reads the prompt from stdin when none is given


def gemini_argv(exe: str, *flags: str) -> list[str]:
    return [exe, "-p", GEMINI_STDIN_NOTE, *flags]  # gemini appends stdin to the -p text
