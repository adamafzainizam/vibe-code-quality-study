#!/usr/bin/env python3
"""Collect the control arm for the multi-language rebuild.

The control definition is an absence claim, so it has to be tested with the same
instrument as the treatment arm, not a weaker one:

  no bot/agent contributor, no AI mention in the README, and no AI tooling
  artefact anywhere in the committed tree.

The artefact sweep is the part the Python run lacked (collect_controls.py rejected
unlicensed repos and never scanned trees for tooling), and re-measuring it here also
gives the contamination base rate for these languages: how many repos that pass the
traditional filter still carry an AI trace.

Sourcing is language x month slices on created date, with no AI vocabulary in the
query, so the query itself cannot bias the sample toward either arm.

Every examined repo is persisted with a verdict and a reason. Rejected rows are the
denominator for the rejection-rate and contamination report; they are not candidates.

Usage:
    export GITHUB_TOKEN=$(gh auth token)
    .venv/bin/python scripts/collect_controls_multi.py \
        --languages typescript,javascript,rust,java --per-lang 800
"""
import argparse
import base64
import csv
import os
import re
import sys
import time

import screen_languages as S

FIELDS = ["language", "repo", "stars", "size_kb", "created", "license", "n_src",
          "artifacts", "weak_artifacts", "bot", "readme_ai", "verdict", "reason", "query"]

# Months from 2024-01 to 2026-11, so controls can be matched to the AI arm's age mix
# one month at a time rather than hoping a single query spans it.
MONTHS = [(y, m) for y in (2024, 2025, 2026) for m in range(1, 13)]
MONTHS = [(y, m) for y, m in MONTHS if (y, m) <= (2026, 11)]

# Weak traces are recorded but do not by themselves exclude: a bare AGENTS.md or a
# prompts/ directory is evidence of agent use in some teams and of nothing in others.
WEAK_ARTIFACT_RE = re.compile(r"(^|/)AGENTS\.md$|(^|/)prompts?(/|$)|(^|/)\.ai(/|$)")


def readme_ai(full):
    data = S.gh(["api", f"repos/{full}/readme"])
    if not isinstance(data, dict) or "content" not in data:
        return 0
    try:
        text = base64.b64decode(data["content"]).decode("utf-8", errors="ignore")
    except Exception:
        return 0
    return int(bool(S.AI_MENTION_RE.search(text[:6000])))


def check(repo, lang, query):
    full = repo["full_name"]
    row = {"language": lang, "repo": full, "stars": repo["stargazers_count"],
           "size_kb": repo["size"], "created": repo["created_at"][:10],
           "license": ((repo.get("license") or {}).get("spdx_id") or "none").lower(),
           "n_src": -1, "artifacts": "", "weak_artifacts": "", "bot": "",
           "readme_ai": "", "verdict": "reject", "reason": "", "query": query}
    if not (50 <= repo["size"] <= 50000):
        row["reason"] = "size-out"
        return row
    tree = S.gh(["api", f"repos/{full}/git/trees/HEAD?recursive=1"])
    if not tree or "tree" not in tree:
        row["reason"] = "tree-failed"
        return row
    paths = [t["path"] for t in tree["tree"] if t.get("type") == "blob"]
    paths = [p for p in paths if not S.EXCLUDE_DIR.search(p)]
    src = [p for p in paths if p.endswith(S.SRC_EXT[lang])]
    row["n_src"] = len(src)
    if len(src) < 5:
        row["reason"] = "too-few-src"
        return row
    strong = sorted({k for k, rx in S.ART_RE.items() for p in paths if rx.search(p)})
    weak = sorted({p for p in paths if WEAK_ARTIFACT_RE.search(p)})[:3]
    row["artifacts"] = "|".join(strong)
    row["weak_artifacts"] = "|".join(weak)
    if strong:
        row["reason"] = "ai-artifact"
        return row
    contribs = S.gh(["api", f"repos/{full}/contributors?per_page=30"])
    bots = []
    if isinstance(contribs, list):
        bots = sorted({c.get("login", "") for c in contribs
                       if S.BOT_RE.match(c.get("login", ""))})
    row["bot"] = "|".join(bots)
    if bots:
        row["reason"] = "bot-contributor"
        return row
    row["readme_ai"] = readme_ai(full)
    if row["readme_ai"]:
        row["reason"] = "readme-ai-mention"
        return row
    row["verdict"] = "accept"
    row["reason"] = "clean"
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--languages", default="typescript,javascript,rust,java")
    ap.add_argument("--per-lang", type=int, default=800,
                    help="stop after this many ACCEPTED controls per language")
    ap.add_argument("--out", default="data/controls_multi.csv")
    ap.add_argument("--months-back", type=int, default=35,
                    help="how many monthly slices to walk (newest first)")
    args = ap.parse_args()

    rows = []
    seen = set()
    if os.path.exists(args.out):
        rows = list(csv.DictReader(open(args.out)))
        seen = {r["repo"] for r in rows}
        print(f"resuming: {len(rows)} rows, "
              f"{sum(1 for r in rows if r['verdict']=='accept')} accepted", flush=True)

    months = list(reversed(MONTHS))[:args.months_back]
    for lang in [x.strip() for x in args.languages.split(",") if x.strip()]:
        accepted = sum(1 for r in rows if r["language"] == lang and r["verdict"] == "accept")
        print(f"\n== {lang}: target {args.per_lang} accepted controls "
              f"({accepted} on disk)", flush=True)
        for y, m in months:
            if accepted >= args.per_lang:
                break
            q = f"language:{lang} created:{y}-{m:02d}-01..{y}-{m:02d}-28 stars:1..50"
            for page in (1, 2):
                if accepted >= args.per_lang:
                    break
                data = S.gh(["api", "-X", "GET", "search/repositories",
                             "-f", f"q={q}", "-f", "per_page=100", "-f", f"page={page}"])
                items = (data or {}).get("items", [])
                if not items:
                    break
                for repo in items:
                    if accepted >= args.per_lang:
                        break
                    if repo.get("fork") or repo["full_name"] in seen:
                        continue
                    seen.add(repo["full_name"])
                    if len(rows) and len(rows) % 40 == 0:
                        S.rate_budget()
                    rec = check(repo, lang, q)
                    rows.append(rec)
                    if rec["verdict"] == "accept":
                        accepted += 1
                        print(f"  [{lang}] accept  {rec['repo']}", flush=True)
                    tmp = args.out + ".tmp"
                    with open(tmp, "w", newline="") as f:
                        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
                        w.writeheader()
                        w.writerows(rows)
                    os.replace(tmp, args.out)
                time.sleep(2)
        print(f"  {lang}: {accepted} accepted", flush=True)

    print("\n=== control collection ===")
    for lang in [x.strip() for x in args.languages.split(",") if x.strip()]:
        sub = [r for r in rows if r["language"] == lang]
        acc = sum(1 for r in sub if r["verdict"] == "accept")
        reasons = {}
        for r in sub:
            if r["verdict"] != "accept":
                reasons[r["reason"]] = reasons.get(r["reason"], 0) + 1
        print(f"  {lang:11s} examined {len(sub):5d}  accepted {acc:5d}  rejections {reasons}")


if __name__ == "__main__":
    main()
