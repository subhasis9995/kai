"""The only user text that reaches a search or a prompt: an NSE/BSE symbol or a company name, nothing else."""
import re

from ..errors import Validation

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9&.\- ]{0,39}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def clean_symbol(raw: str) -> str:
    s = str(raw or "").strip()
    if _CONTROL.search(s) or not _NAME.fullmatch(" ".join(s.split())):
        raise Validation("That does not look like a stock name or NSE symbol.",
                         "Use a company name like Reliance or a symbol like HDFCBANK (letters, digits, & . - only).")
    s = " ".join(s.split())
    return s.upper() if " " not in s else s
