#!/usr/bin/env python3
"""gate.py — deterministic PR risk score. No model calls; same facts → same score.

usage: gate.py --config github (--facts facts.json | --pr N) [--json]
facts: {"files": [{"path","additions","deletions","status": "added|modified|removed|renamed"}], "body": str, "labels": [str]}
"""
import argparse, json, os, re, sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prlib

SIZE_STEPS = [(50, 0), (200, 5), (500, 10), (1000, 20)]


def size_points(lines):
    for limit, pts in SIZE_STEPS:
        if lines <= limit:
            return pts
    return 30


def changed_lines(patch):
    """Added and removed lines of a unified diff (no headers)."""
    return [l[1:] for l in (patch or "").splitlines() if l[:1] in "+-" and not l.startswith(("+++", "---"))]


COMMENT_JS = re.compile(r"^\s*(//|/\*|\*(\s|/|$)|<!--|$)")
COMMENT_HASH = re.compile(r"^\s*(#|$)")
PATCH_CAP = 20000


def comment_only(f):
    """True when we have the whole patch and every changed line is a comment or blank (rules then ignore the file).
    `#` counts as a comment only outside JS/TS (where `#x` is a private field)."""
    patch = f.get("patch")
    if not patch or len(patch) >= PATCH_CAP:
        return False
    rx = COMMENT_JS if re.search(r"\.(ts|tsx|js|jsx|mjs|cjs)$", f["path"]) else COMMENT_HASH
    lines = changed_lines(patch)
    return bool(lines) and all(rx.match(l) for l in lines)


def paths_of(f):
    """A renamed file is checked under its old path too, so moving lib/auth.ts away is still an auth change."""
    return [p for p in (f["path"], f.get("previous")) if p]


HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def diff_lines(patch):
    """Map visible added and removed lines to GitHub review anchors."""
    left = right = None
    for row in patch.split("\n"):
        hunk = HUNK.match(row)
        if hunk:
            left, right = map(int, hunk.groups())
        elif left is not None:
            if row.startswith("+"):
                yield "RIGHT", right, row[1:]
                right += 1
            elif row.startswith("-"):
                yield "LEFT", left, row[1:]
                left += 1
            elif row.startswith(" "):
                left += 1
                right += 1


def config_for(repo, explicit=None):
    if explicit:
        return prlib.load_config(explicit)
    return prlib.load_config("github")


def score(facts, cfg):
    files = facts.get("files") or []
    th = cfg.get("thresholds", {})
    low_max, high_min = th.get("low_max", 19), th.get("high_min", 70)
    parts, forced = [], []

    docs = cfg.get("doc_globs", ["**/*.md", "docs/**"])

    def is_logic(p):
        return prlib.match(p, cfg.get("logic_globs", [])) and not prlib.match(p, cfg.get("ui_globs", []))
    code = [f for f in files if not prlib.match(f["path"], cfg.get("test_globs", [])) and not prlib.match(f["path"], docs)
            and not comment_only(f)]

    # 1. sensitive path rules (each rule counts once; tests and docs never trigger a rule)
    rule_points = 0
    for rule in cfg.get("rules", []):
        pool0 = [f for f in code if not rule.get("logic_only") or any(is_logic(p) for p in paths_of(f))]
        hit = [f for f in pool0 if any(prlib.match(p, rule.get("globs", [])) for p in paths_of(f))]
        pat = rule.get("content")
        if pat and rule.get("globs"):  # globs + content: both must match
            rx = re.compile(pat)
            hit = [f for f in hit if any(rx.search(l) for l in changed_lines(f.get("patch")))]
        hit = [f["path"] for f in hit]
        if pat and not rule.get("globs"):
            rx = re.compile(pat)
            pool = [f for f in code if not (rule.get("skip_tooling") and prlib.match(f["path"], cfg.get("tooling_globs", [])))]
            hit = [f["path"] for f in pool if any(rx.search(l) for l in changed_lines(f.get("patch")))]
        if not hit:
            continue
        if rule.get("force") == "high":
            forced.append(rule["id"])
            parts.append({"item": f"rule:{rule['id']}", "points": 0, "force": "high", "files": hit[:5]})
        else:
            pts = min(rule.get("points", 0), max(0, cfg.get("rule_points_cap", 30) - rule_points))
            rule_points += pts
            parts.append({"item": f"rule:{rule['id']}", "points": pts, "files": hit[:5]})

    # 2. behaviour code
    def is_test(p): return prlib.match(p, cfg.get("test_globs", []))
    logic = [f for f in files if is_logic(f["path"])
             and not is_test(f["path"]) and not prlib.match(f["path"], cfg.get("ignore_size_globs", []))]
    tooling = [f for f in logic if prlib.match(f["path"], cfg.get("tooling_globs", []))]
    runtime = [f for f in logic if f not in tooling]
    if logic:
        all_new = all(f.get("status") == "added" for f in logic)
        base = cfg.get("logic_points", 20) if runtime else cfg.get("tooling_points", 5)
        if all_new and runtime:
            base //= 2
        parts.append({"item": "logic" if runtime else "tooling", "points": base, "files": [f["path"] for f in logic[:5]]})
        lines = sum(int(f.get("additions", 0)) + int(f.get("deletions", 0)) for f in logic)
        pts = size_points(lines)
        if all_new or not runtime:
            pts //= 2
        parts.append({"item": "size", "points": pts, "lines": lines, "all_new": all_new})
        if len(logic) > 20:
            parts.append({"item": "many-files", "points": 5, "count": len(logic)})
        if any(f.get("status") == "removed" for f in logic):
            parts.append({"item": "deletes-code", "points": 5})
        if runtime and not any(is_test(f["path"]) for f in files):
            parts.append({"item": "no-tests", "points": 10})
        if runtime and not prlib.has_test_plan(facts.get("body", "")):
            parts.append({"item": "no-test-plan", "points": 10})

    # 3. content rules cannot see a file whose patch GitHub omitted or we cut: keep such a PR out of "low"
    if any(r.get("content") for r in cfg.get("rules", [])):
        # only for facts fetched from GitHub (they carry a "patch" key; GitHub leaves it empty for big diffs)
        blind = [f["path"] for f in code if "patch" in f and is_logic(f["path"]) and f.get("status") != "removed"
                 and re.search(r"\.(ts|tsx|js|jsx|mjs|cjs|py|sql|ya?ml|sh)$", f["path"])
                 and not prlib.match(f["path"], cfg.get("ignore_size_globs", []))
                 and (not f["patch"] or len(f["patch"]) >= PATCH_CAP)]
        if blind:
            parts.append({"item": "patch-incomplete", "points": 20, "files": blind[:5]})

    incomplete = 0
    if facts.get("complete_files_required"):
        incomplete = sum(f["additions"] + f["deletions"] != sum(1 for _ in diff_lines(f.get("patch") or ""))
                         for f in files)
        if incomplete:
            forced.append("patch-incomplete")
            parts.append({"item": "patch-incomplete", "points": 0, "force": "high"})
    total = sum(p["points"] for p in parts)
    tier = "high" if forced or total >= high_min else ("low" if total <= low_max else "medium")
    return {"score": total, "tier": tier, "forced": forced, "parts": parts, "incomplete": incomplete,
            "thresholds": {"low_max": low_max, "high_min": high_min}}


def fetch_facts(repo, pr):
    files = prlib.gh_pages(f"repos/{repo}/pulls/{pr}/files?per_page=100")
    view = prlib.gh_json(["pr", "view", str(pr), "-R", repo, "--json", "body,labels,title"])
    return {"pr": pr, "repo": repo, "title": view.get("title", ""), "body": view.get("body") or "",
            "labels": [l["name"] for l in view.get("labels", [])], "complete_files_required": True,
            "files": [{"path": f["filename"], "additions": f["additions"], "deletions": f["deletions"],
                       "status": f["status"], "previous": f.get("previous_filename"),
                       "patch": (f.get("patch") or "")[:PATCH_CAP]} for f in files]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--facts")
    ap.add_argument("--pr", type=int)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    cfg = prlib.load_config(a.config)
    facts = json.load(open(a.facts)) if a.facts else fetch_facts(cfg["repo"], a.pr)
    r = score(facts, cfg)
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=1))
    else:
        why = ", ".join(f"{p['item']}+{p['points']}" if not p.get("force") else f"{p['item']}=높음" for p in r["parts"])
        print(f"{r['tier']} {r['score']} ({why or '점수 항목 없음: 문구·UI·문서·시험만'})")


if __name__ == "__main__":
    main()
