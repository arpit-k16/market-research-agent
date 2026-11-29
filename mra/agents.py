"""The three agent roles: Planner, Competitor Analyst (runs in parallel, one per competitor) and Strategist."""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor

from .config import settings
from .groq_client import GroqClient
from .sources import Evidence, fetch_page, hacker_news, norm_url, web_search, wikipedia
from .verify import Grounder, supported

# ------------------------------------------------------------------ planner
PLAN = """You are planning competitive market research.

MARKET / IDEA: {idea}
REGION: {region}
COMPETITORS THE USER ALREADY KNOWS: {known}

Return JSON:
{{"market_definition": one sentence defining the market,
  "competitors": [{{"name": exact product or company name, "why": why it competes}}]  // {n} real, currently operating
                  competitors; include the user's ones first,
  "market_queries": [2 web-search queries about this market's size, growth and trends in the region],
  "comparison_dimensions": [5-7 features or attributes customers compare in this market]}}
Only name companies or products you are confident exist."""


def plan(client: GroqClient, idea: str, region: str, known: list[str], n: int) -> dict:
    out = client.chat_json([{"role": "user", "content": PLAN.format(idea=idea, region=region, n=n,
                                                                    known=", ".join(known) or "none")}],
                           temperature=0.3, max_tokens=1500)
    comps, seen = [], set()
    for c in [{"name": k, "why": "named by you"} for k in known] + list(out.get("competitors") or []):
        name = str(c.get("name", "")).strip() if isinstance(c, dict) else str(c).strip()
        if name and name.lower() not in seen:
            seen.add(name.lower())
            comps.append({"name": name, "why": (c.get("why") if isinstance(c, dict) else "") or ""})
    out["competitors"] = comps[:n]
    out["market_queries"] = [str(q) for q in (out.get("market_queries") or [])][:2] or [f"{idea} market size growth {region}"]
    out["comparison_dimensions"] = [str(d) for d in (out.get("comparison_dimensions") or [])][:7]
    return out


# ------------------------------------------------------------------ competitor analyst
PROFILE = """You are a competitor analyst. Build a profile of "{name}" using ONLY the numbered sources below.
Every item must cite the ONE source it comes from as "source": n. Copy numbers exactly as written in that source.
If something is not in the sources, use null or leave the list empty. Do not use your own knowledge.

Comparison dimensions for this market: {dims}

Return JSON:
{{"name": "{name}",
  "one_liner": what it is, in one sentence,
  "website": its official website URL if one of the sources is it, else null,
  "target_customers": who it is for, or null,
  "pricing": {{"model": "free" | "freemium" | "subscription" | "one-time" | "usage-based" | "enterprise" | null,
              "entry_price": lowest paid price as a number or null, "currency": e.g. "USD"/"INR" or null,
              "period": "month" | "year" | "one-time" | null, "text": the pricing sentence as written, "source": n}},
  "features": [{{"feature": short name, "detail": short phrase, "source": n}}],
  "dimension_support": {{dimension: true | false | null}}  // only true/false when a source says so,
  "strengths": [{{"point": ..., "source": n}}],
  "weaknesses": [{{"point": ..., "source": n}}],
  "facts": [{{"fact": e.g. founding year, HQ, user numbers, funding, "source": n}}]}}

SOURCES:
{sources}"""


def gather(name: str, ev: Evidence, max_pages: int = 2) -> list[dict]:
    """Collect numbered sources for one competitor: searches, the best pages, Wikipedia, Hacker News."""
    results = web_search(f"{name} pricing plans", ev=ev) + web_search(f"{name} review features pros cons", ev=ev)
    seen, sources = set(), []
    for r in results:
        k = norm_url(r["url"])
        if k and k not in seen:
            seen.add(k)
            sources.append({"url": r["url"], "title": r["title"], "text": r["snippet"]})
    # read the most useful pages in full: prefer the official site and a pricing page
    token = re.sub(r"[^a-z0-9]", "", name.lower())[:8]
    ranked = sorted(sources, key=lambda s: (token not in norm_url(s["url"]).replace(".", ""), "pric" not in s["url"].lower()))
    for s in ranked[:max_pages]:
        text = fetch_page(s["url"], ev)
        if text:
            s["text"] = text
    w = wikipedia(name, ev)
    if w and w["extract"]:
        sources.append({"url": w["url"], "title": "Wikipedia: " + w["title"], "text": w["extract"]})
    return [{**s, "n": i} for i, s in enumerate(sources[:9], 1)]


def profile(client: GroqClient, name: str, dims: list[str], ev: Evidence) -> dict:
    sources = gather(name, ev)
    hn = hacker_news(name, ev)
    if not sources:
        return {"name": name, "error": "No sources found", "sources": [], "hn": hn, "removed": []}
    ctx = "\n\n".join(f"[{s['n']}] {s['title']} ({s['url']})\n{s['text'][:1500]}" for s in sources)
    raw = client.chat_json([{"role": "user", "content": PROFILE.format(name=name, dims=", ".join(dims) or "n/a",
                                                                       sources=ctx)}],
                           model=settings.profile_model, temperature=0.1, max_tokens=2500)
    g = Grounder(ev, sources)
    pr = raw.get("pricing") or {}
    if pr.get("entry_price") is not None or pr.get("text"):
        price_claim = f"{pr.get('text') or ''} {pr.get('entry_price') or ''}"
        if not g.check(price_claim, pr.get("source"), "pricing"):
            pr = {"model": pr.get("model"), "entry_price": None, "currency": None, "period": None, "text": None, "source": None}
        else:
            pr["url"] = g.url(pr.get("source"))
    out = {
        "name": raw.get("name") or name,
        "one_liner": raw.get("one_liner"),
        "website": raw.get("website") if raw.get("website") and ev.has(raw["website"]) else None,
        "target_customers": raw.get("target_customers"),
        "pricing": pr,
        "features": g.filter(raw.get("features"), "detail", "features"),
        "dimension_support": raw.get("dimension_support") or {},
        "strengths": g.filter(raw.get("strengths"), "point", "strengths"),
        "weaknesses": g.filter(raw.get("weaknesses"), "point", "weaknesses"),
        "facts": g.filter(raw.get("facts"), "fact", "facts"),
        "sources": [{"n": s["n"], "url": s["url"], "title": s["title"]} for s in sources],
        "hn": hn,
        "removed": g.removed,
        "kept": g.kept,
    }
    return out


def profile_all(client: GroqClient, names: list[str], dims: list[str], ev: Evidence, emit=lambda k, d: None,
                workers: int | None = None) -> list[dict]:
    """Fan out: one analyst per competitor, a few at a time (free-tier rate limits are shared)."""
    def one(name):
        emit("competitor", {"name": name, "status": "start"})
        try:
            p = profile(client, name, dims, ev)
        except Exception as exc:  # one failed competitor must not sink the report
            p = {"name": name, "error": str(exc)[:300], "sources": [], "removed": [], "hn": {}}
        emit("competitor", {"name": name, "status": "done", "kept": p.get("kept", 0), "removed": len(p.get("removed", [])),
                            "error": p.get("error")})
        return p

    with ThreadPoolExecutor(max_workers=workers or settings.workers) as pool:
        return list(pool.map(one, names))


# ------------------------------------------------------------------ market overview
MARKET = """Summarise the market "{idea}" in {region} using ONLY the numbered sources. Cite each item's ONE source as
"source": n and copy numbers exactly. Return JSON:
{{"size": [{{"claim": market size statement with figure and year, "source": n}}],
  "growth": [{{"claim": growth rate / CAGR statement, "source": n}}],
  "trends": [{{"claim": a trend or customer shift, "source": n}}]}}
Leave a list empty if the sources don't cover it.

SOURCES:
{sources}"""


def market_overview(client: GroqClient, idea: str, region: str, queries: list[str], ev: Evidence) -> dict:
    results = []
    for q in queries:
        results += web_search(q, ev=ev)
    seen, sources = set(), []
    for r in results:
        k = norm_url(r["url"])
        if k not in seen:
            seen.add(k)
            sources.append({"url": r["url"], "title": r["title"], "text": r["snippet"]})
    for s in sources[:2]:
        t = fetch_page(s["url"], ev)
        if t:
            s["text"] = t
    sources = [{**s, "n": i} for i, s in enumerate(sources[:8], 1)]
    if not sources:
        return {"size": [], "growth": [], "trends": [], "sources": [], "removed": []}
    ctx = "\n\n".join(f"[{s['n']}] {s['title']} ({s['url']})\n{s['text'][:1500]}" for s in sources)
    raw = client.chat_json([{"role": "user", "content": MARKET.format(idea=idea, region=region, sources=ctx)}],
                           temperature=0.1, max_tokens=1500)
    g = Grounder(ev, sources)
    return {k: g.filter(raw.get(k), "claim", f"market {k}") for k in ("size", "growth", "trends")} | {
        "sources": [{"n": s["n"], "url": s["url"], "title": s["title"]} for s in sources], "removed": g.removed}


# ------------------------------------------------------------------ strategist
STRATEGY = """You are a market strategist. Using ONLY the verified research below, advise on this idea:

IDEA: {idea}
REGION: {region}

VERIFIED RESEARCH (JSON):
{research}

Rules: do not introduce any number that is not in the research; name competitors when you make a point about them.
Return JSON:
{{"executive_summary": [3-5 bullets],
  "positioning": [{{"name": competitor, "price_level": 1-5, "feature_breadth": 1-5, "note": short reason}}],
  "gaps": [{{"gap": an unmet need or under-served segment, "why": evidence from the research}}],
  "swot": {{"strengths": [...], "weaknesses": [...], "opportunities": [...], "threats": [...]}}  // for the IDEA,
  "recommendations": [{{"action": ..., "why": ...}}]  // 3-5, concrete}}"""


def strategize(client: GroqClient, idea: str, region: str, profiles: list[dict], market: dict, ev: Evidence) -> dict:
    slim = {"market": {k: [i["claim"] for i in market.get(k, [])] for k in ("size", "growth", "trends")},
            "competitors": [{"name": p["name"], "one_liner": p.get("one_liner"), "target": p.get("target_customers"),
                             "pricing": {k: p.get("pricing", {}).get(k) for k in ("model", "entry_price", "currency", "period")},
                             "features": [f["feature"] for f in p.get("features", [])],
                             "strengths": [s["point"] for s in p.get("strengths", [])],
                             "weaknesses": [w["point"] for w in p.get("weaknesses", [])],
                             "hn_mentions": (p.get("hn") or {}).get("mentions")} for p in profiles if not p.get("error")]}
    research = json.dumps(slim, ensure_ascii=False)
    out = client.chat_json([{"role": "user", "content": STRATEGY.format(idea=idea, region=region,
                                                                        research=research[:12000])}],
                           temperature=0.4, max_tokens=2500)
    # no new numbers: any figure in the strategy must already be in the verified research
    removed = []

    def keep(text: str, where: str) -> bool:
        ok, missing = supported(text, research)
        if not ok:
            removed.append({"where": where, "claim": str(text)[:200], "why": "number not in the research: " + ", ".join(missing[:4])})
        return ok

    out["executive_summary"] = [s for s in out.get("executive_summary") or [] if keep(s, "summary")]
    out["recommendations"] = [r for r in out.get("recommendations") or [] if isinstance(r, dict)
                              and keep(f"{r.get('action', '')} {r.get('why', '')}", "recommendations")]
    out["gaps"] = [g for g in out.get("gaps") or [] if isinstance(g, dict) and keep(f"{g.get('gap', '')} {g.get('why', '')}", "gaps")]
    sw = out.get("swot") or {}
    out["swot"] = {k: [s for s in sw.get(k) or [] if keep(s, f"swot {k}")] for k in ("strengths", "weaknesses", "opportunities", "threats")}
    out["positioning"] = [p for p in out.get("positioning") or [] if isinstance(p, dict) and p.get("name")]
    out["removed"] = removed
    return out
