#!/usr/bin/env python3
"""Probe: what does the "claude" artefact kind actually consist of?

CLAUDE.md (a declaration an author writes) and .claude/ (a tool's state dir,
sometimes committed with nothing but settings.local.json) are very different
evidence, and the level screen's single regex conflates them. This samples
single-kind "claude" repos and records which paths matched, so the evidence rule
can be tightened on evidence rather than taste.

API only, no clones. Output: data/claude_artifact_probe.csv
"""
import csv
import json
import os
import random
import subprocess
import sys

CLAUDE_MD = ("CLAUDE.md", "claude.md")
KIND_RE = {"md": "CLAUDE.md", "dir": ".claude/"}


def gh(args, retries=3):
    import time
    for i in range(retries):
        out = subprocess.run(["gh"] + args, capture_output=True, text=True)
        if out.returncode == 0:
            try:
                return json.loads(out.stdout)
            except json.JSONDecodeError:
                return None
        if "rate limit" in out.stderr.lower():
            time.sleep(10 * (i + 1))
            continue
        return None
    return None


def probe(full):
    meta = gh(["api", f"repos/{full}"])
    if not meta:
        return None
    branch = meta.get("default_branch", "main")
    tree = gh(["api", f"repos/{full}/git/trees/{branch}?recursive=1"])
    if not tree or "tree" not in tree:
        return None
    paths = [t["path"] for t in tree["tree"] if t.get("type") == "blob"]
    md = [p for p in paths if os.path.basename(p).lower() == "claude.md"]
    cdir = [p for p in paths if p == ".claude" or p.startswith(".claude/")]
    sub = sorted({p.split("/")[1] for p in cdir if p.count("/") >= 2})
    # is there anything in .claude/ beyond settings/state?
    substantive = [p for p in cdir if p.split("/")[-1].lower() not in
                   ("settings.local.json", "settings.json", ".gitignore")]
    return {
        "repo": full,
        "has_md": int(bool(md)),
        "md_path": md[0] if md else "",
        "has_dir": int(bool(cdir)),
        "dir_files": len(cdir),
        "dir_subdirs": "|".join(sub),
        "dir_substantive": int(bool(substantive)),
        "dir_sample": "|".join(cdir[:4]),
    }


def main():
    rows = list(csv.DictReader(open("data/lang_screen.csv")))
    single = [r for r in rows
              if not r["bot"] and len([k for k in r["artifacts"].split("|") if k]) == 1
              and r["artifacts"].strip() == "claude"]
    rng = random.Random(20261130)
    per_lang = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    sample = []
    for lang in ("typescript", "javascript", "rust", "java"):
        sub = [r for r in single if r["language"] == lang]
        rng.shuffle(sub)
        sample += sub[:per_lang]
    out = "data/claude_artifact_probe.csv"
    fields = ["language", "repo", "has_md", "md_path", "has_dir", "dir_files",
              "dir_subdirs", "dir_substantive", "dir_sample"]
    done = set()
    if os.path.exists(out):
        done = {r["repo"] for r in csv.DictReader(open(out))}
    print(f"single-kind claude repos: {len(single)}; probing {len(sample)}", flush=True)
    with open(out, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        if not done:
            w.writeheader()
        for r in sample:
            if r["repo"] in done:
                continue
            rec = probe(r["repo"])
            if not rec:
                print(f"  FAIL {r['repo']}", flush=True)
                continue
            rec["language"] = r["language"]
            w.writerow(rec)
            f.flush()
            print(f"  {rec['language']:11s} md={rec['has_md']} dir={rec['has_dir']}"
                  f"({rec['dir_files']}) sub={rec['dir_subdirs']!r} {rec['repo']}", flush=True)


if __name__ == "__main__":
    main()
