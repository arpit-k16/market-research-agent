"""Streamlit UI for the Market Research Agent."""
from __future__ import annotations

import os
import queue
import threading
import time

import streamlit as st

try:  # Streamlit Cloud: secrets → env vars before settings are read
    for _k, _v in st.secrets.items():
        if isinstance(_v, (str, int, float)) and _k not in os.environ:
            os.environ[_k] = str(_v)
except Exception:
    pass

import pandas as pd  # noqa: E402

from mra import run, to_markdown  # noqa: E402
from mra.config import settings  # noqa: E402
from mra.groq_client import DailyQuotaError, GroqError  # noqa: E402

st.set_page_config(page_title="Market Research Agent", page_icon="📊", layout="wide")

EXAMPLES = {
    "📝 AI notes app for students": ("An AI note-taking app for college students that turns lectures into summaries and "
                                    "flashcards", "India", "Notion, Evernote"),
    "🍱 Healthy meal delivery": ("A subscription service delivering healthy home-style lunch boxes to office workers",
                                "Bengaluru, India", ""),
    "💸 Expense app for freelancers": ("A GST-ready invoicing and expense tracking app for Indian freelancers", "India",
                                      "Zoho Invoice"),
}


def _use_example(k):
    idea, region, known = EXAMPLES[k]
    st.session_state.update(idea=idea, region=region, known=known)


st.title("📊 Market Research Agent")
st.caption("Describe a product idea. A planner picks the competitors, analyst agents research each one in parallel "
           "(web search, their own pages, Wikipedia, Hacker News), and a strategist writes the gaps, SWOT and "
           "recommendations. Every figure must appear in the source it cites, or code removes it.")

with st.sidebar:
    st.header("Try an example")
    for k in EXAMPLES:
        st.button(k, width="stretch", on_click=_use_example, args=(k,))
    st.divider()
    n = st.slider("Competitors to research", 2, 6, settings.max_competitors)
    st.caption(f"Planner + strategist: `{settings.text_model}`  \nAnalysts: `{settings.profile_model}`  \n"
               "Search: DuckDuckGo · Wikipedia · Hacker News (free, no keys)")

idea = st.text_area("Product idea or market", key="idea", height=90,
                    placeholder="e.g. An AI note-taking app for college students")
c1, c2 = st.columns(2)
st.session_state.setdefault("region", "India")
region = c1.text_input("Region", key="region")
known = c2.text_input("Competitors you already know (optional, comma-separated)", key="known")

if not settings.groq_api_key:
    st.error("Add `GROQ_API_KEY` to `.env` (local) or the app's Secrets (Streamlit Cloud). It's free at console.groq.com/keys.")
    st.stop()


@st.cache_resource
def _run_lock():
    return threading.Lock()


if st.button("🔎 Research the market", type="primary", disabled=not (idea or "").strip()):
    lock = _run_lock()
    if not lock.acquire(blocking=False):
        st.warning("Another research run is in progress on this server. Please try again in a minute.")
        st.stop()
    events: queue.Queue = queue.Queue()
    box: dict = {}

    def worker():
        try:
            box["result"] = run(idea, region or "Global", [k.strip() for k in (known or "").split(",")], n,
                                on_event=lambda k, d: events.put((k, d)))
        except DailyQuotaError as exc:
            box["error"] = f"Groq's free daily limit was reached. Try again later. ({exc})"
        except (GroqError, ValueError) as exc:
            box["error"] = str(exc)
        except Exception as exc:  # keep the UI alive
            box["error"] = f"Unexpected error: {exc}"
        finally:
            lock.release()

    t0 = time.monotonic()
    th = threading.Thread(target=worker, daemon=True)
    th.start()
    with st.status("Researching…", expanded=True) as status:
        while th.is_alive() or not events.empty():
            try:
                kind, d = events.get(timeout=0.5)
            except queue.Empty:
                status.update(label=f"Researching… {time.monotonic() - t0:.0f} s")
                continue
            if kind == "stage" and d["status"] == "start":
                status.write(f"**{d['name']}…**")
            elif kind == "stage" and d.get("competitors"):
                status.write("🧭 Competitors: " + ", ".join(d["competitors"]))
            elif kind == "competitor" and d["status"] == "start":
                status.write(f"🔍 Analyst started on **{d['name']}**")
            elif kind == "competitor":
                status.write(f"❌ {d['name']}: {d['error']}" if d.get("error") else
                             f"✅ {d['name']}: {d['kept']} claims verified, {d['removed']} removed")
            elif kind == "wait":
                status.write(f"⏳ Waiting {d['seconds']} s for Groq's free-tier rate limit…")
        status.update(label=f"Done in {time.monotonic() - t0:.0f} s", state="complete" if "result" in box else "error",
                      expanded=False)
    if box.get("error"):
        st.error(box["error"])
    if box.get("result"):
        st.session_state["research"] = box["result"]

r = st.session_state.get("research")
if not r:
    st.info("Describe an idea (or pick an example) and click **Research the market**.")
    st.stop()

s = r.strategy
m1, m2, m3, m4 = st.columns(4)
m1.metric("Competitors", len([p for p in r.profiles if not p.get("error")]))
m2.metric("Sources read", r.sources)
m3.metric("Verified claims", r.kept)
m4.metric("Removed by fact-checker", len(r.removed))
st.download_button("⬇️ Download report (.md)", to_markdown(r), "market-research.md", "text/markdown")

t_sum, t_comp, t_charts, t_strat, t_check = st.tabs(["Summary", "Competitors", "Charts", "Strategy", "Fact-check"])

with t_sum:
    if r.plan.get("market_definition"):
        st.markdown(f"**Market:** {r.plan['market_definition']}")
    for b in s.get("executive_summary", []):
        st.markdown(f"- {b}")
    mk = r.market
    if any(mk.get(k) for k in ("size", "growth", "trends")):
        st.subheader("Market")
        for k, label in (("size", "📏 Size"), ("growth", "📈 Growth"), ("trends", "🌊 Trend")):
            for c in mk.get(k, []):
                st.markdown(f"{label}: {c['claim']} — [source]({c['url']})")
    else:
        st.caption("No market-size figure could be verified from the sources found.")
    rows = []
    for p in r.profiles:
        if p.get("error"):
            continue
        pr = p.get("pricing") or {}
        rows.append({"Competitor": p["name"], "Pricing model": pr.get("model") or "–",
                     "Entry price": (f"{pr.get('currency') or ''} {pr['entry_price']:g}/{pr.get('period') or ''}".strip()
                                     if isinstance(pr.get("entry_price"), (int, float)) else "not verified"),
                     "For": p.get("target_customers") or "–", "Verified features": len(p.get("features", [])),
                     "HN stories (12 mo)": (p.get("hn") or {}).get("mentions")})
    if rows:
        st.subheader("Comparison")
        st.dataframe(rows, hide_index=True, width="stretch")
    dims = r.plan.get("comparison_dimensions") or []
    if dims:
        mat = {p["name"]: {d: {True: "✅", False: "❌"}.get((p.get("dimension_support") or {}).get(d), "?") for d in dims}
               for p in r.profiles if not p.get("error")}
        st.caption("Feature matrix (from the analysts' reading of the sources; ? = not stated)")
        st.dataframe(pd.DataFrame(mat).T, width="stretch")

with t_comp:
    for p in r.profiles:
        with st.expander(f"{p['name']}" + (" — failed" if p.get("error") else ""), expanded=False):
            if p.get("error"):
                st.error(p["error"])
                continue
            st.markdown(p.get("one_liner") or "")
            if p.get("website"):
                st.markdown(f"🌐 {p['website']}")
            pr = p.get("pricing") or {}
            if pr.get("text"):
                st.markdown(f"💰 **Pricing:** {pr['text']} — [source]({pr.get('url')})")
            for f in p.get("features", []):
                st.markdown(f"- **{f['feature']}**: {f.get('detail', '')} ([source]({f['url']}))")
            cs, cw = st.columns(2)
            cs.markdown("**Strengths**")
            for x in p.get("strengths", []):
                cs.markdown(f"- {x['point']} ([src]({x['url']}))")
            cw.markdown("**Weaknesses**")
            for x in p.get("weaknesses", []):
                cw.markdown(f"- {x['point']} ([src]({x['url']}))")
            for f in p.get("facts", []):
                st.markdown(f"📌 {f['fact']} ([source]({f['url']}))")
            hn = p.get("hn") or {}
            if hn.get("top"):
                st.markdown("**On Hacker News**")
                for h in hn["top"][:3]:
                    st.markdown(f"- [{h['title']}]({h['url']}) · {h['points']} points")
            st.caption("Sources: " + " · ".join(f"[{x['n']}]({x['url']})" for x in p.get("sources", [])))

with t_charts:
    prices = [(p["name"], p["pricing"]["entry_price"], p["pricing"].get("currency")) for p in r.profiles
              if isinstance((p.get("pricing") or {}).get("entry_price"), (int, float))]
    curs = {c for _, _, c in prices}
    if prices and len(curs) == 1:
        st.subheader(f"Verified entry price ({curs.pop() or 'same currency'})")
        st.bar_chart(pd.DataFrame({"Entry price": {n_: v for n_, v, _ in prices}}), horizontal=True)
    elif prices:
        st.caption("Entry prices are in different currencies, so they are listed in the Summary table instead of charted.")
    hn = {p["name"]: (p.get("hn") or {}).get("mentions") for p in r.profiles if (p.get("hn") or {}).get("mentions") is not None}
    if hn:
        st.subheader("Hacker News stories in the last 12 months")
        st.bar_chart(pd.DataFrame({"Stories": hn}), horizontal=True)
    pos = [x for x in s.get("positioning", []) if isinstance(x.get("price_level"), (int, float))
           and isinstance(x.get("feature_breadth"), (int, float))]
    if pos:
        st.subheader("Positioning map (strategist's judgement, 1–5)")
        st.scatter_chart(pd.DataFrame(pos), x="price_level", y="feature_breadth", color="name", size=200)

with t_strat:
    if s.get("gaps"):
        st.subheader("Gaps and opportunities")
        for g in s["gaps"]:
            st.markdown(f"- **{g.get('gap')}** — {g.get('why', '')}")
    sw = s.get("swot") or {}
    if any(sw.values()):
        st.subheader("SWOT for your idea")
        a, b = st.columns(2)
        for col, k in ((a, "strengths"), (b, "weaknesses"), (a, "opportunities"), (b, "threats")):
            col.markdown(f"**{k.capitalize()}**")
            for x in sw.get(k, []):
                col.markdown(f"- {x}")
    if s.get("recommendations"):
        st.subheader("Recommendations")
        for i, x in enumerate(s["recommendations"], 1):
            st.markdown(f"{i}. **{x.get('action')}** — {x.get('why', '')}")

with t_check:
    st.markdown("Each claim must cite a source the agents actually fetched in this run, and every number in it must "
                "appear in that source. The strategist may not introduce numbers that aren't in the verified research.")
    if r.removed:
        st.dataframe([{"Where": x["where"], "Claim": x["claim"], "Why removed": x["why"]} for x in r.removed],
                     hide_index=True, width="stretch")
    else:
        st.success("Nothing had to be removed.")
    st.caption(f"{r.seconds} s · {r.tokens:,} tokens")
