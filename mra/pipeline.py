"""Run the research workflow and render a Markdown report.

Planner → (Competitor Analysts in parallel  +  Market overview) → Strategist
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime

from .agents import market_overview, plan, profile_all, strategize
from .config import settings
from .groq_client import GroqClient
from .sources import Evidence


@dataclass
class Research:
    idea: str
    region: str
    plan: dict = field(default_factory=dict)
    profiles: list[dict] = field(default_factory=list)
    market: dict = field(default_factory=dict)
    strategy: dict = field(default_factory=dict)
    seconds: float = 0.0
    tokens: int = 0
    created: str = field(default_factory=lambda: datetime.now().strftime("%d %b %Y, %H:%M"))

    @property
    def removed(self) -> list[dict]:
        out = []
        for p in self.profiles:
            out += [{**r, "where": f"{p['name']} · {r['where']}"} for r in p.get("removed", [])]
        out += self.market.get("removed", []) + self.strategy.get("removed", [])
        return out

    @property
    def kept(self) -> int:
        return sum(p.get("kept", 0) for p in self.profiles) + sum(len(self.market.get(k, [])) for k in ("size", "growth", "trends"))

    @property
    def sources(self) -> int:
        return sum(len(p.get("sources", [])) for p in self.profiles) + len(self.market.get("sources", []))


def run(idea: str, region: str = "India", known: list[str] | None = None, n: int | None = None,
        client: GroqClient | None = None, on_event=lambda k, d: None) -> Research:
    if not idea.strip():
        raise ValueError("Describe the market or product idea to research.")
    client = client or GroqClient(on_event=on_event)
    t0 = time.monotonic()
    ev = Evidence()
    res = Research(idea.strip(), region)

    on_event("stage", {"name": "Planning", "status": "start"})
    res.plan = plan(client, res.idea, region, [k for k in (known or []) if k.strip()], n or settings.max_competitors)
    on_event("stage", {"name": "Planning", "status": "done", "competitors": [c["name"] for c in res.plan["competitors"]]})

    on_event("stage", {"name": "Researching competitors", "status": "start"})
    res.profiles = profile_all(client, [c["name"] for c in res.plan["competitors"]], res.plan["comparison_dimensions"],
                               ev, emit=on_event)
    on_event("stage", {"name": "Researching competitors", "status": "done"})

    on_event("stage", {"name": "Sizing the market", "status": "start"})
    try:
        res.market = market_overview(client, res.idea, region, res.plan["market_queries"], ev)
    except Exception as exc:
        res.market = {"size": [], "growth": [], "trends": [], "sources": [], "removed": [], "error": str(exc)[:200]}
    on_event("stage", {"name": "Sizing the market", "status": "done"})

    on_event("stage", {"name": "Writing the strategy", "status": "start"})
    res.strategy = strategize(client, res.idea, region, res.profiles, res.market, ev)
    on_event("stage", {"name": "Writing the strategy", "status": "done"})

    res.seconds = round(time.monotonic() - t0, 1)
    res.tokens = client.usage.total_tokens
    return res


# ------------------------------------------------------------------ report
def to_markdown(r: Research) -> str:
    s, out = r.strategy, []
    out += [f"# Market research: {r.idea}", "", f"_Region: {r.region} · generated {r.created} · {r.sources} sources · "
            f"{r.kept} verified claims · {len(r.removed)} unverifiable claims removed_", ""]
    if r.plan.get("market_definition"):
        out += [f"**Market:** {r.plan['market_definition']}", ""]
    if s.get("executive_summary"):
        out += ["## Executive summary", ""] + [f"- {b}" for b in s["executive_summary"]] + [""]
    m = r.market
    if any(m.get(k) for k in ("size", "growth", "trends")):
        out += ["## Market", ""]
        for k, label in (("size", "Size"), ("growth", "Growth"), ("trends", "Trends")):
            for c in m.get(k, []):
                out.append(f"- **{label}:** {c['claim']} ([source]({c['url']}))")
        out.append("")
    out += ["## Competitors", ""]
    for p in r.profiles:
        if p.get("error"):
            out += [f"### {p['name']}", "", f"_No profile: {p['error']}_", ""]
            continue
        pr = p.get("pricing") or {}
        price = (f"{pr.get('currency') or ''} {pr['entry_price']:g}/{pr.get('period') or ''}".strip()
                 if isinstance(pr.get("entry_price"), (int, float)) else "not found in sources")
        out += [f"### {p['name']}", "", p.get("one_liner") or "", "",
                f"- **For:** {p.get('target_customers') or 'n/a'}",
                f"- **Pricing:** {pr.get('model') or 'unknown'} · entry price {price}"
                + (f" ([source]({pr['url']}))" if pr.get("url") else "")]
        if p.get("features"):
            out.append("- **Features:** " + "; ".join(f"{f['feature']}" for f in p["features"]))
        for f in p.get("facts", []):
            out.append(f"- {f['fact']} ([source]({f['url']}))")
        for label, key in (("Strength", "strengths"), ("Weakness", "weaknesses")):
            for x in p.get(key, []):
                out.append(f"- **{label}:** {x['point']} ([source]({x['url']}))")
        hn = p.get("hn") or {}
        if hn.get("mentions") is not None:
            out.append(f"- **Hacker News stories (last 12 months):** {hn['mentions']}")
        out.append("")
    if s.get("gaps"):
        out += ["## Gaps and opportunities", ""] + [f"- **{g.get('gap')}** — {g.get('why', '')}" for g in s["gaps"]] + [""]
    if s.get("swot"):
        out += ["## SWOT for your idea", ""]
        for k in ("strengths", "weaknesses", "opportunities", "threats"):
            out += [f"**{k.capitalize()}**"] + [f"- {x}" for x in s["swot"].get(k, [])] + [""]
    if s.get("recommendations"):
        out += ["## Recommendations", ""] + [f"{i}. **{x.get('action')}** — {x.get('why', '')}"
                                            for i, x in enumerate(s["recommendations"], 1)] + [""]
    if r.removed:
        out += ["## Removed by the fact-checker", "", "These claims were dropped because their source was not fetched "
                "or did not contain their numbers:", ""] + [f"- _{x['where']}_: {x['claim']} ({x['why']})" for x in r.removed] + [""]
    return "\n".join(out)
