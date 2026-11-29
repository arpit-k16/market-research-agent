"""Offline tests: no network, no API key. Search, HTTP and the LLM are faked."""
import json
import subprocess
import types

import pytest

from mra import agents, pipeline, sources
from mra.sources import Evidence, html_to_text, norm_url, web_search
from mra.verify import Grounder, figures, supported


# ---------------------------------------------------------------- verify
def test_figures_ignore_small_bare_counts():
    assert figures("3 plans, $12 per month, 40% cheaper, founded 2013") == ["12", "40", "2013"]
    assert figures("₹1,499/year") == ["1499"]


def test_supported_requires_numbers_in_source():
    ok, missing = supported("Pro costs $12/month", "Pro plan: $12 per user per month")
    assert ok and not missing
    ok, missing = supported("Pro costs $15/month", "Pro plan: $12 per user per month")
    assert not ok and missing == ["15"]


def test_grounder_rejects_unfetched_source_and_wrong_figure():
    ev = Evidence()
    ev.add("https://notion.so/pricing", "Plus plan $10 per seat per month")
    g = Grounder(ev, [{"n": 1, "url": "https://www.notion.so/pricing/"}, {"n": 2, "url": "https://made-up.com"}])
    kept = g.filter([{"point": "Plus is $10", "source": 1}, {"point": "Plus is $8", "source": 1},
                     {"point": "Loved by users", "source": 2}, {"point": "no source"}], "point", "strengths")
    assert [k["point"] for k in kept] == ["Plus is $10"]
    assert len(g.removed) == 3


# ---------------------------------------------------------------- sources
def test_norm_url_and_html_to_text():
    assert norm_url("https://www.Example.com/a/") == norm_url("example.com/a")
    html = "<script>x()</script><p>This sentence is long enough to keep as text.</p><p>short</p>"
    assert html_to_text(html) == "This sentence is long enough to keep as text."


def test_web_search_parses_child_output_and_records_evidence():
    def runner(cmd, **kw):
        out = json.dumps([{"title": "T", "href": "https://a.com/x", "body": "Price $9"}])
        return types.SimpleNamespace(returncode=0, stdout="noise\n" + out)

    ev = Evidence()
    res = web_search("q", ev=ev, gap=0, runner=runner)
    assert res == [{"title": "T", "url": "https://a.com/x", "snippet": "Price $9"}]
    assert "$9" in ev.text_for("a.com/x")


def test_web_search_survives_crash_and_timeout():
    assert web_search("q", gap=0, runner=lambda *a, **k: types.SimpleNamespace(returncode=139, stdout="")) == []

    def slow(*a, **k):
        raise subprocess.TimeoutExpired("x", 1)

    assert web_search("q", gap=0, runner=slow) == []


# ---------------------------------------------------------------- end to end with fakes
class FakeClient:
    """Returns canned JSON per prompt type; one profile invents a price to prove it gets removed."""

    def __init__(self):
        self.usage = types.SimpleNamespace(total_tokens=1234)

    def chat_json(self, messages, **kw):
        p = messages[0]["content"]
        if p.startswith("You are planning"):
            return {"market_definition": "Note-taking apps", "competitors": [{"name": "Notion"}, {"name": "Evernote"}],
                    "market_queries": ["note apps market size"], "comparison_dimensions": ["AI", "Offline"]}
        if p.startswith("You are a competitor analyst"):
            name = "Notion" if '"Notion"' in p else "Evernote"
            price = 10 if name == "Notion" else 99          # Evernote's 99 is invented
            return {"name": name, "one_liner": f"{name} app",
                    "pricing": {"model": "freemium", "entry_price": price, "currency": "USD", "period": "month",
                                "text": f"Paid plan ${price}/month", "source": 1},
                    "features": [{"feature": "AI", "detail": "AI assistant", "source": 1}],
                    "strengths": [{"point": "Popular with 100 million users", "source": 1}],
                    "weaknesses": [], "facts": []}
        if p.startswith("Summarise the market"):
            return {"size": [{"claim": "Market worth $5 billion in 2024", "source": 1}], "growth": [], "trends": []}
        return {"executive_summary": ["Notion leads at $10", "Grab 30% share fast"],
                "positioning": [{"name": "Notion", "price_level": 3, "feature_breadth": 5}],
                "gaps": [{"gap": "Offline-first", "why": "neither stresses it"}],
                "swot": {"strengths": ["Simple"], "weaknesses": [], "opportunities": [], "threats": []},
                "recommendations": [{"action": "Launch free tier", "why": "both are freemium"}]}


def fake_search(query, n=None, ev=None, **kw):
    name = query.split()[0]
    url = f"https://{name.lower()}.com/pricing"
    text = {"Notion": "Plus plan $10 per month. 100 million users.", "Evernote": "Personal plan $14.99 per month."}.get(
        name, "The note apps market was $5 billion in 2024.")
    if ev is not None:
        ev.add(url, text, name)
    return [{"title": name, "url": url, "snippet": text}]


def test_run_end_to_end_removes_invented_figures(monkeypatch):
    monkeypatch.setattr(agents, "web_search", fake_search)
    monkeypatch.setattr(agents, "fetch_page", lambda url, ev=None, **k: "")
    monkeypatch.setattr(agents, "wikipedia", lambda name, ev=None, **k: None)
    monkeypatch.setattr(agents, "hacker_news", lambda name, ev=None, **k: {"mentions": 7, "top": []})
    events = []
    r = pipeline.run("AI note-taking app for students", "India", client=FakeClient(), on_event=lambda k, d: events.append(k))

    notion, evernote = r.profiles
    assert notion["pricing"]["entry_price"] == 10 and notion["pricing"]["url"]
    assert evernote["pricing"]["entry_price"] is None                 # invented $99 removed
    assert evernote["strengths"] == []                                # "100 million" not in Evernote's source
    assert r.market["size"][0]["claim"].startswith("Market worth $5 billion")
    assert "Grab 30% share fast" not in r.strategy["executive_summary"]   # strategist may not invent numbers
    assert "Notion leads at $10" in r.strategy["executive_summary"]
    assert any("Evernote" in x["where"] for x in r.removed)

    md = pipeline.to_markdown(r)
    assert "## Removed by the fact-checker" in md and "USD 10/month" in md
    assert "stage" in events and "competitor" in events


def test_one_failing_competitor_does_not_sink_the_run(monkeypatch):
    monkeypatch.setattr(agents, "profile", lambda c, name, dims, ev: (_ for _ in ()).throw(RuntimeError("boom"))
                        if name == "Bad" else {"name": name, "kept": 1, "removed": []})
    out = agents.profile_all(None, ["Good", "Bad"], [], Evidence(), workers=2)
    assert out[0]["name"] == "Good" and "boom" in out[1]["error"]


def test_empty_idea_rejected():
    with pytest.raises(ValueError):
        pipeline.run("  ", client=FakeClient())
