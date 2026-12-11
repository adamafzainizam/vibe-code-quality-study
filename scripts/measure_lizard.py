#!/usr/bin/env python3
"""Stage A for the multi-language rebuild: clone each repo, measure lizard metrics.

Arm-blind by construction: the input is a list of (language, repo) pairs with no arm
column, and the output is keyed by repo alone. The arm mapping is joined later in the
statistics step, so a mistake here cannot leak into a comparison.

Only the repo's own source language is measured (.ts/.tsx for TypeScript, .js/.jsx/
.mjs/.cjs for JavaScript, .rs, .java), with vendored and generated directories skipped,
so a polyglot repository does not skew its language's numbers.

Metrics per repo (lizard, language-agnostic):
  n_files, nloc, n_functions, avg_nloc, avg_ccn, max_ccn,
  pct_func_cc_gt_10, avg_tokens_per_func, pct_func_over_50_nloc

Resumable: repos already recorded with status ok or a permanent failure are skipped.
Usage:
    .venv/bin/python scripts/measure_lizard.py --repos data/repos_to_measure.csv \
        --out data/lizard_raw.csv
"""
import argparse
import csv
import os
import re
import shutil
import subprocess
import sys
import time

import lizard

CACHE = ".lizard-cache"

SRC_EXT = {
    "typescript": (".ts", ".tsx"),
    "javascript": (".js", ".jsx", ".mjs", ".cjs"),
    "rust": (".rs",),
    "java": (".java",),
}

# Skip anything vendored, generated or checked in from a dependency tree.
SKIP_DIR = re.compile(
    r"(^|/)(\.git|node_modules|dist|build|target|out|vendor|third_party|"
    r"\.venv|venv|site-packages|\.next|\.nuxt|coverage|__pycache__|\.lizard-cache)(/|$)")
# Generated or minified files inflate size and complexity without human authorship.
SKIP_FILE = re.compile(r"(\.min\.js|\.bundle\.js|-lock\.json|\.d\.ts|\.generated\.|_generated\.)",
                       re.IGNORECASE)

FIELDS = ["repo", "language", "status", "n_files", "nloc", "n_functions",
          "avg_nloc", "avg_ccn", "max_ccn", "pct_func_cc_gt_10",
          "avg_tokens_per_func", "pct_func_over_50_nloc", "note"]


def clone(full, dest):
    if os.path.isdir(dest):
        shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    r = subprocess.run(["git", "clone", "--depth", "1", "--quiet", "--no-tags",
                        f"https://github.com/{full}.git", dest],
                       capture_output=True, text=True, timeout=300)
    return r.returncode == 0, r.stderr.strip()[:200]


def source_files(root, lang):
    exts = SRC_EXT[lang]
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root)
        rel = "" if rel == "." else rel
        dirnames[:] = [d for d in dirnames
                       if not SKIP_DIR.search((rel + "/" + d).lstrip("/"))]
        for fn in filenames:
            if not fn.endswith(exts) or SKIP_FILE.search(fn):
                continue
            p = os.path.join(dirpath, fn)
            if os.path.getsize(p) > 2_000_000:
                continue
            out.append(p)
    return sorted(out)


def measure(root, lang):
    files = source_files(root, lang)
    if not files:
        return {"status": "no-source", "n_files": 0, "note": "no matching source files"}
    nloc = funcs = 0
    ccns, nlocs, toks = [], [], []
    for p in files:
        try:
            fi = lizard.analyze_file(p)
        except Exception as exc:  # a parse failure on one file must not kill the repo
            print(f"      parse fail {p}: {exc}", flush=True)
            continue
        nloc += fi.nloc
        for f in fi.function_list:
            funcs += 1
            ccns.append(f.cyclomatic_complexity)
            nlocs.append(f.nloc)
            toks.append(f.token_count)
    if funcs == 0:
        return {"status": "no-functions", "n_files": len(files), "nloc": nloc,
                "n_functions": 0, "note": "source present, no functions parsed"}
    mean = lambda xs: sum(xs) / len(xs)
    return {
        "status": "ok",
        "n_files": len(files),
        "nloc": nloc,
        "n_functions": funcs,
        "avg_nloc": round(mean(nlocs), 3),
        "avg_ccn": round(mean(ccns), 3),
        "max_ccn": max(ccns),
        "pct_func_cc_gt_10": round(100.0 * sum(1 for c in ccns if c > 10) / funcs, 3),
        "avg_tokens_per_func": round(mean(toks), 3),
        "pct_func_over_50_nloc": round(100.0 * sum(1 for n in nlocs if n > 50) / funcs, 3),
        "note": "",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repos", required=True, help="CSV with language,repo columns")
    ap.add_argument("--out", default="data/lizard_raw.csv")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    todo = list(csv.DictReader(open(args.repos)))
    done = set()
    if os.path.exists(args.out):
        done = {r["repo"] for r in csv.DictReader(open(args.out))
                if r["status"] in ("ok", "no-source", "no-functions", "clone-failed")}
        print(f"resuming: {len(done)} repos already measured", flush=True)
    if args.limit:
        todo = todo[:args.limit]

    new = not os.path.exists(args.out)
    t0 = time.time()
    with open(args.out, "a" if not new else "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        if new:
            w.writeheader()
        for i, r in enumerate(todo, 1):
            full, lang = r["repo"], r["language"]
            if full in done:
                continue
            dest = os.path.join(CACHE, full.replace("/", "__"))
            ok, err = clone(full, dest)
            if not ok:
                rec = {"repo": full, "language": lang, "status": "clone-failed",
                       "note": err}
            else:
                rec = {"repo": full, "language": lang, **measure(dest, lang)}
                shutil.rmtree(dest, ignore_errors=True)
            w.writerow(rec)
            f.flush()
            if i % 10 == 0 or rec["status"] != "ok":
                el = time.time() - t0
                print(f"  [{i}/{len(todo)}] {rec['status']:12s} "
                      f"files={rec.get('n_files','-')!s:>5s} "
                      f"funcs={rec.get('n_functions','-')!s:>5s} "
                      f"ccn={rec.get('avg_ccn','-')!s:>6s} {full} ({el:.0f}s)", flush=True)
    print("done", flush=True)


if __name__ == "__main__":
    main()
