# -*- coding: utf-8 -*-
"""Best-effort parser that turns a channel post into a structured trade signal.

Signal channels have no standard format, so this is heuristic on purpose: it
recognises the common English/Arabic layouts and returns ``None`` when the text
does not look like a signal at all.  Everything it produces should be treated
as a *suggestion*, never as an order to execute blindly.
"""

import re
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

NUMBER = r"\d+(?:[.,]\d+)?"

LONG_WORDS = ("long", "buy", "شراء", "لونج", "صعود")
SHORT_WORDS = ("short", "sell", "بيع", "شورت", "هبوط")

SYMBOL_RE = re.compile(
    r"(?:^|[\s#$(\[])(?P<base>[A-Z]{2,10})\s*[/\-]?\s*(?P<quote>USDT|USDC|BUSD|BTC|ETH|EUR|USD)\b"
)
BARE_SYMBOL_RE = re.compile(r"(?:^|\s)[#$](?P<base>[A-Za-z]{2,10})\b")

ENTRY_RE = re.compile(
    r"(?:entry|entries|enter|buy\s*zone|price|دخول|الدخول|سعر\s*الدخول)\s*[:\-=]?\s*"
    r"(?P<body>(?:" + NUMBER + r")(?:\s*[-–—/,]\s*" + NUMBER + r")*)",
    re.IGNORECASE,
)
TARGETS_RE = re.compile(
    r"(?:targets?|take\s*profit|الأهداف|الاهداف|هدف|جني\s*الأرباح)\s*[:\-=]?\s*"
    r"(?P<body>(?:" + NUMBER + r")(?:\s*[-–—/,]\s*" + NUMBER + r")*)",
    re.IGNORECASE,
)
SINGLE_TARGET_RE = re.compile(
    r"\btp\s*\d{0,2}\s*[:\-=]\s*(" + NUMBER + r")"
    r"|\btp\s*\d{0,2}\s+(" + NUMBER + r")",
    re.IGNORECASE,
)
STOP_RE = re.compile(
    r"(?:stop\s*-?\s*loss|stoploss|\bsl\b|وقف\s*الخسارة|الاستوب|ستوب)\s*[:\-=]?\s*(" + NUMBER + r")",
    re.IGNORECASE,
)
LEVERAGE_RE = re.compile(
    r"(?:leverage|lev|الرافعة|رافعة)\s*[:\-=]?\s*(?:x\s*)?(" + NUMBER + r")|(" + NUMBER + r")\s*x\b",
    re.IGNORECASE,
)


@dataclass
class Signal:
    symbol: str
    side: str                                   # "LONG" or "SHORT"
    entries: List[float] = field(default_factory=list)
    targets: List[float] = field(default_factory=list)
    stop_loss: Optional[float] = None
    leverage: Optional[float] = None
    raw: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def __str__(self) -> str:
        parts = [f"{self.side} {self.symbol}"]
        if self.entries:
            parts.append("entry " + " / ".join(f"{e:g}" for e in self.entries))
        if self.targets:
            parts.append("tp " + " / ".join(f"{t:g}" for t in self.targets))
        if self.stop_loss is not None:
            parts.append(f"sl {self.stop_loss:g}")
        if self.leverage:
            parts.append(f"x{self.leverage:g}")
        return " | ".join(parts)


def _to_float(value: str) -> Optional[float]:
    value = value.strip().replace(",", ".")
    try:
        return float(value)
    except ValueError:
        return None


def _numbers(body: str) -> List[float]:
    out = []
    for token in re.findall(NUMBER, body):
        number = _to_float(token)
        if number is not None:
            out.append(number)
    return out


def _detect_side(text: str) -> Optional[str]:
    lowered = text.lower()
    long_at = min((lowered.find(w) for w in LONG_WORDS if w in lowered), default=-1)
    short_at = min((lowered.find(w) for w in SHORT_WORDS if w in lowered), default=-1)
    if long_at < 0 and short_at < 0:
        return None
    if short_at < 0:
        return "LONG"
    if long_at < 0:
        return "SHORT"
    return "LONG" if long_at <= short_at else "SHORT"


def _detect_symbol(text: str) -> Optional[str]:
    match = SYMBOL_RE.search(text.upper())
    if match:
        return f"{match.group('base')}/{match.group('quote')}"
    bare = BARE_SYMBOL_RE.search(text)
    if bare:
        return f"{bare.group('base').upper()}/USDT"
    return None


def parse_signal(text: Optional[str]) -> Optional[Signal]:
    """Return a :class:`Signal` when *text* looks like a trade setup, else None.

    A post qualifies only when a side, a symbol and at least one price level
    (entry, target or stop) are present — that filters out chit-chat and news.
    """
    if not text or not text.strip():
        return None

    side = _detect_side(text)
    symbol = _detect_symbol(text)
    if not side or not symbol:
        return None

    entry_match = ENTRY_RE.search(text)
    entries = _numbers(entry_match.group("body")) if entry_match else []

    targets_match = TARGETS_RE.search(text)
    targets = _numbers(targets_match.group("body")) if targets_match else []
    for first, second in SINGLE_TARGET_RE.findall(text):
        number = _to_float(first or second)
        if number is not None:
            targets.append(number)
    targets = sorted(dict.fromkeys(targets))

    stop_match = STOP_RE.search(text)
    stop_loss = _to_float(stop_match.group(1)) if stop_match else None

    leverage = None
    lev_match = LEVERAGE_RE.search(text)
    if lev_match:
        leverage = _to_float(lev_match.group(1) or lev_match.group(2) or "")

    if not entries and not targets and stop_loss is None:
        return None

    return Signal(
        symbol=symbol,
        side=side,
        entries=entries,
        targets=targets,
        stop_loss=stop_loss,
        leverage=leverage,
        raw=text.strip(),
    )
