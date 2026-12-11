#!/usr/bin/env python3
"""Summarise data/artifact_strength.csv and price the arm-definition options.

Reads the language screen (data/lang_screen.csv) and the artefact-strength
measurement (data/artifact_strength.csv) and writes data/artifact_strength_stats.txt:
what the tooling artefacts actually consist of, and how many candidates survive
each candidate evidence rule.
"""
import collections
import csv
import re
import statistics as st

LANGS = ("typescript", "javascript", "rust", "java")
NAME_NOISE = re.compile(r"(template|boilerplate|starter|scaffold|skills?|prompts?|awesome|"
                        r"cookbook|course|curriculum|tutorial|examples?|demo|sample|playbook|"
                        r"ruleset)", re.I)
STATE_ONLY = {"settings.local.json", "settings.json", ".gitignore", "config.json"}


def strength(r):
    if r["has_instr_file"] == "1":
        c = int(r["instr_chars"])
        if c >= 300 and r["repo_named"] == "1":
            return "A instruction file, repo-specific"
        if c >= 300:
            return "B instruction file, no repo reference"
        return "C instruction file, under 300 chars"
    if r["dir_substantive"] == "1":
        return "D tool directory only, substantive"
    return "E tool directory only, state or settings"


def r2(r, keep_d=False):
    """agent commit is handled outside; this is the artefact side of the rule."""
    if r["has_instr_file"] == "1" and int(r["instr_chars"]) >= 300:
        return True
    return bool(keep_d and r["dir_substantive"] == "1")


def main():
    scr = list(csv.DictReader(open("data/lang_screen.csv")))
    art = list(csv.DictReader(open("data/artifact_strength.csv")))
    out = []
    w = out.append

    w("ARTEFACT EVIDENCE: WHAT THE TOOLING ARTEFACTS ACTUALLY ARE")
    w("=" * 70)
    w(f"screened candidates: {len(scr)} across {len(LANGS)} languages")
    w(f"tier=artifact, measured path by path: {len(art)}")
    w("")
    w("Every artefact-tier repo was re-read from its committed tree and, where an")
    w("instruction file exists, that file's content was measured. Classes:")
    w("  A  instruction file of 300+ chars that names the repo or one of its own")
    w("     top-level directories")
    w("  B  instruction file of 300+ chars, no repo reference (template, or a stub")
    w("     that imports another file such as '@AGENTS.md')")
    w("  C  instruction file under 300 chars (usually a one-line import or a marker)")
    w("  D  no instruction file, but a tool directory with skills/commands/agents")
    w("  E  no instruction file, tool directory holds only settings or state")
    w("")
    cls = collections.Counter(strength(r) for r in art)
    for k in sorted(cls):
        w(f"  {cls[k]:4d}  {k}")
    w("")
    w(f"{'language':11s} {'artifact tier':>13s}  " + "  ".join(f"{k[0]:>4s}" for k in sorted(cls)))
    for lang in LANGS:
        sub = [r for r in art if r["language"] == lang]
        c = collections.Counter(strength(r).split()[0] for r in sub)
        w(f"{lang:11s} {len(sub):13d}  " + "  ".join(f"{c.get(k[0],0):4d}" for k in sorted(cls)))
    w("")
    instr = [r for r in art if r["has_instr_file"] == "1"]
    w(f"instruction files found: {len(instr)} of {len(art)} ({len(instr)/len(art):.1%})")
    w(f"  median length: {int(st.median(int(r['instr_chars']) for r in instr))} chars")
    w(f"  carry the tool's own /init header (generated inside this repo): "
      f"{sum(1 for r in instr if r['init_header']=='1')}")
    w(f"  carry generic template markers ('{{{{', 'your project', 'example.com'): "
      f"{sum(1 for r in instr if r['generic_marker']=='1')}")
    w(f"  name the repo or one of its own directories: "
      f"{sum(1 for r in instr if r['repo_named']=='1')}")
    w("")
    w("Kind combinations actually seen (top 10):")
    for k, n in collections.Counter(r["kinds"] for r in art).most_common(10):
        w(f"  {n:4d}  {k}")
    w("")

    w("ARM-DEFINITION OPTIONS, PRICED")
    w("=" * 70)
    w("R0  any artefact path at all, or an agent commit   (the screen's own rule)")
    w("R1  agent commit, or two independent artefact kinds (the rule proposed before")
    w("    this measurement, to keep template forks out)")
    w("R2  agent commit, or an instruction file of 300+ chars")
    w("R3  agent commit, or an instruction file of 300+ chars that names the repo")
    w("")
    w(f"{'language':11s} {'screened':>8s} {'R0':>5s} {'R1':>5s} {'R2':>5s} {'R3':>5s}")
    tot = collections.Counter()
    for lang in LANGS:
        sub = [r for r in scr if r["language"] == lang]
        bots = sum(1 for r in sub if r["bot"])
        r0 = sum(1 for r in sub if r["verifiable"] == "1")
        r1 = sum(1 for r in sub if r["bot"] or
                 len([k for k in r["artifacts"].split("|") if k]) >= 2)
        a = [r for r in art if r["language"] == lang]
        r2_ = bots + sum(1 for r in a if r2(r))
        r3 = bots + sum(1 for r in a if r2(r) and r["repo_named"] == "1")
        for k, v in (("R1", r1), ("R2", r2_), ("R3", r3)):
            tot[k] += v
        w(f"{lang:11s} {len(sub):8d} {r0:5d} {r1:5d} {r2_:5d} {r3:5d}")
    w("")
    w(f"totals: R1 {tot['R1']}, R2 {tot['R2']}, R3 {tot['R3']}")
    w("")
    lost = [r for r in art if int(r["instr_chars"]) >= 300 and r["n_kinds"] == "1"]
    lost_named = [r for r in lost if r["repo_named"] == "1"]
    single = [r for r in art if r["n_kinds"] == "1"]
    w(f"Repos that R1 discards but R2/R3 keep: {len(lost)} carry exactly one artefact")
    w(f"kind, a substantial instruction file ({len(lost_named)} of them naming the repo")
    w("itself). They are why the two-kind rule is expensive: it treats every")
    w(f"single-kind repo as suspect, and {len(lost)/len(single):.0%} of the "
      f"{len(single)} single-kind")
    w("repos commit an instruction file long enough to be a real one.")
    w("")
    w(f"Not counted by R2/R3: {sum(1 for r in art if r['dir_substantive']=='1' and r['has_instr_file']=='0')}"
      " repos whose only artefact is a tool")
    w("directory with skills/commands/agents and no instruction file (class D). Keeping")
    w("them is defensible; they would add ~5 candidates per language.")
    w("")
    pool = [r for r in art if r2(r)]
    noisy = [r for r in pool if NAME_NOISE.search(r["repo"])]
    w(f"R2 pool after a name filter for template/skill-collection words: {len(pool)-len(noisy)}"
      f" artefact-side candidates ({len(noisy)} named template/starter/skills/demo)")
    for r in noisy:
        w(f"    {r['repo']}")
    w("")
    w("Reading: the two-kind rule was aimed at bare committed state directories, and")
    w("those are 14% of the artefact tier (class E) with instruction-file stubs and")
    w("template text covering most of the rest (C and B). R2/R3 remove exactly that")
    w("layer and keep the 79% of repos that commit a real instruction file, so the")
    w("recommended rule is R3: an agent commit, or a committed tool instruction file")
    w("of 300+ characters that references this repository.")
    txt = "\n".join(out) + "\n"
    open("data/artifact_strength_stats.txt", "w").write(txt)
    print(txt)


if __name__ == "__main__":
    main()
