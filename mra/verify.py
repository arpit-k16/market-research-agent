"""Grounding checks by code (same idea as Project 2's trust layer):

- a claim must cite a source the tools actually fetched in this run;
- every figure in the claim (prices, %, user counts, years founded, market sizes) must appear in THAT source.
Claims that fail are removed and listed, never "fixed".
"""
from __future__ import annotations

import re

from .sources import Evidence

_NUM = r"\d[\d,]*(?:\.\d+)?"
_FIG_RE = re.compile(rf"(?P<cur>₹|\brs\.?\s?|\binr\s?|\$|\busd\s?|€|£)?(?P<num>{_NUM})\s?(?P<unit>%|percent|k\b|m\b|bn\b|"
                     r"million|billion|crore|lakh|x\b)?", re.I)


def canon(n: str) -> str:
    n = n.replace(",", "")
    try:
        f = float(n)
    except ValueError:
        return n
    return str(int(f)) if f == int(f) else str(round(f, 4))


def figures(text: str) -> list[str]:
    """Canonical numbers that make a factual claim (ignores small bare counts like '3 plans')."""
    out = []
    for m in _FIG_RE.finditer(str(text or "")):
        num = canon(m.group("num"))
        try:
            v = float(num)
        except ValueError:
            continue
        if not (m.group("cur") or m.group("unit")) and v < 13:
            continue
        out.append(num)
    return out


def supported(text: str, source_text: str) -> tuple[bool, list[str]]:
    """(all figures present?, missing figures)."""
    known = {canon(n) for n in re.findall(_NUM, source_text or "")}
    missing = [f for f in figures(text) if f not in known]
    return not missing, missing


class Grounder:
    """Checks items that cite numbered sources [{n, url}], collecting what was removed and why."""

    def __init__(self, ev: Evidence, sources: list[dict]):
        self.ev = ev
        self.sources = {int(s["n"]): s["url"] for s in sources}
        self.removed: list[dict] = []
        self.kept = 0

    def url(self, n) -> str | None:
        try:
            return self.sources.get(int(n))
        except (TypeError, ValueError):
            return None

    def check(self, text: str, n, where: str) -> bool:
        u = self.url(n)
        if not u or not self.ev.has(u):
            self.removed.append({"where": where, "claim": str(text)[:200], "why": "cites no fetched source"})
            return False
        ok, missing = supported(text, self.ev.text_for(u))
        if not ok:
            self.removed.append({"where": where, "claim": str(text)[:200],
                                 "why": "figure not in its source: " + ", ".join(missing[:4])})
            return False
        self.kept += 1
        return True

    def filter(self, items: list, text_key: str, where: str) -> list:
        out = []
        for it in items or []:
            if isinstance(it, dict) and self.check(it.get(text_key, ""), it.get("source"), where):
                out.append({**it, "url": self.url(it.get("source"))})
        return out
