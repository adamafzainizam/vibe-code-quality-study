#!/usr/bin/env python3
"""How strong is the tooling-artefact evidence, per repo?

The language screen stops at "does any AI-tooling path exist", which cannot tell a
CLAUDE.md an author wrote for this codebase from a generic template, or from a
bare committed .claude/settings.local.json. That distinction decides the arm
definition, so it is measured rather than assumed.

For every repo the screen called tier=artifact, this records
  - which artefacts exist in the committed tree (recomputed, one trees call)
  - whether an instruction FILE exists at all, versus only a tool state directory
  - for the instruction file: its length, whether it carries the tool's own /init
    header, and whether it names something specific to this repo (the repo slug,
    or a top-level source directory) as opposed to generic template text.

Output: data/artifact_strength.csv (resumable).

Usage:
    export GITHUB_TOKEN=$(gh auth token)
    .venv/bin/python scripts/artifact_strength.py
"""
import base64
import csv
import json
import os
import re
import subprocess
import sys
import time

ARTIFACTS = {
    "cursor": r"(^|/)\.cursorrules$|(^|/)\.cursor(/|$)|(^|/)\.cursorignore$",
    "claude": r"(^|/)CLAUDE\.md$|(^|/)\.claude(/|$)",
    "copilot": r"(^|/)\.github/copilot-instructions\.md$",
    "windsurf": r"(^|/)\.windsurf(rules)?(/|$)",
    "aider": r"(^|/)\.aider(\.conf\.yml|\.ignore|rc)?$",
    "cline_roo": r"(^|/)\.clinerules(/|$)|(^|/)\.roo(/|$)|(^|/)\.kilocode(/|$)",
    "continue": r"(^|/)\.continue(/|$)|(^|/)\.continuedev(/|$)",
    "specstory": r"(^|/)\.specstory(/|$)",
    "mcp": r"(^|/)\.mcp\.json$|(^|/)mcp-config\.json$",
}
ART_RE = {k: re.compile(v, re.IGNORECASE) for k, v in ARTIFACTS.items()}

# Where each tool keeps its written instructions. A tool's legacy single file and
# its modern rules directory both count: .cursorrules is the old Cursor format and
# .cursor/rules/*.mdc the current one, so looking only for the file understates.
INSTR_PATHS = {
    "claude": [r"(^|/)CLAUDE\.md$"],
    "cursor": [r"(^|/)\.cursorrules$", r"^\.cursor/rules/.+\.(md|mdc|mdr)$"],
    "copilot": [r"(^|/)\.github/copilot-instructions\.md$",
                r"(^|/)\.github/instructions/.+\.md$"],
    "windsurf": [r"(^|/)\.windsurfrules$", r"(^|/)\.windsurf/rules/.+\.md$"],
    "cline_roo": [r"(^|/)\.clinerules$", r"(^|/)\.clinerules/.+\.md$",
                  r"(^|/)\.roo/rules/.+\.md$"],
    "aider": [r"(^|/)\.aider\.conf\.yml$"],
}
INSTR_RE = {k: [re.compile(p, re.IGNORECASE) for p in v] for k, v in INSTR_PATHS.items()}
INIT_HEADER = re.compile(r"this file provides guidance to claude code", re.IGNORECASE)
GENERIC = re.compile(r"\{\{|<project|\byour[ _-]project\b|\bYOUR_PROJECT_NAME\b|"
                     r"\bexample\.com\b|\bfill (this|in)\b|\bTODO: (describe|add)\b",
                     re.IGNORECASE)
STATE_ONLY = {"settings.local.json", "settings.json", ".gitignore", "config.json"}

FIELDS = ["language", "repo", "kinds", "n_kinds", "has_instr_file", "instr_kind",
          "instr_path", "instr_chars", "init_header", "repo_named", "generic_marker",
          "code_blocks", "headings", "dir_subdirs", "dir_substantive", "first_line"]


def gh(args, retries=3):
    for i in range(retries):
        out = subprocess.run(["gh"] + args, capture_output=True, text=True)
        if out.returncode == 0:
            try:
                return json.loads(out.stdout)
            except json.JSONDecodeError:
                return None
        if "rate limit" in out.stderr.lower() or "secondary" in out.stderr.lower():
            time.sleep(8 * (i + 1))
            continue
        return None
    return None


def fetch_text(full, path):
    data = gh(["api", f"repos/{full}/contents/{path}"])
    if not isinstance(data, dict) or "content" not in data:
        return None
    try:
        return base64.b64decode(data["content"]).decode("utf-8", errors="ignore")
    except Exception:
        return None


def analyse(full, lang, paths):
    kinds = sorted({k for k, rx in ART_RE.items() for p in paths if rx.search(p)})
    row = {"language": lang, "repo": full, "kinds": "|".join(kinds), "n_kinds": len(kinds),
           "has_instr_file": 0, "instr_kind": "", "instr_path": "", "instr_chars": 0,
           "init_header": 0, "repo_named": 0, "generic_marker": 0, "code_blocks": 0,
           "headings": 0, "dir_subdirs": "", "dir_substantive": 0, "first_line": ""}
    # .claude/ (or any tool dir) contents, so a bare state dir is visible
    cdir = [p for p in paths if p.startswith(".claude/")]
    if cdir:
        sub = sorted({p.split("/")[1] for p in cdir if p.count("/") >= 2})
        substantive = [p for p in cdir if os.path.basename(p).lower() not in STATE_ONLY]
        row["dir_subdirs"] = "|".join(sub)
        row["dir_substantive"] = int(bool(substantive))
    for kind, patterns in INSTR_RE.items():
        if kind not in kinds:
            continue
        cands = [p for p in paths if any(rx.search(p) for rx in patterns)]
        if not cands:
            continue
        cands.sort(key=lambda p: (p.count("/"), len(p)))
        text = fetch_text(full, cands[0])
        if text is None:
            continue
        # a rules directory holds many small files; measure the whole set
        if len(cands) > 1:
            for extra in cands[1:6]:
                more = fetch_text(full, extra)
                if more:
                    text += "\n" + more
        slug = full.split("/")[-1]
        tokens = [t for t in re.split(r"[-_.]", slug.lower()) if len(t) >= 4]
        tops = sorted({p.split("/")[0].lower() for p in paths if p.count("/") >= 1
                       and not p.startswith(".")})
        hay = text.lower()
        named = any(t in hay for t in tokens) or any(
            t in hay for t in tops if len(t) >= 4 and t not in ("src", "docs", "test", "tests", "app", "lib"))
        row.update(has_instr_file=1, instr_kind=kind, instr_path=cands[0],
                   instr_chars=len(text), init_header=int(bool(INIT_HEADER.search(text))),
                   repo_named=int(named), generic_marker=int(bool(GENERIC.search(text))),
                   code_blocks=text.count("```"),
                   headings=len(re.findall(r"^#{1,6} ", text, re.MULTILINE)),
                   first_line=(text.strip().splitlines() or [""])[0][:120])
        break
    return row


def main():
    src = "data/lang_screen.csv"
    out = "data/artifact_strength.csv"
    rows = [r for r in csv.DictReader(open(src)) if r["tier"] == "artifact"]
    done = set()
    if os.path.exists(out):
        done = {r["repo"] for r in csv.DictReader(open(out))}
        print(f"resuming: {len(done)} already measured", flush=True)
    print(f"artifact-tier repos: {len(rows)}, to do: {len(rows) - len(done)}", flush=True)
    new = not os.path.exists(out)
    with open(out, "a" if not new else "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        if new:
            w.writeheader()
        for i, r in enumerate(rows, 1):
            if r["repo"] in done:
                continue
            tree = gh(["api", f"repos/{r['repo']}/git/trees/HEAD?recursive=1"])
            if not tree or "tree" not in tree:
                print(f"  FAIL tree {r['repo']}", flush=True)
                continue
            paths = [t["path"] for t in tree["tree"] if t.get("type") == "blob"]
            rec = analyse(r["repo"], r["language"], paths)
            w.writerow(rec)
            f.flush()
            if i % 10 == 0 or rec["has_instr_file"] == 0:
                print(f"  [{i}/{len(rows)}] {rec['kinds']:12s} instr={rec['has_instr_file']}"
                      f" chars={rec['instr_chars']:6d} named={rec['repo_named']} {r['repo']}",
                      flush=True)
    print("done", flush=True)


if __name__ == "__main__":
    main()
