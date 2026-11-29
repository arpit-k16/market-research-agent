# 📊 Market Research Agent

**Describe a product idea and get a cited competitor analysis, market snapshot, SWOT and go-to-market recommendations in a few minutes. Code checks every figure against the page it came from.**

[![Live demo](https://img.shields.io/badge/Live%20demo-Streamlit-FF4B4B?logo=streamlit&logoColor=white)](https://market-research-agent-arpit.streamlit.app)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![LLM](https://img.shields.io/badge/LLM-Groq%20gpt--oss-F55036)
![Cost](https://img.shields.io/badge/Cost-%240-success)
![Tests](https://img.shields.io/badge/tests-9%20passing-brightgreen)

> Project 5 of my Gen AI portfolio. Built on free tools only: Groq's free API, DuckDuckGo, Wikipedia, the Hacker News API and Streamlit Community Cloud.

---

## The problem

Early market research takes a founder or product manager days: find the competitors, open each pricing page, read reviews, try to find a market-size number, then turn it all into a strategy. Asking a chatbot is faster, but chatbots make up prices, user counts and market sizes, and they rarely tell you where a number came from.

## The solution

A team of agents does the legwork, and a code-level fact-checker keeps them honest:

```
                 ┌───────────────┐
   your idea ──► │   Planner     │  market definition, 4-6 real competitors,
                 │ gpt-oss-120b  │  comparison dimensions, market queries
                 └──────┬────────┘
        ┌───────────────┼────────────────┬─────────────────┐
        ▼               ▼                ▼                 ▼
 ┌────────────┐  ┌────────────┐   ┌────────────┐    ┌──────────────┐
 │ Analyst 1  │  │ Analyst 2  │ … │ Analyst N  │    │ Market sizer │   run in parallel
 │ gpt-oss-20b│  │            │   │            │    │              │
 └─────┬──────┘  └─────┬──────┘   └─────┬──────┘    └──────┬───────┘
       │  web search · pricing/official pages · Wikipedia · Hacker News
       ▼               ▼                ▼                  ▼
 ┌──────────────────────────────────────────────────────────────────┐
 │  Fact-checker (plain Python, no LLM)                             │
 │  • the cited source must have been fetched in this run           │
 │  • every number in the claim must appear in that source's text   │
 │  • failing claims are removed and listed, never "fixed"          │
 └──────────────────────────────┬───────────────────────────────────┘
                                ▼
                 ┌───────────────┐
                 │  Strategist   │  gaps, SWOT, positioning, recommendations
                 │ gpt-oss-120b  │  (may not add any number not in the research)
                 └───────────────┘
```

## What you get

| Tab | Contents |
|---|---|
| **Summary** | Executive summary, verified market size, growth and trends, comparison table, feature matrix |
| **Competitors** | One card per competitor: pricing with source, features, strengths, weaknesses, facts, top Hacker News stories |
| **Charts** | Verified entry prices (only when all are in one currency), Hacker News activity, positioning map |
| **Strategy** | Gaps and opportunities, SWOT for your idea, numbered recommendations |
| **Fact-check** | Every claim the checker removed, and why |
| **Export** | The full report as Markdown, with source links |

## Why you can trust the output

The model is never asked to grade itself. Python does the checking:

1. **Sources are numbered.** Each analyst sees only `[1] … [9]` sources that the tools actually downloaded. Each claim must name one.
2. **Citations are checked.** If a claim cites a source that wasn't fetched, it's removed.
3. **Numbers are checked.** Prices, percentages, user counts, years and market sizes in a claim must appear in the cited page's text (`₹1,499` matches `1499`). If they don't, the claim is removed.
4. **The strategist can't add numbers.** Any figure in the summary, gaps, SWOT or recommendations must already be in the verified research.
5. **Prices aren't charted across currencies.** That would be a misleading comparison.

The test suite includes an end-to-end run where an analyst invents a `$99` price and a "100 million users" claim. Both are removed, and the report lists why.

## Tech stack

| Layer | Choice |
|---|---|
| LLMs | Groq `openai/gpt-oss-120b` (planner, strategist) and `openai/gpt-oss-20b` (analysts), called through the OpenAI-compatible REST API with `requests` |
| Search | `ddgs` (DuckDuckGo), run in a child process so a crash or hang costs one query instead of the app |
| Sources | Official and pricing pages (HTML and PDF), Wikipedia REST API with an entity-match check, Hacker News Algolia API |
| Concurrency | `ThreadPoolExecutor` fan-out, with a shared search lock to stay polite |
| Rate limits | Waits for the delay Groq states on HTTP 429, and stops cleanly on the daily quota |
| UI | Streamlit, with live progress from a background thread and built-in charts |

## Run it locally

```bash
git clone https://github.com/arpit-k16/market-research-agent.git
cd market-research-agent
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # then paste your free key from https://console.groq.com/keys
streamlit run app.py
```

From the command line:

```bash
python main.py "AI note-taking app for college students" --region India --known "Notion,Evernote"
```

Tests run offline, with no key needed:

```bash
pytest -q
```

## Deploy on Streamlit Community Cloud (free)

1. Fork this repo, then go to [share.streamlit.io](https://share.streamlit.io) and click **Create app**.
2. Pick the repo, branch `main` and file `app.py`. Under **Advanced settings**, choose Python 3.12.
3. In **Secrets**, add `GROQ_API_KEY = "gsk_..."`.

## Project layout

```
mra/
  sources.py    web search, page fetch (HTML/PDF), Wikipedia, Hacker News, Evidence store
  agents.py     planner, competitor analyst (parallel), market sizer, strategist
  verify.py     figure extraction and the Grounder fact-checker
  pipeline.py   run() orchestration and the Markdown report
  groq_client.py, config.py
app.py          Streamlit UI
main.py         CLI
tests/          offline tests with a fake LLM and fake search
```

## Limitations

- Free search sometimes returns thin results for niche or very local markets. When that happens, the report says a figure couldn't be verified instead of guessing.
- The checker confirms that a number appears in its source. It can't tell whether the source itself is right, so the links are there for you to open.
- The positioning map shows the strategist's judgement (1–5 scales), and it's labelled that way.
- Groq's free tier has per-minute and daily limits. A run uses roughly 25–40k tokens.

## License

MIT © Arpit Kumar
