"""Command line: python main.py "AI note-taking app for students" --region India --known "Notion,Evernote"."""
import argparse
from pathlib import Path

from mra import run, to_markdown


def main():
    ap = argparse.ArgumentParser(description="Market Research Agent")
    ap.add_argument("idea")
    ap.add_argument("--region", default="India")
    ap.add_argument("--known", default="", help="comma-separated competitors you already know")
    ap.add_argument("-n", type=int, default=None, help="number of competitors")
    ap.add_argument("-o", "--out", default="market-research.md")
    a = ap.parse_args()

    def log(kind, d):
        if kind == "stage" and d["status"] == "start":
            print(f"→ {d['name']}…")
        elif kind == "competitor" and d["status"] == "done":
            print(f"  {d['name']}: " + (d["error"] or f"{d['kept']} verified, {d['removed']} removed"))
        elif kind == "wait":
            print(f"  waiting {d['seconds']} s (rate limit)")

    r = run(a.idea, a.region, a.known.split(","), a.n, on_event=log)
    Path(a.out).write_text(to_markdown(r), encoding="utf-8")
    print(f"Saved {a.out} · {r.kept} verified claims · {len(r.removed)} removed · {r.seconds} s")


if __name__ == "__main__":
    main()
